#!/usr/bin/env python3
"""Full / original Batch / local Triton comparison on the saved native trace.

Execution, selection and Consumer implementations are reused unchanged.
Cold first-JIT calls, correctness, normal timing/peaks and diagnostics run as
separate actions. No diagnostic fences/observers enter normal measurements.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import sys
import time

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_kvzap_incremental_reference as base
from tools import profile_kvzap_batch_b as diagnostic


PATHS = ("full", "batch_paged", "local_paged")
MODE = "native_local_comparison_v1"


def run_sequence(layer, path, n, modules, checkpoint=None, observe=None):
    if path not in PATHS:
        raise ValueError("local comparison accepts only Full, original Batch and local Triton")
    runner = base.run_local_sequence if path == "local_paged" else base.run_batch_sequence
    return runner(layer, path, n, modules, checkpoint, observe)


def cache_entries():
    # Only count compiled entries, not hashes or source manifests. This checks
    # whether another specialization appeared after the full warmup trajectory.
    root = Path(os.environ["TRITON_CACHE_DIR"])
    return len(list(root.rglob("*.cubin")))


def warm_paths(layer, modules, repeats):
    for _ in range(repeats):
        for path in PATHS:
            result = run_sequence(layer, path, len(layer["steps"]), modules)
            del result
    torch.cuda.synchronize()


def first_jit(layer, modules):
    """Measure actual cold first calls; do not mislabel wall as compiler-only."""
    initial, step = layer["initial"], layer["steps"][0]
    state = modules["paged"].NativeLocalPagedKV.create(
        initial["keys"], initial["values"], initial["selected"], initial["protected"],
        max_append=layer["max_append"])
    state.keep_cuda.fill_(True)  # Legal U1: append only; no algorithm selection here.
    events = [(torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)) for _ in range(3)]
    for start, end in events:
        start.record()
        end.record()
    torch.cuda.synchronize()
    calls = (
        ("stage_drop", lambda: state._kernels.stage_drop(state)),
        ("write_append", lambda: state._kernels.write_append(
            state, step["new_keys"], step["new_values"], step["new_positions"][0])),
        ("commit_counts", lambda: state._kernels.commit_counts(state)),
    )
    rows = []
    for (name, function), (start, end) in zip(calls, events):
        start.record()
        before = time.perf_counter_ns()
        function()
        returned = time.perf_counter_ns()
        end.record()
        end.synchronize()
        finished = time.perf_counter_ns()
        rows.append({"kernel": name, "host_first_call_us": (returned - before) / 1000,
                     "synchronized_first_call_wall_us": (finished - before) / 1000,
                     "cuda_interval_us": start.elapsed_time(end) * 1000})
    return {"layer": layer["layer"], "rows": rows, "compiled_entries_after": cache_entries(),
            "scope": "fresh isolated Triton disk cache and process; CUDA context/input/allocation/event setup excluded; each first call includes JIT, code loading, dispatch and first execution; not pure compiler time or kernel busy time; driver caches not cleared"}


def paired_differences(groups, prefixes):
    comparisons = (("batch_paged", "full"), ("local_paged", "full"), ("local_paged", "batch_paged"))
    result = {}
    for left, right in comparisons:
        rows = []
        for n in prefixes:
            metrics = {}
            for metric in ("synchronized_wall_us", "cuda_interval_us"):
                pairs = []
                ratios = []
                for group in groups:
                    samples = {s["path"]: next(r for r in s["prefixes"] if r["decode_calls"] == n)
                               for s in group["samples"]}
                    a, b = samples[left][metric], samples[right][metric]
                    pairs.append(a - b)
                    ratios.append(a / b)
                metrics[metric] = {"difference_us": base.summarize(pairs), "ratio": base.summarize(ratios),
                                   "faster_pairs": sum(x < 0 for x in pairs)}
            rows.append({"decode_calls": n, **metrics})
        result[f"{left}_vs_{right}"] = rows
    return result


def validate_layer(evidence, layer, modules):
    plain = base.validate_isolated_layer(evidence, layer, modules, paths=PATHS,
                                         runner=run_sequence, cold_witness=True)
    hooked = diagnostic.validate_hooks(evidence, layer, modules, modules, plain, paths=PATHS)
    # The reusable diagnostic names refer to frozen B. Here equivalence is to
    # this same candidate's uninstrumented implementation, including Local.
    exact = hooked.pop("frozen_b_equivalence")
    plain["hook_validation"] = hooked
    plain["hook_equivalence"] = [{"path": r["path"], "call": r["call"],
                                  "same_candidate_exact": r["frozen_b_exact"]} for r in exact]
    return plain


def measure_layer(layer, modules, prior, prefixes, warmup, trials):
    warm_paths(layer, modules, warmup)
    entries = cache_entries()
    gc.collect()
    torch.cuda.synchronize()
    torch.cuda.empty_cache()
    common = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    timing, groups, initialization = base.measure_sequences(
        layer, prefixes, modules, 0, trials, paths=PATHS, runner=run_sequence, accounting=base.batch_accounting)
    for group in groups:
        for sample in group["samples"]:
            if sample["accounting"] != prior["paths"][sample["path"]]["accounting"]:
                raise AssertionError("timed candidate differs from its correctness accounting")
    memory = {path: [base.memory_sequence(layer, path, n, modules, runner=run_sequence,
                                        accounting=base.batch_accounting) for n in prefixes] for path in PATHS}
    for path, rows in memory.items():
        for row in rows:
            if row["released_bytes"]["allocated"] != row["baseline_bytes"]["allocated"]:
                raise AssertionError("candidate retains private Tensor storage after peak window")
        if rows[-1]["accounting"] != prior["paths"][path]["accounting"]:
            raise AssertionError("peak-window lifecycle differs from correctness")
    if cache_entries() != entries:
        raise AssertionError("a new Triton specialization appeared after warmup; reject steady measurements")
    return {"layer": layer["layer"], "declared_max_append": layer["max_append"],
            "compiled_entries_before_after": [entries, cache_entries()], "common_input_baseline_bytes": common,
            "timing": timing, "trial_groups": groups, "initialization_timing": initialization, "memory": memory,
            "paired_comparisons": paired_differences(groups, prefixes)}


def diagnose_layer(layer, modules, prior, prefixes, trials, output):
    warm_paths(layer, modules, 1)
    variants = tuple(f"{p}/{mode}" for p in PATHS for mode in ("control", "instrumented"))
    for path in PATHS:
        result = diagnostic.run_hooked(layer, path, len(layer["steps"]), modules, diagnostic.host_recorder())
        del result
    torch.cuda.synchronize()
    entries = cache_entries()
    groups = []
    for index, order in enumerate(base.balanced_orders(variants, trials)):
        samples = []
        for variant in order:
            path, mode = variant.split("/")
            row = diagnostic.trial(layer, path, mode == "instrumented", modules, modules, prefixes,
                                   runner=run_sequence)
            if row["accounting"] != prior["paths"][path]["accounting"]:
                raise AssertionError("diagnostic changed lifecycle accounting")
            # Aggregate Host stages remain in every sample. The separate full
            # device trace retains call-level activities; avoid duplicate logs.
            row.pop("stage_rows", None)
            samples.append(row)
        groups.append({"trial_index": index, "order": list(order), "samples": samples})
    perturbation = {path: base.summarize([
        next(r["whole_wall_us"] for r in g["samples"] if r["path"] == path and r["mode"] == "instrumented") -
        next(r["whole_wall_us"] for r in g["samples"] if r["path"] == path and r["mode"] == "control")
        for g in groups]) for path in PATHS}
    traces = {path: diagnostic.device_trace(layer, path, modules, output / f"layer_{layer['layer']}_{path}_trace.json")
              for path in PATHS}
    for path, trace in traces.items():
        if trace["accounting"] != prior["paths"][path]["accounting"]:
            raise AssertionError("Profiler changed lifecycle accounting")
    if cache_entries() != entries:
        raise AssertionError("new Triton specialization appeared in diagnostic execution")
    return {"layer": layer["layer"], "paired_trials": groups,
            "instrumented_minus_control_wall_us": perturbation, "device_traces": traces,
            "scope": "Host stage/API scopes, checkpoint sync and loop residual; separate actual device/runtime traces; no per-stage fences; clocks overlap and must not be added; not primary timing"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("jit", "validate", "bench", "profile"))
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--validated", type=Path)
    parser.add_argument("--steps", type=int, choices=(4, 257), default=257)
    parser.add_argument("--layers", type=int, nargs="+", default=[0, 17, 35])
    parser.add_argument("--prefixes", type=int, nargs="+", default=[4, 128, 130, 257])
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--trials", type=int, default=12)
    args = parser.parse_args()
    prefixes = sorted(set(n for n in args.prefixes if n <= args.steps))
    if (args.warmup < 1 or args.trials < 12 or args.trials % 12 or not prefixes or
            prefixes[0] < 1 or prefixes[-1] != args.steps or
            (args.action in {"bench", "profile"} and args.validated is None)):
        parser.error("requires full warmup, 12n trials, complete positive prefixes and matching proof for measurement")
    if "TRITON_CACHE_DIR" not in os.environ:
        parser.error("set a task-specific TRITON_CACHE_DIR; do not modify the dependency environment")
    cache = Path(os.environ["TRITON_CACHE_DIR"])
    if args.action == "jit" and cache.exists() and any(cache.iterdir()):
        parser.error("first-JIT recording requires an empty isolated cache directory")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-local-comparison-1", "action": f"local-compare-{args.action}", "status": "RUNNING",
              "execution_mode": MODE, "paths": list(PATHS), "consumer": "capacity_kvcache", "page_size": 256,
              "input": str(args.input.resolve()), "input_bytes": args.input.stat().st_size,
              "input_mtime_ns": args.input.stat().st_mtime_ns, "steps": args.steps, "declared_max_append": args.steps,
              "layers": args.layers, "prefixes": prefixes, "triton_cache_dir": str(cache), "results": [],
              "settings": {"warmup": args.warmup, "trials": args.trials}}
    try:
        import triton

        with torch.cuda.device(0), torch.cuda.stream(torch.cuda.default_stream(0)), torch.inference_mode():
            report.update(environment=base.environment(), triton=triton.__version__)
            evidence = torch.load(args.input, map_location="cpu", weights_only=True)
            if (evidence.get("schema") != "kvzap-native-software-loop-delta-input-1" or
                    evidence.get("profile") != "kvzap_native_post_hook" or evidence["window"] != 128 or
                    evidence["context_tokens"] != 4096 or args.steps > evidence["decode_steps"] or not args.layers or
                    len(set(args.layers)) != len(args.layers) or not set(args.layers).issubset(evidence["layers"])):
                raise ValueError("requires saved 4k/native W128 input and unique available layers")
            report.update(profile=evidence["profile"], request_id=evidence["request_id"], context_tokens=4096)
            proof = None
            if args.action in {"bench", "profile"}:
                proof = json.loads(args.validated.read_text())
                base.validate_benchmark_proof(proof, report, action="local-compare-validate", execution_mode=MODE)
                if proof.get("triton") != report["triton"]:
                    raise ValueError("Triton version differs from correctness proof")
                report["validated"] = str(args.validated.resolve())
            modules = base.candidate_modules()
            for layer_id in (args.layers[:1] if args.action == "jit" else args.layers):
                layer = base.prepare_layer(evidence, layer_id, args.steps)
                if (layer["initial"]["keys"].shape[1], layer["initial"]["keys"].shape[-1]) != (8, 128):
                    raise ValueError("requires H8/D128")
                prior = next(r for r in proof["results"] if r["layer"] == layer_id) if proof else None
                if args.action == "jit":
                    result = first_jit(layer, modules)
                elif args.action == "validate":
                    result = validate_layer(evidence, layer, modules)
                elif args.action == "bench":
                    result = measure_layer(layer, modules, prior, prefixes, args.warmup, args.trials)
                else:
                    result = diagnose_layer(layer, modules, prior, prefixes, args.trials, args.output)
                report["results"].append(result)
                del layer
                gc.collect()
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
                (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
                print(json.dumps({args.action: "LAYER_DONE", "layer": layer_id}), flush=True)
            report["measurement_contract"] = {
                "common": "same saved sparse-model trajectory, canonical CPU snapshots and initial KV/Q/new-KV staging excluded for every path; not full-model latency or an independent Full-KV generation",
                "charged": "private initialization/packing, CPU task, checks, KEEP uploads, actual updates, GPU metadata/identity/scratch, common capacity kvcache Consumer, post commit and synchronization",
                "selection": "native post-hook; U1 append only; U>=2 applies prior mature decision at old_extent-129; no future tasks, no selection change or N+1 update",
                "timing": "three paths rotated/reversed in 12n paired groups; fresh state and cold allocator per sample, pre-exercised events, fixed declared capacity equal to steps at every prefix; synchronized cumulative init/requested-prefix wall and CUDA intervals include earlier checkpoints and Host gaps",
                "jit": "fresh-cache first dispatch measured separately with compile/load/first-execution included; full-trajectory warmup before steady samples; no pure compiler-time claim",
                "diagnostics": "separate 12n balanced groups of six control/instrumented variants plus independent full CPU/CUDA traces; Host/runtime/device spans overlap; residual includes unscoped Local counter bookkeeping; profiler does not replace normal timing",
                "memory": "independent single-candidate peak allocated/reserved and release checks; includes 520 KiB Local scratch; shared inputs excluded; no model VRAM or HBM/energy claim",
                "scope": "single request, three layers, BF16 H8/D128 P256/W128, serial default stream; unchanged Full/Batch/Local kernels and Attention; no further optimization",
            }
        report["status"] = "PASS"
    except Exception as error:
        report.update(status="FAIL", error=repr(error))
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({args.action: "PASS", "output": str(args.output)}), flush=True)


if __name__ == "__main__":
    main()
