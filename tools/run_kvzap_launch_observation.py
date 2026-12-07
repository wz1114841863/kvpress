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
import sys
import time

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.run_kvzap_single_path import build_parser, run
from tools.run_kvzap_paired_measurement import _compact_references, _validate_sample

SPARSE = ('fixed', 'fixed_graph', 'post_aux_deferred', 'post_aux_after_ffn',
          'post_aux_graph', 'post_aux_after_ffn_graph')
VARIANTS = ('full', *SPARSE)


def observation_schedule(group):
    if group not in (0, 1):
        raise ValueError('exactly two reversed observation groups')
    variants = SPARSE if group == 0 else tuple(reversed(SPARSE))
    order = ('controls', 'trace') if group == 0 else ('trace', 'controls')
    return [(variant, kind, (('none', 'nvtx') if group == 0 else ('nvtx', 'none'))
             if kind == 'controls' else ('nsys',)) for variant in variants for kind in order]


def request_schedule(variant=None, modes=(), *, reset=False):
    if reset:
        return [('check', v, 'none') for v in (*VARIANTS, *reversed(VARIANTS))]
    if variant not in VARIANTS or tuple(modes) not in {('none',), ('none', 'nvtx'), ('nvtx', 'none'), ('nsys',)}:
        raise ValueError('O/M controls and T must use separate workers')
    if variant == 'full' and tuple(modes) != ('none',):
        raise ValueError('Full is an ordinary anchor only')
    return [('warmup', variant, 'none'), *[('measured', variant, mode) for mode in modes]]


def execute(options, common):
    root = options.task_root
    output = root / options.label
    output.mkdir(exist_ok=False)
    schedule = request_schedule(options.variant, options.modes, reset=options.reset_check)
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
            '--launch-observation', mode, '--launch-window', '124', '132'])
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
        if (root / 'run/resource_conflict').exists():
            raise RuntimeError('resource monitor rejected this experiment')
        rows.append(dict(role=role, variant=variant, mode=mode, summary=str(folder / 'summary.json'),
            request_ms=summary['request_wall_us'] / 1000,
            decode_ms=summary['timing']['decode']['wall_us'] / 1000,
            decode_finish_ms=sum(summary['timing'][p]['wall_us'] for p in ('decode', 'finish')) / 1000,
            model_setup_ms=summary['model_tokenizer_setup_us'] / 1000,
            request_plus_reset_ms=summary['request_plus_reset_wall_us'] / 1000))
        print(json.dumps(rows[-1]), flush=True)
        del summary
    result = dict(status='PASS', reset_check=options.reset_check, rows=rows,
        scope='Each request passed its exact terminal/no-oracle/reset gates. Trace coverage and monitor '
              'completion still require review. A T-worker warmup is under Nsight and is not an ordinary O control.')
    (output / 'sequence_summary.json').write_text(json.dumps(result, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task-root', type=Path, required=True)
    parser.add_argument('--label', required=True)
    parser.add_argument('--variant', choices=VARIANTS)
    parser.add_argument('--modes', nargs='+', default=[], choices=('none', 'nvtx', 'nsys'))
    parser.add_argument('--reset-check', action='store_true')
    options, common = parser.parse_known_args()
    execute(options, common)


if __name__ == '__main__':
    main()
