#!/usr/bin/env python3
"""Single-step Graph versus identical slot-ABI eager execution on real KVzap replay.

The original Full and device-KEEP paths remain same-round bridges. Selection,
local movement and Attention semantics are unchanged; input staging, Graph
construction/restoration and required handoffs remain in the complete bill.
"""
from __future__ import annotations

import argparse
import gc
import itertools
import json
import os
from pathlib import Path
import sys
import time

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_kvzap_resident_comparison as previous

base, frozen, diagnostic = previous.base, previous.frozen, previous.diagnostic
PATHS = ("full", "resident_device", "full_slot_eager", "full_slot_graph",
         "sparse_slot_eager", "sparse_slot_graph")
MODE = "native_single_step_graph_v1"
PAIRS = (("full_slot_graph", "full_slot_eager"),
         ("sparse_slot_graph", "sparse_slot_eager"),
         ("sparse_slot_graph", "full_slot_graph"), ("sparse_slot_graph", "full"),
         ("full_slot_eager", "full"), ("sparse_slot_eager", "resident_device"),
         ("sparse_slot_graph", "resident_device"))
STAGES = previous.STAGES | {"input_qkv_staging", "full_key_append", "full_value_append",
                           "full_commit_counts", "graph_replay"}
_graph_module = None


def comparison_prefixes(steps):
    return [n for n in (4, 128, 130, 257, 512, 1024, 2048, 4096) if n <= steps]


def run_sequence(layer, path, n, modules, checkpoint=None, observe=None, measure=None):
    if path in {"full", "resident_device"}:
        return previous.run_sequence(layer, path, n, modules, checkpoint, observe, measure)
    if path not in PATHS or not 1 <= n <= len(layer["steps"]):
        raise ValueError("invalid Graph comparison path or prefix")
    global _graph_module
    if _graph_module is None:
        _graph_module = base.load_research("sparse_kv_graph")
    run = measure if measure else lambda label, function: function()
    initial = layer["initial"]

    def initialize():
        full = path.startswith("full_")
        state = (base.DenseSource(initial["keys"], initial["values"], layer["max_append"]) if full else
                 modules["paged"].NativeLocalPagedKV.create(initial["keys"], initial["values"],
                     initial["selected"], initial["protected"], max_append=layer["max_append"]))
        context = _graph_module.GraphKVExecution(state, layer, path)
        return {"path": "full" if full else "local_paged", "state": state,
                "resident": context, "post_version": initial["post_version"],
                "post_selected_cpu": initial["selected"],
                "copy_bytes": state.copy_bytes if full else state.total_copy_bytes}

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
            # Only the independent oracle path reads the dynamic position.
            if int(context.position_cuda.item()) != context.initial_tokens + call:
                raise AssertionError("device append position did not advance exactly once")
            observe(runtime, step, output, None)
        if checkpoint:
            checkpoint(call)
    if observe is not None:
        account(runtime)
    return {"runtime": runtime, "output": output}


account = previous.account


def build_timing(runtime):
    return dict(getattr(runtime.get("resident"), "build_timing_us", {}))


def recorder():
    return diagnostic.StageRecorder(0, cpu_stages=STAGES, gpu_stages=set())


