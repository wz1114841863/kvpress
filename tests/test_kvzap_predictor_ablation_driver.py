"""CPU checks for causal controls, acceptance gates and complete pilot accounting."""
import copy
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import run_kvzap_predictor_ablation as driver


def options(tmp_path):
    return SimpleNamespace(root=tmp_path, model=Path('/model'), predictor=Path('/predictor'),
        input_jsonl=Path('/input'), request_id='request', device='cuda:0', action='validate',
        variant='P0', block=None, gpu_uuid='GPU-one', monitor_script=None, resource_root=None)


def test_all_four_paths_have_frozen_matched_driver_contract(tmp_path):
    for variant in driver.VARIANTS:
        args = driver.request_args(options(tmp_path), variant, 'bench', tmp_path / variant)
        assert args.context_tokens == 16384 and args.layers == list(range(36))
        assert args.steps == args.capacity == 257 and args.threshold == -4
        assert args.selected_cache == 'backend' and args.output_views == 'original'
        assert args.score_execution == 'post'
        assert args.numerical_policy == ('record' if variant == 'full' else 'strict')
        assert not args.request_trace and not args.outer_diagnostics and not args.boundary_diagnostics
        assert args.path == ('full' if variant == 'full' else 'sparse')
        assert args.selection_dispatch == ('generic' if variant == 'full' else 'fixed')
        assert args.proof == tmp_path / f'{variant}_validate/summary.json'
        assert args.jit_proof == tmp_path / f'{variant}_first_jit/summary.json'
        first = driver.request_args(options(tmp_path), variant, 'first_jit', tmp_path / 'first')
        assert first.steps == 1 and first.capacity == 257 and first.proof is None
        assert first.jit_proof is None and first.numerical_policy == 'strict'


def test_williams_orders_balance_position_and_predecessor():
    positions = {variant: Counter() for variant in driver.VARIANTS}
    predecessor = Counter()
    for order in driver.ORDERS:
        for index, variant in enumerate(order):
            positions[variant][index] += 1
        predecessor.update(zip(order, order[1:]))
    assert all(dict(counts) == dict.fromkeys(range(4), 1) for counts in positions.values())
    assert len(predecessor) == 12 and set(predecessor.values()) == {1}
    for block in range(4):
        plan = driver.schedule(block)
        measured = [variant for role, variant in plan if role == 'ordinary']
        assert Counter(measured) == dict.fromkeys(driver.VARIANTS, 2)
        assert Counter(variant for role, variant in plan if role == 'warmup') == dict.fromkeys(driver.VARIANTS, 1)
        assert {sum(i for i, v in enumerate(measured) if v == variant) for variant in driver.VARIANTS} == {7}
    assert Counter(v for _, v in driver.schedule()) == dict.fromkeys(driver.VARIANTS, 2)
    with pytest.raises(ValueError):
        driver.schedule(4)


def diagnostic(variant, *, observed=False, steps=257):
    sparse = variant != 'full'
    return dict(schema='kvzap-predictor-ablation-2', variant=variant, expected_steps=steps, token_calls=steps,
        source_identity='fixed-source', generation_mode='fixed_token_trajectory',
        supply_copy_kernels=0, supply_graph_nodes=0,
        strict_state_equivalence='NOT_APPLICABLE_FULL' if not sparse else 'PASS' if observed else 'NOT_OBSERVED',
        score_calls=36 * steps if sparse and variant not in {"P4", "P4_graph"} else 0,
        mature_launches=36*steps if sparse and variant not in {"P4", "P4_graph"} else 0, decision_posts=36*steps if sparse else 0,
        recorded_drop_reads=36*steps if variant in {"P3", "P4", "P4_graph"} else 0,
        decision_copy_submissions=36*steps if variant in {"P3", "P4"} else 0,
        decision_copy_bytes=36*steps*8 if variant in {"P3", "P4"} else 0,
        future_drop_table_bytes=74016 if variant in {"P3", "P4", "P4_graph"} else 0,
        live_score_calls=36 * steps if variant in ('P0', 'P1') else 0,
        recorded_score_reads=36 * steps if variant in ('P1', 'P2', 'P3') else 0,
        future_score_table_bytes=148032 if variant in ('P1', 'P2', 'P3') else 0,
        coverage_complete=True, prefill_checks=36 if observed and sparse else 0,
        decode_checks=36 * steps if observed and sparse else 0,
        prepare_host_us=100., tape_load_host_us=20., finalize_host_us=10.)


