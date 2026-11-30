#!/usr/bin/env python3
"""Diagnose frozen B versus the same hooked operations; do not optimize GPU.

Host scopes have no per-stage CUDA events or added fences. Full-trajectory
checkpoints retain B's protocol; separate complete traces identify actual
device activities and runtime API waits, which cannot be added to Host spans.
"""

from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from pathlib import Path
import sys
import time

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_kvzap_incremental_reference as base
from tools.run_kvzap_persistent_baseline import StageRecorder, profile_stage_totals


PATHS = ("full", "batch_paged")
CPU_STAGES = {"cpu_task_compile", "cpu_update_validate", "cpu_update_commit",
              "cpu_consumer_prepare", "cpu_consumer_output", "cpu_post_commit", "cpu_local_validate"}
API_STAGES = {"initialization", "source_append", "keep_upload", "index_plan", "tail_gather",
              "tail_form", "valid_plan", "valid_rows_sync", "destination_plan",
              "tail_writeback", "gpu_state_commit", "consumer_query_layout", "attention",
              "local_stage_drop", "local_write_append", "local_commit_counts"}


def frozen_modules(modules, code):
    result = dict(modules)
    for name in ("paged", "attention"):
        path = code / "kvpress/research" / f"sparse_kv_{name}.py"
        spec = importlib.util.spec_from_file_location(f"kvzap_frozen_b_{name}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        result[name] = module
    return result


def initialize(layer, path, modules):
    if path == "full":
        return base.initialize_candidate(layer, path, modules)
    first = layer["initial"]
    factory = (modules["paged"].NativeLocalPagedKV if path == "local_paged" else
               modules["paged"].NativeBatchPagedKV)
    state = factory.create(
        first["keys"], first["values"], first["selected"], first["protected"],
        max_append=layer["max_append"])
    return {"path": path, "state": state, "copy_bytes": state.total_copy_bytes,
            "consumer": "capacity_kvcache", "post_version": first["post_version"],
            "post_selected_cpu": first["selected"]}


def run_hooked(layer, path, n, modules, measure, checkpoint=None, observe=None):
    runtime = measure("initialization", lambda: initialize(layer, path, modules))
    if checkpoint:
        checkpoint(0)
    output = None
    for call, step in enumerate(layer["steps"][:n], 1):
        measure.step = call
        output = None
        state = runtime["state"]
        if path == "full":
            measure("source_append", lambda: state.append(
                step["new_keys"], step["new_values"], step["new_positions"]))
        else:
            task = measure("cpu_task_compile", lambda: base.compile_native_batch_task(runtime, step))
            state.update_native(task["keep_cpu"], step["new_keys"], step["new_values"],
                task["new_position"], call_index=task["call_index"],
                mature_position=task["mature_position"], measure=measure)
            runtime["last_task"] = task
        output = modules["attention"].flash_capacity_cache_attention(
            step["query"], state.keys, state.values, state.lengths_cuda, step["scale"],
            block_table=None if path == "full" else state.block_table, measure=measure)

        def commit():
            runtime["post_version"] = step["post_version"]
            runtime["post_selected_cpu"] = step["post_selected_cpu"]

        measure("cpu_post_commit", commit)
        if observe:
            observe(runtime, step, output, None)
        if checkpoint:
            checkpoint(call)
    return {"runtime": runtime, "output": output}


def host_recorder():
    # Reuse the recorder but deliberately record only Host spans. A complete
    # separate profiler trace supplies real device activity instead of treating
    # per-stage CUDA intervals containing dispatch gaps as device busy time.
    return StageRecorder(0, cpu_stages=CPU_STAGES | API_STAGES, gpu_stages=set())


def validate_hooks(evidence, layer, modules, frozen, prior, *, paths=PATHS):
    equivalence = []

    def run(prepared, path, n, loaded, checkpoint=None, observe=None):
        plain = initialize(prepared, path, frozen)

        def check(runtime, step, actual, unused):
            expected = base.batch_candidate_step(plain, step, frozen)
            left, right = runtime["state"], plain["state"]
            if (not torch.equal(actual, expected) or base.batch_accounting(runtime) != base.batch_accounting(plain)):
                raise AssertionError("hook changed frozen B output or accounting")
            if not all(torch.equal(a, b) for a, b in zip(left.materialize(), right.materialize())):
                raise AssertionError("hook changed frozen B live K/V")
            if path in {"batch_paged", "local_paged"} and not torch.equal(left.position_pool, right.position_pool):
                raise AssertionError("hook changed original-position sidecar")
            equivalence.append({"path": path, "call": step["call_index"], "frozen_b_exact": True})
            if observe:
                observe(runtime, step, actual, unused)

        return run_hooked(prepared, path, n, loaded, host_recorder(), checkpoint, check)

    checked = base.validate_isolated_layer(evidence, layer, modules, paths=paths,
                                           runner=run, cold_witness=True)
    for path in paths:
        if checked["paths"][path]["accounting"] != prior["paths"][path]["accounting"]:
            raise AssertionError("hooked lifecycle differs from frozen B proof")
    return {**checked, "frozen_b_equivalence": equivalence}


def trial(layer, path, instrumented, modules, frozen, prefixes, *, runner=None):
    recorder = host_recorder() if instrumented else None
    events = [torch.cuda.Event(enable_timing=True) for _ in range(len(prefixes) + 2)]
    for event in events:
        event.record()
    torch.cuda.synchronize()
    gc.collect()
    torch.cuda.empty_cache()
    events[0].record()
    utc = time.time_ns()
    before = time.perf_counter_ns()
    checkpoints = []

    def checkpoint(number):
        if number != 0 and number not in prefixes:
            return
        event = events[1 if number == 0 else prefixes.index(number) + 2]
        event.record()
        sync_start = time.perf_counter_ns()
        event.synchronize()
        synced = time.perf_counter_ns()
        checkpoints.append({"call": number, "wall_us": (synced - before) / 1000,
                            "cuda_interval_us": events[0].elapsed_time(event) * 1000,
                            "sync_wait_host_us": (synced - sync_start) / 1000})

    if instrumented:
        result = run_hooked(layer, path, len(layer["steps"]), modules, recorder, checkpoint)
    else:
        run = base.run_batch_sequence if runner is None else runner
        result = run(layer, path, len(layer["steps"]), frozen, checkpoint)
    row = {"path": path, "mode": "instrumented" if instrumented else "control",
           "utc_start_ns": utc, "utc_end_ns": time.time_ns(), "checkpoints": checkpoints,
           "whole_wall_us": checkpoints[-1]["wall_us"],
           "whole_cuda_interval_us": checkpoints[-1]["cuda_interval_us"],
           "initialization_wall_us": checkpoints[0]["wall_us"],
           "checkpoint_sync_host_us": sum(c["sync_wait_host_us"] for c in checkpoints),
           "accounting": base.batch_accounting(result["runtime"])}
    if recorder:
        rows = recorder.resolve()
        totals = profile_stage_totals(rows)
        row.update(stage_rows=rows, stage_totals=totals,
                   steady_stage_totals=profile_stage_totals([x for x in rows if x["decode_call"] > 0]))
        row["pure_cpu_host_us"] = sum(x["host_wall_us"] for x in rows if x["stage"] in CPU_STAGES)
        row["loop_recording_residual_host_us"] = row["whole_wall_us"] - sum(
            x["host_wall_us"] for x in rows) - row["checkpoint_sync_host_us"]
        if row["loop_recording_residual_host_us"] < 0:
            raise AssertionError("Host scopes overlap or exceed complete measurement")
    del result
    return row


def device_trace(layer, path, modules, output):
    from tools.run_kvzap_persistent_baseline import profiler_trace_stage_activities

    def record(label, function):
        with torch.profiler.record_function(f"kvzap_batch::{record.step}::{label}"):
            return function()

    record.step = 0
    points = sorted({0, len(layer["steps"]), *(n for n in (4, 128, 130, 257) if n <= len(layer["steps"]))})
    events = {n: torch.cuda.Event(enable_timing=True) for n in points}
    for event in events.values():
        event.record()
    torch.cuda.synchronize()

    def checkpoint(number):
        if number in events:
            with torch.profiler.record_function(f"kvzap_batch::{number}::checkpoint_sync"):
                events[number].record()
                events[number].synchronize()

    gc.collect()
    torch.cuda.synchronize()
    torch.cuda.empty_cache()
    with torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU,
                                            torch.profiler.ProfilerActivity.CUDA],
                                record_shapes=False, profile_memory=False, with_stack=False) as profiler:
        result = run_hooked(layer, path, len(layer["steps"]), modules, record, checkpoint)
    profiler.export_chrome_trace(str(output))
    accounting = base.batch_accounting(result["runtime"])
    del result
    return {"trace": str(output), "decode_calls": len(layer["steps"]), "accounting": accounting,
            "checkpoints": points,
            **profiler_trace_stage_activities(json.loads(output.read_text()))}


