"""Offline receipt/resource audit; reads JSON/logs only, never imports GPU code."""
from collections import Counter
import csv
import io
import json
import math
from pathlib import Path
import statistics

HERE = Path(__file__).resolve().parent
ROOT = HERE / 'received'
FROZEN = HERE.parent / 'co_design_kvzap_fixed_selection_perf_node01_20261130_r1/received'
PHASES = ('setup', 'prefill', 'decode', 'finish')
EXPECTED = ('00_check_full_T', '01_check_fixed_T', '02_bench_full_O',
            '03_bench_fixed_O', '04_bench_fixed_T', '05_bench_full_T')


def stats(values):
    if not values:
        return dict(n=0, min=None, median=None, max=None, mean=None)
    return dict(n=len(values), min=min(values), median=statistics.median(values),
                max=max(values), mean=statistics.mean(values))


def pressure(text):
    return {row.split()[0]: {k: float(v) for k, v in
             (field.split('=') for field in row.split()[1:])}
            for row in text.splitlines()}


def gpu_fields(row):
    fields = next(csv.reader(io.StringIO(row['gpu_state_csv'])))
    names = ('index', 'uuid', 'name', 'memory_used_MiB', 'memory_free_MiB',
             'gpu_util_percent', 'memory_util_percent', 'sm_clock_MHz',
             'memory_clock_MHz', 'power_W', 'temperature_C')
    return {name: fields[i].strip() if i < 3 else float(fields[i])
            for i, name in enumerate(names)}


SAMPLES = [json.loads(line) for line in (ROOT/'run/resource_samples.jsonl').read_text().splitlines()]
for sample in SAMPLES:
    sample['_gpu'] = gpu_fields(sample)
    sample['_pressure'] = pressure(sample['io_pressure'])


def resource_window(start, end):
    inside = [row for row in SAMPLES if start <= row['perf_ns'] <= end]
    before = [row for row in SAMPLES if row['perf_ns'] <= start]
    after = [row for row in SAMPLES if row['perf_ns'] >= end]
    return dict(samples_inside=len(inside),
        bracket_before_ns=before[-1]['perf_ns'] if before else None,
        bracket_after_ns=after[0]['perf_ns'] if after else None,
        before_to_start_ms=(start-before[-1]['perf_ns'])/1e6 if before else None,
        end_to_after_ms=(after[0]['perf_ns']-end)/1e6 if after else None,
        active_gpu_pids=sorted({pid for row in inside for pid in row['active_gpu_pids']}),
        foreign_or_unresolved_pids=sorted({pid for row in inside for pid in row['foreign_or_unresolved_pids']}),
        gpu={field:stats([row['_gpu'][field] for row in inside]) for field in
             ('memory_used_MiB','memory_free_MiB','gpu_util_percent','sm_clock_MHz','power_W')},
        full_io_avg10_percent=stats([row['_pressure']['full']['avg10'] for row in inside]),
        loadavg_1min=stats([float(row['loadavg'].split()[0]) for row in inside]))


