"""CPU-only orchestration and evidence tests; no model or CUDA execution."""
import copy
import importlib.metadata
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
import torch

from tools import run_kvzap_minimal_control as control
from tools import run_kvzap_single_path as single

GPU = 'GPU-test-device'


@pytest.fixture
def frozen(tmp_path):
    n = control.STEPS
    contract = dict(path='sparse', layers=list(control.LAYERS), model='/model', predictor='/predictor',
                    request='/input.jsonl', request_id='frozen', selection_dispatch='fixed_single_fused_w128_v1')
    report = dict(schema=single.SCHEMA, status='PASS', action='validate', contract=contract, steps=n,
                  token_ids=[[11]*n], generation_checks=[True]*(n+1), results=[], adapters=[], frontends=[],
                  selector_posts=3*(n+1), request_clock=dict(start_perf_ns=10, end_perf_ns=20),
                  device_identity=dict(uuid=GPU.removeprefix('GPU-')))
    terminal = {'logits': torch.tensor([1., 2.], dtype=torch.bfloat16)}
    for layer in control.LAYERS:
        report['results'].append(dict(layer=layer, completed_calls=n, initial_checks=[dict(exact_kv=True)],
            posts=[dict(call=c, post_version=2*c+1, drop_bits=[False]) for c in range(n+1)],
            checks=[dict(call=c, finite=True, copied_kv_exact=True, lengths=[2],
                         max_abs_error=0., allowed_max_abs_error=.01) for c in range(1, n+1)],
            terminal={'sparse': dict(phase='closed', call=n, post_version=2*n+1,
                accounting=dict(registered_future_input_views=0, decision_tape_bytes=0))}))
        report['adapters'].append(dict(layer=layer, qkv_exact=n, projection_exact=n, backend_calls=n,
                                       native_decode=0, native_prefill=1, readers=1))
        report['frontends'].append(dict(layer=layer, score_exact_checks=n+1, window_exact_checks=n+1,
            selection_dispatch=contract['selection_dispatch'], decode_posts=n, fused_maturity_launches=n))
        terminal[str(layer)] = dict(selected=torch.tensor([[True, False]]),
            keys=torch.ones(1, 1, 2, dtype=torch.bfloat16), values=torch.zeros(1, 1, 2, dtype=torch.bfloat16),
            attention=torch.ones(2, dtype=torch.bfloat16), score_ring=torch.ones(2, dtype=torch.bfloat16))
    path = tmp_path/'reference/summary.json'
    path.parent.mkdir()
    control.write_json(path, report)
    torch.save(terminal, path.parent/'terminal.pt')
    (tmp_path/'run').mkdir()
    return path, report, terminal


def artifacts(root, frozen, stage, fail=False, terminal_only=False):
    reference_path, reference, expected = frozen
    report, terminal = copy.deepcopy(reference), copy.deepcopy(expected)
    folder = root/stage
    folder.mkdir()
    n = control.STEPS
    if stage.startswith('P'):
        report['contract']['score_execution'] = 'post_aux_deferred'
        report['selection_reference'] = dict(status='PASS', proof=str(reference_path))
        for front in report['frontends']:
            front.update(score_execution='post_aux_deferred', score_launches=n, score_joins=n, pending_score=False,
                hidden_input_copies=n, hidden_input_bytes=8192, score_branch_closed=True, score_branch_drained=True,
                shared_score_stream=True, post_joins=0, consumer_joins=n-1, terminal_joins=1, last_consumer_call=n,
                joined_call=n, functional_event_records=2*n, functional_stream_waits=2*n, validation_ready_waits=n)
    receipt = dict(status='RETURNED', error=None, code_root=str(control.ROOT))
    if fail:
        kind = ('own_' if stage.startswith('F') else 'selection_')+('terminal' if terminal_only else 'trajectory')
        tokens = report.pop('token_ids')
        if not terminal_only:
            tokens[0][186] = 323
        terminal['logits'][0] += 1
        report.update(schema='kvzap-single-path-failure-1', status='FAIL', kind=kind,
            error=dict(type='AssertionError', message='exact comparison failed'), actual_token_ids=tokens,
            reference_token_ids=reference['token_ids'], reference_summary=str(reference_path),
            terminal_artifact='failure_terminal.pt', first_difference=single.first_token_difference(tokens, reference['token_ids']))
        control.write_json(folder/'failure.json', report)
        torch.save(dict(actual=terminal, reference=expected, compared_actual=None), folder/'failure_terminal.pt')
        receipt.update(status='RAISED', error=dict(**report['error'], notes=[]))
    else:
        control.write_json(folder/'summary.json', report)
        torch.save(terminal, folder/'terminal.pt')
    control.write_json(root/'run'/f'{stage}_return.json', receipt)
    return folder