def validate_layer(evidence, layer, modules):
    result = {"layer": layer["layer"], "paths": {}, "without_observer": {}, "hooks": {}}
    for variant in PATHS:
        canonical = "full" if variant == "full" or variant.startswith("full_") else "local_paged"

        def runner(prepared, unused, n, loaded, checkpoint=None, observe=None):
            return run_sequence(prepared, variant, n, loaded, checkpoint, observe)
        plain = base.validate_isolated_layer(evidence, layer, modules, paths=(canonical,),
                                            runner=runner, cold_witness=True)
        expected = plain["paths"][canonical]
        result["paths"][variant] = expected
        final = run_sequence(layer, variant, len(layer["steps"]), modules)
        runtime, state = final["runtime"], final["runtime"]["state"]
        context = runtime.get("resident")
        if hasattr(context, "position_cuda"):
            if int(context.position_cuda.item()) != context.initial_tokens + len(layer["steps"]):
                raise AssertionError("unobserved device append position differs")
        step = layer["steps"][-1]
        if canonical != "full":
            base._check_positions(state.positions, step["selected_cpu"])
        raw = next(itertools.islice(base.iter_native_frames(evidence, layer["layer"]), len(layer["steps"]), None))
        selected = torch.ones_like(step["selected_cpu"]) if canonical == "full" else step["selected_cpu"]
        lengths = (state.tokens,) * state.heads if canonical == "full" else state.lengths_cpu
        stats = modules["attention"].validate_attention(step["query"],
            raw["keys"].to(step["query"].device).contiguous(), raw["values"].to(step["query"].device).contiguous(),
            selected, *state.materialize(), lengths, step["scale"], actual_output=final["output"])
        actual = account(runtime)
        differences = {k: (v, actual.get(k)) for k, v in expected["accounting"].items() if actual.get(k) != v}
        if differences:
            raise AssertionError(f"{variant}: no-observer lifecycle differs: {differences}")
        result["without_observer"][variant] = stats
        result.setdefault("construction_timing_us", {})[variant] = build_timing(runtime)
        del final, runtime, state, context, raw

        def hooked(prepared, unused, n, loaded, checkpoint=None, observe=None):
            return run_sequence(prepared, variant, n, loaded, checkpoint, observe, recorder())
        checked = base.validate_isolated_layer(evidence, layer, modules, paths=(canonical,),
                                              runner=hooked, cold_witness=True)
        if checked["paths"][canonical]["accounting"] != expected["accounting"]:
            raise AssertionError("instrumentation changed canonical accounting")
        result["hooks"][variant] = checked["paths"][canonical]
        result["paths"][variant]["accounting"] = actual
        gc.collect()
    result["events"] = plain["events"]
    if len(layer["steps"]) > 257:
        # Include every Decode-born record whose maturity has been consumed
        # by an actual Attention in this run; never invent an N+1 call.
        births = len(layer["steps"]) - int(evidence["window"]) - 1
        result["events"] = base.load_research("sparse_kv").audit_native_lifecycle_events(
            evidence, layer["layer"], steps=len(layer["steps"]), target_births=births)
        events = result["events"]
        if (events["chain_status"] != "PASS" or
                events["consumed_records"] != events["expected_target_records"]):
            raise AssertionError("long Decode lifecycle does not cover all consumed maturity decisions")
    return result


def steady_results(groups, prefixes):
    """Same-sample differences from the synchronized initialization checkpoint."""
    steady = []
    metrics = ("synchronized_wall_us", "cuda_interval_us")
    for group in groups:
        rows = []
        for sample in group["samples"]:
            rows.append({"path": sample["path"], "prefixes": [
                {"decode_calls": row["decode_calls"],
                 **{key: row[key] - sample["initialization"][key] for key in metrics}}
                for row in sample["prefixes"]]})
        steady.append({"trial_index": group["trial_index"], "samples": rows})
    summaries = {p: [{"decode_calls": n, **{key: base.summarize([
        next(row for row in sample["prefixes"] if row["decode_calls"] == n)[key]
        for group in steady for sample in group["samples"] if sample["path"] == p]) for key in metrics}}
        for n in prefixes] for p in PATHS}
    return {"timing": summaries, "paired_comparisons": previous.paired(steady, prefixes, PAIRS),
            "scope": "same-sample cumulative minus checkpoint 0; includes input staging, KEEP, checks, submissions, Attention and common prefix fences; not replay-only or kernel busy time"}


def interval_results(groups, prefixes, *, paths=None, pairs=None):
    """Adjacent checkpoint differences from each sample, then pair and summarize."""
    paths = PATHS if paths is None else paths
    pairs = PAIRS if pairs is None else pairs
    metrics = ("synchronized_wall_us", "cuda_interval_us")
    starts = dict(zip(prefixes, (0, *prefixes[:-1])))
    intervals = []
    for group in groups:
        samples = []
        for sample in group["samples"]:
            prior, rows = sample["initialization"], []
            for row in sample["prefixes"]:
                rows.append({"decode_calls": row["decode_calls"],
                             **{key: row[key] - prior[key] for key in metrics}})
                prior = row
            samples.append({"path": sample["path"], "prefixes": rows})
        intervals.append({"trial_index": group["trial_index"], "samples": samples})

    timing = {}
    for path in paths:
        timing[path] = []
        for end in prefixes:
            count = end - starts[end]
            rows = [next(row for row in sample["prefixes"] if row["decode_calls"] == end)
                    for group in intervals for sample in group["samples"] if sample["path"] == path]
            timing[path].append({
                "start_decode_call": starts[end], "end_decode_call": end, "interval_decode_calls": count,
                **{key: base.summarize([row[key] for row in rows]) for key in metrics},
                "average_wall_us_per_decode": base.summarize([row[metrics[0]] / count for row in rows]),
                "average_cuda_interval_us_per_decode": base.summarize([row[metrics[1]] / count for row in rows]),
            })
    paired = previous.paired(intervals, prefixes, pairs)
    for rows in paired.values():
        for row in rows:
            end = row.pop("decode_calls")
            count = end - starts[end]
            row.update(start_decode_call=starts[end], end_decode_call=end, interval_decode_calls=count)
            for metric in metrics:
                row[metric]["difference_us_per_decode"] = base.summarize([
                    value / count for value in row[metric]["difference_us"]["trials"]])
    return {"timing": timing, "paired_comparisons": paired,
            "scope": "same-sample adjacent synchronized checkpoint differences, excluding initialization; per-step denominators are interval lengths; includes staging, KEEP, checks, submissions, Attention and checkpoint fences; not differences of medians or kernel busy time"}


