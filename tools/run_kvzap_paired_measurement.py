#!/usr/bin/env python3
"""Bounded paired measurements; no KV execution implementation lives here.

O keeps ordinary phase timing, E adds only the continuous Decode boundary
events, and H adds the existing complete-hook Host observation. A block shares
model weights while every request creates its own predictor, cache and Graph.
The optional score comparisons use four paths and ordinary-only symmetric
blocks; stream diagnostics and independent memory runs are separate. The post
auxiliary comparison also reports Decode plus Finish, including the final drain.
The six-path Host-submit comparison crosses after-FFN submission with an MLP
Graph, preserving ordinary timing and complete request preparation costs.
"""
from __future__ import annotations

import argparse
import copy
import gc
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

VARIANTS = ("full", "generic", "fixed")
SCORE_VARIANTS = ("full", "fixed", "pre_serial", "pre_aux")
SCORE_ORDERS = (
    ("fixed", "pre_serial", "pre_aux"), ("pre_aux", "pre_serial", "fixed"),
    ("pre_serial", "fixed", "pre_aux"), ("pre_aux", "fixed", "pre_serial"),
    ("pre_serial", "pre_aux", "fixed"), ("fixed", "pre_aux", "pre_serial"),
)
POST_AUX_VARIANTS = ("full", "fixed", "post_aux_join", "post_aux_deferred")
POST_AUX_ORDERS = tuple(tuple({"fixed": "fixed", "pre_serial": "post_aux_join",
                              "pre_aux": "post_aux_deferred"}[variant] for variant in order)
                        for order in SCORE_ORDERS)
HOST_SUBMIT_VARIANTS = ("full", "fixed", "post_aux_deferred", "post_aux_after_ffn",
                        "post_aux_graph", "post_aux_after_ffn_graph")
HOST_SUBMIT_ORDERS = tuple(HOST_SUBMIT_VARIANTS[i:] + HOST_SUBMIT_VARIANTS[:i] for i in range(6))
POST_BRANCH_VARIANTS = (*POST_AUX_VARIANTS[2:], *HOST_SUBMIT_VARIANTS[3:])
ORDERS = (
    ("full", "generic", "fixed"), ("fixed", "generic", "full"),
    ("generic", "full", "fixed"), ("fixed", "full", "generic"),
    ("generic", "fixed", "full"), ("full", "fixed", "generic"),
)
T95_DF5 = 2.570581835636314


def block_schedule(block):
    """Six fixed blocks: 36 ordinary and 18 each E/H formal requests in total."""
    if block not in range(6):
        raise ValueError("exactly six blocks, indexed 0 through 5")
    order = ORDERS[block]
    a, b = ("generic", "fixed") if block % 2 == 0 else ("fixed", "generic")
    ordinary = [("full", "O"), (a, "O"), (b, "O"), (b, "O"), (a, "O"), ("full", "O")]
    modes = ("E", "H") if block % 2 == 0 else ("H", "E")
    diagnostic = [(variant, mode) for variant in order for mode in modes]
    formal = ordinary + diagnostic if block % 2 == 0 else diagnostic + ordinary
    return [("warmup", variant, "O") for variant in order] + [
        ("formal", variant, mode) for variant, mode in formal]


def reset_check_schedule():
    return ([("check", v, "O") for v in VARIANTS]
            + [("check", v, m) for v in VARIANTS for m in ("E", "H")]
            + [("check", v, "O") for v in reversed(VARIANTS)])


def score_schedule(block=None, *, post_aux=False):
    """Four paths, ordinary only; symmetric pairs have the same mean position."""
    variants = POST_AUX_VARIANTS if post_aux else SCORE_VARIANTS
    orders = POST_AUX_ORDERS if post_aux else SCORE_ORDERS
    if block is None:
        return [("check", v, "O") for v in (*variants, *reversed(variants))]
    if block not in range(6):
        raise ValueError("exactly six score-comparison blocks")
    sparse = orders[block]
    order = ("full", *sparse, *reversed(sparse), "full")
    return ([("warmup", v, "O") for v in ("full", *sparse)]
            + [("formal", v, "O") for v in order])


def host_submit_schedule(block=None):
    """Six rotated paths, each repeated in reverse order within every block."""
    if block is None:
        return [("check", v, "O") for v in (*HOST_SUBMIT_VARIANTS, *reversed(HOST_SUBMIT_VARIANTS))]
    if block not in range(6):
        raise ValueError("exactly six Host-submit blocks")
    order = HOST_SUBMIT_ORDERS[block]
    return ([("warmup", v, "O") for v in order]
            + [("formal", v, "O") for v in (*order, *reversed(order))])


def expansion_schedule(block=None):
    if block is None:
        return [('check', v, 'O') for v in ('full', 'fixed', 'full', 'fixed')]
    if block not in range(6):
        raise ValueError('exactly six expansion blocks')
    order = ('full', 'fixed') if block % 2 == 0 else ('fixed', 'full')
    return ([('warmup', v, 'O') for v in order]
            + [('formal', v, 'O') for v in (*order, *reversed(order))])


def request_trace_schedule():
    """Independent processes avoid profiler/Graph reinitialization on reuse."""
    return [('check', 'full', 'T'), ('check', 'fixed', 'T'),
            ('bench', 'full', 'O'), ('bench', 'fixed', 'O'),
            ('bench', 'fixed', 'T'), ('bench', 'full', 'T')]


