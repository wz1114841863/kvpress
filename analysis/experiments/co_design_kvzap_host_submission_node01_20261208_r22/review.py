"""Recheck raw terminals, strict resource intervals and bounded O/M/T evidence."""
import json
from pathlib import Path
import re
import sys

import torch

mode, root = sys.argv[1], Path(sys.argv[2])
sys.path.insert(0, str(root / 'code'))
from tools.run_kvzap_single_path import check_gate, check_fixed_graph_report, compare_terminal
from tools.run_kvzap_paired_measurement import _compact_references, _validate_sample
from tools.run_kvzap_launch_observation import HOST_VARIANTS, observation_schedule, request_schedule
SPARSE = ("fixed", *HOST_VARIANTS)
VARIANTS = ("full", *SPARSE)
from tools.analyze_kvzap_launch_trace import analyze, read_activity, correlate

FROZEN = root.parent / '20261203_deferred_causal_node01_r7'
R18 = root.parent / '20261207_cpu_candidates_validate_node01_r18'


def read(path):
    return json.loads(path.read_text())


def sample(folder):
    return read(folder / 'summary.json')


def terminal(folder):
    return torch.load(folder / 'terminal.pt', map_location='cpu', weights_only=True)


def save(path, report):
    path.write_text(json.dumps(report, indent=2) + '\n')
    return report


def tool_messages(label):
    paths = [root / 'run' / (label + '.log')]
    export = root / 'run' / ('capability_export.log' if label == 'trace_capability' else label + '_export.log')
    if export.exists():
        paths.append(export)
    # Preserve every tool warning, even when it is not an activity-loss message.
    warnings = []
    for path in paths:
        for line in path.read_text(errors='replace').splitlines():
            if re.search(r'warning|\berror\b|failed|overflow|\bdropped\b|\blost\b', line, re.I):
                warnings.append(dict(file=str(path), line=line))
    concerning = [w for w in warnings if re.search(r'\berror\b|failed|overflow|\bdropped\b|\blost\b', w['line'], re.I)]
    return dict(logs=[str(p) for p in paths], messages=warnings, concerning_messages=concerning,
        zero_activity_loss='Unknown; no matching log diagnostic is not proof of zero loss')


def intervals():
    children = [json.loads(x) for x in (root / 'run/child_exits.jsonl').read_text().splitlines()]
    gates = [json.loads(x) for x in (root / 'run/resource_stage_gates.jsonl').read_text().splitlines()]
    assert children and len(children) == len(gates)
    assert len({c['stage'] for c in children}) == len(children)
    for child, gate in zip(children, gates):
        assert child['exit_code'] == 0
        assert all(child[k] == gate[k] for k in ('stage', 'start_perf_ns', 'end_perf_ns'))
        o = gate['observation']
        assert gate['strict_gap_check'] and o['status'] == 'NO_SAMPLED_CONFLICT'
        assert o['since_perf_ns'] == child['start_perf_ns'] and o['after_perf_ns'] == child['end_perf_ns']
        assert o['last_sample_start_perf_ns'] >= child['end_perf_ns']
    assert not (root / 'run/resource_conflict').exists()
    assert not (root / 'run/resource_gaps.jsonl').read_bytes()
    monitor = read(root / 'run/resource_monitor_status.json')
    assert monitor['status'] == 'RUNNING'
    assert not any(monitor[k] for k in ('gap_count', 'query_failures', 'sample_attempt_failures', 'recovered_samples'))
    return dict(status='PASS', covered_children=len(children), final_monitor_shutdown='Pending')


def no_oracle(actual, proof, steps):
    assert actual['status'] == 'PASS' and actual['action'] == 'check' and actual['steps'] == steps
    for key in ('contract', 'token_ids', 'selector_posts', 'cache_state', 'cache_handoff'):
        assert actual[key] == proof[key], key
    assert not actual['generation_checks'] and all(not r['checks'] for r in actual['results'])
    assert not actual['diagnostics'] and actual['score_diagnostics'] is None
    assert actual['outer_diagnostics'] is actual['request_trace'] is actual['launch_observation'] is actual['memory'] is None
    assert all(a['qkv_exact'] == a['projection_exact'] == 0 for a in actual['adapters'])
    for front in actual['frontends']:
        assert not front['validation_oracle'] and front['score_exact_checks'] == front['window_exact_checks'] == 0
        assert front['decode_posts'] == front['fused_maturity_launches'] == steps
        assert front['future_score_table_bytes'] == 0
        if actual['contract'].get('score_execution') == 'post_graph':
            check_fixed_graph_report(front, steps)
        elif actual['contract'].get('score_execution', '').startswith('post_aux_'):
            assert front['score_launches'] == front['score_joins'] == steps
            assert not front['pending_score'] and front['score_branch_closed'] and front['score_branch_drained']
            assert front['validation_ready_waits'] == 0