@pytest.mark.parametrize('variant', driver.VARIANTS)
def test_own_diagnostic_counter_and_billing_gate(variant):
    summary = {'predictor_diagnostic': diagnostic(variant)}
    driver.diagnostic_gate(summary, variant, observed=False)
    for field, value in [('token_calls', 256), ('coverage_complete', False),
                         ('prepare_host_us', float('nan')), ('decode_checks', 1)]:
        broken = copy.deepcopy(summary)
        broken['predictor_diagnostic'][field] = value
        with pytest.raises(AssertionError):
            driver.diagnostic_gate(broken, variant, observed=False)
    if variant in ('P1', 'P2', 'P3'):
        broken = copy.deepcopy(summary)
        broken['predictor_diagnostic']['future_score_table_bytes'] = 0
        with pytest.raises(AssertionError):
            driver.diagnostic_gate(broken, variant, observed=False)


def sample(variant='P1'):
    path = 'full' if variant == 'full' else 'sparse'
    data = dict(status='PASS', action='bench', steps=257,
        contract={'path': path, 'capacity':257, 'layers': list(range(36)), 'predictor_diagnostic': dict(
            schema='kvzap-predictor-ablation-2', variant=variant, source_identity='fixed-source',
            numerical_contract='full_record_finite_v1' if variant == 'full' else 'strict_causal_v1',
            maturity_execution='prefill_only' if variant in {'P4', 'P4_graph'} else 'none' if variant == 'full' else 'live',
            drop_source='graph_fill_current_outlet_v1' if variant == 'P4_graph' else 'preloaded_copy_to_fixed_outlet' if variant in {'P3','P4'} else 'none' if variant == 'full' else 'live',
            generation_mode='fixed_token_trajectory')}, token_ids=[[1] * 257],
        generation_checks=[], diagnostics=[], request_trace=None, launch_observation=None,
        outer_diagnostics=None, score_diagnostics=None, memory=None,
        jit_entries_before=30, jit_entries_after=30, terminal_equivalence={'status': 'PASS'},
        predictor_diagnostic=diagnostic(variant), resident_request=True, resident_model_reused=True,
        model_tokenizer_setup_us=0., cache_state={}, cache_handoff={}, selector_posts=0 if path == 'full' else 9288,
        device_identity={'uuid': 'GPU-one'}, results=[], adapters=[], frontends=[],
        request_clock={'start_perf_ns': 0, 'end_perf_ns': 5000}, request_wall_us=5.,
        resident_reset_host_us=1., request_plus_reset_wall_us=8.,
        post_request_validation_us=3., request_plus_validation_and_reset_wall_us=21.,
        resident_reset=dict(status='PASS', tracked_objects=100, dead_objects=100, cleanup_wall_us=2.), timing={})
    if variant == 'full':
        data.update(numerical_policy='record', numerical_differences=[],
            numerical_validation=dict(status='PASS', original_gate_pass=True, difference_count=0))
    for layer in range(36):
        data['results'].append(dict(layer=layer, checks=[], completed_calls=257, terminal={path:
            dict(phase='closed', call=257, post_version=515, graph_setup_host_us={"snapshot": .5, "capture": 1., "total": 2.},
                 accounting=dict(registered_future_input_views=0, decision_tape_bytes=0))}))
        if variant == 'P4_graph':
            data['results'][-1]['terminal']['sparse']['accounting'].update(
                decision_tape_bytes=2056, diagnostic_drop_supply='graph_fill_current_outlet_v1',
                graph_drop_staging_calls=257, graph_drop_staging_bytes=2056,
                graph_setup_drop_staging_calls=4, graph_drop_extra_nodes=0, graph_drop_snapshot_bytes=8)
        data['adapters'].append(dict(layer=layer, backend_calls=257, native_decode=0,
            native_prefill=1, readers=1, qkv_exact=0, projection_exact=0))
        if path != 'full':
            data['frontends'].append(dict(layer=layer, validation_oracle=False, score_exact_checks=0,
                window_exact_checks=0, post_call=257, cursor=1, decode_posts=257, fused_maturity_launches=0 if variant in {'P4', 'P4_graph'} else 257,
                future_drop_table_bytes=2056 if variant in {'P3','P4','P4_graph'} else 0,
                decision_posts=257, recorded_drop_reads=257 if variant in {'P3','P4','P4_graph'} else 0,
                decision_copy_submissions=257 if variant in {'P3','P4'} else 0,
                decision_copy_bytes=2056 if variant in {'P3','P4'} else 0,
                score_ring_mode='frozen_prefill' if variant in {'P4', 'P4_graph'} else 'live',
                future_score_table_bytes=4112 if variant in ('P1', 'P2', 'P3') else 0))
    for index, phase in enumerate(('setup', 'prefill', 'decode', 'finish')):
        data['timing'][phase] = dict(wall_us=1., event_us=.5, start_perf_ns=index * 1000,
                                     end_perf_ns=(index + 1) * 1000)
    data['timing']['decode_partition'] = dict(extra_event_records=1, first_forward_event_us=.2,
        remaining_forwards_event_us=.3, readout_host_us=.1)
    reference = {key: copy.deepcopy(data[key]) for key in
        ('contract', 'token_ids', 'cache_state', 'cache_handoff', 'selector_posts', 'device_identity')}
    return data, reference