def audit(folder, frozen, code=0):
    return control.audit_request(folder, code, *frozen, GPU)


def test_command_uses_frozen_reference_and_only_the_two_original_modes(frozen, tmp_path):
    path, reference, _ = frozen
    for stage in control.SCHEDULE:
        argv = control.command(stage, reference['contract'], path, tmp_path/stage)
        args = single.build_parser().parse_args(argv[5:])
        assert args.action == 'validate' and args.steps == args.capacity == 257
        assert args.context_tokens == 4096 and args.layers == [0, 17, 35]
        assert args.score_execution == ('post' if stage.startswith('F') else 'post_aux_deferred')
        assert (args.proof, args.selection_reference) == ((path, None) if stage.startswith('F') else (None, path))
        assert args.launch_observation == 'none'
        assert not any((args.outer_diagnostics, args.boundary_diagnostics, args.score_diagnostics, args.request_trace))


@pytest.mark.parametrize('stage,fail,terminal_only', [('F0', False, False), ('P0', False, False),
    ('F0', True, False), ('P0', True, False), ('P0', True, True)])
def test_real_gate_and_cpu_artifacts_classify_success_and_retained_failure(tmp_path, frozen, stage, fail, terminal_only):
    folder = artifacts(tmp_path, frozen, stage, fail, terminal_only)
    result = audit(folder, frozen, int(fail))
    assert result['status'] == ('MODEL_FAILED_RECORDED' if fail else 'PASS')
    assert result['terminal_differences'] == (['/logits'] if fail else [])
    assert all(x['posts_equal'] and x['lengths_equal'] for x in result['selection'])
    if fail and not terminal_only:
        assert result['first_token_difference']['token_1based'] == 187


@pytest.mark.parametrize('defect', ['cleanup', 'snapshot', 'missing_tensor', 'truncated_posts', 'wrong_contract',
    'wrong_reference', 'false_token_index', 'incomplete_drain', 'different_exception', 'foreign_gpu'])
def test_bad_failure_evidence_never_counts_as_reproduction(tmp_path, frozen, defect):
    folder = artifacts(tmp_path, frozen, 'P0', fail=True)
    report = control.read_json(folder/'failure.json')
    receipt_path = tmp_path/'run/P0_return.json'
    receipt = control.read_json(receipt_path)
    if defect == 'cleanup':
        receipt['error']['notes'] = ['Request cleanup also failed: simulated failure']
    elif defect == 'snapshot':
        report['snapshot_error'] = 'simulated incomplete copy'
    elif defect == 'missing_tensor':
        (folder/'failure_terminal.pt').unlink()
    elif defect == 'truncated_posts':
        report['results'][0]['posts'].pop()
    elif defect == 'wrong_contract':
        report['contract']['score_execution'] = 'post_aux_graph'
    elif defect == 'wrong_reference':
        report['reference_summary'] = str(tmp_path/'other/summary.json')
    elif defect == 'false_token_index':
        report['first_difference']['token_1based'] = 186
    elif defect == 'incomplete_drain':
        report['frontends'][0]['score_branch_drained'] = False
    elif defect == 'different_exception':
        receipt['error']['message'] = 'unrelated error after snapshot'
    elif defect == 'foreign_gpu':
        report['device_identity']['uuid'] = 'other'
    control.write_json(folder/'failure.json', report)
    control.write_json(receipt_path, receipt)
    with pytest.raises((ValueError, FileNotFoundError)):
        audit(folder, frozen, 1)


