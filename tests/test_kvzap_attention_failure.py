"""A failed envelope remains a failure, with its original data preserved."""
import json
import copy
from types import SimpleNamespace

import pytest
import torch

from tools import run_kvzap_single_path as single
from tests.test_sparse_kv_paged_triton import pytestmark as requires_cuda


def failing_inputs():
    attention=single.load_research('sparse_kv_attention')
    q=torch.zeros(1,32,1,128,dtype=torch.bfloat16)
    k=torch.zeros(1,8,3,128,dtype=torch.bfloat16)
    v=torch.zeros_like(k)
    selected=torch.ones(8,3,dtype=torch.bool)
    packed=k[0].reshape(-1,128).unsqueeze(1)
    out=torch.ones_like(q)
    with pytest.raises(attention.AttentionValidationError) as caught:
        attention.validate_attention(q,k,v,selected,packed,packed,(3,)*8,128**-.5,actual_output=out)
    return attention,caught.value


def pair_for(tmp_path,error):
    tensors=error.tensors
    state=SimpleNamespace(tokens=3,capacity=3,keys=tensors['keys'][0].unsqueeze(2).clone(),
        values=tensors['values'][0].unsqueeze(2).clone(),lengths_cuda=torch.full((8,),3,dtype=torch.int32))
    context=SimpleNamespace(scale=128**-.5,phase='await_post',call=1,post_version=1,state=state,
        query_slot=tensors['query'].clone(),key_slot=tensors['keys'][:,:,-1:].clone(),
        value_slot=tensors['values'][:,:,-1:].clone(),position_cuda=torch.tensor(3))
    return SimpleNamespace(layer=12,call=1,initial_tokens=2,contexts={'full':context},
                           producer=SimpleNamespace(current_call=1),failure_context=lambda:(tmp_path,{}))


def test_failed_gate_preserves_original_references_and_snapshot(tmp_path):
    attention,error=failing_inputs()
    assert isinstance(error,AssertionError) and error.stats['allowed_max_abs_error']==0
    assert error.stats['max_abs_error']==1
    single.save_attention_failure(pair_for(tmp_path,error),error)
    record=json.loads((tmp_path/'attention_failure.json').read_text())
    assert record['status']=='CAPTURED_FAILURE' and (record['layer'],record['call'])==(12,1)
    error.tensors['output'].zero_()
    saved=torch.load(tmp_path/'attention_failure.pt',weights_only=True)
    assert saved['output'].eq(1).all() and saved['reference_fp32'].eq(0).all()
    assert saved['pytorch_baseline'].eq(0).all()


def test_single_full_reraises_after_snapshot_and_keeps_gate_failed(tmp_path):
    attention,error=failing_inputs()
    pair=single.SingleFull(12,2,257,True,None)
    fake=pair_for(tmp_path,error)
    pair.contexts,pair.producer,pair.failure_context=fake.contexts,fake.producer,fake.failure_context
    pair.call=1;pair.raw=error.tensors['keys'],error.tensors['values']
    pair.contexts['full'].state.materialize=lambda:(error.tensors['packed_keys'],error.tensors['packed_values'])
    # SingleFull loads its own research module; use that module's class identity.
    with pytest.raises(pair.attention.AttentionValidationError):
        pair.validate_output(error.tensors['query'],128**-.5,error.tensors['output'])
    assert pair.checks==[] and (tmp_path/'attention_failure.pt').is_file()


def test_capture_failure_does_not_replace_original_error(tmp_path,monkeypatch):
    _,error=failing_inputs()
    def fail(*args,**kwargs):raise OSError('disk unavailable')
    monkeypatch.setattr(torch,'save',fail)
    single.save_attention_failure(pair_for(tmp_path,error),error)
    assert error.stats['max_abs_error']==1 and 'disk unavailable' in error.__notes__[0]
    assert json.loads((tmp_path/'attention_failure.json').read_text())['status']=='CAPTURE_FAILED'