def add_receipts(value, stage):
    value['ablation_driver'] = dict(status='PASS', stage=stage,
        wrapper_start_perf_ns=100, wrapper_end_perf_ns=200, resource_gates=dict(
            before=dict(status='NO_SAMPLED_CONFLICT', gpu_uuid='GPU-one'),
            after=dict(status='NO_SAMPLED_CONFLICT', gpu_uuid='GPU-one', after_perf_ns=200,
                       since_perf_ns=100, last_sample_start_perf_ns=201)))
    return value


def make_pilot_files(tmp_path, study="predictor"):
    """Real JSON paths/structures, synthetic values; no model/CUDA performance evidence."""
    args = options(tmp_path)
    args.study = study
    variants = driver.study_variants(args)
    for variant in variants:
        actual, _ = sample(variant)
        proof = add_receipts(copy.deepcopy(actual), 'validate')
        proof.update(schema=driver.single.SCHEMA, action='validate', generation_checks=[True] * 258,
                     predictor_diagnostic=diagnostic(variant, observed=True))
        if variant != 'full':
            proof['contract']['selection_dispatch'] = 'fixed_single_fused_w128_v1'
            actual['contract']['selection_dispatch'] = 'fixed_single_fused_w128_v1'
            proof['ablation_driver']['cross_path_equivalence'] = {'status': 'PASS', 'reference': 'retained',
                'p4_ring_scope': 'frozen_prefill_checked_each_step' if variant in {'P4', 'P4_graph'} else 'exact_ring'}
        for row in proof['results']:
            row['checks'] = [dict(call=call, path=proof['contract']['path'], finite=True,
                copied_kv_exact=True, max_abs_error=.01, allowed_max_abs_error=.02) for call in range(1, 258)]
        for row in proof['adapters']:
            row.update(qkv_exact=257, projection_exact=257)
        for row in proof['frontends']:
            row.update(validation_oracle=True, score_exact_checks=1 if variant in {'P2','P3','P4','P4_graph'} else 258,
                       window_exact_checks=1 if variant in {'P4', 'P4_graph'} else 258, selection_dispatch='fixed_single_fused_w128_v1')
        folder = tmp_path / f'{variant}_validate'
        folder.mkdir()
        driver.write(folder / 'summary.json', proof)
        if variant == 'full':
            driver.write(folder / 'numerical_differences.json', dict(policy='record', differences=[]))
        (folder / 'terminal.pt').write_bytes(b'synthetic presence fixture; no GPU tensor claim')
        jit = add_receipts(copy.deepcopy(actual), 'first_jit')
        jit.pop('numerical_policy', None)
        jit.pop('numerical_validation', None)
        jit.pop('numerical_differences', None)
        jit.update(action='first_jit', steps=1, jit_entries_before=0, jit_entries_after=30,
                   predictor_diagnostic=diagnostic(variant, steps=1))
        jit['contract'] = proof['contract']
        if variant == 'P4_graph':
            for row in jit['results']:
                row['terminal']['sparse']['accounting'].update(graph_drop_staging_calls=1, graph_drop_staging_bytes=8)
        folder = tmp_path / f'{variant}_first_jit'
        folder.mkdir()
        driver.write(folder / 'summary.json', jit)
    for block in [None, *range(driver.study_blocks(study))]:
        folder = tmp_path / ('reset_check' if block is None else f'block_{block}')
        folder.mkdir()
        plan = driver.schedule(block, study)
        report = dict(status='PASS', block=block,
            schedule=[dict(role=r, variant=v) for r, v in plan], rows=[],
            jit_entries=dict.fromkeys(variants, 30),
            process_identity={'pid': 100 + (block or 0), 'start_ticks': 1000 + (block or 0)},
            ordinary_requests=2*len(variants) if block is not None else 0,
            warmup_requests=len(variants) if block is not None else 0, sequence_wall_us=100.)
        for index, (role, variant) in enumerate(plan):
            current, _ = sample(variant)
            current = add_receipts(current, 'reset' if block is None else 'block')
            current['contract'] = driver.read(driver.proof_path(args, variant))['contract']
            current['action'] = 'check' if block is None else 'bench'
            current['resident_model_reused'] = index > 0
            name = f'{index:02d}_{role}_{variant}'
            request = folder / name
            request.mkdir()
            driver.write(request / 'summary.json', current)
            if variant == 'full':
                driver.write(request / 'numerical_differences.json', dict(policy='record', differences=[]))
            report['rows'].append(dict(index=index, role=role, variant=variant, directory=name))
        driver.write(folder / 'sequence_summary.json', report)
    return args