def validate_request_trace_pair(ordinary, traced, reference, jit_entries):
    """Functional/accounting acceptance is separate from trace-quality review."""
    if ordinary.get('request_trace') is not None or not traced.get('request_trace'):
        raise AssertionError('O and Trace observation modes differ from the comparison')
    for sample in (ordinary, traced):
        if (sample.get('status') != 'PASS' or sample['action'] != 'bench'
                or sample['contract'] != reference['contract']
                or sample['token_ids'] != reference['token_ids']
                or sample['generation_checks'] or sample['diagnostics']
                or sample.get('outer_diagnostics') is not None
                or sample.get('score_diagnostics') is not None
                or sample.get('memory') is not None
                or sample.get('launch_observation') is not None
                or sample['jit_entries_before'] != sample['jit_entries_after']
                or sample['jit_entries_after'] != jit_entries
                or any(row['checks'] for row in sample['results'])
                or any(f['validation_oracle'] or f['score_exact_checks'] or f['window_exact_checks']
                       for f in sample['frontends'])):
            raise AssertionError('request comparison contract, JIT, trajectory or oracle gate failed')
        for key in ('cache_state', 'cache_handoff', 'selector_posts'):
            if sample[key] != reference[key]:
                raise AssertionError('request comparison changed '+key)
        steps, layers = sample['steps'], sample['contract']['layers']
        if steps <= 0 or len(sample['results']) != len(layers) or len(sample['adapters']) != len(layers):
            raise AssertionError('missing request lifecycle results')
        if ({r['layer'] for r in sample['results']} != set(layers)
                or {r['layer'] for r in sample['adapters']} != set(layers)):
            raise AssertionError('request lifecycle layer identities differ')
        for row in sample['results']:
            terminal = row['terminal'][sample['contract']['path']]
            if (row['completed_calls'] != steps or terminal['phase'] != 'closed'
                    or terminal['call'] != steps or terminal['post_version'] != 2*steps+1
                    or terminal['accounting']['registered_future_input_views']
                    or terminal['accounting']['decision_tape_bytes']):
                raise AssertionError('request lifecycle is incomplete or uses future inputs')
        if any(a['backend_calls'] != steps or a['native_decode'] != 0
               or a['native_prefill'] != 1 or a['readers'] != 1
               or a['qkv_exact'] or a['projection_exact'] for a in sample['adapters']):
            raise AssertionError('request reader or native takeover differs')
        sparse = sample['contract']['path'] == 'sparse'
        if (len(sample['frontends']) != (len(layers) if sparse else 0)
                or (sparse and {f['layer'] for f in sample['frontends']} != set(layers))):
            raise AssertionError('missing selection frontends')
        if any(f['future_score_table_bytes'] or f['post_call'] != steps or f['cursor'] != steps % 128
               or f['decode_posts'] != steps or f['fused_maturity_launches'] != steps
               for f in sample['frontends']):
            raise AssertionError('request selection lifecycle is incomplete')
        clock = sample['request_clock']
        if not math.isclose((clock['end_perf_ns']-clock['start_perf_ns'])/1000,
                            sample['request_wall_us'], rel_tol=0, abs_tol=1e-6):
            raise AssertionError('request clock does not match wall time')
        last = clock['start_perf_ns']
        for phase in ('setup', 'prefill', 'decode', 'finish'):
            value = sample['timing'][phase]
            if (not math.isfinite(value['wall_us']) or not math.isfinite(value['event_us'])
                    or value['event_us'] < 0 or value['wall_us'] < 0
                    or not last <= value['start_perf_ns'] <= value['end_perf_ns'] <= clock['end_perf_ns']
                    or not math.isclose((value['end_perf_ns']-value['start_perf_ns'])/1000,
                                        value['wall_us'], rel_tol=0, abs_tol=1e-6)):
                raise AssertionError('phase clocks overlap or accounting differs')
            last = value['end_perf_ns']
    if ordinary['device_identity'] != traced['device_identity']:
        raise AssertionError('O and Trace device identities differ')
    if (bool(ordinary.get('resident_request')) != bool(traced.get('resident_request'))
            or bool(ordinary.get('resident_model_reused')) != bool(traced.get('resident_model_reused'))):
        raise AssertionError('O and Trace model residency differs')
    if ordinary['device_identity'].get('uuid') in {None, '', 'Unknown', 'None'}:
        raise AssertionError('request comparison requires an observed GPU UUID')
    if traced['request_trace'].get('status') != 'CAPTURED_UNREVIEWED':
        raise AssertionError('Trace did not complete capture')


def run_request_trace_comparison(base, *, task_root, evidence_root):
    """Six bounded child requests; no statistical or trace-quality PASS inferred."""
    if (getattr(base, 'request_trace', False) or base.outer_diagnostics or base.boundary_diagnostics
            or base.score_diagnostics or base.score_execution != 'post'
            or getattr(base, 'launch_observation', 'none') != 'none'):
        raise ValueError('request comparison owns its O/Trace options and requires post scoring')
    task_root, evidence_root = task_root.resolve(), evidence_root.resolve()
    references, entries = _compact_references(evidence_root, ('full', 'fixed'))
    output = task_root/'request_trace_comparison'
    output.mkdir(parents=True, exist_ok=False)
    records, samples = [], {}
    for index, (action, variant, mode) in enumerate(request_trace_schedule()):
        if (task_root/'run/resource_conflict').exists():
            raise RuntimeError('resource monitor reported competing GPU work')
        folder = output/f'{index:02d}_{action}_{variant}_{mode}'
        cache = output/f'triton_{index}_{variant}'
        shutil.copytree(evidence_root/f'triton_{variant}', cache)
        command = [sys.executable, '-B', str(ROOT/'tools/run_kvzap_single_path.py'), action,
            '--path', 'full' if variant == 'full' else 'sparse',
            '--selected-cache', 'backend', '--selection-dispatch', 'generic' if variant == 'full' else 'fixed',
            '--output', str(folder), '--proof', str(evidence_root/f'{variant}_validate/summary.json'),
            '--jit-proof', str(evidence_root/f'{variant}_first_jit/summary.json')]
        for key in ('model', 'predictor', 'input_jsonl', 'context_tokens', 'capacity', 'steps',
                    'threshold', 'seed', 'device'):
            value = getattr(base, key)
            if key in {'model', 'predictor', 'input_jsonl'}:
                value = value.resolve()
            command.extend(['--'+key.replace('_', '-'), str(value)])
        if base.request_id is not None:
            command.extend(['--request-id', base.request_id])
        command.extend(['--layers', *map(str, base.layers)])
        if mode == 'T':
            command.append('--request-trace')
        environment = dict(os.environ, TRITON_CACHE_DIR=str(cache.resolve()))
        print(json.dumps(dict(stage='request_begin', index=index, action=action, variant=variant, mode=mode)), flush=True)
        with (output/f'{index:02d}_{action}_{variant}_{mode}.log').open('x') as log:
            result = subprocess.run(command, cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT)
        _write_new(output/f'{index:02d}_process.json', dict(command=command, exit_code=result.returncode,
                    source_compiler_cache=str(evidence_root/f'triton_{variant}'), private_cache=str(cache)))
        if result.returncode:
            raise RuntimeError(f'request subprocess failed: {folder.name}; retained its log')
        if (task_root/'run/resource_conflict').exists():
            raise RuntimeError('resource conflict during request; results not accepted')
        sample = _read(folder/'summary.json')
        if (sample['contract'] != references[variant]['contract'] or sample['status'] != 'PASS'
                or sample['token_ids'] != references[variant]['token_ids']
                or sample['jit_entries_before'] != sample['jit_entries_after']
                or sample['jit_entries_after'] != entries[variant]):
            raise AssertionError('child differs from frozen proof or compiled during collection')
        if mode == 'T':
            capture = _read(folder/'request_trace_capture.json')
            if (not capture['scope_complete'] or capture['failed']
                    or capture['mode'] != 'trace' or capture['status'] != 'CAPTURED_UNREVIEWED'
                    or capture['request_window'] != sample['request_clock']
                    or not (folder/'request_trace.json').is_file()):
                raise AssertionError('continuous trace capture did not finish')
        if action == 'bench':
            samples[variant, mode] = sample
        records.append(dict(index=index, action=action, variant=variant, mode=mode, summary=str(folder/'summary.json')))
    for variant in ('full', 'fixed'):
        validate_request_trace_pair(samples[variant, 'O'], samples[variant, 'T'], references[variant], entries[variant])
    ordinary_delta = samples['fixed', 'O']['request_wall_us']-samples['full', 'O']['request_wall_us']
    phase_deltas = {phase: samples['fixed', 'O']['timing'][phase]['wall_us']
                   - samples['full', 'O']['timing'][phase]['wall_us']
                   for phase in ('setup', 'prefill', 'decode', 'finish')}
    report = dict(schema='kvzap-request-trace-comparison-1',
        status='FUNCTIONAL_PASS_TRACE_REVIEW_REQUIRED', records=records,
        execution_policy=dict(process='one independent cold process per request',
            request_warmup=False, compiler_cache='private copy of matching first-JIT cache',
            model_loading='outside request wall; separately recorded in child summary',
            first_graph='inside request; no request or Graph reuse'),
        ordinary_sparse_minus_full_us=dict(request=ordinary_delta, phases=phase_deltas,
            unassigned_phase_difference=ordinary_delta-sum(phase_deltas.values()),
            scope='One cold-process observation per path; phase differences are not causal module costs'),
        paired_request_wall_us={v: dict(ordinary=samples[v, 'O']['request_wall_us'],
            traced=samples[v, 'T']['request_wall_us'],
            observed_difference=samples[v, 'T']['request_wall_us']-samples[v, 'O']['request_wall_us'])
            for v in ('full', 'fixed')},
        scope='Independent cold processes without request warmup, same contract and matched numerical proof. '
              'These are not the previous resident/preheated ordinary measurements. '
              'One O/Trace pair per path is not a stable overhead or speedup estimate. '
              'Native logs retain collector diagnostics. Resource isolation needs the existing external monitor. '
              'Activity completeness, submission-order perturbation and critical-path attribution remain unreviewed.')
    _write_new(output/'comparison_summary.json', report)
    return report