def test_record_policy_keeps_failed_metrics_and_first_operands(tmp_path):
    attention, error = failing_inputs()
    t = error.tensors
    pair = SimpleNamespace(layer=13, call=6)
    differences = []
    callback = lambda error: single.record_attention_difference(pair, error, tmp_path, differences)
    stats = attention.validate_attention(t['query'], t['keys'], t['values'], t['selected'],
        t['packed_keys'], t['packed_values'], (3,)*8, 128**-.5,
        actual_output=t['output'], on_numerical_error=callback)
    assert stats['numerical_warning'] and stats['max_abs_error'] > stats['allowed_max_abs_error']
    pair.call = 7
    callback(error)
    saved = torch.load(tmp_path/'numerical_attention/layer_13_first.pt', weights_only=True)
    assert saved['call'] == 6 and [r['call'] for r in differences] == [6, 7]
    assert len((tmp_path/'numerical_differences.jsonl').read_text().splitlines()) == 2
    # Nonfinite arithmetic and wrong KV copies remain fatal, even in record mode.
    with pytest.raises(attention.AttentionValidationError):
        attention.validate_attention(t['query'], t['keys'], t['values'], t['selected'],
            t['packed_keys'], t['packed_values'], (3,)*8, 128**-.5,
            actual_output=torch.full_like(t['output'], float('nan')), on_numerical_error=callback)
    with pytest.raises(AssertionError, match='packed K/V differ'):
        attention.validate_attention(t['query'], t['keys'], t['values'], t['selected'],
            t['packed_keys']+1, t['packed_values'], (3,)*8, 128**-.5,
            actual_output=t['output'], on_numerical_error=callback)
    assert len(differences) == 2


def test_record_policy_does_not_swallow_evidence_write_failure(tmp_path, monkeypatch):
    _, error = failing_inputs()
    def fail(*args, **kwargs):
        raise OSError('disk unavailable')
    monkeypatch.setattr(torch, 'save', fail)
    with pytest.raises(OSError, match='disk unavailable'):
        single.record_attention_difference(SimpleNamespace(layer=13, call=6), error, tmp_path, [])


def test_numeric_terminal_records_drift_but_rejects_malformed_or_nonfinite():
    original = {'logits': torch.zeros(1, 3), '0': {'selected': torch.tensor([[True, False]]),
                'keys': torch.zeros(1, 1, 128), 'values': torch.zeros(1, 1, 128)}}
    actual = copy.deepcopy(original)
    actual['logits'][0, 0] = .125
    assert single.compare_terminal_numeric(actual, original)[0]['max_abs'] == .125
    actual['0']['selected'][0, 1] = True
    actual['0']['keys'] = torch.zeros(2, 1, 128)
    actual['0']['values'] = torch.zeros(2, 1, 128)
    assert len(single.compare_terminal_numeric(actual, original)) == 4
    actual['0']['selected'] = original['0']['selected']
    with pytest.raises(AssertionError, match='shape'):
        single.compare_terminal_numeric(actual, original)
    with pytest.raises(AssertionError, match='nonfinite'):
        single.compare_terminal_numeric({'logits': torch.tensor([float('nan')])},
                                        {'logits': torch.zeros(1)})


@pytest.fixture
def reviewed_pair(tmp_path):
    _, error = failing_inputs()
    pair = pair_for(tmp_path, error)
    pair.layer, pair.call, pair.initial_tokens = 34, 251, 4096
    context = pair.contexts['full']
    context.call, context.state.tokens = 251, 4347
    error.stats.update(max_abs_error=.25, allowed_max_abs_error=.109375,
                       pytorch_max_abs_error=.0546875, lengths=[4347]*8)
    single.save_attention_failure(pair, error)
    pair.reviewed_attention_exception = dict(
        record=json.loads((tmp_path/'attention_failure.json').read_text()),
        tensors=torch.load(tmp_path/'attention_failure.pt', weights_only=True), source=str(tmp_path))
    return pair, error


def test_reviewed_exception_accepts_exact_sample_and_keeps_failed_stats(reviewed_pair):
    pair, error = reviewed_pair
    original = copy.deepcopy(error.stats)
    receipt = single.accept_reviewed_attention_exception(pair, error)
    assert receipt['original_gate_pass'] is False and receipt['exact_saved_sample']
    assert error.stats == original


def test_reviewed_exception_requires_bitwise_match_including_signed_zero(reviewed_pair):
    pair,error=reviewed_pair
    error.tensors['query'].flatten()[0]=-0.0
    assert single.accept_reviewed_attention_exception(pair,error) is None


@pytest.mark.parametrize('field', ['query','keys','values','output','reference_fp32',
                                  'reference_bf16','pytorch_baseline','packed_keys','selected'])
def test_reviewed_exception_rejects_changed_failed_tensor(reviewed_pair, field):
    pair,error = reviewed_pair
    value=error.tensors[field]
    value.flatten()[0] = not bool(value.flatten()[0]) if value.dtype == torch.bool else 7
    assert single.accept_reviewed_attention_exception(pair,error) is None