@pytest.fixture
def full_pilot_files(tmp_path):
    return make_pilot_files(tmp_path)


@pytest.mark.parametrize('variant', driver.VARIANTS)
def test_ordinary_accepts_matched_paths_with_true_mature(variant):
    actual, reference = sample(variant)
    driver.ordinary_gate(actual, variant, reference, action='bench', jit_entries=30, reused=True)


@pytest.mark.parametrize('fault', ['tokens', 'live_p2', 'future_qkv', 'post', 'mature', 'layer',
    'oracle', 'resident', 'reset', 'jit', 'terminal', 'clock', 'partition', 'charge'])
def test_ordinary_rejects_confounding_changes(fault):
    actual, reference = sample('P2')
    if fault == 'tokens': actual['token_ids'][0][0] = 2
    if fault == 'live_p2': actual['predictor_diagnostic']['live_score_calls'] = 9252
    if fault == 'future_qkv': actual['results'][0]['terminal']['sparse']['accounting']['registered_future_input_views'] = 1
    if fault == 'post': actual['results'][0]['terminal']['sparse']['post_version'] = 514
    if fault == 'mature': actual['frontends'][0]['fused_maturity_launches'] = 256
    if fault == 'layer': actual['results'][0]['layer'] = 1
    if fault == 'oracle': actual['frontends'][0]['validation_oracle'] = True
    if fault == 'resident': actual['model_tokenizer_setup_us'] = 1.
    if fault == 'reset': actual['resident_reset']['dead_objects'] = 99
    if fault == 'jit': actual['jit_entries_after'] = 31
    if fault == 'terminal': actual['terminal_equivalence']['status'] = 'FAIL'
    if fault == 'clock': actual['request_clock']['end_perf_ns'] = 6000
    if fault == 'partition': actual['timing']['decode_partition']['extra_event_records'] = 0
    if fault == 'charge': actual['request_plus_reset_wall_us'] = 5.
    with pytest.raises((AssertionError, ValueError)):
        driver.ordinary_gate(actual, 'P2', reference, action='bench', jit_entries=30, reused=True)


def test_resource_receipt_requires_new_sample_after_complete_request():
    receipt = dict(status='NO_SAMPLED_CONFLICT', after_perf_ns=200,
        since_perf_ns=100, last_sample_start_perf_ns=201)
    driver.resource_receipt_gate(receipt, after=200, since=100)
    for key, value in [('status', 'RUNNING'), ('after_perf_ns', 199),
                       ('since_perf_ns', 99), ('last_sample_start_perf_ns', 199)]:
        changed = dict(receipt, **{key: value})
        with pytest.raises(AssertionError):
            driver.resource_receipt_gate(changed, after=200, since=100)


def test_first_jit_cannot_borrow_warm_or_other_path_bill(tmp_path, monkeypatch):
    args = options(tmp_path)
    result = dict(status='PASS', action='first_jit', steps=1, contract={'x': 1},
        jit_entries_before=0, jit_entries_after=30, ablation_driver={'status': 'PASS'},
        predictor_diagnostic=diagnostic('P0', steps=1))
    monkeypatch.setattr(driver, 'read', lambda _: result)
    monkeypatch.setattr(driver, 'driver_receipts', lambda _: None)
    driver.first_jit_reference(args, 'P0', {'contract': {'x': 1}})
    result['jit_entries_before'] = 1
    with pytest.raises(AssertionError):
        driver.first_jit_reference(args, 'P0', {'contract': {'x': 1}})