issues = []
summaries = {}
rows = []
all_contracts = []
for name in EXPECTED:
    folder = ROOT/'request_trace_comparison'/name
    sample = json.loads((folder/'summary.json').read_text())
    summaries[name] = sample
    path = sample['contract']['path']
    variant = 'fixed' if path == 'sparse' else 'full'
    frozen = json.loads((FROZEN/f'{variant}_validate/summary.json').read_text())
    jit = json.loads((FROZEN/f'{variant}_first_jit/summary.json').read_text())
    failed = []

    def gate(condition, message):
        if not condition:
            failed.append(message)

    gate(sample['schema'] == 'kvzap-single-path-1' and sample['status'] == 'PASS', 'status/schema')
    gate(sample['action'] == ('check' if name.startswith(('00_', '01_')) else 'bench'), 'action')
    gate(sample['steps'] == 257 and len(sample['token_ids']) == 1 and len(sample['token_ids'][0]) == 257, 'steps/tokens')
    gate(sample['contract'] == frozen['contract'], 'frozen contract')
    gate(sample['token_ids'] == frozen['token_ids'], 'frozen path trajectory')
    gate(sample['jit_entries_before'] == sample['jit_entries_after'] == jit['jit_entries_after'], 'JIT')
    gate(sample['selector_posts'] == (774 if path == 'sparse' else 0), 'selector_posts')
    gate(sample['cache_state'] == frozen['cache_state'] and sample['cache_handoff'] == frozen['cache_handoff'], 'cache/handoff')
    gate(len(sample['cache_state']) == 36 and all(row['logical_tokens'] == 4353 and
         row['backing_rows'] == (1 if row['layer'] in (0,17,35) else 4353) for row in sample['cache_state']), 'cache extents')
    gate(sample['cache_handoff']['released_native_storage_bytes'] == 50331648, 'released native bytes')
    gate({r['layer'] for r in sample['results']} == {0,17,35} and len(sample['results']) == 3, 'result identities')
    for result in sample['results']:
        terminal = result['terminal'][path]
        a = terminal['accounting']
        gate(result['completed_calls'] == 257 and not result['checks'] and not result['initial_checks'], 'completion/oracle')
        gate(terminal['phase'] == 'closed' and terminal['call'] == 257 and terminal['post_version'] == 515, 'terminal')
        gate(a['registered_future_input_views'] == a['decision_tape_bytes'] == 0, 'future input/tape')
        gate(a['captured_graph_count'] == 1 and a['graph_replay_count'] == 257 and a['graph_warmup_iterations'] == 3
             and a['graph_initial_restore_count'] == 4 and a['executed_calls'] == 257, 'graph accounting')
    gate(len(sample['adapters']) == 3 and {a['layer'] for a in sample['adapters']} == {0,17,35}, 'adapter identities')
    gate(all(a['backend_calls'] == 257 and a['native_decode'] == 0 and a['native_prefill'] == 1 and
             a['readers'] == 1 and a['qkv_exact'] == a['projection_exact'] == 0 for a in sample['adapters']), 'adapter counters')
    gate(len(sample['frontends']) == (3 if path == 'sparse' else 0), 'frontends')
    gate(all(f['post_call'] == 257 and f['cursor'] == 1 and f['decode_posts'] == f['fused_maturity_launches'] == 257
             and f['future_score_table_bytes'] == f['score_exact_checks'] == f['window_exact_checks'] == 0
             and not f['validation_oracle'] for f in sample['frontends']), 'frontend counters/oracle')
    gate(not sample['generation_checks'] and not sample['diagnostics'] and sample['memory'] is None and
         sample['outer_diagnostics'] is None and sample['score_diagnostics'] is None, 'extra observers/oracles')
    trace = name.endswith('_T')
    gate(bool(sample['request_trace']) == trace, 'observation mode')
    gate(sample['device_identity']['uuid'].removeprefix('GPU-') == '1e39b4bf-5d45-c1da-67ac-996f3c63d552', 'physical GPU')
    gate(not sample.get('resident_request') and not sample.get('resident_model_reused'), 'cold-process identity')
    clock = sample['request_clock']
    gate(math.isclose((clock['end_perf_ns']-clock['start_perf_ns'])/1000, sample['request_wall_us'], abs_tol=1e-6), 'request clock')
    last = clock['start_perf_ns']
    for phase in PHASES:
        t = sample['timing'][phase]
        gate(last <= t['start_perf_ns'] <= t['end_perf_ns'] <= clock['end_perf_ns'], 'phase order')
        gate(math.isclose((t['end_perf_ns']-t['start_perf_ns'])/1000, t['wall_us'], abs_tol=1e-6), 'phase wall clock')
        last = t['end_perf_ns']
    phase_ms = {phase: sample['timing'][phase]['wall_us']/1000 for phase in PHASES}
    graph_setup = {str(result['layer']):result['terminal'][path]['graph_setup_host_us'] for result in sample['results']}
    states = [result['terminal'][path]['state'] for result in sample['results']]
    native = (ROOT/'request_trace_comparison'/(name+'.log')).read_text()
    gate(native.count('"status": "PASS"') == 1 and 'Traceback' not in native, 'native final record')
    gate('overflow' not in native.lower() and 'dropped' not in native.lower(), 'native loss indication')
    process = json.loads((ROOT/'request_trace_comparison'/(name[:2]+'_process.json')).read_text())
    gate(process['exit_code'] == 0 and ('--request-trace' in process['command']) == trace, 'process receipt')
    for issue in failed:
        issues.append(dict(run=name, issue=issue))
    rows.append(dict(run=name, status='RECEIPTS_VALID' if not failed else 'FAIL', issues=failed,
        request_ms=sample['request_wall_us']/1000, phases_ms=phase_ms,
        phase_events_ms={p:sample['timing'][p]['event_us']/1000 for p in PHASES},
        phase_residual_us=sample['request_wall_us']-sum(sample['timing'][p]['wall_us'] for p in PHASES),
        model_tokenizer_setup_ms=sample['model_tokenizer_setup_us']/1000,
        validation_gate_ms=sample['validation_gate_host_us']/1000,
        graph_setup_host_us=graph_setup,
        graph_setup_host_sum_ms={key:sum(value[key] for value in graph_setup.values())/1000
            for key in ('snapshot_and_ready_inputs','warmup_with_three_resets','capture','final_reset','total')},
        backend_pool_bytes=sum(state['kv_pool_bytes'] for state in states),
        backend_live_payload_bytes=sum(state['live_kv_payload_bytes'] for state in states),
        request_resources=resource_window(clock['start_perf_ns'],clock['end_perf_ns']),
        phase_resources={p:resource_window(sample['timing'][p]['start_perf_ns'],sample['timing'][p]['end_perf_ns']) for p in PHASES},
        native_log=native,
        trace_tools_us=sample['request_trace'].get('tool_timing') if trace else None))