def verify_sequence(label, schedule):
    sequence = read(root / label / 'sequence_summary.json')
    assert sequence['status'] == 'PASS' and len(sequence['rows']) == len(schedule)
    refs, entries = _compact_references(root, tuple(dict.fromkeys(v for _, v, _ in schedule)))
    for i, (row, expected) in enumerate(zip(sequence['rows'], schedule)):
        assert (row['role'], row['variant'], row['mode']) == expected
        role, variant, obs = expected
        folder = root / label / f'{i:02d}_{role}_{variant}_{obs}'
        assert row['summary'] == str(folder / 'summary.json')
        actual = sample(folder)
        assert actual['resident_model_reused'] == (i > 0)
        assert actual['device_identity']['uuid'] == sample(root / f'{variant}_validate')['device_identity']['uuid']
        _validate_sample(actual, variant, 'O', refs[variant], action='check', jit_entries=entries[variant],
                         host_submit=True, launch_observation=None if obs == 'none' else obs)
        compare_terminal(terminal(folder), terminal(root / f'{variant}_validate'), 'resident actual terminal')
        if obs != 'none':
            sidecar = read(folder / 'launch_observation.json')
            assert not sidecar.get('failed', False) and sidecar['mode'] == obs
            assert sidecar['added_cuda_events'] == sidecar['added_cuda_waits'] == 0
            assert sidecar['layers'] == [0, 17, 35] and sidecar['window'] == [124, 132]
    return sequence


if mode == 'capability':
    data = read_activity(root / 'capability.sqlite')
    unresolved = correlate(data['apis'], data['gpu'])
    graphs = [a for a in data['apis'] if 'GraphLaunch' in a['name']]
    counts = [sum(g['kind'] == 'KERNEL' and g.get('api_id') == a['id'] for g in data['gpu']) for a in graphs]
    messages = tool_messages('trace_capability')
    report = save(root / 'capability_review.json', dict(graph_kernel_counts=counts,
        unresolved=unresolved, event_records=len(data['cuda_events']), synchronization=len(data['synchronization']),
        messages=messages))
    assert counts == [2] and not unresolved and data['cuda_events'] and data['synchronization'], report
    assert not messages['concerning_messages'], messages
elif mode == 'validation':
    gpu = read(root / 'run/preflight.json')['gpu_uuid'].removeprefix('GPU-')
    controls = []
    for scope, steps, fixed_folders in (
        ('short', 130, [root/'smoke/fixed_validate', *[root/f'controls/smoke_fixed_after_{v}' for v in SPARSE[1:]]]),
        ('long', 257, [root/'fixed_validate', *[root/f'fixed_after_{v}' for v in SPARSE[1:]]]),
    ):
        reference = FROZEN / scope / 'fixed_validate'
        old = sample(reference)
        for folder in fixed_folders:
            proof = sample(folder)
            check_gate(proof, old['contract'], steps)
            assert proof['token_ids'] == old['token_ids']
            compare_terminal(terminal(folder), terminal(reference), 'fixed self control')
            for actual, expected in zip(proof['results'], old['results']):
                for key in ('layer', 'completed_calls', 'posts', 'checks', 'initial_checks'):
                    assert actual[key] == expected[key], (folder, key)
            controls.append(str(folder))
    for variant in VARIANTS:
        cases = [(root/f'{variant}_validate', root/f'{variant}_check', 257)]
        if variant in SPARSE[1:]:
            cases.append((root/f'smoke/{variant}_validate', root/f'smoke/{variant}_check', 130))
        for proof_dir, check_dir, steps in cases:
            proof, checked = sample(proof_dir), sample(check_dir)
            check_gate(proof, proof['contract'], steps)
            no_oracle(checked, proof, steps)
            assert proof['device_identity']['uuid'].removeprefix('GPU-') == gpu
            assert checked['device_identity']['uuid'].removeprefix('GPU-') == gpu
            compare_terminal(terminal(check_dir), terminal(proof_dir), 'without oracle')
            if variant != 'full':
                fixed = FROZEN / ('short' if steps == 130 else 'long') / 'fixed_validate'
                compare_terminal(terminal(proof_dir), terminal(fixed), 'frozen selection')
                for actual, expected in zip(proof['results'], sample(fixed)['results']):
                    for key in ('layer', 'completed_calls', 'posts', 'checks', 'initial_checks'):
                        assert actual[key] == expected[key], (variant, key)
            if steps == 257:
                jit = sample(root/f'{variant}_first_jit')
                assert jit['status'] == 'PASS' and jit['action'] == 'first_jit' and jit['steps'] == 1
                assert jit['contract'] == proof['contract'] and jit['jit_entries_before'] == 0
                assert proof['jit_entries_before'] == proof['jit_entries_after'] == checked['jit_entries_before'] == checked['jit_entries_after'] == jit['jit_entries_after'] > 0
                if variant != 'fixed_graph':
                    old = sample(R18/f'{variant}_validate')
                    assert old['contract'] == proof['contract'] and old['token_ids'] == proof['token_ids']
                    compare_terminal(terminal(proof_dir), terminal(R18/f'{variant}_validate'), 'r18 frozen path')
    verify_sequence('reset_check', request_schedule(reset=True, host_study=True))
    save(root/'run/validation_gate.json', dict(status='PASS', variants=VARIANTS, fixed_controls=controls,
        reset_requests=10, resources=intervals(), historical_gpu4_bug='Unknown; this is not a repair claim'))
