"""CPU-only contracts for the frozen Predictor counterfactual, not CUDA proof."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

from tools import run_kvzap_single_path as single

ablation = single.load_research("sparse_kv_predictor_ablation")


def options(variant="P0", action="validate"):
    return SimpleNamespace(action=action, context_tokens=16384, steps=1 if action == "first_jit" else 257,
        capacity=257, layers=list(range(36)), selected_cache="backend", threshold=-4,
        path="full" if variant == "full" else "sparse",
        selection_dispatch="generic" if variant == "full" else "fixed",
        score_execution="post", output_views="original",
        numerical_policy="record" if variant == "full" and action != "first_jit" else "strict")


def base_contract():
    value = {key: "test" for key in ablation.COMMON_KEYS}
    value.update(path="sparse", layers=list(range(36)), capacity=257, context_tokens=16384,
        prefill_token_ids=[10, 11], threshold=-4, window=128, seed=42, dtype="bf16",
        selected_cache_ownership="backend_after_prefill", selection_dispatch="fixed_single_fused_w128_v1")
    return value


def source_proof(contract, report, tokens):
    steps = 257
    return dict(schema=single.SCHEMA, contract=contract, status="PASS", action="validate", steps=steps,
        token_ids=[tokens], generation_checks=[True] * 258, selector_posts=36,
        results=[dict(layer=layer, completed_calls=steps,
            checks=[dict(call=call, finite=True, copied_kv_exact=True,
                         max_abs_error=0., allowed_max_abs_error=.01) for call in range(1, 258)],
            terminal={"sparse": dict(phase="closed", call=steps, post_version=515,
                accounting=dict(registered_future_input_views=0, decision_tape_bytes=0))}) for layer in range(36)],
        adapters=[dict(layer=layer, qkv_exact=steps, projection_exact=steps, backend_calls=steps,
            native_decode=0, native_prefill=1, readers=1) for layer in range(36)],
        frontends=[dict(layer=layer, score_exact_checks=258, window_exact_checks=258,
            selection_dispatch="fixed_single_fused_w128_v1", decode_posts=steps,
            fused_maturity_launches=steps) for layer in range(36)],
        predictor_diagnostic=report)


def write_source(directory, *, rows=None):
    directory.mkdir(exist_ok=True)
    controller = ablation.PredictorDiagnostic("P0", "validate", directory, record=True)
    contract = base_contract()
    contract["predictor_diagnostic"] = controller.configure(contract, {"uuid": "cpu-test"}, options())
    controller.prepare("cpu")
    # Synthetic coverage builds a source fixture; actual CUDA coverage is not
    # asserted by these CPU tests. The original gate remains active below.
    controller.scores.zero_()
    controller.drops.zero_()
    controller.tokens_seen = list(range(257))
    controller.score_seen = controller.live_seen = {layer: 257 for layer in range(36)}
    controller.mature_seen = controller.decision_seen = {layer: 257 for layer in range(36)}
    controller.prefill_seen = set(range(36))
    controller.post_seen = {layer: 257 for layer in range(36)}
    controller.audit = {str(layer): [] for layer in range(36)}
    if rows is not None:
        controller.audit["0"] = rows
        for row in rows[1:]:
            controller.scores[0, row["call"] - 1] = row["score"].reshape(8)
            controller.drops[0, row["call"] - 1] = row["drop"].reshape(8)
    report = controller.finalize({"token_ids": [controller.tokens_seen]})
    proof = source_proof(contract, report, controller.tokens_seen)
    single.check_gate(proof, contract, 257)
    (directory / "summary.json").write_text(json.dumps(proof))
    return directory / "score_tape.pt"


def make_controller(tmp_path, variant="P1", action="check", rows=None):
    tape = write_source(tmp_path / "capture", rows=rows)
    controller = ablation.PredictorDiagnostic(variant, action, tmp_path / variant, tape)
    controller.configure(base_contract(), {"uuid": "cpu-test"}, options(variant, action))
    controller.prepare("cpu")
    return controller


def test_score_payload_arithmetic_and_fixed_views_are_real_aliases(tmp_path):
    c = make_controller(tmp_path)
    assert ablation.SCORE_BYTES == 148032
    assert c.score_gpu.numel() * c.score_gpu.element_size() == 148032
    for layer, call in ((0, 0), (17, 128), (35, 256)):
        view = c.score_views[layer][call]
        assert view.shape == (1, 8, 1) and view.is_contiguous()
        assert view.untyped_storage().data_ptr() == c.score_gpu.untyped_storage().data_ptr()
        assert view.storage_offset() == (layer * 257 + call) * 8
    proposed = torch.tensor([[999]])
    result = c.token(1, proposed)
    assert result is c.token_views[0] and result.item() == 0 and proposed.item() == 999
    with pytest.raises(ValueError, match="next actual Decode"):
        c.token(1, proposed)
    c.close()
    assert c.score_gpu is c.token_gpu is None and not c.score_views and not c.token_views


@pytest.mark.parametrize("variant", ["P0", "P1", "P2", "full"])
def test_paths_keep_expected_supply_and_live_execution(tmp_path, variant):
    c = make_controller(tmp_path, variant)
    c.token(1, torch.tensor([[9]]))
    if variant == "full":
        assert not c.execute_predictor and c.score_gpu is None
        return
    frontend = SimpleNamespace(pair=SimpleNamespace(layer=0, call=1))
    live = torch.ones(1, 8, 1, dtype=torch.bfloat16) if c.execute_predictor else None
    actual = c.score(frontend, live)
    assert (actual is live) == (variant == "P0")
    assert c.live_seen[0] == int(variant in {"P0", "P1"})
    assert c.supply_seen[0] == int(variant in {"P1", "P2"})
    assert c.report_for_layer(0)["future_score_table_bytes"] == (4112 if variant in {"P1", "P2"} else 0)
    with pytest.raises(ValueError, match="next post"):
        c.score(frontend, live)


@pytest.mark.parametrize("fault", ["finite", "payload", "dtype", "shape", "drop_payload", "drop_dtype", "drop_shape"])
def test_tape_mutations_are_rejected(tmp_path, fault):
    path = write_source(tmp_path)
    tape = torch.load(path, weights_only=True)
    if fault == "finite":
        tape["scores"][0, 0, 0] = float("nan")
    elif fault == "payload":
        tape["scores"][0, 0, 0] = 1
    elif fault == "dtype":
        tape["scores"] = tape["scores"].float()
    elif fault == "drop_payload":
        tape["drops"][0,0,0] = ~tape["drops"][0,0,0]
    elif fault == "drop_dtype":
        tape["drops"] = tape["drops"].to(torch.int8)
    elif fault == "drop_shape":
        tape["drops"] = tape["drops"][:,:-1]
    else:
        tape["tokens"] = tape["tokens"][:-1]
    with pytest.raises(ValueError):
        ablation.validate_tape(tape)


@pytest.mark.parametrize("fault", ["missing", "failed", "original_gate", "wrong_identity", "flat_tokens"])
def test_source_requires_actual_completed_original_proof(tmp_path, fault):
    path = write_source(tmp_path)
    proof_path = tmp_path / "summary.json"
    proof = json.loads(proof_path.read_text())
    if fault == "missing":
        proof_path.unlink()
    else:
        if fault == "failed":
            proof["status"] = "FAIL"
        elif fault == "original_gate":
            proof["results"][0]["checks"][0]["copied_kv_exact"] = False
        elif fault == "wrong_identity":
            proof["predictor_diagnostic"]["captured_tape_identity"] = "wrong"
        else:
            proof["token_ids"] = proof["token_ids"][0]
        proof_path.write_text(json.dumps(proof))
    with pytest.raises((ValueError, FileNotFoundError)):
        ablation.PredictorDiagnostic("P2", "check", tmp_path / "out", path)


@pytest.mark.parametrize("field,value", [("context_tokens",4096), ("steps",256), ("capacity",258),
    ("layers",[0,17,35]), ("score_execution","post_graph"), ("numerical_policy","record"),
    ("request_trace",True), ("boundary_diagnostics",True)])
def test_frozen_shape_and_measurement_contract(tmp_path, field, value):
    c = ablation.PredictorDiagnostic("P0", "validate", tmp_path, record=True)
    args = options()
    setattr(args, field, value)
    with pytest.raises(ValueError, match="frozen"):
        c.validate_args(args)


def test_first_jit_uses_same_full_tape_with_one_step_coverage(tmp_path):
    c = make_controller(tmp_path, "full", "first_jit")
    c.token(1, torch.tensor([[999]]))
    assert c.finalize({"token_ids": [[0]]})["coverage_complete"]
    report = c.report()
    assert report["expected_steps"] == 1 and report["token_table_bytes"] == 2056
    assert report["strict_state_equivalence"] == "NOT_APPLICABLE_FULL"


def fake_frontend():
    bases = torch.arange(8, dtype=torch.int64) * 512
    positions = torch.full((8 * 512,), -1, dtype=torch.int64)
    for base in bases:
        positions[base:base+128] = torch.arange(16384-128,16384)
    recent = torch.full((8,129),-1,dtype=torch.int64)
    recent[:,:128] = torch.arange(128)
    state = SimpleNamespace(lengths_cuda=torch.full((8,),128,dtype=torch.int32),
        recent_slots_cuda=recent, row_bases_cuda=bases, position_pool=positions,
        block_table=torch.arange(16).reshape(8,2), keep_cuda=torch.ones(8,dtype=torch.bool),
        materialize=lambda: (torch.zeros(8*128,1,128,dtype=torch.bfloat16),
                             torch.ones(8*128,1,128,dtype=torch.bfloat16)))
    c = SimpleNamespace(state=state, call=0, phase="ready", published_call=0, post_version=1,
        graph_output=torch.zeros(1,32,1,128,dtype=torch.bfloat16))
    p = SimpleNamespace(post_call=0,qkv=tuple(torch.zeros(1,h,1,128,dtype=torch.bfloat16) for h in (32,8,8)))
    pair = SimpleNamespace(layer=0,call=0,validate=True,initial_tokens=16384,
        initial_checks=[{"exact_kv":True}],checks=[],producer=p)
    p.drop=torch.empty(1,8,1,dtype=torch.bool)
    return SimpleNamespace(pair=pair,consumer=c,producer=p,window=torch.full((1,8,128),-5.,dtype=torch.bfloat16),
        mature_score=torch.empty(1,8,1,dtype=torch.bfloat16),drop=p.drop,
        post_call=0,cursor=0)


def step(c, f, call):
    c.token(call, torch.tensor([[call - 1]]))
    old_drop = f.drop.clone() if call > 1 else None
    f.pair.call=call
    live=torch.full((1,8,1),float(call),dtype=torch.bfloat16) if c.execute_predictor else None
    score=c.score(f,live) if c.execute_mature else None
    s=f.consumer.state
    keep=torch.ones(8,dtype=torch.bool) if call==1 else ~old_drop.reshape(8)
    i=(call+127)%129
    slots=torch.where(keep,s.lengths_cuda.long(),s.recent_slots_cuda[:,i])
    s.position_pool[s.row_bases_cuda+slots]=16384+call-1
    s.recent_slots_cuda[:,i]=slots
    s.lengths_cuda+=keep.to(torch.int32)
    s.keep_cuda.copy_(keep)
    if c.execute_mature:
        f.mature_score.copy_(f.window[:,:,f.cursor:f.cursor+1])
        f.drop.copy_(f.mature_score.float() < -4)
        f.window[:,:,f.cursor:f.cursor+1].copy_(score)
        c.mature_seen[0]+=1
    c.publish_drop(f)
    f.cursor=call%128
    f.post_call=f.producer.post_call=call
    f.consumer.call=f.consumer.published_call=call
    f.consumer.post_version=2*call+1
    f.pair.checks.append({"call":call})
    c.after_post(f,score)


def test_real_ring_and_slot_transitions_match_frozen_record(tmp_path):
    source=ablation.PredictorDiagnostic("P0","validate",tmp_path / "capture",record=True)
    source.configure(base_contract(),{"uuid":"cpu-test"},options())
    source.prepare("cpu")
    f=fake_frontend()
    source.after_post(f,None)
    step(source,f,1)
    step(source,f,2)
    recorded=copy.deepcopy(source.audit["0"])
    c=make_controller(tmp_path,"P2","validate",rows=recorded)
    g=fake_frontend()
    c.after_post(g,None)
    step(c,g,1)
    step(c,g,2)
    assert c.post_seen[0]==2 and c.live_seen[0]==0
    assert c.previous[0]["positions"].equal(source.previous[0]["positions"])
    assert "positions" not in recorded[1]  # no per-step full-position dump
    c.close()


def test_score_mismatch_saves_actual_failure_before_raising(tmp_path):
    c=make_controller(tmp_path,"P1","validate")
    c.token(1,torch.tensor([[0]]))
    f=SimpleNamespace(pair=SimpleNamespace(layer=0,call=1))
    with pytest.raises(AssertionError,match="live_score"):
        c.score(f,torch.ones(1,8,1,dtype=torch.bfloat16))
    failure=torch.load(tmp_path / "P1/diagnostic_failure/mismatch.pt",weights_only=True)
    assert torch.equal(failure["actual"],torch.ones(1,8,1,dtype=torch.bfloat16))
    assert torch.equal(failure["expected"],torch.zeros(1,8,1,dtype=torch.bfloat16))


def test_missing_calls_and_state_checks_cannot_be_promoted(tmp_path):
    c=make_controller(tmp_path,"P2","validate")
    with pytest.raises(AssertionError,match="incomplete fixed token"):
        c.finalize({"token_ids":[[]]})
    c.tokens_seen=list(range(257))
    with pytest.raises(AssertionError,match="score coverage"):
        c.finalize({"token_ids":[c.tokens_seen]})
    c.score_seen={layer:257 for layer in range(36)}
    c.mature_seen=c.decision_seen={layer:257 for layer in range(36)}
    with pytest.raises(AssertionError,match="state equivalence"):
        c.finalize({"token_ids":[c.tokens_seen]})


def test_changed_initial_valid_kv_is_rejected_even_before_any_drop(tmp_path):
    source=ablation.PredictorDiagnostic("P0","validate",tmp_path / "source",record=True)
    source.configure(base_contract(),{"uuid":"cpu-test"},options())
    source.prepare("cpu")
    f=fake_frontend()
    source.after_post(f,None)
    reference=copy.deepcopy(source.audit["0"])
    c=make_controller(tmp_path,"P2","validate",rows=reference)
    g=fake_frontend()
    good=g.consumer.state.materialize()
    changed=good[0].clone()
    changed[0,0,0]=1
    g.consumer.state.materialize=lambda: (changed,good[1])
    with pytest.raises(AssertionError,match="initial_kv_fingerprints"):
        c.after_post(g,None)
    receipt=json.loads((tmp_path / "P2/diagnostic_failure/mismatch.json").read_text())
    assert receipt["call"]==0 and receipt["field"]=="initial_kv_fingerprints"


def test_initial_content_fingerprint_includes_all_raw_bits_and_dtype():
    a=torch.tensor([0.,1.],dtype=torch.bfloat16)
    assert ablation.content_fingerprint(a)==ablation.content_fingerprint(a.clone())
    changed=a.clone()
    changed[0]=-0.0
    assert torch.equal(a,changed)
    assert ablation.content_fingerprint(a)!=ablation.content_fingerprint(changed)
    assert ablation.content_fingerprint(a)!=ablation.content_fingerprint(a.float())


@pytest.mark.parametrize('action', ['validate', 'check', 'bench', 'first_jit'])
def test_full_record_policy_is_explicit_and_first_jit_keeps_same_contract(tmp_path, action):
    c = make_controller(tmp_path, variant='full', action=action)
    args = options('full', action)
    spec = c.configure(base_contract(), {'uuid': 'cpu-test'}, args)
    assert spec['numerical_contract'] == 'full_record_finite_v1'
    args.numerical_policy = 'record' if action == 'first_jit' else 'strict'
    with pytest.raises(ValueError, match='frozen'):
        c.validate_args(args)


@pytest.mark.parametrize('variant', ['P3','P4'])
def test_preloaded_decisions_keep_actual_outlet_and_original_state_transition(tmp_path, variant):
    source=ablation.PredictorDiagnostic('P0','validate',tmp_path/'source',record=True)
    source.configure(base_contract(),{'uuid':'cpu-test'},options())
    source.prepare('cpu')
    f=fake_frontend();source.after_post(f,None)
    step(source,f,1);step(source,f,2)
    c=make_controller(tmp_path,variant,'validate',rows=copy.deepcopy(source.audit['0']))
    g=fake_frontend();c.after_post(g,None)
    outlet=g.drop;initial=g.window.clone()
    for call in (1,2):
        step(c,g,call)
        assert g.drop is outlet and g.producer.drop is outlet
        assert torch.equal(g.drop,source.audit['0'][call]['drop'])
        if call==2:assert torch.equal(c.previous[0]['positions'],source.previous[0]['positions'])
        assert c.drop_supply_seen[0]==c.decision_seen[0]==call
        assert c.mature_seen[0]==(call if variant=='P3' else 0)
        if variant=='P4':assert torch.equal(g.window,initial)
    assert c.score_gpu is None if variant=='P4' else c.score_gpu is not None
    assert c.drop_views[0][1].untyped_storage().data_ptr()==c.drop_gpu.untyped_storage().data_ptr()
    with pytest.raises(ValueError,match='decision supply'):c.publish_drop(g)
    c.close();assert c.drop_gpu is None and not c.drop_views


@pytest.mark.parametrize('fault',['early','replace_outlet','wrong_drop','frozen_ring'])
def test_p4_cannot_waive_decision_time_identity_or_consumer_checks(tmp_path,fault):
    c=make_controller(tmp_path,'P4','validate')
    f=fake_frontend()
    # Reuse matching initial fields; these tests target post-time checks.
    c.reference_audit['layers']['0']=[dict(call=0)]
    c.observe=False
    if fault=='early':
        f.pair.call=1
        with pytest.raises(ValueError,match='decision supply'):c.publish_drop(f)
        return
    c.token(1,torch.tensor([[0]]));f.pair.call=1
    if fault=='replace_outlet':
        f.drop=f.drop.clone()
        with pytest.raises(ValueError,match='outlet'):c.publish_drop(f)
        return
    # A real two-step source supplies the reference for corruption tests.
    source=ablation.PredictorDiagnostic('P0','validate',tmp_path/'src',record=True)
    source.configure(base_contract(),{'uuid':'cpu-test'},options());source.prepare('cpu')
    original=fake_frontend();source.after_post(original,None);step(source,original,1)
    separate=tmp_path/'case';separate.mkdir()
    c=make_controller(separate,'P4','validate',rows=source.audit['0'])
    f=fake_frontend();c.after_post(f,None)
    if fault=='wrong_drop':c.drop_gpu[0,0].logical_not_()
    if fault=='frozen_ring':f.window.add_(1)
    with pytest.raises(AssertionError,match='published_drop|frozen_prefill_ring'):
        step(c,f,1)
    assert (separate/'P4/diagnostic_failure/mismatch.pt').is_file()


def test_p3_computed_drop_must_match_record_before_copy(tmp_path):
    c=make_controller(tmp_path,'P3','validate')
    c.token(1,torch.tensor([[0]]))
    f=fake_frontend();f.pair.call=1
    c.score(f,None);c.mature_seen[0]=1
    f.drop.fill_(True)  # tape is all False
    with pytest.raises(AssertionError,match='live_drop'):c.publish_drop(f)
    assert f.drop.all() and c.drop_supply_seen[0]==c.decision_seen[0]==0
    assert (tmp_path/'P3/diagnostic_failure/mismatch.pt').is_file()


def test_graph_drop_binds_source_once_and_does_not_copy_at_post(tmp_path):
    c = make_controller(tmp_path, 'P4_graph')
    f = fake_frontend()
    bound = []
    f.consumer.bind_diagnostic_drop_tape = bound.append
    c.bind_frontend(f)
    assert len(bound) == 1 and bound[0].shape == (257, 8)
    assert bound[0].untyped_storage().data_ptr() == c.drop_gpu.untyped_storage().data_ptr()
    assert c.supply_weakrefs[-1][1]() is bound[0]
    with pytest.raises(ValueError, match='bind once'):
        c.bind_frontend(f)
    c.token(1, torch.tensor([[0]]))
    f.pair.call = 1
    f.drop.fill_(True)  # Tape is False. A hidden post copy would overwrite this.
    c.publish_drop(f)
    assert f.drop.all() and c.drop_supply_seen[0] == c.decision_seen[0] == 1
    r = c.report_for_layer(0)
    assert r['decision_copy_submissions'] == r['decision_copy_bytes'] == 0
    assert r['recorded_drop_reads'] == 1 and r['future_drop_table_bytes'] == 2056
    with pytest.raises(ValueError, match='decision supply'):
        c.publish_drop(f)
    c.close()
    assert c.drop_gpu is None and not c.drop_views


def test_graph_post_rejects_unbound_source(tmp_path):
    c = make_controller(tmp_path, 'P4_graph')
    f = fake_frontend()
    c.token(1, torch.tensor([[0]])); f.pair.call = 1
    with pytest.raises(ValueError, match='not bound'):
        c.publish_drop(f)