def benchmark(layer, modules, prior, prefixes, trials):
    for path in PATHS:
        r = run_sequence(layer, path, len(layer["steps"]), modules)
        del r
    entries = frozen.cache_entries()
    construction = []

    def measured_runner(prepared, path, n, loaded, checkpoint=None):
        r = run_sequence(prepared, path, n, loaded, checkpoint)
        # Last checkpoint already fenced and stopped the complete timer.
        construction.append((path, build_timing(r["runtime"])))
        return r
    timing, groups, initial = base.measure_sequences(layer, prefixes, modules, 0, trials,
        paths=PATHS, runner=measured_runner, accounting=account)
    recorded = iter(construction)
    for group in groups:
        for row in group["samples"]:
            path, build = next(recorded)
            if path != row["path"]:
                raise AssertionError("construction timing order differs")
            row["construction_timing_us"] = build
            if row["accounting"] != prior["paths"][path]["accounting"]:
                raise AssertionError("timing accounting differs from correctness proof")
    memory = {p: [base.memory_sequence(layer, p, n, modules, runner=run_sequence, accounting=account)
                  for n in prefixes] for p in PATHS}
    for p, rows in memory.items():
        for row in rows:
            if row["released_bytes"]["allocated"] != row["baseline_bytes"]["allocated"]:
                raise AssertionError(f"{p}: private backing or Graph pool leaked")
        if rows[-1]["accounting"] != prior["paths"][p]["accounting"]:
            raise AssertionError("memory accounting differs from correctness proof")
    if frozen.cache_entries() != entries:
        raise AssertionError("new JIT specialization during measurement")
    return {"layer": layer["layer"], "timing": timing, "trial_groups": groups,
            "initialization_timing": initial, "steady_decode": steady_results(groups, prefixes),
            "decode_intervals": interval_results(groups, prefixes),
            "memory": memory, "paired_comparisons": previous.paired(groups, prefixes, PAIRS),
            "compiled_entries_before_after": [entries, frozen.cache_entries()]}


def profile(layer, modules, prior, prefixes, trials, output):
    variants = tuple((p, instrumented) for p in PATHS for instrumented in (False, True))
    for path in PATHS:
        r = run_sequence(layer, path, len(layer["steps"]), modules)
        del r
    entries = frozen.cache_entries()
    groups = []
    for order in base.balanced_orders(variants, trials):
        rows = []
        for path, instrumented in order:
            rec = recorder() if instrumented else None
            stamps = {i: torch.cuda.Event(enable_timing=True) for i in (0, *prefixes)}
            begin = torch.cuda.Event(enable_timing=True)
            begin.record()
            for event in stamps.values():
                event.record()
            torch.cuda.synchronize()
            gc.collect()
            torch.cuda.empty_cache()
            utc = time.time_ns()
            begin.record()
            before = time.perf_counter_ns()
            points = []

            def checkpoint(call):
                if call in stamps:
                    stamps[call].record()
                    started = time.perf_counter_ns()
                    stamps[call].synchronize()
                    points.append({"call": call, "wall_us": (time.perf_counter_ns() - before) / 1000,
                                   "sync_wait_us": (time.perf_counter_ns() - started) / 1000,
                                   "cuda_interval_us": begin.elapsed_time(stamps[call]) * 1000})
            r = run_sequence(layer, path, len(layer["steps"]), modules, checkpoint=checkpoint, measure=rec)
            row = {"path": path, "instrumented": instrumented, "checkpoints": points,
                   "utc_start_ns": utc, "utc_end_ns": time.time_ns(), "accounting": account(r["runtime"]),
                   "construction_timing_us": build_timing(r["runtime"])}
            if row["accounting"] != prior["paths"][path]["accounting"]:
                raise AssertionError("profile accounting differs from correctness proof")
            if rec:
                resolved = rec.resolve()
                row["stages"] = diagnostic.profile_stage_totals(resolved)
                row["decode_stages"] = diagnostic.profile_stage_totals([s for s in resolved if s["decode_call"] > 0])
            rows.append(row)
            del r
        groups.append(rows)
    traces = {}
    for path in PATHS:
        def record(label, function):
            with torch.profiler.record_function(f"graph_comparison::{record.step}::{label}"):
                return function()
        record.step = 0
        gc.collect()
        torch.cuda.synchronize()
        with torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU, torch.profiler.ProfilerActivity.CUDA]) as prof:
            r = run_sequence(layer, path, len(layer["steps"]), modules, measure=record)
            torch.cuda.synchronize()
        destination = output / f"layer_{layer['layer']}_{path}_trace.json"
        prof.export_chrome_trace(str(destination))
        traces[path] = {"trace": str(destination), "accounting": account(r["runtime"])}
        if traces[path]["accounting"] != prior["paths"][path]["accounting"]:
            raise AssertionError("trace accounting differs from correctness proof")
        del r
    if frozen.cache_entries() != entries:
        raise AssertionError("new JIT specialization during profiling")
    return {"layer": layer["layer"], "paired_trials": groups, "traces": traces,
            "compiled_entries_before_after": [entries, frozen.cache_entries()],
            "scope": "independent diagnostics; Graph has one replay Host scope; graph/node identity and capture versus replay must be checked before attributing device activities, ordinary launch correlation alone is insufficient; Host/API/GPU clocks overlap and are not additive"}