@pytest.mark.parametrize('fault', ['layer','call','stats','query_slot','pool_keys','lengths','phase'])
def test_reviewed_exception_rejects_other_position_state_or_error(reviewed_pair,fault):
    pair,error=reviewed_pair
    c=pair.contexts['full']
    if fault == 'layer': pair.layer=33
    if fault == 'call': pair.call=252
    if fault == 'stats': error.stats['max_abs_error']=.5
    if fault == 'query_slot': c.query_slot.flatten()[0]=8
    if fault == 'pool_keys': c.state.keys.flatten()[0]=8
    if fault == 'lengths': c.state.lengths_cuda[0]=4
    if fault == 'phase': c.phase='ready'
    assert single.accept_reviewed_attention_exception(pair,error) is None


def reviewed_proof():
    contract=dict(path='full',layers=list(range(36)),context_tokens=4096,
                  reviewed_attention_exception=single.REVIEWED_ATTENTION_EXCEPTION)
    row=dict(finite=True,copied_kv_exact=True,max_abs_error=0.,allowed_max_abs_error=.01)
    results=[dict(layer=l,completed_calls=257,
        checks=[dict(row,call=i,path='full') for i in range(1,258)],
        terminal={'full':dict(phase='closed',call=257,post_version=515,
            accounting=dict(registered_future_input_views=0,decision_tape_bytes=0))}) for l in range(36)]
    results[34]['checks'][250].update(max_abs_error=.25,allowed_max_abs_error=.109375,
        pytorch_max_abs_error=.0546875,lengths=[4347]*8,
        reviewed_exception=dict(id=single.REVIEWED_ATTENTION_EXCEPTION,original_gate_pass=False,
                                exact_saved_sample=True,source='/r27/capture'))
    return dict(schema=single.SCHEMA,contract=contract,status='PASS_WITH_REVIEWED_EXCEPTION',
        action='validate',steps=257,generation_checks=[True]*258,results=results,frontends=[],selector_posts=0,
        adapters=[dict(qkv_exact=257,projection_exact=257,backend_calls=257,
                       native_decode=0,native_prefill=1,readers=1) for _ in range(36)],
        numerical_validation=dict(status='PASS_WITH_REVIEWED_EXCEPTION',original_gate_pass=False,
                                  reviewed_exception_count=1))


def test_reviewed_proof_requires_explicit_acceptance_and_preserves_all_other_gates():
    proof=reviewed_proof()
    with pytest.raises(ValueError): single.check_gate(proof,proof['contract'],257)
    single.check_gate(proof,proof['contract'],257,allow_reviewed_exception=True)
    for fault in ('status','new_error','duplicate','nonfinite','kv','adapter','lifecycle','accounting'):
        changed=copy.deepcopy(proof)
        row=changed['results'][34]['checks'][250]
        if fault=='status': changed['status']='PASS'
        if fault=='new_error': changed['results'][35]['checks'][0]['max_abs_error']=1
        if fault=='duplicate': changed['results'][34]['checks'][249]=copy.deepcopy(row)
        if fault=='nonfinite': row['finite']=False
        if fault=='kv': row['copied_kv_exact']=False
        if fault=='adapter': changed['adapters'][0]['qkv_exact']=256
        if fault=='lifecycle': changed['results'][0]['terminal']['full']['phase']='ready'
        if fault=='accounting': changed.pop('numerical_validation')
        with pytest.raises(ValueError):
            single.check_gate(changed,changed['contract'],257,allow_reviewed_exception=True)


def test_recorded_attention_proof_requires_matching_ledger_and_finite_exact_kv():
    proof = reviewed_proof()
    del proof['contract']['reviewed_attention_exception']
    row = proof['results'][34]['checks'][250]
    del row['reviewed_exception']
    stats = {k: v for k, v in row.items() if k not in {'path', 'call'}}
    row['numerical_warning'] = True
    proof.update(status='COMPLETED_WITH_NUMERICAL_DIFFERENCES', numerical_policy='record',
        numerical_differences=[dict(kind='attention', layer=34, call=251, stats=stats)],
        numerical_validation=dict(status='COMPLETED_WITH_NUMERICAL_DIFFERENCES',
                                  original_gate_pass=False, difference_count=1))
    single.check_gate(proof, proof['contract'], 257, allow_numerical_differences=True)
    with pytest.raises(ValueError, match='explicit'):
        single.check_gate(proof, proof['contract'], 257)
    for fault in ('stats', 'call', 'finite', 'kv', 'count', 'status'):
        changed = copy.deepcopy(proof)
        if fault == 'stats': changed['numerical_differences'][0]['stats']['max_abs_error'] = 0
        if fault == 'call': changed['numerical_differences'][0]['call'] = 252
        if fault == 'finite': changed['results'][34]['checks'][250]['finite'] = False
        if fault == 'kv': changed['results'][34]['checks'][250]['copied_kv_exact'] = False
        if fault == 'count': changed['numerical_validation']['difference_count'] = 0
        if fault == 'status': changed['status'] = 'PASS'
        with pytest.raises(ValueError):
            single.check_gate(changed, changed['contract'], 257, allow_numerical_differences=True)