def test_pair_statistics_use_blocks_and_keep_inconclusive_interval():
    result = driver.paired_statistics([100., -100., 100., -100.])
    assert result['mean_ms'] == 0 and result['stdev_ms'] > 0
    assert result['ci95_ms'][0] < -100 and result['ci95_ms'][1] > 100
    assert result['n_independent_blocks'] == 4
    for values in ([1.] * 257, [1., 2., 3.], [1., 2., 3., float('nan')]):
        with pytest.raises(ValueError):
            driver.paired_statistics(values)


def test_decode_event_partition_is_not_reported_as_wall():
    actual, _ = sample()
    assert driver.metric_value(actual, 'decode') == .001
    assert driver.metric_value(actual, 'first_forward_event') == .0002
    assert driver.metric_value(actual, 'remaining_forwards_event') == .0003
    assert driver.metric_value(actual, 'graph_setup_host') == .072
    actual['timing']['finish'].update(start_perf_ns=3500, end_perf_ns=4500)
    assert driver.metric_value(actual, 'decode_finish') == .0025


def test_wrong_gpu_binding_stops_before_controller_and_preserves_failure(tmp_path, monkeypatch):
    args = options(tmp_path)
    called = []
    monkeypatch.setattr(driver, 'resource_gate', lambda *a, **k: {'status': 'NO_SAMPLED_CONFLICT'})
    def reject(*_):
        raise ValueError('wrong GPU binding')
    monkeypatch.setattr(driver, 'verify_device', reject)
    monkeypatch.setattr(driver.single, 'run', lambda *a, **k: called.append('model'))
    with pytest.raises(ValueError, match='wrong GPU'):
        driver.invoke(args, object(), 'P0', 'validate', tmp_path / 'request')
    assert called == []
    failure = driver.read(tmp_path / 'request/driver_failure.json')
    assert failure['status'] == 'FAILED' and failure['error_type'] == 'ValueError'


@pytest.mark.parametrize('actual,expected,same', [
    ('one', 'GPU-one', True), ('GPU-one', 'one', True),
    ('one', 'one', True), ('GPU-one', 'GPU-one', True),
    ('two', 'GPU-one', False), ('GPU-two', 'one', False),
])
def test_device_uuid_comparison_accepts_only_prefix_difference(monkeypatch, actual, expected, same):
    import torch
    properties = SimpleNamespace(uuid=actual, name='NVIDIA A100-PCIE-40GB')
    monkeypatch.setattr(torch.cuda, 'get_device_properties', lambda _: properties)
    if same:
        driver.verify_device('cuda:0', expected)
    else:
        with pytest.raises(ValueError, match='monitored A100'):
            driver.verify_device('cuda:0', expected)
    assert properties.uuid == actual


@pytest.mark.parametrize('actual,expected,same', [
    ('one', 'GPU-one', True), ('GPU-one', 'one', True),
    ('one', 'one', True), ('GPU-one', 'GPU-one', True),
    ('two', 'GPU-one', False), ('GPU-two', 'one', False),
])
def test_invoke_preserves_raw_uuid_and_rejects_other_gpu(tmp_path, monkeypatch, actual, expected, same):
    args = options(tmp_path)
    args.gpu_uuid = expected
    summary = {'device_identity': {'uuid': actual}}
    closed = []
    monkeypatch.setattr(driver, 'resource_gate', lambda *a, **k: {
        'status': 'NO_SAMPLED_CONFLICT', 'gpu_uuid': expected})
    monkeypatch.setattr(driver, 'verify_device', lambda *_: None)
    monkeypatch.setattr(driver.single, 'load_research', lambda _: SimpleNamespace(
        PredictorDiagnostic=lambda *a, **k: SimpleNamespace(close=lambda: closed.append(True))))
    monkeypatch.setattr(driver.single, 'run', lambda *a, **k: summary)
    output = tmp_path / 'request'
    if same:
        result = driver.invoke(args, object(), 'P0', 'validate', output)
        assert result['device_identity']['uuid'] == actual
        assert all(r['gpu_uuid'] == expected for r in result['ablation_driver']['resource_gates'].values())
    else:
        with pytest.raises(AssertionError, match='differs from resource monitor'):
            driver.invoke(args, object(), 'P0', 'validate', output)
        assert driver.read(output / 'driver_failure.json')['status'] == 'FAILED'
    assert closed == [True] and summary['device_identity']['uuid'] == actual


