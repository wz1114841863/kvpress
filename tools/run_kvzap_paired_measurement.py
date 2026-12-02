#!/usr/bin/env python3
"""Bounded paired measurements; no KV execution implementation lives here.

O keeps ordinary phase timing, E adds only the continuous Decode boundary
events, and H adds the existing complete-hook Host observation. A block shares
model weights while every request creates its own predictor, cache and Graph.
The optional score comparison uses four paths and ordinary-only symmetric
blocks; its stream diagnostics and independent memory runs are separate.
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


def score_schedule(block=None):
    """Four paths, ordinary only; symmetric pairs have the same mean position."""
    if block is None:
        return [("check", v, "O") for v in (*SCORE_VARIANTS, *reversed(SCORE_VARIANTS))]
    if block not in range(6):
        raise ValueError("exactly six score-comparison blocks")
    sparse = SCORE_ORDERS[block]
    order = ("full", *sparse, *reversed(sparse), "full")
    return ([("warmup", v, "O") for v in ("full", *sparse)]
            + [("formal", v, "O") for v in order])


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
            or base.score_diagnostics or base.score_execution != 'post'):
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


def run_sequence(base_args, *, task_root, evidence_root, block=None, score_comparison=False):
    from tools.run_kvzap_single_path import run

    if getattr(base_args, 'request_trace', False):
        raise ValueError('resident O/E/H blocks cannot contain request Trace; use request-trace mode')
    sequence_start = time.perf_counter_ns()
    is_check = block is None
    schedule = (score_schedule(block) if score_comparison else
                reset_check_schedule() if is_check else block_schedule(block))
    output = task_root / ("reset_check" if is_check else f"block_{block}")
    output.mkdir(parents=True, exist_ok=False)
    prepare_start = time.perf_counter_ns()
    references, frozen_jit_entries = _compact_references(
        evidence_root, SCORE_VARIANTS if score_comparison else VARIANTS)
    evidence_prepare_us = (time.perf_counter_ns()-prepare_start)/1000
    metadata = dict(schema="kvzap-paired-sequence-1", block=block,
        evidence_root=str(evidence_root.resolve()), task_root=str(task_root.resolve()),
        measurement_evidence_prepare_us=evidence_prepare_us,
        scope="One resident model; fresh request state, predictor and Graph each time. "
              "Warmups, model load and inter-request cleanup are separately retained; "
              "formal request wall still includes setup, Prefill, all Decode and finish.",
        schedule=[dict(role=r, variant=v, mode=m) for r, v, m in schedule])
    _write_new(output / "schedule.json", metadata)
    resident, rows = {}, []
    for index, (role, variant, mode) in enumerate(schedule):
        if (task_root / "run/resource_conflict").exists():
            raise RuntimeError("resource monitor detected competing GPU work; stop without replacement")
        args = copy.copy(base_args)
        args.action = "check" if is_check else "bench"
        args.path = "full" if variant == "full" else "sparse"
        args.selection_dispatch = "fixed" if variant in {"fixed", "pre_serial", "pre_aux"} else "generic"
        if score_comparison:
            args.score_execution = variant if variant in {"pre_serial", "pre_aux"} else "post"
            args.score_diagnostics = False
            args.selection_reference = None
        args.outer_diagnostics, args.boundary_diagnostics = mode == "H", mode == "E"
        args.proof = evidence_root / f"{variant}_validate" / "summary.json"
        args.jit_proof = None if is_check else evidence_root / f"{variant}_first_jit" / "summary.json"
        args.output = output / f"{index:02d}_{role}_{variant}_{mode}"
        cache = task_root / f"triton_{variant}"
        if not cache.is_dir():
            raise ValueError(f"missing privately copied frozen cache: {cache}")
        os.environ["TRITON_CACHE_DIR"] = str(cache.resolve())
        print(json.dumps(dict(stage="begin", index=index, role=role, variant=variant, mode=mode)), flush=True)
        summary = run(args, resident=resident)
        if (task_root / "run/resource_conflict").exists():
            raise RuntimeError("resource conflict during request; do not accept or replace this sample")
        if (summary.get("status") != "PASS" or not summary.get("resident_request")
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
        _validate_sample(summary, variant, mode, references[variant], action=args.action,
                         jit_entries=frozen_jit_entries[variant])
        if summary["resident_model_reused"] != (index > 0):
            raise AssertionError("model reuse differs from the request sequence")
        if index > 0 and summary["model_tokenizer_setup_us"] != 0:
            raise AssertionError("model was loaded again inside a resident block")
        (args.output / "summary.json").write_text(json.dumps(summary, indent=2)+"\n")
        row = dict(index=index, role=role, variant=variant, mode=mode,
                   summary=str(args.output / "summary.json"),
                   cleanup_gc_us=cleanup_us, collected_objects=collected,
                   model_setup_us=summary["model_tokenizer_setup_us"])
        rows.append(row)
        _write_new(args.output / "measurement_cleanup.json", row)
        del summary
        print(json.dumps(dict(stage="pass", **row)), flush=True)
    report = dict(**metadata, status="PASS", rows=rows,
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


def _compact_references(evidence_root, variants=VARIANTS):
    """Retain only gate inputs, never full numerical proof trees in a GPU run."""
    references, entries = {}, {}
    for variant in variants:
        proof = _read(evidence_root / f"{variant}_validate/summary.json")
        references[variant] = {key: proof[key] for key in
                              ("contract", "token_ids", "cache_state", "cache_handoff", "selector_posts")}
        del proof
        jit = _read(evidence_root / f"{variant}_first_jit/summary.json")
        if jit["status"] != "PASS" or jit["contract"] != references[variant]["contract"]:
            raise AssertionError("frozen JIT evidence differs")
        entries[variant] = jit["jit_entries_after"]
        del jit
    return references, entries


def _validate_sample(summary, variant, mode, reference, *, action, jit_entries):
    if (summary["status"] != "PASS" or summary["action"] != action
            or summary["contract"] != reference["contract"]
            or summary["token_ids"] != reference["token_ids"]
            or summary["steps"] != 257 or summary["contract"]["context_tokens"] != 4096
            or summary["contract"]["layers"] != [0, 17, 35]
            or summary["jit_entries_before"] != summary["jit_entries_after"]
            or summary["jit_entries_after"] != jit_entries
            or not summary.get("resident_request")
            or summary.get("resident_reset", {}).get("status") != "PASS"
            or summary["diagnostics"] or summary["memory"] is not None
            or summary.get('request_trace') is not None):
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
        if (r["completed_calls"] != 257 or t["phase"] != "closed" or t["call"] != 257
                or t["post_version"] != 515 or t["accounting"]["registered_future_input_views"]
                or t["accounting"]["decision_tape_bytes"]):
            raise AssertionError("incomplete lifecycle or future input replay appeared")
    if len(summary["adapters"]) != 3 or any(
            a["backend_calls"] != 257 or a["native_prefill"] != 1 or a["native_decode"] != 0
            or a["readers"] != 1 or a["qkv_exact"] or a["projection_exact"] for a in summary["adapters"]):
        raise AssertionError("backend ownership/reader or oracle gate failed")
    if len(summary["frontends"]) != (0 if variant == "full" else 3):
        raise AssertionError("selection frontend count differs")
    for front in summary["frontends"]:
        if (front["validation_oracle"] or front["score_exact_checks"] or front["window_exact_checks"]
                or front["future_score_table_bytes"] or front["post_call"] != 257 or front["cursor"] != 1):
            raise AssertionError("selection lifecycle or oracle gate failed")
        if variant in {"fixed", "pre_serial", "pre_aux"} and (
                front["decode_posts"] != 257 or front["fused_maturity_launches"] != 257):
            raise AssertionError("fixed selection count differs")
        if variant in {"pre_serial", "pre_aux"} and (
                front.get("score_execution") != variant or front.get("score_launches") != 257
                or front.get("score_joins") != 257 or front.get("pending_score") is not False
                or front.get("score_branch_closed") is not True):
            raise AssertionError("score branch did not complete its request")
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


def analyze_score(task_root, evidence_root):
    """Ordinary six-block evidence; no automated follow-up or diagnostic pooling."""
    references, entries = _compact_references(evidence_root, SCORE_VARIANTS)
    blocks, bills = [], []
    for block in (None, *range(6)):
        folder = "reset_check" if block is None else f"block_{block}"
        record = _read(task_root / folder / "sequence_summary.json")
        schedule = score_schedule(block)
        if record["status"] != "PASS" or len(record["rows"]) != len(schedule):
            raise AssertionError(f"incomplete score sequence: {folder}")
        samples = {v: [] for v in SCORE_VARIANTS}
        warmup_us = 0.
        for row, expected in zip(record["rows"], schedule):
            if (row["role"], row["variant"], row["mode"]) != expected:
                raise AssertionError("predeclared score order changed")
            s = _read(Path(row["summary"]))
            v = row["variant"]
            _validate_sample(s, v, "O", references[v], action="check" if block is None else "bench",
                             jit_entries=entries[v])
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
    for metric in ("decode", "decode_event", "request", "request_plus_reset"):
        def value(sample):
            if metric.startswith("decode"):
                return sample["timing"]["decode"]["event_us" if metric.endswith("event") else "wall_us"]/1000
            return sample[f"{metric}_wall_us"]/1000
        means = [{v: statistics.mean(value(s) for s in rows) for v, rows in b.items()} for b in blocks]
        comparisons = {f"{a}_minus_{b}": paired_stats([m[a]-m[b] for m in means]) for a, b in (
            ("pre_serial", "fixed"), ("pre_aux", "fixed"), ("pre_aux", "pre_serial"),
            ("fixed", "full"), ("pre_serial", "full"), ("pre_aux", "full"))}
        metrics[metric] = dict(block_means_ms=means, comparisons=comparisons,
            ordinary_repeat_second_minus_first={v: paired_stats([
                value(b[v][1])-value(b[v][0]) for b in blocks]) for v in SCORE_VARIANTS})
    resource = _read(task_root / "run/resource_gate.json")
    if resource["status"] != "PASS":
        raise AssertionError("resource gate failed")
    report = dict(status="PASS", schema="kvzap-score-paired-analysis-1", blocks=6,
        correctness_requests=8, formal_requests=48, warmup_requests=24, metrics=metrics,
        separate_process_and_warmup_bills=bills, resource_gate=resource,
        scope="Resident model, fresh request state and Graph; initialization and first Graph included. "
              "Decode event spans include submission gaps, not pure kernel time. Diagnostics and isolated "
              "memory runs remain separate. No outlier deletion, added blocks or automatic follow-up.")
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
    args, remaining = p.parse_known_args()
    if args.mode == "analyze":
        if remaining or args.block is not None:
            p.error("analyze accepts only task/evidence roots")
        if args.score_comparison:
            report = analyze_score(args.task_root, args.evidence_root)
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
        if args.score_comparison:
            p.error('request-trace observes only Full/fixed post; omit --score-comparison')
        if base.layers != [0, 17, 35] or base.selected_cache != 'backend':
            p.error('request-trace requires layers 0/17/35 and backend cache ownership')
        run_request_trace_comparison(base, task_root=args.task_root, evidence_root=args.evidence_root)
        return
    if base.steps != 257 or base.context_tokens != 4096 or base.layers != [0, 17, 35] or base.selected_cache != "backend":
        p.error("this bounded comparison requires 4K/257 steps, layers 0/17/35, backend cache ownership")
    run_sequence(base, task_root=args.task_root, evidence_root=args.evidence_root, block=args.block,
                 score_comparison=args.score_comparison)


if __name__ == "__main__":
    main()