def _write_new(path, value):
    with path.open("x") as f:
        json.dump(value, f, indent=2)
        f.write("\n")


def run_sequence(base_args, *, task_root, evidence_root, block=None, score_comparison=False,
                 post_aux_comparison=False, host_submit_comparison=False, expansion=False,
                 memory_variant=None, memory_repeat=None, resource_root=None):
    from tools.run_kvzap_single_path import run

    if getattr(base_args, 'request_trace', False):
        raise ValueError('resident O/E/H blocks cannot contain request Trace; use request-trace mode')
    if getattr(base_args, 'launch_observation', 'none') != 'none':
        raise ValueError('launch observation must stay separate from ordinary paired blocks')
    sequence_start = time.perf_counter_ns()
    is_check = block is None and memory_variant is None
    resource_root = resource_root or task_root
    shape = (base_args.context_tokens, base_args.layers, base_args.steps) if expansion else None
    if expansion and (score_comparison or post_aux_comparison or host_submit_comparison
            or base_args.numerical_policy != 'record' or base_args.context_tokens not in (4096, 16384)
            or base_args.layers not in ([0, 17, 35], list(range(36))) or base_args.steps != 257):
        raise ValueError('expansion is limited to the original Full/fixed four-shape pilot')
    if memory_variant is not None and (not expansion or memory_variant not in ('full', 'fixed')
                                      or memory_repeat not in (0, 1) or block is not None):
        raise ValueError('isolated expansion memory needs one path and repeat 0/1')
    if sum((score_comparison, post_aux_comparison, host_submit_comparison)) > 1:
        raise ValueError('choose one score comparison')
    comparison = score_comparison or post_aux_comparison or host_submit_comparison
    if expansion:
        variants, schedule = ('full', 'fixed'), expansion_schedule(block)
        if memory_variant is not None:
            schedule = [('warmup', memory_variant, 'O'), ('memory', memory_variant, 'O')]
    elif host_submit_comparison:
        variants, schedule = HOST_SUBMIT_VARIANTS, host_submit_schedule(block)
    else:
        variants = POST_AUX_VARIANTS if post_aux_comparison else SCORE_VARIANTS if score_comparison else VARIANTS
        schedule = (score_schedule(block, post_aux=post_aux_comparison) if comparison else
                    reset_check_schedule() if is_check else block_schedule(block))
    output = task_root / (f'memory_{memory_variant}_{memory_repeat}' if memory_variant is not None
                          else 'reset_check' if is_check else f'block_{block}')
    output.mkdir(parents=True, exist_ok=False)
    prepare_start = time.perf_counter_ns()
    references, frozen_jit_entries = _compact_references(evidence_root, variants,
                                                        jit_root=task_root if expansion else None)
    evidence_prepare_us = (time.perf_counter_ns()-prepare_start)/1000
    metadata = dict(schema="kvzap-paired-sequence-1", block=block,
        evidence_root=str(evidence_root.resolve()), task_root=str(task_root.resolve()),
        measurement_evidence_prepare_us=evidence_prepare_us,
        scope="One resident model; fresh request state, predictor and Graph each time. "
              "Warmups, model load and inter-request cleanup are separately retained; "
              "formal request wall still includes setup, Prefill, all Decode and finish.",
        schedule=[dict(role=r, variant=v, mode=m) for r, v, m in schedule])
    if host_submit_comparison:
        metadata.update(comparison='host_submit', variants=list(variants))
    if expansion:
        metadata.update(comparison='expansion_memory' if memory_variant is not None else 'expansion',
                        execution_shape=shape, numerical_policy='record',
                        memory_variant=memory_variant, memory_repeat=memory_repeat)
    _write_new(output / "schedule.json", metadata)
    resident, rows = {}, []
    for index, (role, variant, mode) in enumerate(schedule):
        if (resource_root / "run/resource_conflict").exists():
            raise RuntimeError("resource monitor detected competing GPU work; stop without replacement")
        args = copy.copy(base_args)
        args.action = 'memory' if role == 'memory' else "check" if is_check else "bench"
        if expansion:
            args.expansion_measurement = not is_check
        args.path = "full" if variant == "full" else "sparse"
        args.selection_dispatch = "fixed" if variant != "full" and variant != "generic" else "generic"
        if comparison:
            args.score_execution = variant if variant not in {"full", "fixed"} else "post"
            args.score_diagnostics = False
            args.selection_reference = None
        args.outer_diagnostics, args.boundary_diagnostics = mode == "H", mode == "E"
        args.proof = evidence_root / f"{variant}_validate" / "summary.json"
        args.jit_proof = None if is_check else (task_root if expansion else evidence_root) / f"{variant}_first_jit" / "summary.json"
        args.output = output / f"{index:02d}_{role}_{variant}_{mode}"
        cache = task_root / f"triton_{variant}"
        if not cache.is_dir():
            raise ValueError(f"missing privately copied frozen cache: {cache}")
        os.environ["TRITON_CACHE_DIR"] = str(cache.resolve())
        print(json.dumps(dict(stage="begin", index=index, role=role, variant=variant, mode=mode)), flush=True)
        summary = run(args, resident=resident)
        if (resource_root / "run/resource_conflict").exists():
            raise RuntimeError("resource conflict during request; do not accept or replace this sample")
        if (summary.get("status") not in ({'PASS', 'COMPLETED_WITH_NUMERICAL_DIFFERENCES'} if expansion else {'PASS'}) or not summary.get("resident_request")
                or summary.get("resident_reset", {}).get("status") != "BINDINGS_RESTORED"):
            raise AssertionError("request or resident state restoration failed")
        # run() owns request construction/restoration. Collect now, never inside
        # the request, so a previous request's cycles cannot enter its successor.
        start = time.perf_counter_ns()
        collected = gc.collect()
        import torch
        torch.cuda.current_stream().synchronize()
        cleanup_us = (time.perf_counter_ns() - start) / 1000
        refs = resident.pop("_request_refs")
        alive = [name for name, reference in refs if reference() is not None]
        if not refs or alive:
            raise AssertionError(f"request objects survived reset: {alive}")
        reset_host_us = summary["resident_reset_host_us"]
        summary["resident_reset"].update(status="PASS", tracked_objects=len(refs), dead_objects=len(refs),
            cleanup_wall_us=cleanup_us, collected_objects=collected,
            scope="Bindings restored, request weak references dead after GC and stream drain. "
                  "Cleanup is outside Decode but included in request_plus_reset_wall_us.")
        summary["request_plus_reset_wall_us"] = summary["request_wall_us"] + reset_host_us + cleanup_us
        if expansion:
            summary['request_plus_validation_and_reset_wall_us'] = (
                summary['request_plus_reset_wall_us'] + summary['post_request_validation_us'])
        _validate_sample(summary, variant, mode, references[variant], action=args.action,
                         jit_entries=frozen_jit_entries[variant], host_submit=host_submit_comparison,
                         execution_shape=shape, allow_numerical_differences=expansion,
                         expansion_measurement=expansion and not is_check)
        if summary["resident_model_reused"] != (index > 0):
            raise AssertionError("model reuse differs from the request sequence")
        if index > 0 and summary["model_tokenizer_setup_us"] != 0:
            raise AssertionError("model was loaded again inside a resident block")
        (args.output / "summary.json").write_text(json.dumps(summary, indent=2)+"\n")
        row = dict(index=index, role=role, variant=variant, mode=mode,
                   status=summary['status'],
                   summary=str(args.output / "summary.json"),
                   cleanup_gc_us=cleanup_us, collected_objects=collected,
                   model_setup_us=summary["model_tokenizer_setup_us"])
        rows.append(row)
        _write_new(args.output / "measurement_cleanup.json", row)
        del summary
        print(json.dumps(dict(stage="pass", **row)), flush=True)
    report = dict(**metadata, status=('COMPLETED_WITH_NUMERICAL_DIFFERENCES' if any(
                  r['status'] == 'COMPLETED_WITH_NUMERICAL_DIFFERENCES' for r in rows) else 'PASS'), rows=rows,
                  sequence_wall_us=(time.perf_counter_ns()-sequence_start)/1000,
                  model_setup_us=sum(r["model_setup_us"] for r in rows),
                  cleanup_gc_us=sum(r["cleanup_gc_us"] for r in rows),
                  formal_requests=sum(r["role"] == "formal" for r in rows),
                  warmup_requests=sum(r["role"] == "warmup" for r in rows))
    _write_new(output / "sequence_summary.json", report)
    return report


