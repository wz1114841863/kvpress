#!/usr/bin/env python3
"""Check, then measure two nonpersistent GPU gather paths on saved native KVzap inputs."""

from __future__ import annotations

import argparse
import gc
import json
from pathlib import Path
import platform
import statistics
import sys
import time

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.run_kvzap_software_loop import load_research


def environment():
    import flash_attn

    return {
        "python": platform.python_version(), "torch": str(torch.__version__),
        "cuda_runtime": torch.version.cuda, "flash_attn": flash_attn.__version__,
        "gpu": torch.cuda.get_device_name(),
        "capability": list(torch.cuda.get_device_capability()),
        "device_total_bytes": torch.cuda.get_device_properties(0).total_memory,
    }


def load_cases(path):
    evidence = torch.load(path, map_location="cpu", weights_only=True)
    if evidence.get("profile") != "kvzap_native_post_hook":
        raise ValueError("only the saved native post-hook profile is supported")
    ref = load_research("sparse_kv")
    cases = []
    for layer in evidence["layers"]:
        frames = [f for f in evidence["frames"] if f["layer"] == layer]
        adapter = ref.NativeKVzapAdapter(str(path.resolve()), layer, frames[0]["keys"].shape[1])
        previous_tokens = previous_buffer = 0
        for frame in frames:
            state = adapter.observe_attention(
                total_tokens=frame["keys"].shape[2], new_positions=frame["new_positions"],
                masked_indices=frame["masked_before"],
            )
            keep = ref.native_selected(frame["masked_before"], *state.selected.shape)
            protected = torch.zeros_like(keep)
            protected[:, previous_tokens - previous_buffer:] = True
            if not torch.equal(state.selected, keep) or not torch.equal(state.protected, protected):
                raise AssertionError("current snapshot differs from raw native indices/window")
            if not torch.equal(keep, frame["selected"]) or not torch.equal(protected, frame["protected"]):
                raise AssertionError("saved current snapshot differs from native boundary")
            if frame["query_position"] != frame["keys"].shape[2] - 1:
                raise ValueError("only the latest single-query full-context boundary is supported")
            if bool((keep.sum(1) == 0).any()):
                raise ValueError("empty heads are outside this consumer profile")
            cases.append({"frame": frame, "keep": keep, "label": {
                "case": f"{layer}:{frame['call_index']}", "layer": layer,
                "call_index": frame["call_index"], "query_position": frame["query_position"],
                "snapshot_version": state.version, "supersedes": state.supersedes,
                "selection_epoch": state.selection_epoch, "boundary": state.boundary,
                "protected_counts": protected.sum(1).tolist(),
                "lengths": keep.sum(1).tolist(), "source_shape": list(frame["keys"].shape),
            }})
            post = adapter.observe_post_hook(**frame["post_hook"])
            native_after = ref.native_selected(frame["post_hook"]["masked_indices"], *keep.shape)
            post_p = torch.zeros_like(keep)
            previous_buffer = frame["post_hook"]["score_buffer_length"]
            if previous_buffer:
                post_p[:, -previous_buffer:] = True
            if not torch.equal(post.selected, native_after) or not torch.equal(post.protected, post_p):
                raise AssertionError("post-hook snapshot differs from raw native state")
            previous_tokens = keep.shape[1]
    return cases


def select_cases(cases, names):
    if names is None:
        return cases
    found = [case for case in cases if case["label"]["case"] in names]
    if len(found) != len(set(names)):
        raise ValueError("requested case is missing from the saved input")
    return found


def device_inputs(case):
    frame = case["frame"]
    q, k, v = (frame[name].to("cuda") for name in ("query", "keys", "values"))
    # No unreported source rebuild: the selected artifact already has dense head-major storage.
    if not k.is_contiguous() or not v.is_contiguous():
        raise ValueError("baseline requires contiguous head-major source K/V; normalize separately")
    if q.dtype != torch.bfloat16 or k.dtype != q.dtype or v.dtype != q.dtype:
        raise ValueError("this correctness protocol requires BF16 Q/K/V")
    mask = case["keep"].to("cuda")
    dim = k.shape[-1]
    return q, k, v, k.view(-1, dim), v.view(-1, dim), mask