@pytest.mark.parametrize('defect', ['tensor_value', 'tensor_dtype', 'missing_field', 'nan', 'false_PASS', 'posts'])
def test_success_is_verified_from_values_and_gate_not_exit_zero(tmp_path, frozen, defect):
    folder = artifacts(tmp_path, frozen, 'F0')
    data = torch.load(folder/'terminal.pt', weights_only=True)
    report = control.read_json(folder/'summary.json')
    if defect == 'tensor_value':
        data['logits'][0] += 1
    elif defect == 'tensor_dtype':
        data['logits'] = data['logits'].float()
    elif defect == 'missing_field':
        del data['0']['selected']
    elif defect == 'nan':
        data['logits'][0] = float('nan')
    elif defect == 'false_PASS':
        report['adapters'][0]['qkv_exact'] -= 1
    elif defect == 'posts':
        report['results'][0]['posts'][1]['drop_bits'] = [True]
    torch.save(data, folder/'terminal.pt')
    control.write_json(folder/'summary.json', report)
    if defect == 'posts':
        assert audit(folder, frozen)['status'] == 'SELECTION_DRIFT'
    else:
        with pytest.raises(ValueError):
            audit(folder, frozen)


def test_statistics_difference_is_recorded_but_not_called_a_tensor_failure(tmp_path, frozen):
    folder = artifacts(tmp_path, frozen, 'F0')
    report = control.read_json(folder/'summary.json')
    report['results'][2]['checks'][181]['max_abs_error'] = .001
    control.write_json(folder/'summary.json', report)
    result = audit(folder, frozen)
    assert result['status'] == 'PASS' and result['terminal_differences'] == []
    assert result['selection'][2]['first_check_stat_difference'] == 182


def records_until(count, failed=(), reference_failed=None, signatures=None):
    return [dict(stage=stage, audit=dict(
        status='MODEL_FAILED_RECORDED' if stage in failed or stage == reference_failed else 'PASS',
        signature=(signatures or {}).get(stage, {'kind': 'same_observed_failure'}) if stage in failed else None))
        for stage in control.SCHEDULE[:count]]


def test_two_failures_only_count_after_following_fixed_passes():
    status, pairs = control.decision(records_until(5, failed=('P0', 'P1')))
    assert status == 'CONTINUE' and len(pairs) == 1
    status, pairs = control.decision(records_until(6, failed=('P0', 'P1')))
    assert status == 'REPEATED_CANDIDATE_FAILURE' and len(pairs) == 2
    assert pairs[-1]['after'] == 'F3'


@pytest.mark.parametrize('stage', ['F0', 'F1', 'F2', 'F3', 'F4'])
def test_failed_control_stops_instead_of_becoming_new_gold(stage):
    n = control.SCHEDULE.index(stage)+1
    assert control.decision(records_until(n, failed=('P0', 'P1'), reference_failed=stage)) == ('REFERENCE_FAILED', [])


def test_bounded_nonreproduction_and_distinct_failures_are_inconclusive():
    assert control.decision(records_until(8))[0] == 'NOT_REPRODUCED'
    assert control.decision(records_until(8, failed=('P0',)))[0] == 'INCONCLUSIVE_FAILURES'
    assert control.decision(records_until(8, failed=('P0', 'P1'), signatures={
        'P0': {'kind': 'trajectory'}, 'P1': {'kind': 'terminal'}}))[0] == 'INCONCLUSIVE_FAILURES'
    with pytest.raises(ValueError, match='schedule'):
        control.decision(records_until(3)[1:])


def test_request_wrapper_preserves_original_exception_and_cleanup_notes(tmp_path, monkeypatch):
    (tmp_path/'run').mkdir()
    args = SimpleNamespace(output=tmp_path/'P0')
    monkeypatch.setattr(single, 'build_parser', lambda: SimpleNamespace(parse_args=lambda: args))
    error = AssertionError('original exact gate')
    error.add_note('Request cleanup also failed: simulated')
    def fail(_):
        raise error
    monkeypatch.setattr(single, 'run', fail)
    with pytest.raises(AssertionError) as caught:
        control.request_main()
    assert caught.value is error
    receipt = control.read_json(tmp_path/'run/P0_return.json')
    assert receipt['error']['notes'] == error.__notes__