def paired_stats(values):
    if len(values) != 6 or not all(math.isfinite(v) for v in values):
        raise ValueError("statistics require exactly six process-block differences")
    mean = statistics.mean(values)
    half = T95_DF5 * statistics.stdev(values) / (len(values) ** .5)
    return dict(block_differences_ms=values, mean_ms=mean, median_ms=statistics.median(values),
                ci95_ms=[mean-half, mean+half], faster_blocks=sum(x < 0 for x in values),
                n_independent_process_blocks=6,
                interval_method="Paired Student t, df=5; small-sample interval assumes block differences "
                                "are reasonably independent and approximately normal, not per-token replication.")


def _read(path):
    return json.loads(path.read_text())


def _compact_references(evidence_root, variants=VARIANTS, *, jit_root=None):
    """Retain only gate inputs, never full numerical proof trees in a GPU run."""
    references, entries = {}, {}
    for variant in variants:
        proof = _read(evidence_root / f"{variant}_validate/summary.json")
        references[variant] = {key: proof[key] for key in
                              ("contract", "token_ids", "cache_state", "cache_handoff", "selector_posts")}
        del proof
        jit = _read((jit_root or evidence_root) / f"{variant}_first_jit/summary.json")
        if jit["status"] != "PASS" or jit["contract"] != references[variant]["contract"]:
            raise AssertionError("frozen JIT evidence differs")
        entries[variant] = jit["jit_entries_after"]
        del jit
    return references, entries


