#!/usr/bin/env python3
"""Bounded fixed/deferred control; optional fixed-only boundary localization.

Run from the same code checkout/environment as the model workers. The existing
resource_monitor.py is supplied explicitly; no monitor or model implementation
is copied here. The default adds no model observers; --fixed-localization uses
the separate observer for at most three fixed requests. This is validate-only
evidence, never ordinary timing evidence.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SCHEDULE = ('F0', 'F1', 'P0', 'F2', 'P1', 'F3', 'P2', 'F4')
STEPS = 257
LAYERS = (0, 17, 35)


def read_json(path):
    return json.loads(Path(path).read_text())


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(value, indent=2)+'\n')
    temporary.replace(path)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def request_main(run_request=None):
    """Only wrap the existing runner's return/exception, after its finally block.

    By default no hooks, Tensor copies, synchronization or generation changes
    are added. The separate fixed-localization entry injects its observed runner
    here so that observation cleanup is enclosed by the same exit receipt.
    Exception notes preserve cleanup/capture failures instead of accepting them
    as a reproduced numerical failure.
    """
    from tools import run_kvzap_single_path as single
    args = single.build_parser().parse_args()
    receipt = dict(status='RETURNED', error=None, code_root=str(ROOT))
    request_error = None
    try:
        (single.run if run_request is None else run_request)(args)
    except BaseException as error:
        request_error = error
        receipt.update(status='RAISED', error=dict(type=type(error).__name__, message=str(error),
                                                  notes=list(getattr(error, '__notes__', ()))))
        raise
    finally:
        try:
            write_json(args.output.parent/'run'/f'{args.output.name}_return.json', receipt)
        except Exception as error:
            if request_error is None:
                raise
            request_error.add_note(f'Exit receipt also failed: {error}')


def command(stage, contract, reference, output, *, fixed_localization=False):
    mode = 'post' if stage.startswith('F') else 'post_aux_deferred'
    require(not fixed_localization or mode == 'post', 'localization is fixed-only')
    entry = 'run_kvzap_fixed_localization' if fixed_localization else 'run_kvzap_minimal_control'
    return [sys.executable, '-B', '-u', '-c',
            f'from tools.{entry} import request_main; request_main()',
            'validate', '--path', 'sparse', '--selection-dispatch', 'fixed',
            '--score-execution', mode, '--selected-cache', 'backend',
            '--model', contract['model'], '--predictor', contract['predictor'],
            '--input-jsonl', contract['request'], '--request-id', contract['request_id'],
            '--layers', '0', '17', '35', '--threshold', '-4', '--seed', '42',
            '--capacity', '257', '--context-tokens', '4096', '--steps', '257', '--device', 'cuda:0',
            '--proof' if stage.startswith('F') else '--selection-reference', str(reference),
            '--output', str(output)]


def tensor_differences(actual, expected, prefix=''):
    """Compare all reference fields on CPU; failure snapshots have extra fields."""
    import torch
    if isinstance(expected, dict):
        require(isinstance(actual, dict), f'missing terminal dictionary {prefix}')
        require(expected.keys() <= actual.keys(), f'missing terminal fields {prefix}')
        return [item for key, value in expected.items()
                for item in tensor_differences(actual[key], value, f'{prefix}/{key}')]
    require(isinstance(actual, torch.Tensor) and isinstance(expected, torch.Tensor),
            f'non-Tensor terminal field {prefix}')
    require(actual.device.type == expected.device.type == 'cpu', 'CPU comparison only')
    require(bool(torch.isfinite(actual).all()) and bool(torch.isfinite(expected).all()),
            f'nonfinite terminal field {prefix}')
    if actual.shape != expected.shape or actual.dtype != expected.dtype or not torch.equal(actual, expected):
        return [prefix]
    return []


def selection_comparison(actual, reference):
    require([r['layer'] for r in actual] == list(LAYERS), 'missing/reordered layers')
    require([r['layer'] for r in reference] == list(LAYERS), 'missing/reordered reference layers')
    rows = []
    for left, right in zip(actual, reference):
        require(left['completed_calls'] == STEPS and len(left['posts']) == STEPS+1
                and len(left['checks']) == STEPS, 'incomplete posts/checks')
        require([p['call'] for p in left['posts']] == list(range(STEPS+1)), 'post generations differ')
        require([c['call'] for c in left['checks']] == list(range(1, STEPS+1)), 'consumer generations differ')
        first = next((a['call'] for a, b in zip(left['checks'], right['checks']) if a != b), None)
        rows.append(dict(layer=left['layer'], posts_equal=left['posts'] == right['posts'],
                         lengths_equal=all(a['lengths'] == b['lengths']
                                           for a, b in zip(left['checks'], right['checks'])),
                         initial_checks_equal=left['initial_checks'] == right['initial_checks'],
                         first_check_stat_difference=first))
    return rows


def audit_request(folder, exit_code, reference_path, reference, reference_terminal, gpu, *, fixed_localization=False):
    """A recorded model exception may continue; incomplete execution may not."""
    import torch
    from tools import run_kvzap_single_path as single
    stage = folder.name
    fixed = stage.startswith('F')
    receipt = read_json(folder.parent/'run'/f'{stage}_return.json')
    require(receipt['code_root'] == str(ROOT), 'worker imported a different code checkout')
    expected_contract = dict(reference['contract'])
    if not fixed:
        expected_contract['score_execution'] = 'post_aux_deferred'
    failure = folder/'failure.json'
    if exit_code == 0:
        require(receipt['status'] == 'RETURNED' and receipt['error'] is None and not failure.exists(),
                'successful exit conflicts with failure receipt')
        report = read_json(folder/'summary.json')
        single.check_gate(report, expected_contract, STEPS, fixed_localization=fixed_localization)
        tokens = report['token_ids']
        terminal = torch.load(folder/'terminal.pt', map_location='cpu', weights_only=True)
        kind = None
    else:
        require(exit_code == 1 and receipt['status'] == 'RAISED', 'aborted/unrecorded worker')
        report = read_json(failure)
        require(report.get('fixed_localization') == ('kvzap-fixed-localization-1' if fixed_localization else None),
                'failure observation mode differs')
        require(not (folder/'summary.json').exists() and not (folder/'terminal.pt').exists(),
                'failed request has success artifacts')
        require(report['schema'] == 'kvzap-single-path-failure-1' and report['status'] == 'FAIL'
                and report['action'] == 'validate' and report['contract'] == expected_contract,
                'failure contract differs')
        require(receipt['error']['type'] == report['error']['type'] == 'AssertionError'
                and receipt['error']['message'] == report['error']['message']
                and not receipt['error']['notes'] and not report.get('snapshot_error'),
                'exception, cleanup or failure capture incomplete')
        kind = report['kind']
        require(kind in ({'own_trajectory', 'own_terminal'} if fixed else
                         {'selection_trajectory', 'selection_terminal'}), 'not a retained exact-gate failure')
        require(Path(report['reference_summary']).resolve() == reference_path.resolve()
                and report['reference_token_ids'] == reference['token_ids'], 'failure used a different reference')
        require(report['terminal_artifact'] == 'failure_terminal.pt', 'missing failure terminal')
        saved = torch.load(folder/'failure_terminal.pt', map_location='cpu', weights_only=True)
        require(not tensor_differences(saved['reference'], reference_terminal), 'saved reference differs')
        terminal = saved['actual']
        tokens = report['actual_token_ids']
        # These are completion checks, not a fabricated PASS proof. The original
        # failed gate remains failed; no synthetic selection_reference is made.
        require(report['generation_checks'] == [True]*(STEPS+1), 'incomplete generation')
        require([r['layer'] for r in report['adapters']] == list(LAYERS), 'missing adapters')
        require([r['layer'] for r in report['frontends']] == list(LAYERS), 'missing frontends')
        for adapter in report['adapters']:
            require(all(adapter[k] == STEPS for k in ('qkv_exact', 'projection_exact', 'backend_calls'))
                    and adapter['native_decode'] == 0 and adapter['native_prefill'] == 1
                    and adapter['readers'] == 1, 'incomplete producer validation')
        for front in report['frontends']:
            require(front['score_exact_checks'] == front['window_exact_checks'] == STEPS+1
                    and front['decode_posts'] == front['fused_maturity_launches'] == STEPS,
                    'incomplete frontend validation')
            if not fixed:
                require(front['score_branch_closed'] and front['score_branch_drained']
                        and not front['pending_score'] and front['score_launches'] == front['score_joins'] == STEPS
                        and front['consumer_joins'] == STEPS-1 and front['terminal_joins'] == 1
                        and front['post_joins'] == 0 and front['last_consumer_call'] == front['joined_call'] == STEPS
                        and front['hidden_input_copies'] == front['validation_ready_waits'] == STEPS
                        and front['functional_event_records'] == front['functional_stream_waits'] == 2*STEPS,
                        'incomplete deferred drain')
        for result in report['results']:
            state = result['terminal']['sparse']
            require(state['phase'] == 'closed' and state['call'] == STEPS
                    and state['post_version'] == 2*STEPS+1, 'incomplete backend drain')
            require(all(c['finite'] and c['copied_kv_exact'] and c['max_abs_error'] <= c['allowed_max_abs_error']
                        for c in result['checks']), 'earlier numerical gate failed')
    require(report['device_identity']['uuid'].removeprefix('GPU-') == gpu.removeprefix('GPU-'),
            'worker used a different GPU')
    require(len(tokens) == 1 and len(tokens[0]) == STEPS, 'incomplete generated tokens')
    require(report['request_clock']['end_perf_ns'] > report['request_clock']['start_perf_ns'],
            'missing complete request clock')
    first = single.first_token_difference(tokens, reference['token_ids'])
    differences = tensor_differences(terminal, reference_terminal)
    selection = selection_comparison(report['results'], reference['results'])
    selection_equal = all(r['posts_equal'] and r['lengths_equal'] for r in selection)
    if kind is None:
        require(first is None and not differences, 'PASS artifacts differ from frozen reference')
        status = 'PASS' if selection_equal else 'SELECTION_DRIFT'
    else:
        require((first is not None) if kind.endswith('_trajectory') else (first is None and bool(differences)),
                'saved tensors/tokens do not substantiate the original exception')
        require(report['first_difference'] == first, 'recorded first token differs')
        status = 'MODEL_FAILED_RECORDED'
    return dict(status=status, kind=kind, first_token_difference=first, selection=selection,
                terminal_differences=differences, request_clock=report['request_clock'],
                signature=None if kind is None else dict(kind=kind, first_token_difference=first,
                    selection=selection, terminal_differences=differences))


def decision(records):
    """Only count P failures after their following F has passed."""
    require([r['stage'] for r in records] == list(SCHEDULE[:len(records)]), 'schedule is not a prefix')
    if any(r['stage'].startswith('F') and r['audit']['status'] != 'PASS' for r in records):
        return 'REFERENCE_FAILED', []
    if any(r['audit']['status'] == 'SELECTION_DRIFT' for r in records):
        return 'SELECTION_DRIFT', []
    pairs = []
    for i, record in enumerate(records):
        if record['stage'].startswith('P') and i+1 < len(records):
            require(records[i-1]['audit']['status'] == records[i+1]['audit']['status'] == 'PASS',
                    'P lacks passing surrounding controls')
            pairs.append(dict(candidate=record['stage'], before=records[i-1]['stage'],
                              after=records[i+1]['stage'], signature=record['audit']['signature']))
    signatures = [p['signature'] for p in pairs if p['signature'] is not None]
    if any(signatures.count(s) >= 2 for s in signatures):
        return 'REPEATED_CANDIDATE_FAILURE', pairs
    if len(records) == len(SCHEDULE):
        return ('INCONCLUSIVE_FAILURES' if signatures else 'NOT_REPRODUCED'), pairs
    return 'CONTINUE', pairs


def preflight(base, *, fixed_only=False):
    import flash_attn
    import torch
    import transformers
    import triton
    from tools.run_kvzap_single_path import check_gate
    reference_path = base/'long/fixed_validate/summary.json'
    reference = read_json(reference_path)
    contract = reference['contract']
    check_gate(reference, contract, STEPS)
    require(contract['context_tokens'] == 4096 and contract['capacity'] == STEPS
            and contract['layers'] == list(LAYERS) and contract['seed'] == 42
            and contract['threshold'] == -4 and contract['window'] == 128 and contract['dtype'] == 'bf16'
            and contract['path'] == 'sparse' and 'score_execution' not in contract
            and contract['selected_cache_ownership'] == 'backend_after_prefill'
            and contract['selection_dispatch'] == 'fixed_single_fused_w128_v1', 'wrong frozen workload')
    # Match the original runner's imported runtime versions. Wheel metadata can
    # omit Torch's CUDA build suffix even when torch.__version__ matches exactly.
    versions = dict(torch=str(torch.__version__), transformers=transformers.__version__,
                    triton=triton.__version__, flash_attn=flash_attn.__version__)
    expected_versions = {k: contract[k] for k in versions}
    require(versions == expected_versions,
            f'environment differs from frozen reference: runtime={versions}, expected={expected_versions}')
    for key in ('model', 'predictor', 'request'):
        require(Path(contract[key]).exists(), f'missing {key}: {contract[key]}')
    terminal = torch.load(reference_path.parent/'terminal.pt', map_location='cpu', weights_only=True)
    require(set(terminal) == {'logits', *(str(layer) for layer in LAYERS)}
            and all(set(terminal[str(layer)]) == {'keys', 'values', 'selected', 'attention', 'score_ring'}
                    for layer in LAYERS), 'incomplete frozen terminal')
    require(len(reference['token_ids']) == 1 and len(reference['token_ids'][0]) == STEPS
            and len(contract['prefill_token_ids']) == 4096, 'incomplete frozen tokens')
    tensor_differences(terminal, terminal)
    selection_comparison(reference['results'], reference['results'])
    caches = {}
    for role, variant in [('F', 'fixed'), ('P', 'post_aux_deferred')]:
        if fixed_only and role == 'P':
            continue
        cache = base/f'triton_4096_{variant}'
        jit = read_json(base/f'long/{variant}_first_jit/summary.json')
        expected = dict(contract)
        if role == 'P':
            expected['score_execution'] = variant
        require(jit['status'] == 'PASS' and jit['action'] == 'first_jit' and jit['steps'] == 1
                and jit['contract'] == expected, 'warm cache proof differs')
        require(cache.is_dir() and any(p.is_file() for p in cache.rglob('*')), 'missing warm cache')
        caches[role] = cache
    return reference_path, reference, terminal, caches


def guard_idle(monitor, gpu):
    def query(arguments):
        for attempt in range(2):
            try:
                return monitor['query'](['nvidia-smi', '-i', gpu, *arguments])
            except (RuntimeError, subprocess.TimeoutExpired):
                if attempt:
                    raise
                time.sleep(1)
    processes = query(['--query-compute-apps=gpu_uuid,pid,used_gpu_memory', '--format=csv,noheader,nounits'])
    require(not any(row for row in csv.reader(io.StringIO(processes)) if row), 'GPU is occupied')
    name, free = query(['--query-gpu=name,memory.free', '--format=csv,noheader,nounits']).strip().rsplit(',', 1)
    require(name.strip() == 'NVIDIA A100-PCIE-40GB' and int(free) >= 35000, 'wrong/busy GPU')


def run(args):
    localization = getattr(args, 'fixed_localization', False)
    schedule = ('F0', 'F1', 'F2') if localization else SCHEDULE
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    (root/'run').mkdir()
    records = []
    result = dict(status='PREPARING', schedule=schedule, requests=records, pairs=[],
                  fixed_localization=localization,
                  scope='Bounded validate-only control. No performance or repair claim; matching signatures '
                        'are repeated observations, not proof of one root cause. Finite F repeats do not prove determinism.')
    save = lambda: write_json(root/'run/control.json', result)
    save()
    monitor_process = None
    monitor_log = None
    child = None
    try:
        reference_path, reference, terminal, caches = (preflight(args.base_root.resolve(), fixed_only=True)
            if localization else preflight(args.base_root.resolve()))
        monitor = runpy.run_path(str(args.monitor.resolve()))
        require(monitor['QUERY_TIMEOUT_SECONDS'] == 30 and monitor['SAMPLE_ATTEMPTS'] == 2,
                'use the existing recovered monitor settings')
        env = dict(os.environ, CUDA_VISIBLE_DEVICES=args.gpu, PYTHONPATH=str(ROOT),
                   PYTHONDONTWRITEBYTECODE='1', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                   HF_HUB_DISABLE_PROGRESS_BARS='1')
        result.update(reference=str(reference_path), code_root=str(ROOT), gpu=args.gpu,
                      caches={k: str(v) for k, v in caches.items()},
                      inherited_environment={k: env.get(k) for k in
                          ('CUBLAS_WORKSPACE_CONFIG', 'NVIDIA_TF32_OVERRIDE', 'PYTORCH_CUDA_ALLOC_CONF',
                           'PYTORCH_ALLOC_CONF', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS')})
        save()

        def register(pid, stage):
            try:
                ticks = monitor['process_info'](Path(f'/proc/{pid}/stat').read_text())['start_ticks']
            except FileNotFoundError:
                ticks = None
            with (root/'run/stage_roots.jsonl').open('a') as stream:
                stream.write(json.dumps(dict(pid=pid, start_ticks=ticks, stage=stage,
                    registration='REGISTERED' if ticks is not None else 'EXITED_BEFORE_REGISTRATION'))+'\n')

        guard_idle(monitor, args.gpu)
        register(os.getpid(), 'minimal_control')
        monitor_log = (root/'run/resource_monitor.log').open('w')
        monitor_process = subprocess.Popen([sys.executable, '-B', str(args.monitor.resolve()),
            '--root', str(root), '--gpu', args.gpu], stdout=monitor_log, stderr=subprocess.STDOUT, env=env)
        for stage in schedule:
            result['status'] = 'RUNNING'
            (root/'run/current_stage').write_text(stage+'\n')
            before = monitor['gate'](root, args.gpu, after_perf_ns=time.perf_counter_ns())
            guard_idle(monitor, args.gpu)
            argv = command(stage, reference['contract'], reference_path, root/stage,
                           fixed_localization=localization)
            record = dict(stage=stage, command=argv, resource_before=before, start_perf_ns=time.perf_counter_ns())
            records.append(record)
            save()
            with (root/'run'/f'{stage}.log').open('w') as log:
                child = subprocess.Popen(argv, cwd=ROOT, env=dict(env, TRITON_CACHE_DIR=str(caches[stage[0]])),
                                         stdout=log, stderr=subprocess.STDOUT)
                register(child.pid, stage)
                record['pid'] = child.pid
                record['exit_code'] = child.wait()
                record['end_perf_ns'] = time.perf_counter_ns()
                child = None
                save()  # Preserve end/exit even if the after-gate rejects this request.
            record['resource_after'] = monitor['gate'](root, args.gpu, after_perf_ns=record['end_perf_ns'],
                                                       since_perf_ns=record['start_perf_ns'])
            record['audit'] = audit_request(root/stage, record['exit_code'], reference_path,
                                           reference, terminal, args.gpu, fixed_localization=localization)
            clock = record['audit']['request_clock']
            require(record['start_perf_ns'] <= clock['start_perf_ns'] < clock['end_perf_ns'] <= record['end_perf_ns'],
                    'request is outside the observed child interval')
            if localization:
                from tools import run_kvzap_fixed_localization as locate
                record['localization'] = locate.audit_trace(root/stage, reference)
            if not localization and stage.startswith('F') and stage != 'F0' and record['audit']['status'] == 'PASS':
                import torch
                first = torch.load(root/'F0/terminal.pt', map_location='cpu', weights_only=True)
                current = torch.load(root/stage/'terminal.pt', map_location='cpu', weights_only=True)
                require(not tensor_differences(current, first), 'fixed repeats differ')
                record['audit']['fixed_vs_F0_terminal'] = 'EXACT'
            if localization:
                result['status'], result['pairs'] = locate.decision(records, root)
            else:
                result['status'], result['pairs'] = decision(records)
            save()
            print(json.dumps(dict(stage=stage, model=record['audit']['status'], decision=result['status'])), flush=True)
            if result['status'] != 'CONTINUE':
                break
    except BaseException as error:
        result.update(status='INCOMPLETE', error=dict(type=type(error).__name__, message=str(error)))
        traceback.print_exc()
    finally:
        if child is not None and child.poll() is None:
            child.terminate()  # Only our own incomplete child, never a foreign GPU process.
            try:
                child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        try:
            if monitor_process is not None:
                monitor_process.terminate()
                try:
                    monitor_process.wait(timeout=35)
                except subprocess.TimeoutExpired:
                    monitor_process.kill()
                    monitor_process.wait()
                path = root/'run/resource_monitor_status.json'
                final = read_json(path) if path.exists() else {}
                result['monitor_final'] = final
                if monitor_process.returncode != 0 or final.get('status') != 'STOPPED':
                    result.update(status='INCOMPLETE', monitor_exit_code=monitor_process.returncode)
        except Exception as error:
            result.update(status='INCOMPLETE', monitor_cleanup_error=str(error))
        finally:
            if monitor_log is not None:
                monitor_log.close()
        save()
    exit_code = (2 if result['status'] == 'INCOMPLETE' else
                 0 if result['status'] == 'NOT_REPRODUCED' else 1)
    (root/'run/exit_code').write_text(str(exit_code)+'\n')
    return exit_code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-root', type=Path, required=True, help='Existing r7 root with frozen fixed and warm caches')
    parser.add_argument('--monitor', type=Path, required=True, help='Existing r13 resource_monitor.py (30s, two attempts)')
    parser.add_argument('--gpu', required=True, help='Idle A100-PCIE-40GB GPU UUID, not a mutable ordinal')
    parser.add_argument('--output', type=Path, required=True, help='New independent output root; never resume/overwrite')
    parser.add_argument('--fixed-localization', action='store_true',
                        help='At most three observed fixed validates; preserve original proof and all gates; no P/performance')
    args = parser.parse_args()
    if not args.gpu.startswith('GPU-'):
        parser.error('--gpu must be a GPU UUID')
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