ordinary_full = summaries['02_bench_full_O']
ordinary_sparse = summaries['03_bench_fixed_O']
first_divergence = next((i+1 for i,(a,b) in enumerate(zip(ordinary_full['token_ids'][0],ordinary_sparse['token_ids'][0])) if a != b),None)
pairs = {}
for variant,o,t in [('full','02_bench_full_O','05_bench_full_T'),('fixed','03_bench_fixed_O','04_bench_fixed_T')]:
    a,b = summaries[o],summaries[t]
    pairs[variant] = dict(same_contract=a['contract']==b['contract'],same_tokens=a['token_ids']==b['token_ids'],
        same_cache=a['cache_state']==b['cache_state'],
        trace_minus_ordinary_request_ms=(b['request_wall_us']-a['request_wall_us'])/1000,
        trace_over_ordinary_ratio=b['request_wall_us']/a['request_wall_us'],
        phase_delta_ms={p:(b['timing'][p]['wall_us']-a['timing'][p]['wall_us'])/1000 for p in PHASES})

times = [row['perf_ns'] for row in SAMPLES]
gaps = [(b-a)/1e9 for a,b in zip(times,times[1:])]
foreign = sorted({pid for row in SAMPLES for pid in row['foreign_or_unresolved_pids']})
unowned = [(row['sample'],pid) for row in SAMPLES for pid in row['active_gpu_pids'] if str(pid) not in row['owned_processes']]
result = dict(schema='kvzap-request-summary-resource-review-1',
    scope='Offline independent receipts and sampled-resource audit; not model rerun or full Trace validation',
    status='RECEIPTS_AND_SAMPLES_CONSISTENT' if not issues and not foreign and not unowned else 'ISSUES_FOUND',
    issues=issues, runs=rows, pairs=pairs, full_sparse_first_divergent_generated_token_1based=first_divergence,
    ordinary_sparse_minus_full_ms=dict(request=(ordinary_sparse['request_wall_us']-ordinary_full['request_wall_us'])/1000,
        phases={p:(ordinary_sparse['timing'][p]['wall_us']-ordinary_full['timing'][p]['wall_us'])/1000 for p in PHASES},
        request_percent=100*(ordinary_sparse['request_wall_us']/ordinary_full['request_wall_us']-1)),
    resources=dict(samples=len(SAMPLES), contiguous_indices=[r['sample'] for r in SAMPLES]==list(range(1,len(SAMPLES)+1)),
        first_timestamp=SAMPLES[0]['timestamp'],last_timestamp=SAMPLES[-1]['timestamp'],
        covered_elapsed_s=(times[-1]-times[0])/1e9,sampling_gap_s=stats(gaps),
        gaps_over_2_5s=[dict(after_sample=SAMPLES[i]['sample'],seconds=gap) for i,gap in enumerate(gaps) if gap>2.5],
        foreign_or_unresolved_gpu_pids=foreign,unowned_active_pid_records=unowned,
        observed_gpu_pids=sorted({pid for row in SAMPLES for pid in row['active_gpu_pids']}),
        stage_sample_counts=dict(Counter(row['current_stage'] for row in SAMPLES)),
        full_io_avg10_percent=stats([r['_pressure']['full']['avg10'] for r in SAMPLES]),
        gpu_memory_used_MiB=stats([r['_gpu']['memory_used_MiB'] for r in SAMPLES]),
        gpu_util_percent=stats([r['_gpu']['gpu_util_percent'] for r in SAMPLES]),
        loadavg_1min=stats([float(r['loadavg'].split()[0]) for r in SAMPLES])),
    limitations=['One O per path; no stable latency or speedup estimate',
        'Shared Host/NFS activity and two-second samples do not prove zero interference',
        'Global I/O PSI is not a causal fraction of a request wall time',
        'No samples inside short phases means unobserved at this sampling cadence, not zero activity',
        'Monitor persists accepted PID/start identities, not full historical parent snapshots',
        'Host Graph setup spans include warmup, synchronization, allocation and runtime work; not additive GPU kernel cost',
        'Terminal tensors and complete trace activity are audited separately'])
(HERE/'summary_resource_review.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps({k:result[k] for k in ('status','issues','pairs','ordinary_sparse_minus_full_ms','resources')},indent=2))