def _validate_sample(summary, variant, mode, reference, *, action, jit_entries, host_submit=False,
                     launch_observation=None, execution_shape=None, allow_numerical_differences=False,
                     expansion_measurement=False):
    record_numeric = summary.get('numerical_policy', 'strict') == 'record'
    if expansion_measurement:
        if (not allow_numerical_differences or not record_numeric or execution_shape is None
                or action not in {'bench', 'memory'} or mode != 'O'
                or execution_shape[0] not in (4096, 16384) or execution_shape[2] != 257
                or list(execution_shape[1]) not in ([0, 17, 35], list(range(36)))
                or summary.get('expansion_measurement') is not True
                or summary.get('terminal_inspection') != 'all_fields_after_request'):
            raise AssertionError('invalid explicit expansion measurement')
        validation = summary.get('post_request_validation_us')
        if (not isinstance(validation, (int, float)) or not math.isfinite(validation) or validation < 0
                or not math.isclose(summary.get('request_plus_validation_and_reset_wall_us', -1),
                    summary['request_plus_reset_wall_us'] + validation, rel_tol=0, abs_tol=1e-6)):
            raise AssertionError('missing post-request validation accounting')
        if action == 'memory':
            memory = summary.get('memory')
            if not isinstance(memory, dict) or any(name not in memory for name in (
                    'before_request', 'after_prefill', 'after_decode', 'after_finish')):
                raise AssertionError('incomplete separate memory measurement')
            for name in ('before_request', 'after_prefill', 'after_decode', 'after_finish'):
                for field in ('allocated_bytes', 'reserved_bytes', 'peak_allocated_bytes', 'peak_reserved_bytes'):
                    v = memory[name][field]
                    if not isinstance(v, int) or v < 0:
                        raise AssertionError('invalid memory bytes')
            for field in ('allocated_bytes', 'reserved_bytes'):
                if memory['request_peak_'+field] != max(memory[name]['peak_'+field] for name in
                        ('after_prefill', 'after_decode', 'after_finish')):
                    raise AssertionError('incomplete whole-request memory peak')
    if allow_numerical_differences and ((action != 'check' and not expansion_measurement) or execution_shape is None or mode != 'O'):
        raise AssertionError('numerical continuation is limited to explicit functional expansion checks')
    if record_numeric and not allow_numerical_differences:
        raise AssertionError('numerical continuation requires explicit functional acceptance')
    differences = summary.get('numerical_differences', [])
    if differences and not record_numeric:
        raise AssertionError('numerical differences require the record policy')
    if any(row.get('kind') not in {'own_trajectory', 'own_terminal'} for row in differences):
        raise AssertionError('unexpected numerical observation in a no-oracle check')
    if len({row['kind'] for row in differences}) != len(differences):
        raise AssertionError('duplicate numerical difference accounting')
    wanted_status = 'COMPLETED_WITH_NUMERICAL_DIFFERENCES' if differences else 'PASS'
    if record_numeric:
        numeric = summary.get('numerical_validation', {})
        if (numeric.get('status') != wanted_status or numeric.get('original_gate_pass') is not (not differences)
                or numeric.get('difference_count') != len(differences)):
            raise AssertionError('missing numerical difference accounting')
    trajectory_equal = summary['token_ids'] == reference['token_ids']
    if trajectory_equal and any(row['kind'] == 'own_trajectory' for row in differences):
        raise AssertionError('recorded trajectory difference does not exist')
    if not trajectory_equal:
        from tools.run_kvzap_single_path import first_token_difference
        first = first_token_difference(summary['token_ids'], reference['token_ids'])
        count = sum(a != b for actual, expected in zip(summary['token_ids'], reference['token_ids'])
                    for a, b in zip(actual, expected))
        if (len(summary['token_ids']) != len(reference['token_ids']) or any(
                len(a) != len(b) for a, b in zip(summary['token_ids'], reference['token_ids']))):
            raise AssertionError('generated token extent changed')
        recorded = any(row.get('kind') == 'own_trajectory' and row.get('first_difference') == first
                       and row.get('differing_tokens') == count for row in differences)
        if not (record_numeric and allow_numerical_differences and recorded):
            raise AssertionError('unrecorded trajectory difference')
    if summary.get('full_localization') is not None:
        raise AssertionError('Full localization is not an ordinary performance sample')
    if summary['contract'].get('reviewed_attention_exception') and (
            action != 'check' or execution_shape is None):
        raise AssertionError('reviewed Attention exception is functional evidence, not performance authorization')
    # Historical studies keep their frozen shape. Expansion is explicit and
    # limited to the original Full/fixed ordinary paths, not old candidates.
    context, layers, steps = 4096, [0, 17, 35], 257
    if execution_shape is not None:
        context, layers, steps = execution_shape
        layers = list(layers)
        contract = summary['contract']
        if (variant not in {'full', 'fixed'} or mode != 'O' or host_submit
                or launch_observation is not None or contract.get('score_execution') is not None
                or contract.get('output_views') is not None
                or context <= 128 or not 0 < steps <= contract['capacity']
                or not layers or len(set(layers)) != len(layers)
                or any(not 0 <= layer < 36 for layer in layers)):
            raise AssertionError('invalid explicit expansion contract')
        expected_path = 'full' if variant == 'full' else 'sparse'
        expected_dispatch = None if variant == 'full' else 'fixed_single_fused_w128_v1'
        if (contract['path'] != expected_path or contract.get('selection_dispatch') != expected_dispatch
                or contract.get('selected_cache_ownership') != 'backend_after_prefill'
                or contract['window'] != 128 or contract['threshold'] != -4):
            raise AssertionError('expansion changed the frozen execution policy')
        for field in ('results', 'adapters'):
            if sorted(row['layer'] for row in summary[field]) != sorted(layers):
                raise AssertionError('expansion layer coverage differs')
        if sorted(row['layer'] for row in summary['frontends']) != (sorted(layers) if variant == 'fixed' else []):
            raise AssertionError('expansion frontend layer coverage differs')
        if (variant == 'full' and summary['selector_posts'] != 0) or (
                variant == 'fixed' and summary['selector_posts'] != len(layers) * (steps + 1)):
            raise AssertionError('expansion selector count differs')
    # Explicit opt-in for the separate O/M/T driver. Ordinary callers continue
    # to reject all launch observation, including marker-only requests.
    observation = summary.get('launch_observation')
    if launch_observation is not None:
        if launch_observation not in {'nvtx', 'nsys', 'host_m0', 'host_m1'} or mode != 'O' or observation is None:
            raise AssertionError('invalid separate launch observation contract')
        counts = observation.get('counts', {})
        profiled = int(launch_observation == 'nsys')
        host = launch_observation in {'host_m0', 'host_m1'}
        if host:
            if (variant not in {'fixed_graph', 'post_aux_graph', 'post_aux_after_ffn_graph'}
                    or observation.get('schema') != 'kvzap-host-observation-1'
                    or observation.get('mode') != launch_observation or observation.get('window') != [128, 131]
                    or observation.get('status') != 'HOST_CAPTURED_UNREVIEWED'
                    or counts.get('decode_steps') != 4 or not counts.get('host_begin')
                    or counts.get('host_begin') != counts.get('host_end')
                    or any(counts.get(key) != 0 for key in ('nvtx_push', 'nvtx_pop', 'cuda_profiler_start',
                                                          'cuda_profiler_stop', 'device_synchronize'))):
                raise AssertionError('Host observation window or no-CUDA contract differs')
        elif (observation.get('schema') != 'kvzap-launch-observation-1'
                or observation.get('mode') != launch_observation or observation.get('window') != [124, 132]
                or counts.get('decode_steps') != 9 or not counts.get('nvtx_push')
                or counts.get('nvtx_push') != counts.get('nvtx_pop')
                or any(counts.get(key) != profiled for key in
                       ('cuda_profiler_start', 'cuda_profiler_stop', 'device_synchronize'))):
            raise AssertionError('launch observation window, markers or synchronization differs')
    if (summary["status"] != wanted_status or summary["action"] != action
            or summary["contract"] != reference["contract"]
            or summary["steps"] != steps or summary["contract"]["context_tokens"] != context
            or summary["contract"]["layers"] != layers
            or summary["jit_entries_before"] != summary["jit_entries_after"]
            or summary["jit_entries_after"] != jit_entries
            or not summary.get("resident_request")
            or summary.get("resident_reset", {}).get("status") != "PASS"
            or summary["diagnostics"] or (summary["memory"] is not None and not (expansion_measurement and action == 'memory'))
            or summary.get('request_trace') is not None
            or (launch_observation is None and observation is not None)):
        raise AssertionError(f"contract, trajectory, JIT or reset gate failed: {variant}/{mode}")
    reset = summary["resident_reset"]
    if reset["tracked_objects"] < 1 or reset["dead_objects"] != reset["tracked_objects"]:
        raise AssertionError("request state was not fully reclaimed")
    reset_total = summary["request_wall_us"] + summary["resident_reset_host_us"] + reset["cleanup_wall_us"]
    if not math.isclose(summary["request_plus_reset_wall_us"], reset_total, rel_tol=0, abs_tol=1e-6):
        raise AssertionError("request plus reset accounting differs")
    for key in ("cache_state", "cache_handoff", "selector_posts"):
        if summary[key] != reference[key]:
            raise AssertionError(f"frozen {key} differs")
    if summary["generation_checks"] or any(row["checks"] for row in summary["results"]):
        raise AssertionError("numeric oracle entered ordinary or diagnostic execution")
    phases = summary["timing"]
    scalars = [summary[k] for k in ("request_wall_us", "request_plus_reset_wall_us",
               "resident_reset_host_us", "model_tokenizer_setup_us")] + [reset["cleanup_wall_us"]]
    scalars += [phases[name][kind] for name in ("setup", "prefill", "decode", "finish")
                for kind in ("wall_us", "event_us")]
    if any(not math.isfinite(x) or x < 0 for x in scalars):
        raise AssertionError("nonfinite or negative measured time")
    if summary["request_wall_us"] + 1 < sum(phases[x]["wall_us"] for x in ("setup", "prefill", "decode", "finish")):
        raise AssertionError("request does not include all phases")
    for r in summary["results"]:
        t = r["terminal"][summary["contract"]["path"]]
        if (r["completed_calls"] != steps or t["phase"] != "closed" or t["call"] != steps
                or t["post_version"] != 2 * steps + 1 or t["accounting"]["registered_future_input_views"]
                or t["accounting"]["decision_tape_bytes"]):
            raise AssertionError("incomplete lifecycle or future input replay appeared")
    if len(summary["adapters"]) != len(layers) or any(
            a["backend_calls"] != steps or a["native_prefill"] != 1 or a["native_decode"] != 0
            or a["readers"] != 1 or a["qkv_exact"] or a["projection_exact"] for a in summary["adapters"]):
        raise AssertionError("backend ownership/reader or oracle gate failed")
    if len(summary["frontends"]) != (0 if variant == "full" else len(layers)):
        raise AssertionError("selection frontend count differs")
    for front in summary["frontends"]:
        if (front["validation_oracle"] or front["score_exact_checks"] or front["window_exact_checks"]
                or front["future_score_table_bytes"] or front["post_call"] != steps or front["cursor"] != steps % 128):
            raise AssertionError("selection lifecycle or oracle gate failed")
        if variant == 'fixed_graph':
            from tools.run_kvzap_single_path import check_fixed_graph_report
            check_fixed_graph_report(front, 257)
        if variant in ("fixed", "pre_serial", "pre_aux", *POST_BRANCH_VARIANTS) and (
                front["decode_posts"] != steps or front["fused_maturity_launches"] != steps):
            raise AssertionError("fixed selection count differs")
        if variant in ("pre_serial", "pre_aux", *POST_BRANCH_VARIANTS) and (
                front.get("score_execution") != variant or front.get("score_launches") != 257
                or front.get("score_joins") != 257 or front.get("pending_score") is not False
                or front.get("score_branch_closed") is not True):
            raise AssertionError("score branch did not complete its request")
        if variant in POST_BRANCH_VARIANTS:
            deferred = variant != "post_aux_join"
            if (front.get("hidden_input_bytes") != 8192 or front.get("hidden_input_copies") != 257
                    or front.get("score_branch_drained") is not True
                    or front.get("shared_score_stream") is not True
                    or front.get("validation_ready_waits") != 0
                    or front.get("post_joins") != (0 if deferred else 257)
                    or front.get("consumer_joins") != (256 if deferred else 0)
                    or front.get("terminal_joins") != (1 if deferred else 0)
                    or front.get("last_consumer_call") != 257 or front.get("joined_call") != 257
                    or front.get("functional_event_records") != 514
                    or front.get("functional_stream_waits") != 514):
                raise AssertionError("post auxiliary bounded input or consumer/terminal handoff gate failed")
        if variant in HOST_SUBMIT_VARIANTS[3:] or (host_submit and variant == 'post_aux_deferred'):
            after_ffn = variant in {'post_aux_after_ffn', 'post_aux_after_ffn_graph'}
            graph = variant in {'post_aux_graph', 'post_aux_after_ffn_graph'}
            if (front.get('post_prepare_calls') != 257
                    or front.get('decoder_submit_calls') != (257 if after_ffn else 0)
                    or front.get('deferred_submit_calls') != (257 if after_ffn else 0)
                    or 'prepared_call' not in front or front['prepared_call'] is not None
                    or front.get('frontend_graph_replays') != (257 if graph else 0)
                    or front.get('frontend_graph_builds') != (1 if graph else 0)
                    or front.get('frontend_graph_warmups') != (3 if graph else 0)
                    or front.get('frontend_graph_setup_in_request') is not True):
                raise AssertionError('Host-submit preparation, decoder publication or MLP Graph gate failed')
            setup_us = front.get('frontend_graph_setup_wall_us')
            if (not isinstance(setup_us, (int, float)) or not math.isfinite(setup_us)
                    or setup_us < 0 or (not graph and setup_us != 0)):
                raise AssertionError('MLP Graph setup cost is missing, invalid or assigned to a non-Graph path')
    outer = summary["outer_diagnostics"]
    if mode == "O":
        if outer is not None or summary.get("score_diagnostics") is not None:
            raise AssertionError("ordinary request contains diagnostic observation")
    else:
        expected = {str(x) for x in (0, 17, 35)} if mode == "H" and variant != "full" else set()
        if (outer is None or set(outer["frontend_host_us"]) != expected
                or outer["mode"] != ("outer_host_and_continuous_decode_v1" if mode == "H" else "decode_boundary_only_v1")
                or outer["frontend_clock_reads_per_call"] != (2 if mode == "H" else 0)
                or any(outer[x] != 2 for x in ("decode_boundary_event_objects", "decode_boundary_records",
                                              "event_materialization_records_before_request"))
                or any(len(x) != 258 for x in outer["frontend_host_us"].values())
                or outer["decode_span"]["first_call"] != 2 or outer["decode_span"]["last_call"] != 257
                or outer["decode_span"]["forwards"] != 256
                or outer["added_gpu_synchronizations"] != 0 or outer["frontend_cuda_events"] != 0):
            raise AssertionError("O/E/H observation boundary differs")
        span = outer["decode_span"]["event_us"]
        if not math.isfinite(span) or not (0 < span <= phases["decode"]["event_us"]):
            raise AssertionError("invalid continuous Decode span")
        if any(not math.isfinite(x) or x < 0 for row in outer["frontend_host_us"].values() for x in row):
            raise AssertionError("nonfinite or negative Host observation")