def profile_layer(evidence, layer, modules, frozen, prior, output, trials, trace):
    correctness = validate_hooks(evidence, layer, modules, frozen, prior)
    variants = ("full/control", "full/instrumented", "batch_paged/control", "batch_paged/instrumented")
    for path in PATHS:
        for hooked in (False, True):
            result = (run_hooked(layer, path, len(layer["steps"]), modules, host_recorder()) if hooked else
                      base.run_batch_sequence(layer, path, len(layer["steps"]), frozen))
            del result
    torch.cuda.synchronize()
    prefixes = [n for n in (4, 128, 130, 257) if n <= len(layer["steps"])]
    if len(layer["steps"]) not in prefixes:
        prefixes.append(len(layer["steps"]))
    groups = []
    for index, order in enumerate(base.balanced_orders(variants, trials)):
        rows = []
        for variant in order:
            path, mode = variant.split("/")
            row = trial(layer, path, mode == "instrumented", modules, frozen, prefixes)
            if row["accounting"] != prior["paths"][path]["accounting"]:
                raise AssertionError("timed lifecycle changed frozen B accounting")
            rows.append(row)
        groups.append({"trial_index": index, "order": list(order), "samples": rows})
    summary = {}
    for variant in variants:
        path, mode = variant.split("/")
        rows = [next(r for r in g["samples"] if r["path"] == path and r["mode"] == mode) for g in groups]
        item = {key: base.summarize([r[key] for r in rows]) for key in
                ("whole_wall_us", "whole_cuda_interval_us", "initialization_wall_us", "checkpoint_sync_host_us")}
        if mode == "instrumented":
            item["pure_cpu_host_us"] = base.summarize([r["pure_cpu_host_us"] for r in rows])
            item["stages"] = {label: base.summarize([r["steady_stage_totals"].get(label, {}).get("host_wall_us", 0)
                                                     for r in rows]) for label in sorted(CPU_STAGES | API_STAGES - {"initialization"})}
        summary[variant] = item
    perturbation = {path: base.summarize([
        next(r["whole_wall_us"] for r in g["samples"] if r["path"] == path and r["mode"] == "instrumented") -
        next(r["whole_wall_us"] for r in g["samples"] if r["path"] == path and r["mode"] == "control")
        for g in groups]) for path in PATHS}
    result = {"layer": layer["layer"], "correctness": correctness, "summary": summary,
              "paired_trials": groups, "instrumented_minus_control_wall_us": perturbation}
    if trace:
        result["device_traces"] = {path: device_trace(layer, path, modules, output / f"layer_{layer['layer']}_{path}_trace.json")
                                   for path in PATHS}
        for path, observed in result["device_traces"].items():
            if observed["accounting"] != prior["paths"][path]["accounting"]:
                raise AssertionError("Profiler changed frozen B lifecycle accounting")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--validated", type=Path, required=True)
    parser.add_argument("--reference-code", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--steps", type=int, choices=(4, 257), default=257)
    parser.add_argument("--layers", nargs="+", type=int, default=[0, 17, 35])
    parser.add_argument("--trials", type=int, default=8)
    parser.add_argument("--trace", action="store_true", help="separate full-trajectory CPU/CUDA traces for both measured paths")
    args = parser.parse_args()
    if args.trials < 8 or args.trials % 8:
        parser.error("four variants require 8n balanced groups")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-batch-b-profile-1", "status": "RUNNING", "action": "batch-profile",
              "execution_mode": base.BATCH_EXECUTION_MODE, "consumer": "capacity_kvcache",
              "paths": list(base.BATCH_PATHS), "measured_paths": list(PATHS), "page_size": 256,
              "input": str(args.input.resolve()), "input_bytes": args.input.stat().st_size,
              "input_mtime_ns": args.input.stat().st_mtime_ns, "steps": args.steps,
              "declared_max_append": args.steps, "layers": args.layers, "environment": base.environment(),
              "reference_code": str(args.reference_code), "results": [],
              "scope": "B diagnosis only: Host stage spans, whole CUDA intervals and separate real-device traces; no GPU optimization, model-quality, HBM/energy or hardware claim"}
    try:
        with torch.inference_mode():
            evidence = torch.load(args.input, map_location="cpu", weights_only=True)
            report.update(profile=evidence["profile"], request_id=evidence["request_id"],
                          context_tokens=evidence["context_tokens"])
            if evidence["window"] != 128 or evidence["context_tokens"] != 4096 or args.steps > evidence["decode_steps"]:
                raise ValueError("requires frozen B 4k/native W128 input")
            proof = json.loads(args.validated.read_text())
            base.validate_benchmark_proof(proof, report, action="batch-validate", execution_mode=base.BATCH_EXECUTION_MODE)
            modules = base.candidate_modules()
            frozen = frozen_modules(modules, args.reference_code)
            for layer_id in args.layers:
                prepared = base.prepare_layer(evidence, layer_id, args.steps)
                prior = next(r for r in proof["results"] if r["layer"] == layer_id)
                report["results"].append(profile_layer(evidence, prepared, modules, frozen, prior,
                                                       args.output, args.trials, args.trace))
                del prepared
                gc.collect()
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
                print(json.dumps({"batch-profile": "LAYER_DONE", "layer": layer_id}), flush=True)
                (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
        report["status"] = "PASS"
    except Exception as error:
        report.update(status="FAIL", error=repr(error))
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"batch-profile": "PASS", "output": str(args.output)}), flush=True)


if __name__ == "__main__":
    main()