def test_resource_rejection_stops_before_model_and_preserves_failure(tmp_path, monkeypatch):
    args = options(tmp_path)
    def reject(*a, **k):
        raise RuntimeError('resource conflict')
    monkeypatch.setattr(driver, 'resource_gate', reject)
    monkeypatch.setattr(driver, 'verify_device', lambda *_: pytest.fail('device work after rejection'))
    with pytest.raises(RuntimeError, match='resource conflict'):
        driver.invoke(args, object(), 'P0', 'validate', tmp_path / 'request')
    assert driver.read(tmp_path / 'request/driver_failure.json')['before_resource_gate'] is None


def test_cross_path_failure_does_not_promote_single_pass(tmp_path, monkeypatch):
    import torch
    args = options(tmp_path)
    args.variant = 'P1'
    monkeypatch.setattr(driver, 'capture_reference', lambda _: {})
    monkeypatch.setattr(driver, 'validation_reference', lambda *a: {})
    monkeypatch.setattr(driver, 'select_cache', lambda *a, **k: None)
    monkeypatch.setattr(driver, 'diagnostic_gate', lambda *a, **k: None)
    monkeypatch.setattr(driver.single, 'check_gate', lambda *a, **k: None)
    def invoked(*a, **k):
        folder = a[4]
        folder.mkdir()
        return dict(status='PASS', action='validate', contract={}, ablation_driver={'status': 'REQUEST_COMPLETED'})
    monkeypatch.setattr(driver, 'invoke', invoked)
    monkeypatch.setattr(torch, 'load', lambda *a, **k: {})
    def mismatch(*_):
        raise AssertionError('fixed-trajectory terminal differs')
    monkeypatch.setattr(driver.single, 'compare_terminal', mismatch)
    with pytest.raises(AssertionError, match='terminal differs'):
        driver.run_single_stage(args, object())
    summary = driver.read(tmp_path / 'P1_validate/summary.json')
    assert summary['status'] == 'PASS' and summary['ablation_driver']['status'] == 'FAILED'
    assert driver.read(tmp_path / 'P1_validate/stage_failure.json')['error_type'] == 'AssertionError'


@pytest.mark.parametrize('summary_uuid', ['GPU-one', 'one'])
@pytest.mark.parametrize('monitor_uuid', ['GPU-one', 'one'])
def test_resource_receipts_are_bound_to_request_interval_and_uuid(summary_uuid, monitor_uuid):
    data = dict(device_identity={'uuid': summary_uuid}, ablation_driver=dict(status='PASS',
        wrapper_start_perf_ns=100, wrapper_end_perf_ns=200, resource_gates=dict(
            before=dict(status='NO_SAMPLED_CONFLICT', gpu_uuid=monitor_uuid),
            after=dict(status='NO_SAMPLED_CONFLICT', gpu_uuid=monitor_uuid, after_perf_ns=200,
                       since_perf_ns=100, last_sample_start_perf_ns=201))))
    original = copy.deepcopy(data)
    driver.driver_receipts(data)
    assert data == original
    data['ablation_driver']['resource_gates']['after']['gpu_uuid'] = 'GPU-two'
    with pytest.raises(AssertionError, match='another GPU'):
        driver.driver_receipts(data)


def test_analyze_reads_complete_four_block_artifacts(full_pilot_files):
    result = driver.analyze(full_pilot_files)
    assert result['status'] == 'PILOT_COMPLETE'
    assert result['ordinary_requests'] == 32 and result['warmup_requests'] == 16
    assert result['metrics']['graph_setup_host']['means_ms']['P0'] == .072
    assert result['metrics']['decode']['p1_minus_p2']['n_independent_blocks'] == 4
    assert result['equivalence']['p1_minus_p0']['classification'] == 'WITHIN_REGISTERED_EQUIVALENCE_BOUND'
    assert (full_pilot_files.root / 'paired_analysis.json').is_file()


@pytest.mark.parametrize('fault', ['missing_request', 'changed_order', 'stale_monitor', 'same_process'])
def test_analyzer_rejects_incomplete_or_confounded_artifacts(full_pilot_files, fault):
    args = full_pilot_files
    folder = args.root / 'block_3'
    summary_path = folder / 'sequence_summary.json'
    report = driver.read(summary_path)
    if fault == 'missing_request':
        (folder / report['rows'][-1]['directory'] / 'summary.json').unlink()
    elif fault == 'changed_order':
        report['rows'][4]['variant'] = 'P0' if report['rows'][4]['variant'] != 'P0' else 'P1'
        driver.write(summary_path, report)
    elif fault == 'stale_monitor':
        path = folder / report['rows'][-1]['directory'] / 'summary.json'
        current = driver.read(path)
        current['ablation_driver']['resource_gates']['after']['last_sample_start_perf_ns'] = 199
        driver.write(path, current)
    else:
        report['process_identity'] = driver.read(args.root / 'block_0/sequence_summary.json')['process_identity']
        driver.write(summary_path, report)
    with pytest.raises((AssertionError, FileNotFoundError)):
        driver.analyze(args)
    assert not (args.root / 'paired_analysis.json').exists()