elif mode == 'trace':
    label = sys.argv[3]
    sequence = read(root/label/'sequence_summary.json')
    variant = sequence['rows'][-1]['variant']
    verify_sequence(label, request_schedule(variant, ('nsys',)))
    folder = Path(sequence['rows'][-1]['summary']).parent
    report = analyze(folder)
    report['tool_messages'] = tool_messages(label)
    save(folder/'launch_analysis.json', report)
    assert not report['tool_messages']['concerning_messages'], report['tool_messages']
    assert report['status'] == 'REVIEWED_CAPTURE_NOT_ORDINARY_ATTRIBUTION', report['issues']
elif mode == 'observation':
    assert read(root/'run/validation_gate.json')['status'] == 'PASS'
    pairs = []
    for group in (0, 1):
        for variant, kind, modes in observation_schedule(group):
            verify_sequence(f'g{group}_{variant}_{kind}', request_schedule(variant, modes))
        for variant in SPARSE:
            label = f'g{group}_{variant}'
            controls = read(root/(label+'_controls')/'sequence_summary.json')['rows']
            ordinary = next(r for r in controls if r['role'] == 'measured' and r['mode'] == 'none')
            marker = next(r for r in controls if r['role'] == 'measured' and r['mode'] == 'nvtx')
            traced = read(root/(label+'_trace')/'sequence_summary.json')['rows'][-1]
            analysis = read(Path(traced['summary']).parent/'launch_analysis.json')
            assert analysis['status'] == 'REVIEWED_CAPTURE_NOT_ORDINARY_ATTRIBUTION'
            o, m, t = map(lambda r: sample(Path(r['summary']).parent), (ordinary, marker, traced))
            assert o['contract'] == m['contract'] == t['contract'] and o['token_ids'] == m['token_ids'] == t['token_ids']
            marker_sidecar = read(Path(marker['summary']).parent/'launch_observation.json')
            trace_sidecar = read(Path(traced['summary']).parent/'launch_observation.json')
            def scopes(sidecar):
                return [(s['layer'], s['call'], s['stage']) for s in sidecar['spans']]
            # Compare event ordering, not timestamp differences or nested sums.
            same_order = scopes(marker_sidecar) == scopes(trace_sidecar)
            pairs.append(dict(group=group, variant=variant, ordinary=ordinary, marker=marker, trace=traced,
                same_marker_trace_host_scope_order=same_order,
                marker_minus_O_ms=marker['request_ms']-ordinary['request_ms'],
                trace_minus_O_ms=traced['request_ms']-ordinary['request_ms'],
                kernel_submission_order_vs_O='Unknown; ordinary O does not collect CUDA API activity',
                analysis=str(Path(traced['summary']).parent/'launch_analysis.json')))
            assert same_order, label
    for group in (0, 1):
        verify_sequence(f'full_anchor_{group}', request_schedule('full', ('none',)))
    save(root/'observation_analysis.json', dict(status='COMPLETE_REQUIRES_FINAL_MONITOR_REVIEW',
        pairs=pairs, measured_requests=38, warmup_requests=26, resources=intervals(),
        scope='T explains captured mechanisms, not ordinary latency. Two reversed groups plus Full O anchors '
              'do not establish a new stable performance effect. Resource contention and exact consumer stall may remain Unknown.'))
else:
    raise ValueError(mode)
assert not torch.cuda.is_initialized(), 'CPU artifact review unexpectedly initialized CUDA'
print(mode, 'PASS; final monitor shutdown still requires review', flush=True)