def test_exit_receipt_write_error_does_not_replace_the_original_exception(tmp_path, monkeypatch):
    args = SimpleNamespace(output=tmp_path/'missing_parent/P0')
    monkeypatch.setattr(single, 'build_parser', lambda: SimpleNamespace(parse_args=lambda: args))
    error = AssertionError('original model failure')
    def fail(_):
        raise error
    monkeypatch.setattr(single, 'run', fail)
    with pytest.raises(AssertionError) as caught:
        control.request_main()
    assert caught.value is error and 'Exit receipt also failed' in error.__notes__[0]


@pytest.mark.parametrize('gate_error', ['foreign or unresolved GPU PID', 'resource observation gap intersects interval'])
def test_after_gate_failure_keeps_child_exit_and_end_without_launching_next(tmp_path, frozen, monkeypatch, gate_error):
    root = tmp_path/'batch'
    monkeypatch.setattr(control, 'preflight', lambda _: (*frozen, {'F': tmp_path, 'P': tmp_path}))
    monkeypatch.setattr(control, 'guard_idle', lambda *_: None)
    calls = []
    def gate(*_, **kwargs):
        if 'since_perf_ns' in kwargs:
            raise RuntimeError(gate_error)
        return dict(status='NO_SAMPLED_CONFLICT')
    monkeypatch.setattr(control.runpy, 'run_path', lambda _: dict(
        QUERY_TIMEOUT_SECONDS=30, SAMPLE_ATTEMPTS=2, gate=gate,
        process_info=lambda _: dict(start_ticks=1)))
    class FakeProcess:
        def __init__(self, argv, **kwargs):
            calls.append(argv)
            self.pid = control.os.getpid()
            self.returncode = None
            self.monitor = '--root' in argv
        def wait(self, **kwargs):
            self.returncode = 0
            return 0
        def poll(self):
            return self.returncode
        def terminate(self):
            self.returncode = 0
            if self.monitor:
                control.write_json(root/'run/resource_monitor_status.json', dict(status='STOPPED'))
    monkeypatch.setattr(control.subprocess, 'Popen', FakeProcess)
    args = SimpleNamespace(output=root, base_root=tmp_path, monitor=tmp_path/'monitor.py', gpu=GPU)
    assert control.run(args) == 2
    result = control.read_json(root/'run/control.json')
    assert len(result['requests']) == 1 and len(calls) == 2  # One monitor, one F, no P.
    row = result['requests'][0]
    assert row['exit_code'] == 0 and row['end_perf_ns'] > row['start_perf_ns']
    assert 'audit' not in row and gate_error in result['error']['message']
    with pytest.raises(FileExistsError):
        control.run(args)


@pytest.mark.parametrize('failed,terminal_only,expected,stages', [
    ((), (), 'NOT_REPRODUCED', 8),
    (('F1',), (), 'REFERENCE_FAILED', 2),
    (('P0', 'P1'), (), 'REPEATED_CANDIDATE_FAILURE', 6),
    (('P0', 'P1', 'F3'), (), 'REFERENCE_FAILED', 6),
    (('P0', 'P1'), ('P1',), 'INCONCLUSIVE_FAILURES', 8),
])
def test_complete_driver_with_fake_workers_and_real_cpu_artifact_audit(
        tmp_path, frozen, monkeypatch, failed, terminal_only, expected, stages):
    root = tmp_path/'batch'
    monkeypatch.setattr(control, 'preflight', lambda _: (*frozen, {'F': tmp_path, 'P': tmp_path}))
    monkeypatch.setattr(control, 'guard_idle', lambda *_: None)
    gate_calls = []
    def gate(*_, **kwargs):
        gate_calls.append(kwargs)
        return dict(status='NO_SAMPLED_CONFLICT')
    monkeypatch.setattr(control.runpy, 'run_path', lambda _: dict(
        QUERY_TIMEOUT_SECONDS=30, SAMPLE_ATTEMPTS=2, gate=gate,
        process_info=lambda _: dict(start_ticks=1)))
    launched = []
    class FakeProcess:
        def __init__(self, argv, **kwargs):
            self.pid = control.os.getpid()
            self.returncode = None
            self.stage = Path(argv[argv.index('--output')+1]).name if '--output' in argv else None
            if self.stage:
                launched.append(self.stage)
                assert kwargs['cwd'] == control.ROOT
                assert kwargs['env']['CUDA_VISIBLE_DEVICES'] == GPU
        def wait(self, **kwargs):
            if self.stage:
                folder = artifacts(root, frozen, self.stage, self.stage in failed, self.stage in terminal_only)
                report_path = folder/('failure.json' if self.stage in failed else 'summary.json')
                report = control.read_json(report_path)
                now = control.time.perf_counter_ns()
                report['request_clock'] = dict(start_perf_ns=now-2, end_perf_ns=now-1)
                control.write_json(report_path, report)
            self.returncode = int(self.stage in failed) if self.stage else 0
            return self.returncode
        def poll(self):
            return self.returncode
        def terminate(self):
            assert self.stage is None  # Completed workers are never killed.
            control.write_json(root/'run/resource_monitor_status.json', dict(status='STOPPED'))
    monkeypatch.setattr(control.subprocess, 'Popen', FakeProcess)
    args = SimpleNamespace(output=root, base_root=tmp_path, monitor=tmp_path/'monitor.py', gpu=GPU)
    assert control.run(args) == (0 if expected == 'NOT_REPRODUCED' else 1)
    result = control.read_json(root/'run/control.json')
    assert result['status'] == expected and result['monitor_final']['status'] == 'STOPPED'
    assert launched == list(control.SCHEDULE[:stages])
    assert len(gate_calls) == 2*stages
    for row, before, after in zip(result['requests'], gate_calls[::2], gate_calls[1::2]):
        assert 'since_perf_ns' not in before
        assert after == dict(after_perf_ns=row['end_perf_ns'], since_perf_ns=row['start_perf_ns'])