def mark_full_difference(summary, rows):
    summary.update(status='COMPLETED_WITH_NUMERICAL_DIFFERENCES', numerical_policy='record',
        numerical_differences=rows, numerical_validation=dict(status='COMPLETED_WITH_NUMERICAL_DIFFERENCES',
            original_gate_pass=False, difference_count=len(rows)))
    if summary['action'] != 'validate':
        summary['terminal_equivalence']['status'] = 'RECORDED_NUMERICAL_DIFFERENCES'


def test_full_records_finite_terminal_drift_without_waiving_tokens_or_lifetime():
    actual, proof = sample('full')
    mark_full_difference(actual, [dict(kind='own_terminal', differences=[dict(
        field='/0/attention', max_abs=.125, differing_elements=1, elements=4096)])])
    driver.ordinary_gate(actual, 'full', proof, action='bench', jit_entries=30, reused=True)
    for fault in ('token', 'reset', 'jit', 'state', 'nonfinite', 'missing_count', 'pretend_pass'):
        broken = copy.deepcopy(actual)
        if fault == 'token': broken['token_ids'][0][0] = 4
        if fault == 'reset': broken['resident_reset']['dead_objects'] = 99
        if fault == 'jit': broken['jit_entries_after'] = 31
        if fault == 'state': broken['numerical_differences'][0]['differences'][0]['field'] = '/0/selected'
        if fault == 'nonfinite': broken['numerical_differences'][0]['differences'][0]['max_abs'] = float('inf')
        if fault == 'missing_count': broken.pop('numerical_validation')
        if fault == 'pretend_pass': broken['status'] = 'PASS'
        with pytest.raises(AssertionError):
            driver.ordinary_gate(broken, 'full', proof, action='bench', jit_entries=30, reused=True)
    for variant in ('P0', 'P1', 'P2'):
        with pytest.raises(AssertionError, match='strict'):
            driver.numerical_gate(actual, variant)


def test_full_validation_requires_original_threshold_and_failed_operand_capture(full_pilot_files):
    args = full_pilot_files
    path = driver.proof_path(args, 'full')
    proof = driver.read(path)
    stats = dict(finite=True, copied_kv_exact=True, max_abs_error=.25,
                 pytorch_max_abs_error=.09375, allowed_max_abs_error=.1875)
    proof['results'][5]['checks'][92].update(stats, numerical_warning=True)
    rows = [dict(kind='attention', layer=5, call=93, stats=stats,
                 artifact='numerical_attention/layer_5_first.pt')]
    mark_full_difference(proof, rows)
    driver.write(path, proof)
    driver.write(path.parent / 'numerical_differences.json', dict(policy='record', differences=rows))
    (path.parent / 'numerical_differences.jsonl').write_text(__import__('json').dumps(rows[0]) + '\n')
    capture = path.parent / rows[0]['artifact']
    capture.parent.mkdir()
    capture.write_bytes(b'presence fixture; actual captured tensor contents tested separately')
    assert driver.validation_reference(args, 'full')['numerical_validation']['original_gate_pass'] is False
    result = driver.analyze(args)
    assert result['numerical_outcomes']['validation']['full']['difference_count'] == 1
    assert result['numerical_outcomes']['validation']['P2']['status'] == 'PASS'
    capture.unlink()
    with pytest.raises(AssertionError, match='capture is missing'):
        driver.validation_reference(args, 'full')
    broken = copy.deepcopy(proof)
    broken['numerical_differences'][0]['stats']['allowed_max_abs_error'] = .2
    with pytest.raises(AssertionError, match='threshold'):
        driver.numerical_gate(broken, 'full')


def test_maturity_study_preserves_schedule_bills_and_distinct_effects(tmp_path):
    args=make_pilot_files(tmp_path,'mature')
    result=driver.analyze(args)
    assert result['variants']==['P2','P3','P4','full']
    assert result['equivalence_baseline']=='P2'
    assert result['metrics']['decode']['p3_minus_p2']['mean_ms']==0
    assert result['metrics']['decode']['p3_minus_p4']['mean_ms']==0
    assert result['metrics']['decode']['p4_minus_full']['mean_ms']==0
    assert 'p1_minus_p2' not in result['metrics']['decode']
    for b in range(4):
        assert Counter(v for role,v in driver.schedule(b,'mature') if role=='ordinary')==dict.fromkeys(driver.STUDIES['mature'],2)


