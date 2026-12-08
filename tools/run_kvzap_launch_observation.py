#!/usr/bin/env python3
"""Minimal resident O/M/T controls using the existing real-path runner and gates.

Run O/M outside Nsight and T in a separate profiled process. Warmups, model
loading and reset are retained separately; Setup/Prefill/Decode/Finish remain
inside every request. These two groups are not a new six-block performance test.
"""
import argparse
import gc
import json
import os
from pathlib import Path
import shutil
import sys
import time

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.run_kvzap_single_path import build_parser, run, compare_terminal
from tools.run_kvzap_paired_measurement import _compact_references, _validate_sample

SPARSE = ('fixed', 'fixed_graph', 'post_aux_deferred', 'post_aux_after_ffn',
          'post_aux_graph', 'post_aux_after_ffn_graph')
VARIANTS = ('full', *SPARSE)
HOST_VARIANTS = ('fixed_graph', 'post_aux_graph', 'post_aux_after_ffn_graph')


def host_observation_schedule(group):
    if group not in (0, 1):
        raise ValueError('exactly two reversed Host observation groups')
    modes = ('none', 'host_m0', 'host_m1', 'none') if group == 0 else ('none', 'host_m1', 'host_m0', 'none')
    return [(v, modes) for v in (HOST_VARIANTS if group == 0 else reversed(HOST_VARIANTS))]


def host_study_plan():
    rows = [dict(label=f'{v}_anchor_0', variant=v, modes=['none'], group=None) for v in ('full', 'fixed')]
    rows += [dict(label=f'g{g}_{v}_host', variant=v, modes=list(m), group=g)
             for g in (0, 1) for v, m in host_observation_schedule(g)]
    rows += [dict(label=f'{v}_anchor_1', variant=v, modes=['none'], group=None) for v in ('fixed', 'full')]
    return rows


def observation_schedule(group):
    if group not in (0, 1):
        raise ValueError('exactly two reversed observation groups')
    variants = SPARSE if group == 0 else tuple(reversed(SPARSE))
    order = ('controls', 'trace') if group == 0 else ('trace', 'controls')
    return [(variant, kind, (('none', 'nvtx') if group == 0 else ('nvtx', 'none'))
             if kind == 'controls' else ('nsys',)) for variant in variants for kind in order]


def request_schedule(variant=None, modes=(), *, reset=False, host_study=False):
    if reset:
        variants = ('full', 'fixed', *HOST_VARIANTS) if host_study else VARIANTS
        return [('check', v, 'none') for v in (*variants, *reversed(variants))]
    host = any(m in {'host_m0', 'host_m1'} for m in modes)
    if host and (variant not in HOST_VARIANTS or tuple(modes) not in {
            ('none', 'host_m0', 'host_m1', 'none'), ('none', 'host_m1', 'host_m0', 'none')}):
        raise ValueError('Host study requires complete bracketed O/M0/M1/O sequence')
    if variant not in VARIANTS or not host and tuple(modes) not in {('none',), ('none', 'nvtx'), ('nvtx', 'none'), ('nsys',)}:
        raise ValueError('O/M controls and T must use separate workers')
    if variant == 'full' and tuple(modes) != ('none',):
        raise ValueError('Full is an ordinary anchor only')
    return [('warmup', variant, 'none'), *[('measured', variant, mode) for mode in modes]]