@pytest.mark.parametrize('mismatch', [None, 'torch', 'transformers'])
def test_preflight_uses_exact_runtime_versions_including_cuda_suffix(tmp_path, frozen, monkeypatch, mismatch):
    _, reference, terminal = frozen
    base = tmp_path/'base'
    folder = base/'long/fixed_validate'
    folder.mkdir(parents=True)
    expected = dict(torch='2.10.0+cu128', transformers='5.0.0', triton='3.6.0', flash_attn='2.8.3.post1')
    contract = reference['contract']
    contract.update(expected, context_tokens=4096, capacity=257, seed=42, threshold=-4, window=128,
                    dtype='bf16', selected_cache_ownership='backend_after_prefill', prefill_token_ids=[1]*4096)
    for key in ('model', 'predictor', 'request'):
        path = tmp_path/key
        path.touch()
        contract[key] = str(path)
    control.write_json(folder/'summary.json', reference)
    torch.save(terminal, folder/'terminal.pt')
    for variant in ('fixed', 'post_aux_deferred'):
        cache = base/f'triton_4096_{variant}'
        cache.mkdir()
        (cache/'warm_marker').touch()
        jit_folder = base/f'long/{variant}_first_jit'
        jit_folder.mkdir()
        jit_contract = dict(contract)
        if variant != 'fixed':
            jit_contract['score_execution'] = variant
        control.write_json(jit_folder/'summary.json', dict(status='PASS', action='first_jit', steps=1,
                                                          contract=jit_contract))
    runtime = dict(expected)
    if mismatch == 'torch':
        runtime['torch'] = '2.10.0'  # A missing runtime CUDA suffix is still rejected.
    elif mismatch == 'transformers':
        runtime['transformers'] = '5.1.0'
    monkeypatch.setattr(torch, '__version__', runtime['torch'])
    for name in ('transformers', 'triton', 'flash_attn'):
        monkeypatch.setitem(sys.modules, name, SimpleNamespace(__version__=runtime[name]))
    # Reproduce node01's legitimate wheel-metadata/runtime difference.
    metadata_calls = []
    def metadata_version(name):
        metadata_calls.append(name)
        return '2.10.0' if name == 'torch' else expected[name]
    monkeypatch.setattr(importlib.metadata, 'version', metadata_version)
    if mismatch:
        with pytest.raises(ValueError, match='runtime=.*expected='):
            control.preflight(base)
    else:
        path, _, _, caches = control.preflight(base)
        assert path == folder/'summary.json' and set(caches) == {'F', 'P'}
    assert metadata_calls == []