def check_cases(cases, ops):
    attention = load_research("sparse_kv_attention")
    results = []
    for case in cases:
        q, k, v, rows_k, rows_v, mask = device_inputs(case)
        metadata = ops.prepare_attention_metadata(mask)
        cu_q, cu_k, maximum = metadata
        lengths = tuple(case["label"]["lengths"])
        expected_cu = [0]
        for length in lengths:
            expected_cu.append(expected_cu[-1] + length)
        if cu_q.dtype != torch.int32 or cu_k.dtype != torch.int32:
            raise AssertionError("FA cumulative lengths must be int32")
        if cu_q.tolist() != list(range(len(lengths) + 1)) or cu_k.tolist() != expected_cu or maximum != max(lengths):
            raise AssertionError("prepared FA metadata differs from original per-head lengths")
        checks = {}
        for path in ("boolean", "index"):
            packed = (ops.boolean_gather(rows_k, rows_v, mask.flatten()) if path == "boolean" else
                      ops.index_gather(rows_k, rows_v, ops.selection_indices(mask.flatten())))
            stats = attention.validate_attention(q, k, v, case["keep"], *packed, lengths, case["frame"]["scale"])
            actual = ops.flash_attention_prepared(q, *packed, *metadata, case["frame"]["scale"])
            original = attention.flash_attention(q, *packed, lengths, case["frame"]["scale"])
            if not torch.equal(actual, original):
                raise AssertionError("the measured prepared-FA entry differs from the validated consumer")
            stats["prepared_consumer_exact"] = True
            stats["metadata_exact"] = True
            checks[path] = stats
        results.append({**case["label"], "checks": checks})
        print(json.dumps({"correctness": "PASS", "case": case["label"]["case"]}), flush=True)
    return results


def summarize(values):
    return {"median": statistics.median(values), "min": min(values), "max": max(values), "trials": values}


def measure_group(functions, warmup, iterations, trials, first_order=None):
    """Measure one stage, alternating candidate order within each case.

    Each sample is a group average over ``iterations``, not a single-call
    latency. UTC bounds allow correlation with external GPU-state monitoring.
    """
    names = tuple(functions) if first_order is None else tuple(first_order)
    if set(names) != set(functions) or len(names) != len(functions):
        raise ValueError("measurement order must contain each candidate exactly once")
    for number in range(warmup):
        for name in names if number % 2 == 0 else names[::-1]:
            value = functions[name]()
            del value
    torch.cuda.synchronize()
    events = {(trial, name): (torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True))
              for trial in range(trials) for name in names}
    # CUDA events initialize lazily. Exercise every event before the timed groups.
    for start, end in events.values():
        start.record()
        end.record()
    torch.cuda.synchronize()
    samples = {name: [] for name in names}
    groups = []
    for trial in range(trials):
        order = names if trial % 2 == 0 else names[::-1]
        group = {"trial_index": trial, "order": list(order), "utc_start_ns": time.time_ns(), "samples": []}
        for name in order:
            start, end = events[trial, name]
            utc_start = time.time_ns()
            start.record()
            before = time.perf_counter_ns()
            for _ in range(iterations):
                value = functions[name]()
                del value
            end.record()
            end.synchronize()
            elapsed_ns = time.perf_counter_ns() - before
            sample = {"path": name, "iterations": iterations,
                      "utc_start_ns": utc_start, "utc_end_ns": time.time_ns(),
                      "wall_elapsed_ns": elapsed_ns,
                      "cuda_interval_us_per_call": start.elapsed_time(end) * 1000 / iterations,
                      "synchronized_wall_us_per_call": elapsed_ns / 1000 / iterations}
            samples[name].append(sample)
            group["samples"].append(sample)
        group["utc_end_ns"] = time.time_ns()
        groups.append(group)
    summaries = {name: {
        "cuda_interval_us_per_call": summarize([x["cuda_interval_us_per_call"] for x in rows]),
        "synchronized_wall_us_per_call": summarize([x["synchronized_wall_us_per_call"] for x in rows]),
    } for name, rows in samples.items()}
    return summaries, groups