def test_drop_supply_three_path_pilot_balances_six_blocks_and_keeps_full_bills(tmp_path):
    args = make_pilot_files(tmp_path, 'drop_supply')
    result = driver.analyze(args)
    assert result['variants'] == ['P4', 'P4_graph', 'full']
    assert result['blocks'] == 6 and result['ordinary_requests'] == 36 and result['warmup_requests'] == 18
    assert result['supply_decision']['classification'] == 'WITHIN_REGISTERED_EQUIVALENCE_BOUND'
    assert len(result['first_jit_bills']) == 3
    assert set(result['equivalence']) == {'p4_graph_minus_p4'}
    positions = {v: Counter() for v in result['variants']}
    for block in range(6):
        plan = driver.schedule(block, 'drop_supply')
        assert Counter(v for r, v in plan if r == 'ordinary') == dict.fromkeys(result['variants'], 2)
        for i, (_, v) in enumerate(plan[:3]):
            positions[v][i] += 1
    assert all(set(x.values()) == {2} for x in positions.values())
    with pytest.raises(ValueError):
        driver.schedule(6, 'drop_supply')
    values = [1., 2., 3., 4., 5., 6.]
    stats = driver.paired_statistics(values, blocks=6)
    assert stats['n_independent_blocks'] == 6 and 'df=5' in stats['interval']
    assert stats['ci95_ms'][1] == pytest.approx(3.5 + 2.570581835636305 * (3.5/6)**.5)


@pytest.mark.parametrize('fault', ['hidden_table', 'copy', 'missing_graph', 'snapshot', 'early_post', 'score'])
def test_graph_supply_gates_do_not_hide_oracle_or_remove_safety(fault):
    s, proof = sample('P4_graph')
    if fault == 'hidden_table': s['results'][0]['terminal']['sparse']['accounting']['decision_tape_bytes'] = 0
    if fault == 'copy': s['predictor_diagnostic']['decision_copy_submissions'] = 9252
    if fault == 'missing_graph': s['results'][0]['terminal']['sparse']['accounting']['graph_drop_staging_calls'] = 0
    if fault == 'snapshot': s['results'][0]['terminal']['sparse']['accounting']['graph_drop_snapshot_bytes'] = 0
    if fault == 'early_post': s['results'][0]['terminal']['sparse']['post_version'] += 2
    if fault == 'score': s['predictor_diagnostic']['score_calls'] = 9252
    with pytest.raises((AssertionError, ValueError)):
        driver.ordinary_gate(s, 'P4_graph', proof, action='bench', jit_entries=30, reused=True)


@pytest.mark.parametrize('variant',['P3','P4'])
@pytest.mark.parametrize('fault',['copy','mature','policy','oracle','post'])
def test_mature_ordinary_gates_keep_real_work_and_strict_policy(variant,fault):
    s,p=sample(variant)
    driver.ordinary_gate(s,variant,p,action='bench',jit_entries=30,reused=True)
    if fault=='copy':s['frontends'][0]['decision_copy_submissions']=0
    if fault=='mature':s['predictor_diagnostic']['mature_launches']+=1
    if fault=='policy':s['numerical_policy']='record'
    if fault=='oracle':s['predictor_diagnostic']['future_drop_table_bytes']=0
    if fault=='post':s['results'][0]['terminal']['sparse']['post_version']=513
    with pytest.raises((AssertionError,ValueError)):
        driver.ordinary_gate(s,variant,p,action='bench',jit_entries=30,reused=True)


def test_p4_shared_terminal_comparison_only_excludes_removed_ring_evolution():
    import torch
    actual={'logits':torch.zeros(1)}
    for layer in range(36):
        actual[str(layer)]={name:torch.zeros(1) for name in ['score_ring','keys','values','attention','selected']}
    expected=copy.deepcopy(actual)
    expected['0']['score_ring'].add_(1)
    driver.compare_cross_path_terminal(actual,expected,'P4')
    with pytest.raises(AssertionError):driver.compare_cross_path_terminal(actual,expected,'P3')
    expected['0']['keys'].add_(1)
    with pytest.raises(AssertionError):driver.compare_cross_path_terminal(actual,expected,'P4')
