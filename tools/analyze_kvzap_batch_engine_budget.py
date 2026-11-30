#!/usr/bin/env python3
"""Offline C budgets from frozen B evidence; no torch, GPU or hardware claim.

Keep B's initialization and software/Consumer policy. Replace only the local
tail executor. Unknown retained software and handoff costs are sensitivity
coordinates, never subtracted from measured Host spans or Profiler totals.
Handoff excludes control-byte service already charged to the executor; retained
software excludes the local metadata updates delegated to that executor.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics


def summary(values):
    return {"median": statistics.median(values), "min": min(values), "max": max(values), "trials": values}


def reconstruct(validation):
    """Reconstruct actual native tasks and check them against frozen pool writes."""
    paths = validation["paths"]
    checks = paths["batch_paged"]["checks"]
    first = checks[0]["lengths"]
    heads = len(first)
    previous = [n - 1 for n in first]  # U1 only appends; post0 already selected.
    cold = [(n - 128) // 256 * 256 for n in previous]
    tasks, seals = [], []
    for call, row in enumerate(checks, 1):
        if row["call_index"] != call:
            raise ValueError("nonconsecutive native calls")
        lengths = row["lengths"]
        drops = [old + 1 - new for old, new in zip(previous, lengths)]
        if any(d not in (0, 1) for d in drops) or (call == 1 and any(drops)):
            raise ValueError("task is not the declared single-maturity native profile")
        counts = [n - c for n, c in zip(lengths, cold)]
        promote = [(n - 129) // 256 * 256 for n in counts]
        if any(not 129 <= n <= 385 for n in counts) or any(p not in (0, 256) for p in promote):
            raise ValueError("native bounded-tail or seal invariant failed")
        for h, p in enumerate(promote):
            if p:
                seals.append({"call": call, "head": h, "pages": p // 256})
        n = sum(counts)
        # Conservative same-task implementation: rewrite every valid tail row.
        # Read kept old K/V + actual new K/V, write all valid K/V and positions.
        kv_read = kv_write = n * 512
        position_read, position_write = (n - heads) * 8, n * 8
        tasks.append({"call": call, "output_records": n, "per_head_output_records": counts,
                      "mature_drops": sum(drops), "kv_read_bytes": kv_read, "kv_write_bytes": kv_write,
                      "position_read_bytes": position_read, "position_write_bytes": position_write,
                      "logical_rw_bytes": kv_read + kv_write + position_read + position_write})
        cold = [c + p for c, p in zip(cold, promote)]
        previous = lengths
    account = paths["batch_paged"]["accounting"]
    write = sum(t["kv_write_bytes"] for t in tasks)
    if (write != account["total_logical_kv_write_bytes"]["tail_write"] or
            write != paths["paged"]["accounting"]["total_logical_kv_write_bytes"]["tail_write"] or
            [n // 256 for n in cold] != account["cold_pages"]):
        raise ValueError("reconstructed tasks disagree with frozen B accounting")
    return tasks, seals


def analyze(validation, benchmark, retained, handoff, bandwidth, extra_init, control_bytes):
    if validation["status"] != "PASS" or benchmark["status"] != "PASS":
        raise ValueError("C requires completed B validation and measurement")
    for key in ("input", "input_bytes", "input_mtime_ns", "profile", "request_id", "environment", "paths",
                "execution_mode", "consumer", "steps", "layers", "declared_max_append", "page_size"):
        if validation[key] != benchmark[key]:
            raise ValueError(f"B evidence mismatch: {key}")
    if validation["execution_mode"] != "native_batch_lifecycle_v1" or validation["steps"] != 257:
        raise ValueError("this C analysis uses the frozen 257-step native B contract")
    result = []
    for val, bench in zip(validation["results"], benchmark["results"]):
        if val["layer"] != bench["layer"]:
            raise ValueError("layer order differs")
        tasks, seals = reconstruct(val)
        n = len(tasks)
        payload = sum(t["logical_rw_bytes"] for t in tasks)
        traffic = payload + n * control_bytes
        # Whole-trial clocks only: no device/Host overlap or cross-run subtraction.
        groups = [{s["path"]: s for s in g["samples"]} for g in bench["trial_groups"]]
        measured, ceilings = {}, {}
        for prefix in benchmark["prefixes"]:
            rows = {p: [next(r["synchronized_wall_us"] for r in g[p]["prefixes"]
                             if r["decode_calls"] == prefix) for g in groups]
                    for p in ("full", "index", "batch_paged")}
            initial = [g["batch_paged"]["initialization"]["synchronized_wall_us"] for g in groups]
            measured[str(prefix)] = {p: summary(values) for p, values in rows.items()}
            ceilings[str(prefix)] = {
                p: summary([(t - i) / prefix for t, i in zip(values, initial)])
                for p, values in rows.items()}
        initial = [g["batch_paged"]["initialization"]["synchronized_wall_us"] for g in groups]
        cases = []
        for r in retained:
            for h in handoff:
                for bw in bandwidth:
                    # GB/s is decimal: 1 GB/s = 1000 B/us. Effective throughput
                    # already includes local stalls, sharing and amplification.
                    service_us = traffic / (bw * 1000)
                    total = [i + extra_init + n * (r + h) + service_us for i in initial]
                    targets = {}
                    for path in ("full", "index", "batch_paged"):
                        reference = measured[str(n)][path]["trials"]
                        available = [t - i - extra_init - n * (r + h) for t, i in zip(reference, initial)]
                        required = [traffic / (a * 1000) if a > 0 else None for a in available]
                        targets[path] = {
                            "wins_in_frozen_8_targets": sum(t < ref for t, ref in zip(total, reference)),
                            "net_saving_us": summary([ref - t for t, ref in zip(total, reference)]),
                            "blocked_even_infinite_bandwidth": sum(a <= 0 for a in available),
                            "required_bandwidth_gbps": required,
                            "all_targets_required_bandwidth_gbps": max(required) if all(a > 0 for a in available) else None,
                        }
                    cases.append({"retained_software_consumer_us_per_step": r,
                                  "submit_complete_visibility_us_per_step": h,
                                  "effective_engine_gbps": bw,
                                  "engine_service_us_per_step": service_us / n,
                                  "modeled_total_us": summary(total), "targets": targets})
        result.append({"layer": val["layer"], "tasks": tasks, "seals": seals,
                       "logical_payload_rw_bytes": payload, "modeled_control_rw_bytes": n * control_bytes,
                       "measured_total_us": measured,
                       "post_init_all_work_ceiling_us_per_step": ceilings,
                       "scenarios": cases})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--benchmark", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--retained-us", nargs="+", type=float, default=[30, 50, 70, 90])
    parser.add_argument("--handoff-us", nargs="+", type=float, default=[1, 5, 10],
                        help="extra submit/completion/visibility latency, excluding already modeled control-byte service")
    parser.add_argument("--bandwidth-gbps", nargs="+", type=float, default=[10, 25, 50, 100, 200])
    parser.add_argument("--extra-init-us", type=float, default=20)
    args = parser.parse_args()
    if (min(args.retained_us + args.handoff_us + [args.extra_init_us]) < 0 or
            min(args.bandwidth_gbps) <= 0):
        parser.error("costs must be nonnegative and bandwidth positive")
    validation, benchmark = (json.loads(p.read_text()) for p in (args.validation, args.benchmark))
    # Example finite descriptor/state/completion contract; not a frozen ABI.
    control = {"descriptor_read_bytes": 128, "completion_write_bytes": 32,
               # Preserve B's int64 row-base/capacity/cold/tail and int32 length.
               "eight_head_state_read_bytes": 8 * (8 + 8 + 8 + 8),
               "eight_head_state_write_bytes": 8 * (8 + 8 + 4)}
    rows = analyze(validation, benchmark, args.retained_us, args.handoff_us,
                   args.bandwidth_gbps, args.extra_init_us, sum(control.values()))
    buffers = [{"parallel_heads": g, "records_per_chunk": q, "buffers_per_head": 2,
                "data_bytes": g * 2 * q * (512 + 8)} for g in (1, 2, 4, 8) for q in (16, 32, 64)]
    args.output.mkdir(parents=True, exist_ok=False)
    report = {
        "schema": "kvzap-batch-engine-budget-1", "status": "COMPLETE_OFFLINE_ANALYSIS",
        "sources": {"validation": str(args.validation), "benchmark": str(args.benchmark)},
        "assumptions_proposed": {
            "formula": "I_B + extra_init + N*(retained_software_consumer + submit_complete_visibility) + logical_RW/effective_engine_bandwidth",
            "initialization": "B initialization retained per trial; additional engine initialization parameter is charged",
            "extra_init_us": args.extra_init_us, "control_rw_bytes_per_task": control,
            "execution": "serial ready native tasks, valid full-tail streaming rewrite, same P256 layout/sidecar/capacity Consumer; no delayed DROP or inter-step/Attention overlap",
            "effective_bandwidth": "combined logical read+write processing rate including local stalls, memory sharing and transaction amplification; not peak HBM bandwidth; do not add the same efficiency penalty twice",
            "grid": "all retained/handoff/rate values are sensitivity coordinates, not measured or platform-validated forecasts",
            "buffer": "chunked in-place left compaction reads each chunk before writing; table excludes queues/new KV/ports/CDC/ECC/inflight additions and is not an SRAM lower bound",
        },
        "unknown": ["ordinary 257-step retained software/Consumer split", "target shared-HBM access and GPU visibility",
                    "measured submit/completion overhead", "transaction amplification/arbitration", "effective executor throughput",
                    "area/frequency/SRAM ports", "actual GPU and engine energy", "same-task fused-GPU cost"],
        "results": rows, "buffer_sensitivity_proposed": buffers,
        "scope": "conditional budget only; no GPU optimization, new model/GPU/RTL experiment, measured acceleration, area or energy result",
    }
    (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"status": report["status"], "layers": [r["layer"] for r in rows], "output": str(args.output)}))


if __name__ == "__main__":
    main()