def measure(function, warmup, iterations, trials):
    summaries, groups = measure_group({"control": function}, warmup, iterations, trials)
    return {**summaries["control"], "trial_groups": groups}


def memory_peak(function):
    gc.collect()
    torch.cuda.synchronize()
    # Separate, untimed allocation measurement with unused allocator blocks released.
    torch.cuda.empty_cache()
    baseline = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    torch.cuda.reset_peak_memory_stats()
    value = function()
    torch.cuda.synchronize()
    peak = {"allocated": torch.cuda.max_memory_allocated(), "reserved": torch.cuda.max_memory_reserved()}
    end = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    del value
    return {"baseline_bytes": baseline, "peak_bytes": peak, "end_with_output_bytes": end,
            "peak_increment_bytes": {key: peak[key] - baseline[key] for key in baseline},
            "scope": "one complete mask-to-Attention call; resident source Q/K/V+mask; no oracle or prebuilt indices/metadata"}


def benchmark_case(case, inputs, ops, settings, first_order):
    q, k, v, rows_k, rows_v, mask = inputs
    flat_mask, scale = mask.flatten(), case["frame"]["scale"]
    timing = {path: {} for path in first_order}
    trial_groups = {}

    def stage(name, functions):
        order = tuple(path for path in first_order if path in functions)
        summaries, groups = measure_group(functions, first_order=order, **settings)
        trial_groups[name] = groups
        for path, stats in summaries.items():
            timing[path][name] = stats

    stage("metadata", {path: lambda: ops.prepare_attention_metadata(mask) for path in first_order})
    # Boolean indexing creates its own indices inside Packing; it has no separate free step.
    timing["boolean"]["index_generation"] = None
    stage("index_generation", {"index": lambda: ops.selection_indices(flat_mask)})
    indices = ops.selection_indices(flat_mask)
    packing_functions = {"boolean": lambda: ops.boolean_gather(rows_k, rows_v, flat_mask),
                         "index": lambda: ops.index_gather(rows_k, rows_v, indices)}
    stage("packing", packing_functions)
    # Both paths produced exact same K/V in the preceding check. Share one
    # prepared input for this common Consumer component instead of retaining two.
    packed, metadata = ops.boolean_gather(rows_k, rows_v, flat_mask), ops.prepare_attention_metadata(mask)
    attention_functions = {path: lambda: ops.flash_attention_prepared(q, *packed, *metadata, scale)
                           for path in first_order}
    stage("attention_prepared", attention_functions)
    # Do not retain component-prepared inputs in the complete-path memory baseline.
    del attention_functions, packed, metadata, packing_functions, indices
    torch.cuda.synchronize()

    def complete(path):
        metadata = ops.prepare_attention_metadata(mask)
        packed = (ops.boolean_gather(rows_k, rows_v, flat_mask) if path == "boolean" else
                  ops.index_gather(rows_k, rows_v, ops.selection_indices(flat_mask)))
        return ops.flash_attention_prepared(q, *packed, *metadata, scale)

    complete_functions = {"boolean": lambda: complete("boolean"), "index": lambda: complete("index")}
    stage("complete", complete_functions)
    paths = [{"path": path, "timing": timing[path], "memory": memory_peak(complete_functions[path]),
              "packing_index_scope": "implicit, charged inside packing" if path == "boolean" else "indices prepared; generation measured separately"}
             for path in first_order]
    return paths, trial_groups


