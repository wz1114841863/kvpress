#!/usr/bin/env python3
"""Bounded CPU-origin and conditional device-origin Local execution comparison."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import itertools
import json
import os
from pathlib import Path
import sys
import time

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_kvzap_incremental_reference as base
from tools import run_kvzap_local_comparison as frozen
from tools import profile_kvzap_batch_b as diagnostic

spec = importlib.util.spec_from_file_location("sparse_kv_resident", ROOT / "kvpress/research/sparse_kv_resident.py")
resident = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resident)
MODE = "native_resident_eager_v1"
CONTRACTS = {"C": ("full", "full_bound", "local_paged", "resident_cpu"),
             "D": ("full_bound", "device_eager", "resident_device")}
STAGES = diagnostic.CPU_STAGES | diagnostic.API_STAGES | {
    "cpu_ready_check", "cpu_keep_extract", "keep_device_handoff", "context_bind"}


def run_sequence(layer, path, n, modules, checkpoint=None, observe=None, measure=None):
    if path in {"full", "local_paged"}:
        if measure is not None:
            return diagnostic.run_hooked(layer, path, n, modules, measure, checkpoint, observe)
        return frozen.run_sequence(layer, path, n, modules, checkpoint, observe)
    if path not in {"full_bound", "resident_cpu", "device_eager", "resident_device"} or not 1 <= n <= len(layer["steps"]):
        raise ValueError("invalid registered execution path or prefix")
    run = measure if measure else lambda label, function: function()
    initial = layer["initial"]

    def initialize():
        state = (base.DenseSource(initial["keys"], initial["values"], layer["max_append"]) if path == "full_bound" else
                 modules["paged"].NativeLocalPagedKV.create(initial["keys"], initial["values"],
                     initial["selected"], initial["protected"], max_append=layer["max_append"]))
        context = resident.ResidentKVExecution(state, layer, path)
        return {"path": "full" if context.full else "local_paged", "state": state,
                "resident": context, "post_version": initial["post_version"],
                "post_selected_cpu": initial["selected"],
                "copy_bytes": state.copy_bytes if context.full else state.total_copy_bytes}

    runtime = run("initialization", initialize)
    context = runtime["resident"]
    if checkpoint:
        checkpoint(0)
    output = None
    for call, step in enumerate(layer["steps"][:n], 1):
        if measure is not None:
            measure.step = call
        output = None
        output = context.execute(call, runtime["post_version"], measure)

        def commit():
            context.commit_post(call, step["post_version"])
            runtime["post_version"] = step["post_version"]
            runtime["post_selected_cpu"] = step["post_selected_cpu"]
        run("cpu_post_commit", commit)
        if observe is not None:
            if not context.full:
                runtime["last_task"] = context.inspection_task()
            observe(runtime, step, output, None)
        if checkpoint:
            checkpoint(call)
    # The oracle's existing accounting expects counters; only validation takes
    # this branch. Timing/peak runners call account after their final fence.
    if observe is not None:
        account(runtime)
    return {"runtime": runtime, "output": output}


def account(runtime):
    extra = runtime["resident"].refresh_accounting() if "resident" in runtime else {}
    if runtime["path"] == "local_paged":
        runtime["copy_bytes"] = runtime["state"].total_copy_bytes
    return {**base.candidate_accounting(runtime), **extra}


def recorder():
    return diagnostic.StageRecorder(0, cpu_stages=STAGES, gpu_stages=set())


def validate_layer(evidence, layer, modules, paths):
    result = {"layer": layer["layer"], "paths": {}, "without_observer": {}, "hooks": {}}
    for variant in paths:
        canonical = "full" if variant in {"full", "full_bound"} else "local_paged"

        def runner(prepared, unused, n, loaded, checkpoint=None, observe=None):
            return run_sequence(prepared, variant, n, loaded, checkpoint, observe)
        plain = base.validate_isolated_layer(evidence, layer, modules, paths=(canonical,),
                                            runner=runner, cold_witness=True)
        expected = plain["paths"][canonical]
        result["paths"][variant] = expected
        # Independently rerun without per-step readbacks; final K/V, positions
        # and FA are checked against the final raw frame using the same oracle.
        def final_only(prepared, unused, n, loaded, checkpoint=None, observe=None):
            output = run_sequence(prepared, variant, n, loaded)  # No observer at all.
            runtime = output["runtime"]
            if canonical != "full":
                if "resident" in runtime:
                    runtime["last_task"] = runtime["resident"].inspection_task()
                base._check_positions(runtime["state"].positions, prepared["steps"][-1]["selected_cpu"])
            raw = next(itertools.islice(base.iter_native_frames(evidence, layer["layer"]), n, None))
            step = prepared["steps"][-1]
            selected = torch.ones_like(step["selected_cpu"]) if canonical == "full" else step["selected_cpu"]
            state = runtime["state"]
            lengths = (state.tokens,) * state.heads if canonical == "full" else state.lengths_cpu
            stats = modules["attention"].validate_attention(step["query"],
                raw["keys"].to(step["query"].device).contiguous(), raw["values"].to(step["query"].device).contiguous(),
                selected, *state.materialize(), lengths, step["scale"], actual_output=output["output"])
            actual = account(runtime)
            # Existing validation saved accounting through the canonical runner.
            differences = {k: (v, actual.get(k)) for k, v in expected["accounting"].items() if actual.get(k) != v}
            if differences:
                raise AssertionError(f"{variant}: no-observer lifecycle differs: {differences}")
            return stats, actual
        result["without_observer"][variant], actual_accounting = final_only(layer, canonical, len(layer["steps"]), modules)

        # Hooked execution is independently checked by the raw per-step oracle.
        def hooked(prepared, unused, n, loaded, checkpoint=None, observe=None):
            return run_sequence(prepared, variant, n, loaded, checkpoint, observe, recorder())
        checked = base.validate_isolated_layer(evidence, layer, modules, paths=(canonical,), runner=hooked, cold_witness=True)
        if checked["paths"][canonical]["accounting"] != expected["accounting"]:
            raise AssertionError("hooked accounting differs")
        result["hooks"][variant] = checked["paths"][canonical]
        # Save the candidate-specific memory/decision ledger for benchmark gates.
        result["paths"][variant]["accounting"] = actual_accounting
        gc.collect()
    result["events"] = plain["events"]
    return result


def paired(groups, prefixes, pairs):
    result = {}
    for left, right in pairs:
        result[f"{left}_vs_{right}"] = []
        for n in prefixes:
            row = {"decode_calls": n}
            for metric in ("synchronized_wall_us", "cuda_interval_us"):
                differences, ratios = [], []
                for group in groups:
                    samples = {s["path"]: next(r for r in s["prefixes"] if r["decode_calls"] == n) for s in group["samples"]}
                    a, b = samples[left][metric], samples[right][metric]
                    differences.append(a - b)
                    ratios.append(a / b)
                row[metric] = {"difference_us": base.summarize(differences), "ratio": base.summarize(ratios),
                               "faster_pairs": sum(x < 0 for x in differences)}
            result[f"{left}_vs_{right}"].append(row)
    return result


def benchmark(layer, modules, paths, prior, prefixes, trials):
    for path in paths:
        r = run_sequence(layer, path, len(layer["steps"]), modules)
        del r
    entries = frozen.cache_entries()
    timing, groups, initial = base.measure_sequences(layer, prefixes, modules, 0, trials,
        paths=paths, runner=run_sequence, accounting=account)
    for group in groups:
        for row in group["samples"]:
            if row["accounting"] != prior["paths"][row["path"]]["accounting"]:
                raise AssertionError("timing accounting differs from validation")
    memory = {p: [base.memory_sequence(layer, p, n, modules, runner=run_sequence, accounting=account)
                  for n in prefixes] for p in paths}
    for p, rows in memory.items():
        for r in rows:
            if r["released_bytes"]["allocated"] != r["baseline_bytes"]["allocated"]:
                raise AssertionError("private backing leaked")
        if rows[-1]["accounting"] != prior["paths"][p]["accounting"]:
            raise AssertionError("peak accounting differs from validation")
    if frozen.cache_entries() != entries:
        raise AssertionError("new JIT specialization during measurement")
    pairs = (("resident_cpu", "local_paged"), ("resident_cpu", "full_bound"), ("full_bound", "full")) if "resident_cpu" in paths else (
        ("resident_device", "device_eager"), ("resident_device", "full_bound"))
    return {"layer": layer["layer"], "timing": timing, "trial_groups": groups, "initialization_timing": initial,
            "memory": memory, "paired_comparisons": paired(groups, prefixes, pairs), "compiled_entries_before_after": [entries, frozen.cache_entries()]}


def profile(layer, modules, paths, prefixes, trials, output, prior):
    # Normal timing is produced by bench in another process. These Host scopes
    # and the separate traces are only attribution and disturbance diagnostics.
    variants = tuple((p, m) for p in paths for m in (False, True))
    for p in paths:
        r = run_sequence(layer, p, len(layer["steps"]), modules)
        del r
    entries = frozen.cache_entries()
    groups = []
    for order in base.balanced_orders(variants, trials):
        rows = []
        for p, instrumented in order:
            rec = recorder() if instrumented else None
            stamps = {i: torch.cuda.Event(enable_timing=True) for i in (0, *prefixes)}
            begin = torch.cuda.Event(enable_timing=True)
            begin.record()
            for e in stamps.values(): e.record()
            torch.cuda.synchronize()
            gc.collect()
            torch.cuda.empty_cache()
            utc_start = time.time_ns()
            begin.record()
            start = time.perf_counter_ns()
            points = []
            def checkpoint(i):
                if i in stamps:
                    stamps[i].record()
                    before = time.perf_counter_ns()
                    stamps[i].synchronize()
                    points.append({"call": i, "wall_us": (time.perf_counter_ns()-start)/1000,
                                   "sync_wait_us": (time.perf_counter_ns()-before)/1000,
                                   "cuda_interval_us": begin.elapsed_time(stamps[i]) * 1000})
            r = run_sequence(layer, p, len(layer["steps"]), modules, checkpoint=checkpoint, measure=rec)
            row = {"path": p, "instrumented": instrumented, "checkpoints": points,
                   "utc_start_ns": utc_start, "utc_end_ns": time.time_ns(), "accounting": account(r["runtime"])}
            if row["accounting"] != prior["paths"][p]["accounting"]:
                raise AssertionError("diagnostic accounting differs from validation")
            if rec:
                resolved = rec.resolve()
                row["stages"] = diagnostic.profile_stage_totals(resolved)
                row["decode_stages"] = diagnostic.profile_stage_totals([s for s in resolved if s["decode_call"] > 0])
            rows.append(row)
            del r
        groups.append(rows)
    traces = {}
    for p in paths:
        def record(label, fn):
            with torch.profiler.record_function(f"resident::{record.step}::{label}"):
                return fn()
        record.step = 0
        gc.collect()
        torch.cuda.synchronize()
        with torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU, torch.profiler.ProfilerActivity.CUDA]) as prof:
            r = run_sequence(layer, p, len(layer["steps"]), modules, measure=record)
            torch.cuda.synchronize()
        path = output / f"layer_{layer['layer']}_{p}_trace.json"
        prof.export_chrome_trace(str(path))
        traces[p] = {"trace": str(path), "accounting": account(r["runtime"])}
        if traces[p]["accounting"] != prior["paths"][p]["accounting"]:
            raise AssertionError("trace accounting differs from validation")
        del r
    if entries != frozen.cache_entries():
        raise AssertionError("new JIT specialization during diagnostic")
    return {"layer": layer["layer"], "paired_trials": groups, "traces": traces,
            "compiled_entries_before_after": [entries, frozen.cache_entries()],
            "scope": "Host/API/device clocks overlap; raw traces include cuda_driver; not primary timing or HBM counters"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("validate", "bench", "profile"))
    parser.add_argument("--contract", choices=CONTRACTS, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--validated", type=Path)
    parser.add_argument("--steps", type=int, choices=(4, 257), default=257)
    parser.add_argument("--layers", type=int, nargs="+", default=[0, 17, 35])
    parser.add_argument("--trials", type=int, default=24)
    args = parser.parse_args()
    paths = CONTRACTS[args.contract]
    if args.trials < 24 or args.trials % 24 or "TRITON_CACHE_DIR" not in os.environ:
        parser.error("requires 24n balanced trials and a task-specific Triton cache")
    if args.action == "profile" and args.trials % (4 * len(paths)):
        parser.error("profile requires full forward/reverse rotations of instrumented/control variants (use 48)")
    if args.action != "validate" and not args.validated:
        parser.error("measurement requires matching correctness proof")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-resident-comparison-1", "status": "RUNNING", "action": "resident-"+args.action,
              "execution_mode": MODE, "contract": args.contract, "paths": list(paths), "steps": args.steps,
              "declared_max_append": args.steps, "layers": args.layers, "consumer": "capacity_kvcache", "page_size": 256,
              "input": str(args.input.resolve()), "input_bytes": args.input.stat().st_size,
              "input_mtime_ns": args.input.stat().st_mtime_ns, "results": [], "trials": args.trials}
    try:
        with torch.cuda.device(0), torch.cuda.stream(torch.cuda.default_stream(0)), torch.inference_mode():
            report["environment"] = base.environment()
            evidence = torch.load(args.input, map_location="cpu", weights_only=True)
            if (evidence.get("schema") != "kvzap-native-software-loop-delta-input-1" or
                    evidence.get("profile") != "kvzap_native_post_hook" or evidence["context_tokens"] != 4096 or
                    evidence["window"] != 128 or args.steps > evidence["decode_steps"] or
                    not args.layers or len(set(args.layers)) != len(args.layers) or not set(args.layers).issubset(evidence["layers"])):
                raise ValueError("requires unchanged real 4k/native W128 trace")
            report["profile"] = evidence["profile"]
            proof = None
            if args.validated:
                proof = json.loads(args.validated.read_text())
                base.validate_benchmark_proof(proof, report, action="resident-validate", execution_mode=MODE)
                if proof.get("contract") != args.contract: raise ValueError("input contract differs")
            modules = base.candidate_modules()
            for layer_id in args.layers:
                layer = base.prepare_layer(evidence, layer_id, args.steps)
                prefixes = [x for x in (4, 128, 130, 257) if x <= args.steps]
                if args.action == "validate":
                    result = validate_layer(evidence, layer, modules, paths)
                elif args.action == "bench":
                    prior = next(r for r in proof["results"] if r["layer"] == layer_id)
                    result = benchmark(layer, modules, paths, prior, prefixes, args.trials)
                else:
                    prior = next(r for r in proof["results"] if r["layer"] == layer_id)
                    result = profile(layer, modules, paths, prefixes, args.trials, args.output, prior)
                report["results"].append(result)
                (args.output/"summary.json").write_text(json.dumps(report, indent=2)+"\n")
                print(json.dumps({"layer": layer_id, "action": args.action, "contract": args.contract, "status": "LAYER_DONE"}), flush=True)
                del layer
                gc.collect()
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
        report["status"] = "PASS"
        report["scope"] = {"common_excluded": "model/predictor/Adapter and common Q/K/V residency, as frozen replay",
                           "charged": "registration, packing, device decision tape preparation/upload, current task/KEEP handoff, update, Consumer, post/required synchronization",
                           "D_limit": "conditional GPU decision replay, not online predictor; no future decision consumption",
                           "cold_start": "unchanged three kernels; first JIT recorded separately with frozen entry, full warmup before timing",
                           "memory": "private allocated/reserved increments; borrowed immutable input views share common backing; no model/HBM/energy claim"}
    except Exception as exc:
        report.update(status="FAIL", error=repr(exc))
        raise
    finally:
        (args.output/"summary.json").write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
