"""CPU contract checks; actual CUDA consumers are exercised by Phase A only."""
import copy
import json
from types import SimpleNamespace

import pytest
import torch

from tools import run_kvzap_attention_layout_validation as phase


def metadata():
    states = {}
    for layer, (call, post, context_phase) in phase.LAYERS.items():
        states[str(layer)] = dict(attention_call=call, producer_current_call=call,
            context_call=call, expected_attention_call=call, producer_post_call=post,
            context_published_call=post, frontend_post_call=post, expected_post_call=post,
            context_phase=context_phase, current_qkv_position=4096 + call - 1,
            raw_history_rows=4096 + call, qkv_and_backend_output_valid=True, not_yet_produced=[])
    return dict(schema="kvzap-triggered-capture-diagnostic-1", diagnostic_only=True,
        capture_complete=True, trigger_status="TRIGGERED", snapshot_error=None, cleanup_error=None,
        trigger=dict(call=182, layer=17, phase="after_attention_validation_before_o_proj_and_post"),
        generation_mode="natural_free_generation", runner_action="validate", states=dict(selected=states))


@pytest.fixture
def sample():
    generator = torch.Generator().manual_seed(123)
    query = torch.randn(1, 32, 1, 128, generator=generator, dtype=torch.bfloat16)
    raw_k = torch.randn(1, 8, 6, 128, generator=generator, dtype=torch.bfloat16)
    raw_v = torch.randn(1, 8, 6, 128, generator=generator, dtype=torch.bfloat16)
    capacities = [512] + [256] * 7
    bases = [0]
    for capacity in capacities[:-1]:
        bases.append(bases[-1] + capacity)
    total = sum(capacities)
    pool_k = torch.full((total // 256, 256, 1, 128), float("nan"), dtype=torch.bfloat16)
    pool_v = pool_k.clone()
    table = torch.zeros(8, 2, dtype=torch.int32)
    positions = torch.full((total,), -1, dtype=torch.int64)
    physical = torch.tensor([5, 1, 3])
    for head, (start, capacity) in enumerate(zip(bases, capacities)):
        table[head, :capacity // 256] = torch.arange(start // 256, (start + capacity) // 256)
        positions[start:start + 3] = physical
        pool_k.view(total, 1, 128)[start:start + 3, 0] = raw_k[0, head, physical]
        pool_v.view(total, 1, 128)[start:start + 3, 0] = raw_v[0, head, physical]
    tensors = {"producer/query": query, "raw_history/keys": raw_k, "raw_history/values": raw_v,
        "producer/key": raw_k[:, :, -1:].clone(), "producer/value": raw_v[:, :, -1:].clone(),
        "backend/query_slot": query.clone(), "backend/key_slot": raw_k[:, :, -1:].clone(),
        "backend/value_slot": raw_v[:, :, -1:].clone(), "backend/position_cuda": torch.tensor(6),
        "backend/graph_output": query.clone(), "state/keys": pool_k, "state/values": pool_v,
        "state/row_bases_cuda": torch.tensor(bases), "state/lengths_cuda": torch.full((8,), 3, dtype=torch.int32),
        "state/block_table": table, "state/position_pool": positions}
    state = dict(raw_history_rows=6, current_qkv_position=5)
    return tensors, state


def test_source_call_and_phase_are_distinct_not_aligned():
    original = metadata()
    phase.validate_metadata(original)
    broken = copy.deepcopy(original)
    broken["states"]["selected"]["35"]["attention_call"] = 182
    with pytest.raises(AssertionError, match="wrong attention_call"):
        phase.validate_metadata(broken)
    broken = copy.deepcopy(original)
    broken["states"]["selected"]["17"]["context_phase"] = "ready"
    with pytest.raises(AssertionError, match="wrong phase"):
        phase.validate_metadata(broken)


@pytest.mark.parametrize("field,value", [("capture_complete", False), ("snapshot_error", "lost"),
                                        ("cleanup_error", "drain failed"), ("generation_mode", "teacher_forced")])
def test_metadata_failures_are_hard_errors(field, value):
    record = metadata()
    record[field] = value
    with pytest.raises(AssertionError):
        phase.validate_metadata(record)


def test_identity_uses_live_positions_not_padding(sample):
    tensors, state = sample
    identity = phase.validate_layer(tensors, state, full_capacity=9)
    assert identity["lengths"] == [3] * 8
    assert identity["capacities"] == [512] + [256] * 7
    assert identity["max_seqlen_k"] == 512
    assert identity["physical_positions"][0].tolist() == [5, 1, 3]
    assert identity["selected"][0].nonzero().flatten().tolist() == [1, 3, 5]


@pytest.mark.parametrize("failure", ["duplicate", "out_of_range", "wrong_kv", "missing_current", "table", "capacity", "query", "cursor", "raw_nonfinite"])
def test_identity_rejects_real_corruption(sample, failure):
    tensors, state = sample
    if failure == "duplicate":
        tensors["state/position_pool"][0] = 1
    elif failure == "out_of_range":
        tensors["state/position_pool"][0] = 6
    elif failure == "wrong_kv":
        tensors["state/keys"][0, 0, 0, 0] = 88
    elif failure == "missing_current":
        tensors["state/position_pool"][0] = 2
    elif failure == "table":
        tensors["state/block_table"][0, 1] = 7
    elif failure == "capacity":
        tensors["state/lengths_cuda"][1] = 257
    elif failure == "query":
        tensors["backend/query_slot"][0, 0, 0, 0] = 88
    elif failure == "cursor":
        tensors["backend/position_cuda"].fill_(5)
    elif failure == "raw_nonfinite":
        tensors["raw_history/keys"][0, 0, 0, 0] = float("nan")
    with pytest.raises(AssertionError):
        phase.validate_layer(tensors, state, full_capacity=9)


def test_layouts_separate_full_compact_and_zero_copy_segmented(sample):
    tensors, state = sample
    identity = phase.validate_layer(tensors, state, full_capacity=9)
    layouts = phase.construct_layouts(tensors, identity, "cpu")
    assert layouts["A1"]["k"].shape == (8, 9, 1, 128)
    assert torch.equal(layouts["A1"]["k"][:, :6, 0], tensors["raw_history/keys"][0])
    assert layouts["A2"]["k"].shape == (24, 1, 128)
    assert layouts["A2"]["cu_k"].tolist() == list(range(0, 25, 3))
    assert layouts["A4"]["cu_k"].tolist() == identity["boundaries"]
    assert layouts["A4"]["k"].data_ptr() == layouts["A3"]["k"].data_ptr()
    assert layouts["A4"]["k"].untyped_storage().nbytes() == layouts["A3"]["k"].untyped_storage().nbytes()
    assert layouts["A2"]["k"].data_ptr() != layouts["A3"]["k"].data_ptr()
    assert torch.equal(layouts["A2"]["k"][:3, 0], tensors["raw_history/keys"][0, 0, [5, 1, 3]])
    assert layouts["A4"]["k"].data_ptr() != tensors["state/keys"].data_ptr()


def test_input_immutability_compares_nan_payload_bytes(sample):
    tensors, state = sample
    layout = phase.construct_layouts(tensors, phase.validate_layer(tensors, state), "cpu")["A4"]
    original = phase.snapshot_inputs(layout)
    phase.assert_readonly(layout, original)
    layout["k"][99, 0, 0] = 12
    with pytest.raises(AssertionError, match="consumer mutated input: k"):
        phase.assert_readonly(layout, original)


def test_padding_and_mutation_only_touch_working_storage(sample):
    tensors, state = sample
    identity = phase.validate_layer(tensors, state, full_capacity=9)
    layouts = phase.construct_layouts(tensors, identity, "cpu")
    original_source = tensors["state/values"].clone()
    assert not phase.padding_slices("A2", layouts["A2"], identity)
    for name in phase.VARIANTS:
        layout = layouts[name]
        original = phase.snapshot_inputs(layout)
        for tensor, _ in phase.padding_slices(name, layout, identity):
            tensor.fill_(37)
        if name == "A1":
            assert torch.equal(layout["k"][:, :6, 0], tensors["raw_history/keys"][0])
        elif name != "A2":
            for head, start in enumerate(identity["boundaries"][:-1]):
                assert torch.equal(layout["k"].view(-1, 1, 128)[start:start + 3, 0],
                                   tensors["raw_history/keys"][0, head, [5, 1, 3]])
        for key, value in original.items():
            layout[key].copy_(value)
        position, physical, target = phase.mutation_target(name, layout, identity, tensors["raw_history/keys"])
        if name != "A1":
            assert position == identity["physical_positions"][0][physical]
        target.add_(128)
        assert phase.bits_equal(tensors["state/values"], original_source)
        for key, value in original.items():
            layout[key].copy_(value)


def test_varlen_paths_share_interface_capacity_and_effective_lengths(sample, monkeypatch):
    import sys
    calls = []
    def varlen(*args, **kwargs):
        calls.append((args, kwargs))
        return (args[0].clone(), None, None, None)
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=lambda *a, **k: a[0].clone()))
    monkeypatch.setitem(sys.modules, "flash_attn.flash_attn_interface", SimpleNamespace(_flash_attn_varlen_forward=varlen))
    tensors, state = sample
    identity = phase.validate_layer(tensors, state)
    layouts = phase.construct_layouts(tensors, identity, "cpu")
    for name in ("A2", "A4"):
        output = phase.make_consumer(name, layouts[name], identity["max_seqlen_k"])()
        assert output.shape == tensors["producer/query"].shape
    for args, kwargs in calls:
        assert args[5:10] == (1, 512, 0.0, phase.SCALE, True)
        assert kwargs["block_table"] is None and kwargs["seqused_k"].tolist() == [3] * 8
        assert kwargs["window_size_left"] == kwargs["window_size_right"] == -1
    assert calls[0][0][4].tolist() != calls[1][0][4].tolist()


def test_original_numerical_envelope_has_no_epsilon_and_preserves_failure(tmp_path):
    query = torch.zeros(1, 32, 1, 128, dtype=torch.bfloat16)
    raw = torch.zeros(1, 8, 2, 128, dtype=torch.bfloat16)
    selected = torch.ones(8, 2, dtype=torch.bool)
    passed, _ = phase.check_output(query, raw, raw, selected, query, tmp_path, "zero")
    assert passed["numerical_pass"] and passed["allowed_max_abs_error"] == 0
    failed, _ = phase.check_output(query, raw, raw, selected, torch.ones_like(query), tmp_path, "failure")
    assert not failed["numerical_pass"] and failed["allowed_max_abs_error"] == 0
    saved = torch.load(tmp_path / "failure_failure.pt", weights_only=True)
    assert saved["output"].eq(1).all() and saved["reference_fp32"].eq(0).all()
    with pytest.raises(phase.ATTENTION.AttentionValidationError):
        phase.check_output(query, raw, raw, selected, torch.full_like(query, float("nan")), tmp_path, "nonfinite")
    assert (tmp_path / "nonfinite_failure.pt").is_file()


def test_capture_load_checks_tensor_inventory_and_payload_bytes(tmp_path, monkeypatch):
    record = metadata()
    tensors = {f"selected/layer{layer}/stub": torch.tensor([layer]) for layer in phase.LAYERS}
    record["snapshots"] = {key: dict(shape=[1], dtype="torch.int64", bytes=8) for key in tensors}
    record["snapshot_bytes"] = 24
    (tmp_path / "diagnostic.json").write_text(json.dumps(record))
    (tmp_path / "model").mkdir()
    (tmp_path / "model/failure.json").write_text(json.dumps(dict(status="FAIL", action="validate",
        device_identity=dict(name="NVIDIA A100-PCIE-40GB", uuid="source-gpu"))))
    torch.save(dict(diagnostic_only=True, tensors=tensors), tmp_path / "diagnostic_snapshots.pt")
    monkeypatch.setattr(phase, "validate_layer", lambda source, state: {"stub": True})
    _, _, loaded = phase.load_capture(tmp_path)
    assert set(loaded) == set(phase.LAYERS)
    record["snapshot_bytes"] = (tmp_path / "diagnostic_snapshots.pt").stat().st_size
    (tmp_path / "diagnostic.json").write_text(json.dumps(record))
    with pytest.raises(AssertionError, match="byte inventory"):
        phase.load_capture(tmp_path)


def test_missing_capture_cannot_be_reported_as_pass_or_reuse_output(tmp_path, monkeypatch):
    output = tmp_path / "out"
    args = SimpleNamespace(output=output, capture=tmp_path / "missing", device="cuda:0", expected_gpu_uuid="unused")
    monkeypatch.setattr(phase, "check_device", lambda *args: pytest.fail("CUDA checked before CPU source gate"))
    with pytest.raises(FileNotFoundError):
        phase.run(args)
    summary = json.loads((output / "summary.json").read_text())
    assert summary["status"] == "ERROR" and not summary["phase_a_pass"]
    assert summary["source_request_status"] == "CONTROL_UNMATCHED"
    with pytest.raises(FileExistsError):
        phase.run(args)


def test_consumer_import_failure_marks_variant_error(sample, tmp_path, monkeypatch):
    tensors, state = sample
    identity = phase.validate_layer(tensors, state, full_capacity=9)
    layouts = phase.construct_layouts(tensors, identity, "cpu")
    def fail(*args):
        raise ImportError("private interface unavailable")
    monkeypatch.setattr(phase, "make_consumer", fail)
    with pytest.raises(ImportError, match="private interface"):
        phase.validate_variant("A4", layouts["A4"], identity, tensors["raw_history/keys"],
                               tensors["raw_history/values"], tmp_path / "A4")
    result = json.loads((tmp_path / "A4/validation.json").read_text())
    assert result["status"] == "ERROR"
    assert (tmp_path / "A4/consumer_inputs.pt").is_file()


def test_noncontiguous_lengths_are_rejected(sample):
    tensors, state = sample
    tensors["state/lengths_cuda"] = torch.full((16,), 3, dtype=torch.int32)[::2]
    with pytest.raises(AssertionError, match="length/base"):
        phase.validate_layer(tensors, state)


def current_manifest():
    entries = []
    for call in phase.CURRENT_CALLS:
        for layer in range(36):
            key = f"u{call:03d}_layer_{layer:02d}"
            entries.append(dict(snapshot_id=key, layer=layer, call=call,
                metadata=f"snapshots/{key}/metadata.json", source_inputs=f"snapshots/{key}/source_inputs.pt"))
    return dict(schema=phase.CURRENT_CAPTURE_SCHEMA, status="COMPLETED_WITH_NUMERICAL_DIFFERENCES",
        diagnostic_only=True, capture_complete=True, context_tokens=4096, steps=257,
        calls=list(phase.CURRENT_CALLS), layers=list(range(36)), snapshot_count=108, snapshots=entries,
        generation_mode="natural_free_generation", runner_action="validate",
        device_identity=dict(name="NVIDIA A100-PCIE-40GB", uuid="source"),
        math_flags=dict(allow_tf32=False, allow_bf16_reduced_precision_reduction=True,
            cudnn_deterministic=False, cudnn_benchmark=False, deterministic_algorithms=False),
        contract=dict(path="sparse", layers=list(range(36)), context_tokens=4096, capacity=257,
            threshold=-4, window=128, dtype="bf16", input_supply="real_current_only",
            native_cache_retained=False, selected_cache_ownership="backend_after_prefill",
            selection_dispatch="fixed_single_fused_w128_v1"))


@pytest.mark.parametrize("corruption", ["duplicate", "future_call", "path", "incomplete", "score", "threshold", "nondiagnostic"])
def test_current_manifest_rejects_changed_scope_or_contract(corruption):
    manifest = current_manifest()
    phase.validate_current_manifest(manifest)
    if corruption == "duplicate": manifest["snapshots"][-1] = manifest["snapshots"][0]
    elif corruption == "future_call": manifest["calls"][-1] = 258
    elif corruption == "path": manifest["snapshots"][0]["source_inputs"] = "../other.pt"
    elif corruption == "incomplete": manifest["capture_complete"] = False
    elif corruption == "score": manifest["contract"]["score_execution"] = "pre_aux"
    elif corruption == "threshold": manifest["contract"]["threshold"] = -3
    else: manifest["diagnostic_only"] = False
    with pytest.raises(AssertionError):
        phase.validate_current_manifest(manifest)


def current_snapshot_record(manifest, identity):
    entry = manifest["snapshots"][0]
    return dict(schema="kvzap-attention-layout-current-snapshot-1", diagnostic_only=True, status="PASS",
        snapshot_id=entry["snapshot_id"], layer=0, call=1, context_tokens=4096, full_capacity=4353,
        state=dict(attention_call=1, producer_current_call=1, context_call=1, producer_post_call=0,
            context_published_call=0, context_post_version=1, context_phase="await_post",
            raw_history_rows=4097, current_qkv_position=4096),
        tensors={"stub": dict(shape=[1], dtype="torch.int64", bytes=8)}, tensor_bytes=8,
        identity=dict(identity, selected_exact=True))


def test_current_loader_is_lazy_and_rechecks_exact_phase_and_tensor_inventory(tmp_path, monkeypatch):
    manifest = current_manifest()
    identity = dict(lengths=[1]*8, capacities=[256]*8, boundaries=list(range(0, 2049, 256)),
                    full_rows=4097, max_seqlen_k=256)
    entry = manifest["snapshots"][0]
    folder = tmp_path / "snapshots" / entry["snapshot_id"]
    folder.mkdir(parents=True)
    record = current_snapshot_record(manifest, identity)
    (folder / "metadata.json").write_text(json.dumps(record))
    torch.save({"stub": torch.tensor([91])}, folder / "source_inputs.pt")
    (tmp_path / "summary.json").write_text(json.dumps(manifest))
    calls = []
    def validate(source, state, *, full_capacity):
        calls.append((int(source["stub"]), state["attention_call"], full_capacity))
        return dict(identity)
    monkeypatch.setattr(phase, "validate_layer", validate)
    _, device, snapshots = phase.load_capture(tmp_path)
    assert not calls and device["uuid"] == "source"
    iterator = snapshots.items()
    key, (_, loaded) = next(iterator)
    assert key == "u001_layer_00" and calls == [(91, 1, 4353)]
    assert loaded["source_reference"] == str((folder / "source_inputs.pt").resolve())
    with pytest.raises(FileNotFoundError):
        next(iterator)
    record["state"]["context_post_version"] = 2
    (folder / "metadata.json").write_text(json.dumps(record))
    with pytest.raises(AssertionError, match="lifecycle"):
        next(snapshots.items())
    record["state"]["context_post_version"] = 1
    record["tensor_bytes"] = 9
    (folder / "metadata.json").write_text(json.dumps(record))
    with pytest.raises(AssertionError, match="payload"):
        next(snapshots.items())


@pytest.mark.parametrize("failed_call", [None, 1])
def test_current_phase_a_handles_multiple_calls_without_reusing_source_or_writing_large_copies(sample, tmp_path, monkeypatch, failed_call):
    tensors, _ = sample
    manifest = current_manifest()
    manifest["states"] = dict(math_flags=manifest["math_flags"])
    pairs = {}
    for call in (1, 130):
        identity = phase.validate_layer(tensors, dict(raw_history_rows=6, current_qkv_position=5), full_capacity=9)
        identity.update(source_layer=0, source_call=call, context_tokens=4096,
            source_reference=str(tmp_path / f"source_{call}.pt"), source_metadata=str(tmp_path / f"meta_{call}.json"),
            source_state=dict(attention_call=call))
        pairs[f"u{call:03d}_layer_00"] = (tensors, identity)
    monkeypatch.setattr(phase, "load_capture", lambda _: (manifest, manifest["device_identity"], pairs))
    monkeypatch.setattr(phase, "check_device", lambda *args: manifest["device_identity"])
    monkeypatch.setattr(phase.importlib.metadata, "version", lambda name: "2.8.3.post1")
    monkeypatch.setattr(phase.torch.cuda, "synchronize", lambda: None)
    observed = []
    def validate(name, layout, identity, raw_k, raw_v, directory, *, save_large_inputs):
        directory.mkdir()
        observed.append((identity["source_call"], name, save_large_inputs))
        torch.save(dict(output=tensors["backend/graph_output"]), directory / "eager.pt")
        passed = not (identity["source_call"] == failed_call and name == "A2")
        return dict(status="PASS" if passed else "NUMERICAL_FAILURE", outputs=[dict(numerical_pass=passed, finite=True)]*6)
    monkeypatch.setattr(phase, "validate_variant", validate)
    args = SimpleNamespace(output=tmp_path / "out", capture=tmp_path / "capture", device="cpu", expected_gpu_uuid="source")
    assert phase.run(args) == (1 if failed_call else 0)
    result = json.loads((args.output / "summary.json").read_text())
    calls = (1,) if failed_call else (1, 130)
    assert result["completed_variants"] == 4*len(calls) and result["output_checks"] == 24*len(calls)
    assert result["status"] == ("NUMERICAL_FAILURE" if failed_call else "PASS")
    assert result["source_request_status"] == "COMPLETED_WITH_NUMERICAL_DIFFERENCES"
    assert observed == [(call, name, False) for call in calls for name in phase.VARIANTS]
    assert not list(args.output.rglob("source_inputs.pt")) and not list(args.output.rglob("consumer_inputs.pt"))
    assert all((args.output / f"u{call:03d}_layer_00/summary.json").is_file() for call in calls)
    assert len(list(args.output.rglob("source_reference.json"))) == len(calls)