def analyze(task_root, evidence_root):
    references, frozen_jit_entries = _compact_references(evidence_root)
    checks = _read(task_root / "reset_check/sequence_summary.json")
    if checks["status"] != "PASS" or len(checks["rows"]) != 12:
        raise AssertionError("missing twelve-request reset correctness gate")
    for row, expected in zip(checks["rows"], reset_check_schedule()):
        if (row["role"], row["variant"], row["mode"]) != expected:
            raise AssertionError("reset-check sequence changed")
        _validate_sample(_read(Path(row["summary"])), row["variant"], row["mode"],
                         references[row["variant"]], action="check", jit_entries=frozen_jit_entries[row["variant"]])
    blocks, bills = [], []
    for block in range(6):
        record = _read(task_root / f"block_{block}/sequence_summary.json")
        if (record["status"] != "PASS" or record["formal_requests"] != 12
                or record["warmup_requests"] != 3 or len(record["rows"]) != 15):
            raise AssertionError(f"incomplete fixed block {block}")
        samples = {(v, m): [] for v in VARIANTS for m in ("O", "E", "H")}
        warmup_request_us = 0
        for row, expected in zip(record["rows"], block_schedule(block)):
            if (row["role"], row["variant"], row["mode"]) != expected:
                raise AssertionError("predeclared order changed")
            s = _read(Path(row["summary"]))
            _validate_sample(s, row["variant"], row["mode"], references[row["variant"]], action="bench",
                             jit_entries=frozen_jit_entries[row["variant"]])
            if s["resident_model_reused"] != (row["index"] > 0):
                raise AssertionError("model reuse or model-load accounting differs")
            if row["index"] > 0 and s["model_tokenizer_setup_us"] != 0:
                raise AssertionError("model loaded more than once per block")
            if row["role"] == "formal":
                samples[row["variant"], row["mode"]].append(s)
            else:
                warmup_request_us += s["request_wall_us"]
        if any(len(samples[v, m]) != (2 if m == "O" else 1) for v, m in samples):
            raise AssertionError("sample counts differ from fixed O/E/H contract")
        blocks.append(samples)
        bills.append(dict(block=block, model_load_ms=record["model_setup_us"]/1000,
                          measurement_evidence_prepare_ms=record["measurement_evidence_prepare_us"]/1000,
                          warmup_request_ms=warmup_request_us/1000,
                          inter_request_gc_ms=record["cleanup_gc_us"]/1000,
                          sequence_wall_ms=record["sequence_wall_us"]/1000))

    metrics = {}
    for metric in ("decode", "request", "request_plus_reset"):
        def value(sample):
            if metric == "decode":
                return sample["timing"]["decode"]["wall_us"]/1000
            return sample[f"{metric}_wall_us"]/1000
        means = [{key: statistics.mean(value(s) for s in rows) for key, rows in b.items()} for b in blocks]
        ordinary = {}
        for label, a, b in (("new_minus_old", "fixed", "generic"),
                            ("new_minus_full", "fixed", "full"),
                            ("old_minus_full", "generic", "full")):
            ordinary[label] = paired_stats([m[a, "O"]-m[b, "O"] for m in means])
        effects = {v: {f"{a}_minus_{b}": paired_stats([m[v, a]-m[v, b] for m in means])
                       for a, b in (("E", "O"), ("H", "E"), ("H", "O"))} for v in VARIANTS}
        interaction = paired_stats([(m["fixed", "H"]-m["generic", "H"])
                                    -(m["fixed", "O"]-m["generic", "O"]) for m in means])
        aa = {v: paired_stats([value(b[v, "O"][1])-value(b[v, "O"][0]) for b in blocks]) for v in VARIANTS}
        metrics[metric] = dict(ordinary=ordinary, observation_mode_effects=effects,
            change_in_new_minus_old_under_H=interaction, ordinary_repeat_second_minus_first=aa,
            block_means_ms=[{f"{v}_{mode}": val for (v, mode), val in m.items()} for m in means])

    resource_file = task_root / "run/resource_gate.json"
    resource_gate = _read(resource_file) if resource_file.exists() else dict(status="MISSING")
    eligible = resource_gate.get("status") == "PASS" and all(
        metrics[m]["ordinary"]["new_minus_old"]["ci95_ms"][1] < 0
        and metrics[m]["ordinary"]["new_minus_old"]["faster_blocks"] >= 5
        for m in ("decode", "request", "request_plus_reset"))
    report = dict(schema="kvzap-paired-analysis-1", status="PASS", formal_requests=72, warmup_requests=18,
        correctness_requests=12, blocks=6, metrics=metrics, separate_process_and_warmup_bills=bills,
        resource_gate=resource_gate, eligible_original_confirmation=eligible,
        confirmation_rule="Predeclared: ordinary complete Decode, request and request-plus-reset new-minus-old "
                          "95% paired t upper bounds below zero, at least 5/6 blocks faster for each, "
                          "and all correctness/reset/JIT/accounting/resource gates pass. "
                          "Only then run the existing independent-process 18-request ordinary confirmation.",
        scope="Inference is conditional on model-resident fresh requests. It does not replace "
              "frozen independent-process results. No token-level pseudo-replication, no outlier deletion, "
              "no extra blocks after examining results. Missing significance is not proof of no effect. "
              "O/E/H effects are execution perturbations, not subtractable timer costs.")
    _write_new(task_root / "paired_analysis.json", report)
    return report