def first_jit(layer, modules):
    if frozen.cache_entries():
        raise ValueError("first_jit requires an empty task-specific Triton cache")
    rows = []
    # First Graph contexts compile their own device ABI before capture. The
    # old sparse bridge then compiles its scalar ABI; all remaining paths reuse.
    for path in ("full_slot_graph", "sparse_slot_graph", "resident_device",
                 "full_slot_eager", "sparse_slot_eager", "full"):
        torch.cuda.synchronize()
        entries = frozen.cache_entries()
        before = time.perf_counter_ns()
        r = run_sequence(layer, path, 1, modules)
        torch.cuda.synchronize()
        elapsed = (time.perf_counter_ns() - before) / 1000
        rows.append({"path": path, "first_context_and_one_step_wall_us": elapsed,
                     "construction_timing_us": build_timing(r["runtime"]),
                     "compiled_entries_before_after": [entries, frozen.cache_entries()]})
        del r
        gc.collect()
    return {"layer": layer["layer"], "rows": rows,
            "scope": "fresh process/disk Triton cache; CUDA context and common input preparation excluded; sequential first contexts include packing, allocation, registration, JIT/code loading when needed, Graph warmup/capture/reset, one real step and final fence; not compiler-only timing"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("first_jit", "validate", "bench", "profile"))
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--validated", type=Path)
    parser.add_argument("--steps", type=int, choices=(4, 257, 4096), default=257)
    parser.add_argument("--layers", type=int, nargs="+", default=[0, 17, 35])
    parser.add_argument("--trials", type=int, default=24)
    args = parser.parse_args()
    if args.trials < 24 or args.trials % 24 or "TRITON_CACHE_DIR" not in os.environ:
        parser.error("requires 24n balanced trials and a task-specific Triton cache")
    if args.action in {"bench", "profile"} and not args.validated:
        parser.error("measurement requires matching correctness proof")
    if args.action == "first_jit" and len(args.layers) != 1:
        parser.error("first_jit takes exactly one representative layer")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-graph-comparison-1", "status": "RUNNING", "action": "graph-" + args.action,
              "execution_mode": MODE, "contract": "D", "paths": list(PATHS), "steps": args.steps,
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
                base.validate_benchmark_proof(proof, report, action="graph-validate", execution_mode=MODE)
                if proof.get("contract") != "D":
                    raise ValueError("device-origin contract differs")
            modules = base.candidate_modules()
            for layer_id in args.layers:
                layer = base.prepare_layer(evidence, layer_id, args.steps)
                prefixes = comparison_prefixes(args.steps)
                if args.action == "first_jit":
                    result = first_jit(layer, modules)
                elif args.action == "validate":
                    result = validate_layer(evidence, layer, modules)
                else:
                    prior = next(r for r in proof["results"] if r["layer"] == layer_id)
                    result = (benchmark(layer, modules, prior, prefixes, args.trials) if args.action == "bench" else
                              profile(layer, modules, prior, prefixes, args.trials, args.output))
                report["results"].append(result)
                (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
                print(json.dumps({"layer": layer_id, "action": args.action, "status": "LAYER_DONE"}), flush=True)
                del layer
                gc.collect()
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
        report["status"] = "PASS"
        report["scope"] = {
            "common_excluded": "model/predictor/Adapter and immutable common Q/K/V residency, as frozen replay",
            "charged": "initial packing/registration, decision tape preparation/upload, input slots and staging, device position ABI, Graph warmup/capture/restoration, current KEEP copy, update, Attention, post and required fences",
            "D_limit": "conditional saved device-decision producer, not online predictor; single legal step per replay",
            "cold_start": "first contexts/JIT separately measured; normal measurement warms all specializations but charges fresh Graph construction each sample",
            "memory": "private allocated/reserved peaks include construction snapshots and Graph pool; final cache/output retained; separate release check; not model VRAM or HBM/energy"}
    except Exception as exc:
        report.update(status="FAIL", error=repr(exc))
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