def benchmark(cases, ops, settings):
    results = []
    for number, case in enumerate(cases):
        gc.collect()
        torch.cuda.synchronize()
        torch.cuda.empty_cache()
        inputs = device_inputs(case)
        # Alternate initial order across cases and candidate order in every trial.
        order = ("boolean", "index") if number % 2 == 0 else ("index", "boolean")
        paths, trial_groups = benchmark_case(case, inputs, ops, settings, order)
        q, k, v, rows_k, rows_v, mask = inputs
        record_bytes = k.shape[-1] * k.element_size() * 2
        results.append({**case["label"], "initial_path_order": list(order), "trial_groups": trial_groups, "paths": paths,
                        "resident_input_logical_bytes": sum(x.numel() * x.element_size() for x in (q, k, v, mask)),
                        "source_kv_logical_bytes": k.numel() * k.element_size() * 2,
                        "packed_kv_logical_bytes": sum(case["label"]["lengths"]) * record_bytes})
        print(json.dumps({"measurement": "DONE", "case": case["label"]["case"]}), flush=True)
        del inputs, q, k, v, rows_k, rows_v, mask
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "bench"))
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--validated", type=Path, help="PASS correctness summary required before measurement")
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--iterations", type=int, default=20)
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    if min(args.warmup, args.iterations, args.trials) < 1:
        parser.error("warmup, iterations and trials must be positive")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-gather-baseline-2", "action": args.action, "status": "RUNNING",
              "input": str(args.input.resolve()), "input_bytes": args.input.stat().st_size,
              "input_mtime_ns": args.input.stat().st_mtime_ns, "profile": "kvzap_native_post_hook"}
    target = args.output / "summary.json"
    try:
        with torch.inference_mode():
            report["environment"] = environment()
            cases = select_cases(load_cases(args.input), args.cases)
            ops = load_research("sparse_kv_gather")
            if args.action == "check":
                report["results"] = check_cases(cases, ops)
            else:
                if args.validated is None:
                    raise ValueError("measurement requires a saved PASS correctness summary")
                proof = json.loads(args.validated.read_text())
                for key in ("input", "input_bytes", "input_mtime_ns", "profile", "environment"):
                    if proof.get(key) != report[key]:
                        raise ValueError(f"correctness proof differs in {key}")
                if proof.get("action") != "check" or proof.get("status") != "PASS":
                    raise ValueError("correctness proof did not pass")
                verified = {row["case"] for row in proof["results"]}
                if any(case["label"]["case"] not in verified for case in cases):
                    raise ValueError("a requested measurement case has not passed correctness")
                settings = {"warmup": args.warmup, "iterations": args.iterations, "trials": args.trials}
                report["validated"] = str(args.validated.resolve())
                report["settings"] = settings
                report["empty_loop_instrumentation"] = measure(lambda: None, **settings)
                report["results"] = benchmark(cases, ops, settings)
                report["measurement_contract"] = {
                    "inputs": "GPU-resident original current-Attention bool mask and Q/K/V; no score recomputation",
                    "output": "head-contiguous K/V, same original per-head order, same prepared FlashAttention",
                    "excluded": "capture, H2D input loading, native Adapter/CPU identity checks, dense oracle and exact comparisons",
                    "complete_includes": "metadata reductions/allocations/max.item, index generation (explicit or implicit), K/V allocation+gather, Q reshape, FA and output",
                    "time": "median/range of trial-average calls; CUDA intervals include submission/implicit-sync gaps, not isolated kernel time; wall includes ending synchronization",
                    "trial_pairing": "same case/stage alternates path order each trial; events exercised before timing; paired event/wall and UTC bounds saved per group",
                    "attention_component": "same prepared K/V and metadata shared by the identical Consumer; component differences are scheduling noise, not a different Attention algorithm",
                    "memory": "separate untimed complete call after empty_cache, resident source+mask retained; allocated/reserved are PyTorch allocator statistics",
                    "limits": "same saved snapshot repeatedly consumed; no persistent update, model cache replacement, HBM counters, energy or end-to-end speedup",
                }
            report["status"] = "PASS"
    except Exception as error:
        report["status"], report["error"] = "FAIL", repr(error)
        target.write_text(json.dumps(report, indent=2) + "\n")
        raise
    target.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({args.action: report["status"], "cases": len(report["results"]), "output": str(target)}), flush=True)


if __name__ == "__main__":
    main()