@requires_cuda
def test_replay_saved_attention_is_read_only_and_does_not_accept_failed_gate(tmp_path):
    from tools.replay_kvzap_attention_failure import diagnose
    _,error=failing_inputs()
    single.save_attention_failure(pair_for(tmp_path,error),error)
    report=diagnose(tmp_path,tmp_path/'replay')
    assert report['status']=='DIAGNOSTIC_COMPLETE_NOT_VALIDATION_PASS'
    assert all(report['input_invariants'].values())
    assert report['fp32_reference_exact'] and report['bf16_reference_exact']
    assert not report['comparisons']['output']['original_envelope_pass']
    for name in ('eager_splits0_0','eager_splits1_0','attention_only_graph_0','varlen'):
        assert report['comparisons'][name]['original_envelope_pass']
        assert not report['comparisons'][name]['exact_to_captured']


def test_recorded_full_snapshot_contains_current_slots_context_and_first_failure(tmp_path):
    _, error = failing_inputs()
    pair = pair_for(tmp_path, error)
    rows = []
    context = dict(contract={'context_tokens': 2}, device_identity={'uuid': 'CPU-fixture'}, input_token_ids=[[9]])
    single.record_attention_difference(pair, error, tmp_path, rows, capture_context=context)
    pair.call = 2
    pair.contexts['full'].query_slot.fill_(7)
    single.record_attention_difference(pair, error, tmp_path, rows, capture_context=context)
    saved = torch.load(tmp_path / rows[0]['artifact'], weights_only=True)
    assert saved['layer'] == 12 and saved['call'] == 1 and saved['context'] == context
    assert saved['backend']['producer_call'] == 1 and saved['backend']['phase'] == 'await_post'
    assert saved['tensors']['query_slot'].eq(0).all()
    assert set(saved['tensors']) == set(error.tensors) | {'query_slot', 'key_slot', 'value_slot', 'lengths_cuda', 'position_cuda'}
    assert saved['stats'] == error.stats and [r['call'] for r in rows] == [1, 2]


@pytest.mark.parametrize('bad_slot', [False, True])
def test_recorded_full_attention_still_checks_actual_current_qkv(tmp_path, bad_slot):
    _, error = failing_inputs()
    t = error.tensors
    pair = single.SingleFull(12, 2, 257, True, None)
    pair.call = 0
    pair.raw = t['keys'][:, :, :2], t['values'][:, :, :2]
    pair.contexts = pair_for(tmp_path, error).contexts
    c = pair.contexts['full']
    c.execute_fixed = lambda *a, **k: t['output']
    c.state.materialize = lambda: (t['packed_keys'], t['packed_values'])
    if bad_slot:
        c.key_slot.fill_(3)
    differences = []
    pair.on_numerical_error = lambda e: single.record_attention_difference(pair, e, tmp_path, differences)
    if bad_slot:
        with pytest.raises(AssertionError, match='current slots changed'):
            pair.before_attention(t['query'], t['keys'], t['values'], 128**-.5, cache_positions=torch.tensor([2]))
    else:
        assert pair.before_attention(t['query'], t['keys'], t['values'], 128**-.5,
                                     cache_positions=torch.tensor([2])) is t['output']
    assert len(differences) == 1 and pair.checks[0]['numerical_warning']


def test_full_numeric_terminal_only_allows_finite_floating_value_drift():
    actual, expected = {'logits': torch.tensor([.125])}, {'logits': torch.tensor([0.])}
    assert single.compare_terminal_numeric(actual, expected, floating_only=True)[0]['max_abs'] == .125
    for left, right in ((torch.tensor([1]), torch.tensor([2])),
                        (torch.tensor([True]), torch.tensor([False])),
                        (torch.tensor([float('nan')]), torch.tensor([0.])),
                        (torch.tensor([1., 2.]), torch.tensor([1.])),
                        (torch.tensor([1.], dtype=torch.float64), torch.tensor([1.]))):
        with pytest.raises(AssertionError):
            single.compare_terminal_numeric({'logits': left}, {'logits': right}, floating_only=True)