def execute(options, common):
    root = options.task_root
    output = root / options.label
    output.mkdir(exist_ok=False)
    schedule = request_schedule(options.variant, options.modes, reset=options.reset_check,
                                host_study=getattr(options, 'host_study', False))
    variants = tuple(dict.fromkeys(v for _, v, _ in schedule))
    references, entries = _compact_references(root, variants)
    resident, rows = {}, []
    for index, (role, variant, mode) in enumerate(schedule):
        if (root / 'run/resource_conflict').exists():
            raise RuntimeError('resource monitor rejected this experiment')
        os.environ['TRITON_CACHE_DIR'] = str(root / f'triton_{variant}')
        folder = output / f'{index:02d}_{role}_{variant}_{mode}'
        execution = 'post' if variant in {'full', 'fixed'} else 'post_graph' if variant == 'fixed_graph' else variant
        args = build_parser().parse_args(['check', *common,
            '--path', 'full' if variant == 'full' else 'sparse',
            '--selection-dispatch', 'generic' if variant == 'full' else 'fixed',
            '--score-execution', execution,
            '--proof', str(root / f'{variant}_validate/summary.json'),
            '--jit-proof', str(root / f'{variant}_first_jit/summary.json'),
            '--output', str(folder), '--steps', '257',
            '--launch-observation', mode, '--launch-window',
            *(['128', '131'] if mode in {'host_m0', 'host_m1'} else ['124', '132'])])
        summary = run(args, resident=resident)
        assert summary['resident_model_reused'] == (index > 0)
        started = time.perf_counter_ns()
        collected = gc.collect()
        torch.cuda.current_stream().synchronize()
        refs = resident.pop('_request_refs')
        alive = [name for name, reference in refs if reference() is not None]
        assert refs and not alive, alive
        cleanup_us = (time.perf_counter_ns() - started) / 1000
        summary['resident_reset'].update(status='PASS', tracked_objects=len(refs), dead_objects=len(refs),
                                         cleanup_wall_us=cleanup_us, collected_objects=collected)
        summary['request_plus_reset_wall_us'] = (summary['request_wall_us']
            + summary['resident_reset_host_us'] + cleanup_us)
        (folder / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        _validate_sample(summary, variant, 'O', references[variant], action='check',
            jit_entries=entries[variant], host_submit=True,
            launch_observation=None if mode == 'none' else mode)
        if mode in {'host_m0', 'host_m1'}:
            from tools.analyze_kvzap_launch_trace import analyze_host
            analysis_start = time.perf_counter_ns()
            analysis = analyze_host(folder)
            with (folder/'host_analysis.json').open('x') as stream:
                json.dump(analysis, stream, indent=2)
                stream.write('\n')
            analysis_wall_us = (time.perf_counter_ns()-analysis_start)/1000
        else:
            analysis_wall_us = 0.
        if (root / 'run/resource_conflict').exists():
            raise RuntimeError('resource monitor rejected this experiment')
        rows.append(dict(role=role, variant=variant, mode=mode, summary=str(folder / 'summary.json'),
            request_ms=summary['request_wall_us'] / 1000,
            decode_ms=summary['timing']['decode']['wall_us'] / 1000,
            decode_finish_ms=sum(summary['timing'][p]['wall_us'] for p in ('decode', 'finish')) / 1000,
            model_setup_ms=summary['model_tokenizer_setup_us'] / 1000,
            request_plus_reset_ms=summary['request_plus_reset_wall_us'] / 1000,
            observation_analysis_ms=analysis_wall_us / 1000))
        print(json.dumps(rows[-1]), flush=True)
        del summary
    result = dict(status='PASS', reset_check=options.reset_check, rows=rows,
        scope='Each request passed its exact terminal/no-oracle/reset gates. Trace coverage and monitor '
              'completion still require review. A T-worker warmup is under Nsight and is not an ordinary O control.')
    (output / 'sequence_summary.json').write_text(json.dumps(result, indent=2) + '\n')


def review_host_study(root):
    """Original exact/no-oracle/reset gates plus Host coverage and O brackets.

    Invoked inside the existing monitored run_child. Monitor termination must
    still be checked after the launcher exits, as in the original experiment.
    """
    from tools.analyze_kvzap_launch_trace import analyze_host, host_request_ledger
    refs, entries = _compact_references(root, ('full', 'fixed', *HOST_VARIANTS))
    if json.loads((root/'run/validation_gate.json').read_text())['status'] != 'PASS':
        raise ValueError('original functional gates must precede Host study')
    sequences, comparisons, phase_rows = [], [], []
    for spec in host_study_plan():
        sequence = json.loads((root/spec['label']/'sequence_summary.json').read_text())
        expected = request_schedule(spec['variant'], spec['modes'])
        if sequence['status'] != 'PASS' or len(sequence['rows']) != len(expected):
            raise ValueError('incomplete Host observation sequence')
        measured = []
        for i, ((role, variant, mode), row) in enumerate(zip(expected, sequence['rows'])):
            if (row['role'], row['variant'], row['mode']) != (role, variant, mode):
                raise ValueError('Host study request order changed')
            folder = root/spec['label']/f'{i:02d}_{role}_{variant}_{mode}'
            actual = json.loads((folder/'summary.json').read_text())
            _validate_sample(actual, variant, 'O', refs[variant], action='check', jit_entries=entries[variant],
                             host_submit=True, launch_observation=None if mode == 'none' else mode)
            proof = root/f'{variant}_validate'
            proof_summary = json.loads((proof/'summary.json').read_text())
            if (actual['resident_model_reused'] != (i > 0)
                    or actual['device_identity']['uuid'] != proof_summary['device_identity']['uuid']):
                raise ValueError('resident request or GPU identity changed')
            compare_terminal(torch.load(folder/'terminal.pt', map_location='cpu', weights_only=True),
                             torch.load(proof/'terminal.pt', map_location='cpu', weights_only=True),
                             'Host study actual terminal')
            ledger = host_request_ledger(actual)
            phase_rows.append(dict(label=spec['label'], index=i, role=role, variant=variant, mode=mode, **ledger))
            analysis = analyze_host(folder) if mode != 'none' else None
            if role == 'measured':
                measured.append(dict(mode=mode, ledger=ledger, analysis=analysis))
        sequences.append(dict(**spec, measured=measured))
        if spec['group'] is not None:
            ordinary = [r['ledger'] for r in measured if r['mode'] == 'none']
            modes = {r['mode']: r for r in measured if r['mode'] != 'none'}
            reference = {k: (ordinary[0][k]+ordinary[1][k])/2 for k in ordinary[0]}
            comparisons.append(dict(group=spec['group'], variant=spec['variant'],
                ordinary_before=ordinary[0], ordinary_after=ordinary[1], ordinary_mean=reference,
                perturbation_ms={m: {k: r['ledger'][k]-reference[k] for k in reference} for m,r in modes.items()},
                m1_minus_m0=[dict(layer=a['layer'], call=a['call'],
                    successor_entry_span_ns=b['successor_entry_span_ns']-a['successor_entry_span_ns'],
                    successor_return_span_ns=b['successor_return_span_ns']-a['successor_return_span_ns'],
                    successor_thread_cpu_ns=b['successor_thread_cpu_ns']-a['successor_thread_cpu_ns'])
                    for a,b in zip(modes['host_m0']['analysis']['cases'], modes['host_m1']['analysis']['cases'])]))
    contrasts = []
    for group in (0, 1):
        by_variant = {s['variant']: s for s in sequences if s['group'] == group}
        for candidate, control in (('post_aux_graph', 'fixed_graph'),
                                   ('post_aux_after_ffn_graph', 'post_aux_graph')):
            for mode in ('host_m0', 'host_m1'):
                left, right = [next(r['analysis']['cases'] for r in by_variant[v]['measured'] if r['mode']==mode)
                               for v in (candidate, control)]
                contrasts.append(dict(group=group, mode=mode, candidate=candidate, control=control,
                    cases=[dict(layer=a['layer'], call=a['call'],
                        successor_entry_span_ns=a['successor_entry_span_ns']-b['successor_entry_span_ns'],
                        successor_return_span_ns=a['successor_return_span_ns']-b['successor_return_span_ns'])
                        for a,b in zip(left, right)]))
    # Use the unchanged monitor's strict child interval receipts, not exit=0.
    children = [json.loads(x) for x in (root/'run/child_exits.jsonl').read_text().splitlines()]
    gates = [json.loads(x) for x in (root/'run/resource_stage_gates.jsonl').read_text().splitlines()]
    if not children or len(children) != len(gates) or (root/'run/resource_conflict').exists() or (root/'run/resource_gaps.jsonl').read_bytes():
        raise ValueError('incomplete or failed resource evidence')
    by_stage = {c['stage']: c for c in children}
    if len(by_stage) != len(children) or any(s['label'] not in by_stage for s in host_study_plan()):
        raise ValueError('missing/duplicate monitored Host study worker')
    for row in phase_rows:
        folder = root/row['label']/f'{row["index"]:02d}_{row["role"]}_{row["variant"]}_{row["mode"]}'
        clock = json.loads((folder/'summary.json').read_text())['request_clock']
        child = by_stage[row['label']]
        if not child['start_perf_ns'] <= clock['start_perf_ns'] <= clock['end_perf_ns'] <= child['end_perf_ns']:
            raise ValueError('request lies outside monitored worker interval')
    for child, gate in zip(children, gates):
        o = gate['observation']
        if (child['exit_code'] != 0 or not gate['strict_gap_check']
                or any(child[k] != gate[k] for k in ('stage','start_perf_ns','end_perf_ns'))
                or o['status'] != 'NO_SAMPLED_CONFLICT' or o['since_perf_ns'] != child['start_perf_ns']
                or o['after_perf_ns'] != child['end_perf_ns'] or o['last_sample_start_perf_ns'] < child['end_perf_ns']):
            raise ValueError('resource interval gate differs')
    monitor = json.loads((root/'run/resource_monitor_status.json').read_text())
    if monitor['status'] not in {'RUNNING', 'STOPPED'} or any(monitor[k] for k in
            ('gap_count','query_failures','sample_attempt_failures','recovered_samples')):
        raise ValueError('resource monitor failure')
    result = dict(status='HOST_STUDY_REVIEWED_NOT_CAUSAL_ATTRIBUTION', measured_requests=28,
        warmup_requests=10, sequences=sequences, comparisons=comparisons, path_contrasts=contrasts, request_ledger=phase_rows,
        final_monitor_shutdown='Pending' if monitor['status']=='RUNNING' else 'STOPPED',
        scope='Two reversed groups, no new performance confidence interval. Full/fixed are ordinary anchors. '
              'M1-minus-M0 measures perturbation; do not subtract it to invent ordinary module costs. '
              'Kernel ordering, GPU waits, CPU scheduling causes and ordinary causal contributions remain Unknown.')
    with (root/'host_study_analysis.json').open('x') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    return result


def prepare_host_study(template, root):
    """Prepare only: reuse the r21 resource launcher and exact validation review.

    No SSH, GPU query or subprocess. Runtime TASK_ROOT/GPU_UUID must be supplied
    after authorization; helpers and original evidence remain unmodified.
    """
    script = (template/'run_observation.sh').read_text()
    def replace_once(old, new):
        nonlocal script
        if script.count(old) != 1:
            raise ValueError('r21 launcher template changed: '+old[:80])
        script = script.replace(old, new, 1)
    import re
    script, n = re.subn(r'^TASK_ROOT=.*$', 'TASK_ROOT="${TASK_ROOT:?Set a new independent remote result root}"', script, flags=re.M)
    if n != 1:
        raise ValueError('missing task root assignment')
    script, n = re.subn(r'^GPU_UUID=.*$', 'GPU_UUID="${GPU_UUID:?Set the authorized idle GPU UUID}"', script, flags=re.M)
    if n != 1:
        raise ValueError('missing GPU assignment')
    replace_once('run_child capture_mode_probe "$PYTHON" -B "$TASK_ROOT/capture_mode_probe.py" "$TASK_ROOT"\n', '')
    a = script.index('# Graph-node/Event capture capability')
    b = script.index('# Original short and long exact/without-oracle gates', a)
    script = script[:a] + script[b:]
    replace_once('for variant in fixed_graph post_aux_deferred post_aux_after_ffn post_aux_graph post_aux_after_ffn_graph; do',
                 'for variant in fixed_graph post_aux_graph post_aux_after_ffn_graph; do')
    replace_once('variants=(full fixed fixed_graph post_aux_deferred post_aux_after_ffn post_aux_graph post_aux_after_ffn_graph)',
                 'variants=(full fixed fixed_graph post_aux_graph post_aux_after_ffn_graph)')
    replace_once('tools/run_kvzap_launch_observation.py --reset-check',
                 'tools/run_kvzap_launch_observation.py --host-study --reset-check')
    replace_once('tests/test_kvzap_request_trace_analysis.py\n',
                 'tests/test_kvzap_request_trace_analysis.py tests/test_kvzap_host_observation.py\n')
    script = script[:script.index('mkdir "$TASK_ROOT/nsys_reports"')]
    for spec in host_study_plan():
        script += (f'run_child {spec["label"]} "$PYTHON" -B -u tools/run_kvzap_launch_observation.py '
                   f'--task-root "$TASK_ROOT" --label {spec["label"]} --variant {spec["variant"]} '
                   f'--modes {" ".join(spec["modes"])} "${{common[@]}}"\n')
    script += ('run_child host_study_review "$PYTHON" -B tools/run_kvzap_launch_observation.py '
               '--task-root "$TASK_ROOT" --review-host-study\n'
               'printf "Host study completed; final monitor shutdown still requires review. No optimization or performance follow-up.\\n"\n')
    review = (template/'review.py').read_text()
    review = review.replace('from tools.run_kvzap_launch_observation import SPARSE, VARIANTS, observation_schedule, request_schedule',
        'from tools.run_kvzap_launch_observation import HOST_VARIANTS, observation_schedule, request_schedule\n'
        'SPARSE = ("fixed", *HOST_VARIANTS)\nVARIANTS = ("full", *SPARSE)')
    review = review.replace('request_schedule(reset=True)', 'request_schedule(reset=True, host_study=True)')
    review = review.replace('reset_requests=14', 'reset_requests=10')
    root.mkdir(parents=True, exist_ok=False)
    (root/'run_observation.sh').write_text(script)
    (root/'review.py').write_text(review)
    for name in ('resource_monitor.py', 'test_resource_monitor.py'):
        shutil.copyfile(template/name, root/name)
    (root/'host_study_plan.json').write_text(json.dumps(host_study_plan(), indent=2)+'\n')
    return dict(status='PREPARED_NOT_LAUNCHED', root=str(root), measured_requests=28)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task-root', type=Path, required=True)
    parser.add_argument('--label')
    parser.add_argument('--variant', choices=VARIANTS)
    parser.add_argument('--modes', nargs='+', default=[], choices=('none', 'nvtx', 'nsys', 'host_m0', 'host_m1'))
    parser.add_argument('--reset-check', action='store_true')
    parser.add_argument('--host-study', action='store_true', help='Five-path reset checks for the Host study')
    parser.add_argument('--prepare-host-study', type=Path, help='Read r21 launcher/helpers and prepare a new directory only')
    parser.add_argument('--review-host-study', action='store_true')
    options, common = parser.parse_known_args()
    if options.prepare_host_study:
        print(json.dumps(prepare_host_study(options.prepare_host_study, options.task_root)))
    elif options.review_host_study:
        result = review_host_study(options.task_root)
        print(json.dumps({k: result[k] for k in ('status', 'measured_requests', 'final_monitor_shutdown')}))
    else:
        if not options.label:
            parser.error('--label is required for a request worker')
        execute(options, common)


if __name__ == '__main__':
    main()