def host_submit_contrasts(block_means):
    """Paired cost contrasts for after-FFN submission crossed with an MLP Graph."""
    base, after, graph, both = HOST_SUBMIT_VARIANTS[2:]
    values = {
        'after_ffn_without_graph': [m[after]-m[base] for m in block_means],
        'after_ffn_with_graph': [m[both]-m[graph] for m in block_means],
        'graph_at_post': [m[graph]-m[base] for m in block_means],
        'graph_after_ffn': [m[both]-m[after] for m in block_means],
        'after_ffn_x_graph_interaction': [m[both]-m[after]-m[graph]+m[base] for m in block_means],
    }
    return {name: paired_stats(differences) for name, differences in values.items()}


def analyze_score(task_root, evidence_root, *, post_aux=False, host_submit=False):
    """Ordinary six-block evidence; no automated follow-up or diagnostic pooling."""
    if post_aux and host_submit:
        raise ValueError('choose one score comparison')
    variants = HOST_SUBMIT_VARIANTS if host_submit else POST_AUX_VARIANTS if post_aux else SCORE_VARIANTS
    references, entries = _compact_references(evidence_root, variants)
    blocks, bills = [], []
    for block in (None, *range(6)):
        folder = "reset_check" if block is None else f"block_{block}"
        record = _read(task_root / folder / "sequence_summary.json")
        schedule = host_submit_schedule(block) if host_submit else score_schedule(block, post_aux=post_aux)
        if record["status"] != "PASS" or len(record["rows"]) != len(schedule):
            raise AssertionError(f"incomplete score sequence: {folder}")
        samples = {v: [] for v in variants}
        warmup_us = 0.
        for row, expected in zip(record["rows"], schedule):
            if (row["role"], row["variant"], row["mode"]) != expected:
                raise AssertionError("predeclared score order changed")
            s = _read(Path(row["summary"]))
            v = row["variant"]
            _validate_sample(s, v, "O", references[v], action="check" if block is None else "bench",
                             jit_entries=entries[v], host_submit=host_submit)
            if s["resident_model_reused"] != (row["index"] > 0) or (
                    row["index"] > 0 and s["model_tokenizer_setup_us"] != 0):
                raise AssertionError("resident model reuse or loading changed")
            if row["role"] == "formal":
                samples[v].append(s)
            elif row["role"] == "warmup":
                warmup_us += s["request_wall_us"]
        if block is None:
            continue
        if any(len(rows) != 2 for rows in samples.values()):
            raise AssertionError("each score path requires two ordinary requests per block")
        blocks.append(samples)
        bills.append(dict(block=block, model_load_ms=record["model_setup_us"]/1000,
            measurement_evidence_prepare_ms=record["measurement_evidence_prepare_us"]/1000,
            warmup_request_ms=warmup_us/1000, inter_request_gc_ms=record["cleanup_gc_us"]/1000,
            sequence_wall_ms=record["sequence_wall_us"]/1000))
    metrics = {}
    metric_names = (("decode", "decode_finish", "request", "request_plus_reset") if host_submit else
                    ("decode", "decode_event", "decode_finish", "request", "request_plus_reset") if post_aux else
                    ("decode", "decode_event", "request", "request_plus_reset"))
    for metric in metric_names:
        def value(sample):
            if metric == "decode_finish":
                return sum(sample["timing"][name]["wall_us"] for name in ("decode", "finish"))/1000
            if metric.startswith("decode"):
                return sample["timing"]["decode"]["event_us" if metric.endswith("event") else "wall_us"]/1000
            return sample[f"{metric}_wall_us"]/1000
        means = [{v: statistics.mean(value(s) for s in rows) for v, rows in b.items()} for b in blocks]
        if host_submit:
            pairs = [(a, b) for a in variants[2:] for b in ('fixed', 'full')]
            pairs += [(a, 'post_aux_deferred') for a in variants[3:]] + [('fixed', 'full')]
        else:
            immediate, deferred = variants[2:]
            pairs = ((immediate, "fixed"), (deferred, "fixed"), (deferred, immediate),
                     ("fixed", "full"), (immediate, "full"), (deferred, "full"))
        comparisons = {f"{a}_minus_{b}": paired_stats([m[a]-m[b] for m in means]) for a, b in pairs}
        metrics[metric] = dict(block_means_ms=means, comparisons=comparisons,
            ordinary_repeat_second_minus_first={v: paired_stats([
                value(b[v][1])-value(b[v][0]) for b in blocks]) for v in variants})
        if host_submit:
            metrics[metric]['factorial_contrasts'] = host_submit_contrasts(means)
    resource = _read(task_root / "run/resource_gate.json")
    if resource["status"] != "PASS":
        raise AssertionError("resource gate failed")
    schema = ('kvzap-host-submit-paired-analysis-1' if host_submit else
              'kvzap-post-aux-paired-analysis-1' if post_aux else 'kvzap-score-paired-analysis-1')
    report = dict(status="PASS", schema=schema, blocks=6,
        correctness_requests=2*len(variants), formal_requests=12*len(variants),
        warmup_requests=6*len(variants), metrics=metrics,
        separate_process_and_warmup_bills=bills, resource_gate=resource,
        scope="Resident model, fresh request state and Graph; initialization and first Graph included. "
              "Decode event spans include submission gaps, not pure kernel time. Diagnostics and isolated "
              "memory runs remain separate. No outlier deletion, added blocks or automatic follow-up."
              + (" Post auxiliary final work is drained in Finish; judge Decode plus Finish and the full request, "
                 "not a reduction in Decode alone." if post_aux or host_submit else ""))
    if host_submit:
        report.update(variants=list(variants),
            factorial_scope='Base=post_aux_deferred; after-FFN submission and MLP Graph form a 2x2 comparison. '
                'Graph preparation remains inside each request. Contrasts are costs: negative is faster. '
                'Interaction=(both-after_ffn)-(graph-base); negative indicates a larger combined cost reduction '
                'than the sum of the two individual reductions. These are paired six-block contrasts, not '
                'token-level replication or pure module-cost attribution.')
    _write_new(task_root / "paired_analysis.json", report)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("check", "block", "analyze", "request-trace"))
    p.add_argument("--block", type=int, choices=range(6))
    p.add_argument("--task-root", type=Path, required=True)
    p.add_argument("--evidence-root", type=Path, required=True)
    p.add_argument("--score-comparison", action="store_true",
                   help="Six ordinary Full/fixed/pre_serial/pre_aux blocks, without O/E/H crossover")
    p.add_argument("--post-aux-comparison", action="store_true",
                   help="Six ordinary Full/fixed/post_aux_join/post_aux_deferred blocks, with terminal drain charged")
    p.add_argument("--host-submit-comparison", action="store_true",
                   help="Six ordinary six-path blocks crossing after-FFN submission with an MLP Graph")
    args, remaining = p.parse_known_args()
    if sum((args.score_comparison, args.post_aux_comparison, args.host_submit_comparison)) > 1:
        p.error('choose only one comparison flag')
    if args.mode == "analyze":
        if remaining or args.block is not None:
            p.error("analyze accepts only task/evidence roots")
        if args.score_comparison or args.post_aux_comparison or args.host_submit_comparison:
            report = analyze_score(args.task_root, args.evidence_root, post_aux=args.post_aux_comparison,
                                   host_submit=args.host_submit_comparison)
            print(json.dumps(dict(status=report["status"], automatic_followup=False)), flush=True)
            return
        report = analyze(args.task_root, args.evidence_root)
        print(json.dumps(dict(status=report["status"], eligible_original_confirmation=
                              report["eligible_original_confirmation"])), flush=True)
        return
    if (args.mode == "block") != (args.block is not None):
        p.error("block requires --block; check does not accept it")
    from tools.run_kvzap_single_path import build_parser
    base = build_parser().parse_args(["check" if args.mode == "check" else "bench",
        "--path", "full", "--output", str(args.task_root / "unused"), *remaining])
    if args.mode == 'request-trace':
        if args.score_comparison or args.post_aux_comparison or args.host_submit_comparison:
            p.error('request-trace observes only Full/fixed post; omit score comparison flags')
        if base.layers != [0, 17, 35] or base.selected_cache != 'backend':
            p.error('request-trace requires layers 0/17/35 and backend cache ownership')
        run_request_trace_comparison(base, task_root=args.task_root, evidence_root=args.evidence_root)
        return
    if base.steps != 257 or base.context_tokens != 4096 or base.layers != [0, 17, 35] or base.selected_cache != "backend":
        p.error("this bounded comparison requires 4K/257 steps, layers 0/17/35, backend cache ownership")
    run_sequence(base, task_root=args.task_root, evidence_root=args.evidence_root, block=args.block,
                 score_comparison=args.score_comparison, post_aux_comparison=args.post_aux_comparison,
                 host_submit_comparison=args.host_submit_comparison)


if __name__ == "__main__":
    main()
