#!/usr/bin/env python3
"""Check and measure real native-KVzap Decode trajectories with persistent KV.

The three candidates consume exactly the same saved selection and Q/K/V. This
is a replay experiment, not a replacement of the model's native cache. Dense
source snapshots are staged one layer at a time and excluded from execution
timing; their substantial resident-memory cost is reported separately.
"""

from __future__ import annotations

import argparse
import gc
import json
from pathlib import Path
import sys
import time

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.run_kvzap_software_loop import iter_native_frames, load_research
from tools.run_kvzap_gather_baseline import environment, summarize


PATHS = ("boolean", "index", "persistent")


def balanced_orders(names, trials):
    """Rotate and reverse three candidates instead of fixing the middle one."""
    names = tuple(names)
    if len(names) != 3 or len(set(names)) != 3:
        raise ValueError("this comparison requires three distinct candidates")
    cycle = [names[i:] + names[:i] for i in range(3)]
    cycle += [order[::-1] for order in cycle]
    return [cycle[i % 6] for i in range(trials)]


def selected_prefixes(values, available):
    prefixes = sorted(set(values))
    if not prefixes or prefixes[0] < 1 or prefixes[-1] > available:
        raise ValueError(f"prefixes must be positive and within {available} real Decode calls")
    return prefixes


def load_layer(evidence, layer, max_steps, device="cuda", position_mode="python", write_mode="concat"):
    """Validate native boundaries and stage contiguous sources for one layer."""
    ref = load_research("sparse_kv")
    adapter = None
    initial = None
    steps = []
    previous_tokens = previous_buffer = 0
    for frame in iter_native_frames(evidence, layer):
        call = frame["call_index"]
        if call > max_steps:
            break
        heads, tokens = frame["keys"].shape[1:3]
        if adapter is None:
            adapter = ref.NativeKVzapAdapter(evidence["sequence_instance"], layer, heads)
        current = adapter.observe_attention(total_tokens=tokens, new_positions=frame["new_positions"],
                                            masked_indices=frame["masked_before"])
        selected = ref.native_selected(frame["masked_before"], heads, tokens)
        protected = torch.zeros_like(selected)
        protected[:, previous_tokens - previous_buffer:] = True
        if not torch.equal(current.selected, selected) or not torch.equal(current.protected, protected):
            raise AssertionError("native current selection/protection boundary differs")
        if not torch.equal(frame["selected"], selected) or not torch.equal(frame["protected"], protected):
            raise AssertionError("saved current snapshot differs from native indices")
        if frame["query_position"] != tokens - 1:
            raise ValueError("only the latest single Query is supported")
        post = adapter.observe_post_hook(**frame["post_hook"])
        post_selected = ref.native_selected(frame["post_hook"]["masked_indices"], heads, tokens)
        post_protected = torch.zeros_like(selected)
        previous_buffer = frame["post_hook"]["score_buffer_length"]
        if previous_buffer:
            post_protected[:, -previous_buffer:] = True
        if not torch.equal(post.selected, post_selected) or not torch.equal(post.protected, post_protected):
            raise AssertionError("native post-hook selection/protection boundary differs")
        if not torch.equal(frame["post_selected"], post_selected) or not torch.equal(frame["post_protected"], post_protected):
            raise AssertionError("saved post-hook snapshot differs from native indices")
        keys, values = (frame[name].to(device).contiguous() for name in ("keys", "values"))
        if keys.dtype != torch.bfloat16 or values.dtype != keys.dtype:
            raise ValueError("this numerical protocol requires BF16 K/V")
        if call == 0:
            initial = {"keys": keys, "values": values, "selected": post_selected,
                       "tokens": tokens, "post_protected_counts": post_protected.sum(1).tolist()}
        else:
            new_positions = tuple(frame["new_positions"].reshape(-1).tolist())
            if len(new_positions) != 1:
                raise ValueError("this first Decode profile requires one new record per head")
            steps.append({"keys": keys, "values": values,
                          "query": frame["query"].to(device), "mask": selected.to(device),
                          "selected_cpu": selected, "post_selected_cpu": post_selected,
                          "new_keys": keys[:, :, -1:].contiguous(),
                          "new_values": values[:, :, -1:].contiguous(),
                          "new_positions": new_positions, "scale": frame["scale"],
                          "label": {"layer": layer, "call_index": call,
                                    "query_position": frame["query_position"],
                                    "lengths": selected.sum(1).tolist(),
                                    "protected_counts": protected.sum(1).tolist(),
                                    "post_protected_counts": post_protected.sum(1).tolist(),
                                    "snapshot_version": current.version, "supersedes": current.supersedes}})
        previous_tokens = tokens
    if initial is None or len(steps) != max_steps:
        raise ValueError("saved input does not cover the requested complete Decode prefix")
    return {"layer": layer, "initial": initial, "steps": steps,
            "position_mode": position_mode, "write_mode": write_mode}


def initial_packed(layer, persistent):
    initial = layer["initial"]
    return persistent.pack_initial(initial["keys"], initial["values"], initial["selected"],
                                   position_mode=layer.get("position_mode", "python"))


def position_tuples(positions):
    """Materialize positions only in untimed correctness checks, never updates."""
    return tuple(tuple(row.tolist()) if isinstance(row, torch.Tensor) else row for row in positions)


def check_same_packed(left, right, *, same_copy_operations=True):
    if (position_tuples(left.positions) != position_tuples(right.positions) or
            left.lengths != right.lengths or (same_copy_operations and left.copy_bytes != right.copy_bytes) or
            not torch.equal(left.keys, right.keys) or not torch.equal(left.values, right.values)):
        raise AssertionError("position variants differ in K/V, positions, lengths or copy accounting")


def pack_for_step(path, previous, step, ops, persistent, write_mode="concat"):
    """All candidate-specific preparation here belongs inside timed execution."""
    if path == "persistent":
        selectors = persistent.transition_selection(previous.positions, step["selected_cpu"], step["new_positions"])
        result = persistent.update_packed(previous, selectors, step["new_keys"], step["new_values"],
                                          step["new_positions"], write_mode=write_mode)
        return result, result.copy_bytes
    rows_k = step["keys"].view(-1, step["keys"].shape[-1])
    rows_v = step["values"].view_as(rows_k)
    flat_mask = step["mask"].flatten()
    keys, values = (ops.boolean_gather(rows_k, rows_v, flat_mask) if path == "boolean" else
                    ops.index_gather(rows_k, rows_v, ops.selection_indices(flat_mask)))
    return (keys, values), {"gather": keys.numel() * keys.element_size() * 2}


def run_sequence(layer, path, n, ops, persistent, checkpoint=None):
    """Run one fresh trajectory; DROP removal is paid by the next real update."""
    previous = None
    copied = {}
    initial = layer["initial"]
    if path == "persistent":
        previous = initial_packed(layer, persistent)
        copied.update(previous.copy_bytes)
    if checkpoint is not None:
        checkpoint(0)
    records = []
    output = None
    for number, step in enumerate(layer["steps"][:n], 1):
        packed, counts = pack_for_step(path, previous, step, ops, persistent, layer.get("write_mode", "concat"))
        if path == "persistent":
            previous = packed
            keys, values = packed.keys, packed.values
        else:
            keys, values = packed
        for name, count in counts.items():
            copied[name] = copied.get(name, 0) + count
        metadata = ops.prepare_attention_metadata(step["mask"])
        output = ops.flash_attention_prepared(step["query"], keys, values, *metadata, step["scale"])
        # Algorithm post-hook output is an input to this replay. Logical commit
        # names the exact next-state snapshot; physical removal can wait until
        # the next update. Never recompute a selection or compact a phantom N+1.
        committed_snapshot = step["post_selected_cpu"]
        records.append({"decode_calls": number, "copy_bytes": dict(copied),
                        "logical_post_tokens": committed_snapshot.shape[1]})
        if checkpoint is not None:
            checkpoint(number)
    return {"copy_prefixes": records, "_live": (previous, packed, output)}


def check_layer(layer, ops, persistent):
    attention = load_research("sparse_kv_attention")
    initial = layer["initial"]
    previous = initial_packed(layer, persistent)
    python_reference = None
    if layer.get("position_mode", "python") == "tensor" or layer.get("write_mode", "concat") == "direct":
        python_reference = persistent.pack_initial(initial["keys"], initial["values"], initial["selected"])
        check_same_packed(previous, python_reference)
    expected_positions = tuple(tuple(torch.where(row)[0].tolist()) for row in initial["selected"])
    if position_tuples(previous.positions) != expected_positions:
        raise AssertionError("initial Record ID/position mapping differs")
    expected_k = torch.cat([initial["keys"][0, h, row.to(initial["keys"].device)]
                            for h, row in enumerate(initial["selected"])]).unsqueeze(1)
    expected_v = torch.cat([initial["values"][0, h, row.to(initial["values"].device)]
                            for h, row in enumerate(initial["selected"])]).unsqueeze(1)
    if not torch.equal(previous.keys, expected_k) or not torch.equal(previous.values, expected_v):
        raise AssertionError("initial post-prefill K/V packing differs from raw selection")
    del expected_k, expected_v
    results = []
    for step in layer["steps"]:
        checks = {}
        for path in PATHS:
            packed, counts = pack_for_step(path, previous, step, ops, persistent, layer.get("write_mode", "concat"))
            if path == "persistent":
                positions = tuple(tuple(torch.where(row)[0].tolist()) for row in step["selected_cpu"])
                if position_tuples(packed.positions) != position_tuples(packed.serials) or position_tuples(packed.positions) != positions:
                    raise AssertionError("persistent K/V Record ID/original-position mapping differs")
                if python_reference is not None:
                    legacy_selectors = persistent.transition_selection(
                        python_reference.positions, step["selected_cpu"], step["new_positions"])
                    tensor_selectors = persistent.transition_selection(
                        previous.positions, step["selected_cpu"], step["new_positions"])
                    if not all(torch.equal(a, b) for a, b in zip(legacy_selectors, tensor_selectors)):
                        raise AssertionError("Tensor and Python historical row selectors differ")
                    python_reference = persistent.update_packed(
                        python_reference, legacy_selectors, step["new_keys"], step["new_values"], step["new_positions"])
                    check_same_packed(packed, python_reference,
                                      same_copy_operations=layer.get("write_mode", "concat") == "concat")
                previous = packed
                keys, values = packed.keys, packed.values
            else:
                keys, values = packed
            lengths = tuple(step["label"]["lengths"])
            stats = attention.validate_attention(step["query"], step["keys"], step["values"],
                                                  step["selected_cpu"], keys, values, lengths, step["scale"])
            metadata = ops.prepare_attention_metadata(step["mask"])
            actual = ops.flash_attention_prepared(step["query"], keys, values, *metadata, step["scale"])
            reference_consumer = attention.flash_attention(step["query"], keys, values, lengths, step["scale"])
            if not torch.equal(actual, reference_consumer):
                raise AssertionError("prepared Consumer differs from validated FA entry")
            if path == "persistent" and python_reference is not None:
                legacy_output = ops.flash_attention_prepared(
                    step["query"], python_reference.keys, python_reference.values, *metadata, step["scale"])
                if not torch.equal(actual, legacy_output):
                    raise AssertionError("Tensor position mode changed Attention output")
                stats["python_reference_exact"] = True
                if layer.get("write_mode", "concat") == "direct":
                    payload = keys.numel() * keys.element_size() * 2
                    if counts != {"initial_gather": 0, "old_filter": 0, "head_concat": 0,
                                  "flatten_concat": 0, "direct_write": payload}:
                        raise AssertionError("direct write copy accounting differs from one output payload")
                    stats["direct_write_payload_exact"] = True
            stats.update({"prepared_consumer_exact": True, "copy_bytes": counts,
                          "position_mapping_exact": True})
            checks[path] = stats
        results.append({**step["label"], "checks": checks})
        print(json.dumps({"correctness": "PASS", "layer": layer["layer"], "decode_calls": step["label"]["call_index"]}), flush=True)
    return {"layer": layer["layer"], "initial_records": sum(map(len, expected_positions)),
            "initial_post_protected_counts": initial["post_protected_counts"], "results": results}


def measure_sequences(functions, prefixes, warmup, trials, orders=None):
    """Measure fresh full trajectories and real cumulative prefix checkpoints.

    Each checkpoint synchronizes: this intentionally conservative serial replay
    adds a common checkpoint barrier. Prefix wall/event includes prior barriers;
    no component-median sum or future-output-aware scheduling is used.
    """
    orders = balanced_orders(tuple(functions), trials) if orders is None else orders
    for _ in range(warmup):
        for name in functions:
            result = functions[name](None)
            del result
    torch.cuda.synchronize()
    events = {(trial, name): [torch.cuda.Event(enable_timing=True) for _ in range(len(prefixes) + 2)]
              for trial in range(trials) for name in functions}
    for group in events.values():
        for event in group:
            event.record()
    torch.cuda.synchronize()
    groups = []
    samples = {name: {n: [] for n in prefixes} for name in functions}
    for trial, order in enumerate(orders):
        group = {"trial_index": trial, "order": list(order), "utc_start_ns": time.time_ns(), "samples": []}
        for name in order:
            torch.cuda.synchronize()
            event_group = events[trial, name]
            event_group[0].record()
            utc_start = time.time_ns()
            before = time.perf_counter_ns()
            checkpoints = []
            initialization = []

            def checkpoint(number):
                if number != 0 and number not in prefixes:
                    return
                event = event_group[1 if number == 0 else prefixes.index(number) + 2]
                event.record()
                event.synchronize()
                elapsed_ns = time.perf_counter_ns() - before
                row = {"path": name, "decode_calls": number, "utc_start_ns": utc_start,
                       "utc_end_ns": time.time_ns(), "wall_elapsed_ns": elapsed_ns,
                       "cuda_interval_us": event_group[0].elapsed_time(event) * 1000,
                       "synchronized_wall_us": elapsed_ns / 1000}
                if number == 0:
                    initialization.append(row)
                else:
                    checkpoints.append(row)
                    samples[name][number].append(row)

            result = functions[name](checkpoint)
            if [row["decode_calls"] for row in checkpoints] != prefixes:
                raise AssertionError("timed trajectory did not produce every requested real prefix")
            group["samples"].append({"path": name, "prefixes": checkpoints,
                                     "initialization": initialization,
                                     "copy_prefixes": result["copy_prefixes"]})
            del result
        group["utc_end_ns"] = time.time_ns()
        groups.append(group)
    summaries = {name: [{"decode_calls": n,
                        "cuda_interval_us": summarize([r["cuda_interval_us"] for r in rows]),
                        "synchronized_wall_us": summarize([r["synchronized_wall_us"] for r in rows]),
                        "average_wall_us_per_decode": summarize([r["synchronized_wall_us"] / n for r in rows])}
                       for n, rows in data.items()] for name, data in samples.items()}
    return summaries, groups


def memory_sequence(function):
    gc.collect()
    torch.cuda.synchronize()
    torch.cuda.empty_cache()
    baseline = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    torch.cuda.reset_peak_memory_stats()
    result = function(None)
    torch.cuda.synchronize()
    peak = {"allocated": torch.cuda.max_memory_allocated(), "reserved": torch.cuda.max_memory_reserved()}
    end = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    copied = result["copy_prefixes"][-1]["copy_bytes"]
    del result
    return {"baseline_bytes": baseline, "peak_bytes": peak, "end_with_last_state_bytes": end,
            "peak_increment_bytes": {key: peak[key] - baseline[key] for key in baseline},
            "logical_kv_copy_payload_bytes": copied,
            "scope": "resident replay sources/Q/masks/new-KV retained; one fresh sequence; not model cache memory or HBM counters"}


def benchmark_layer(layer, prefixes, ops, persistent, warmup, trials, compare_position_modes=False,
                    compare_write_modes=False):
    functions = {path: (lambda callback, path=path: run_sequence(layer, path, max(prefixes), ops, persistent, callback))
                 for path in PATHS}
    timing, groups = measure_sequences(functions, prefixes, warmup, trials)
    initialization = {path: {
        "cuda_interval_us": summarize([sample["initialization"][0]["cuda_interval_us"]
                                        for group in groups for sample in group["samples"] if sample["path"] == path]),
        "synchronized_wall_us": summarize([sample["initialization"][0]["synchronized_wall_us"]
                                            for group in groups for sample in group["samples"] if sample["path"] == path]),
    } for path in PATHS}
    memory = {path: [{"decode_calls": n, **memory_sequence(
        lambda callback, path=path, n=n: run_sequence(layer, path, n, ops, persistent, callback))}
                    for n in prefixes] for path in PATHS}
    result = {"layer": layer["layer"], "timing": timing, "initialization_timing": initialization,
              "trial_groups": groups, "memory": memory}
    if compare_position_modes:
        variants = {mode: {**layer, "position_mode": mode} for mode in ("python", "tensor")}
        functions = {mode: (lambda callback, variant=variant: run_sequence(
            variant, "persistent", max(prefixes), ops, persistent, callback)) for mode, variant in variants.items()}
        orders = [("python", "tensor") if i % 2 == 0 else ("tensor", "python") for i in range(trials)]
        timing, groups = measure_sequences(functions, prefixes, warmup, trials, orders)
        for group in groups:
            a, b = group["samples"]
            if a["copy_prefixes"] != b["copy_prefixes"]:
                raise AssertionError("position modes executed different K/V copy operations")
        result["position_mode_comparison"] = {
            "timing": timing, "paired_trial_groups": groups, "copy_accounting_exact": True,
            "scope": "fresh Python/Tensor persistent trajectories alternate order; same selected K/V write_mode, FA and prefix checkpoints; position/index work and uploads charged; not the three-path comparison or profiler timing"}
    if compare_write_modes:
        variants = {mode: {**layer, "write_mode": mode} for mode in ("concat", "direct")}
        functions = {mode: (lambda callback, variant=variant: run_sequence(
            variant, "persistent", max(prefixes), ops, persistent, callback)) for mode, variant in variants.items()}
        orders = [("concat", "direct") if i % 2 == 0 else ("direct", "concat") for i in range(trials)]
        timing, groups = measure_sequences(functions, prefixes, warmup, trials, orders)
        for group in groups:
            samples = {sample["path"]: sample for sample in group["samples"]}
            for concat, direct in zip(samples["concat"]["copy_prefixes"], samples["direct"]["copy_prefixes"]):
                if (concat["decode_calls"] != direct["decode_calls"] or
                        concat["logical_post_tokens"] != direct["logical_post_tokens"] or
                        sum(direct["copy_bytes"].values()) > sum(concat["copy_bytes"].values())):
                    raise AssertionError("write comparison differs in trajectory or expected copy reduction")
        result["write_mode_comparison"] = {
            "timing": timing, "paired_trial_groups": groups, "logical_copy_payload_reduced": True,
            "scope": "fresh concat/direct persistent trajectories alternate order; same CPU Tensor position mode, snapshots, source and FA; destination allocation/layout and all copy submissions charged; copy payload is logical, not HBM counters"}
    return result


CPU_STAGES = {"cpu_selection", "cpu_index_processing", "cpu_position_update", "cpu_output_layout"}
GPU_STAGES = {"initial_pack", "index_upload", "old_filter", "head_concat", "flatten_concat",
              "attention_metadata", "attention", "allocate_output", "direct_write"}


class StageRecorder:
    """Host spans and submission-inclusive CUDA intervals without per-stage fences."""

    def __init__(self, maximum_gpu_calls, *, cpu_stages=None, gpu_stages=None):
        self.cpu_stages = CPU_STAGES if cpu_stages is None else set(cpu_stages)
        self.gpu_stages = GPU_STAGES if gpu_stages is None else set(gpu_stages)
        self.events = [(torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True))
                       for _ in range(maximum_gpu_calls)]
        for start, end in self.events:
            start.record()
            end.record()
        torch.cuda.synchronize()
        self.rows = []
        self.step = 0
        self.used = 0

    def __call__(self, label, function):
        if label not in self.cpu_stages | self.gpu_stages:
            raise ValueError(f"unregistered diagnostic stage: {label}")
        pair = None
        if label in self.gpu_stages:
            pair = self.events[self.used]
            self.used += 1
            pair[0].record()
        before = time.perf_counter_ns()
        result = function()
        elapsed = time.perf_counter_ns() - before
        if pair is not None:
            pair[1].record()
        self.rows.append({"decode_call": self.step, "stage": label,
                          "host_wall_us": elapsed / 1000, "event_index": None if pair is None else self.used - 1})
        return result

    def resolve(self):
        # The enclosing whole-trajectory end event has already synchronized.
        for row in self.rows:
            index = row.pop("event_index")
            row["cuda_interval_us"] = None if index is None else self.events[index][0].elapsed_time(self.events[index][1]) * 1000
        return self.rows


def run_profile_sequence(layer, n, ops, persistent, measure, observe=None):
    """Same update and Attention operations, with optional diagnostic boundaries."""
    previous = measure("initial_pack", lambda: initial_packed(layer, persistent))
    copied = dict(previous.copy_bytes)
    records = []
    for number, step in enumerate(layer["steps"][:n], 1):
        if isinstance(measure, StageRecorder):
            measure.step = number
        selectors = measure("cpu_selection", lambda: persistent.transition_selection(
            previous.positions, step["selected_cpu"], step["new_positions"]))
        previous = persistent.update_packed(previous, selectors, step["new_keys"], step["new_values"],
                                            step["new_positions"], measure=measure,
                                            write_mode=layer.get("write_mode", "concat"))
        metadata = measure("attention_metadata", lambda: ops.prepare_attention_metadata(step["mask"]))
        output = measure("attention", lambda: ops.flash_attention_prepared(
            step["query"], previous.keys, previous.values, *metadata, step["scale"]))
        for label, count in previous.copy_bytes.items():
            copied[label] = copied.get(label, 0) + count
        records.append({"decode_calls": number, "copy_bytes": dict(copied),
                        "logical_post_tokens": step["post_selected_cpu"].shape[1]})
        if observe is not None:
            observe(number, previous, output)
    return {"copy_prefixes": records, "_live": (previous, previous, output)}


def validate_profile_path(layer, n, ops, persistent, measure=None):
    """Check the actual hooked path against ordinary updates before diagnostic timing."""
    initial = layer["initial"]
    plain = initial_packed(layer, persistent)
    results = []
    if measure is None:
        heads = len(initial["post_protected_counts"])
        measure = StageRecorder(1 + n * (3 * heads + 3))

    def observe(number, hooked, actual):
        nonlocal plain
        step = layer["steps"][number - 1]
        plain, _ = pack_for_step("persistent", plain, step, ops, persistent, layer.get("write_mode", "concat"))
        positions = tuple(tuple(torch.where(row)[0].tolist()) for row in step["selected_cpu"])
        if (position_tuples(plain.positions) != position_tuples(hooked.positions) or position_tuples(hooked.positions) != positions or
                plain.lengths != hooked.lengths or plain.copy_bytes != hooked.copy_bytes or
                not torch.equal(plain.keys, hooked.keys) or not torch.equal(plain.values, hooked.values)):
            raise AssertionError("hooked update differs from ordinary K/V, position or copy accounting")
        metadata = ops.prepare_attention_metadata(step["mask"])
        expected = ops.flash_attention_prepared(step["query"], plain.keys, plain.values, *metadata, step["scale"])
        if not torch.equal(actual, expected) or not bool(torch.isfinite(actual).all()):
            raise AssertionError("hooked Attention differs from ordinary validated Consumer")
        results.append({"decode_call": number, "kv_exact": True, "positions_exact": True,
                        "attention_exact": True, "copy_accounting_exact": True})
    result = run_profile_sequence(layer, n, ops, persistent, measure, observe)
    if isinstance(measure, StageRecorder):
        torch.cuda.synchronize()
    del result
    return results


def profile_stage_totals(rows):
    totals = {}
    for row in rows:
        total = totals.setdefault(row["stage"], {"calls": 0, "host_wall_us": 0.0, "cuda_interval_us": None})
        total["calls"] += 1
        total["host_wall_us"] += row["host_wall_us"]
        if row["cuda_interval_us"] is not None:
            total["cuda_interval_us"] = (total["cuda_interval_us"] or 0.0) + row["cuda_interval_us"]
    return totals


def profile_trial(layer, mode, n, ops, persistent):
    heads = len(layer["initial"]["post_protected_counts"])
    recorder = StageRecorder(1 + n * (3 * heads + 3)) if mode == "instrumented" else None
    start, end = (torch.cuda.Event(enable_timing=True) for _ in range(2))
    start.record()
    end.record()
    torch.cuda.synchronize()
    start.record()
    utc_start = time.time_ns()
    before = time.perf_counter_ns()
    result = (run_sequence(layer, "persistent", n, ops, persistent) if recorder is None else
              run_profile_sequence(layer, n, ops, persistent, recorder))
    end.record()
    before_sync = time.perf_counter_ns()
    end.synchronize()
    after = time.perf_counter_ns()
    row = {"path": mode, "utc_start_ns": utc_start, "utc_end_ns": time.time_ns(),
           "whole_wall_us": (after - before) / 1000,
           "whole_cuda_interval_us": start.elapsed_time(end) * 1000,
           "ending_sync_host_us": (after - before_sync) / 1000,
           "copy_bytes": result["copy_prefixes"][-1]["copy_bytes"]}
    if recorder is not None:
        row["stage_rows"] = recorder.resolve()
        row["stage_totals"] = profile_stage_totals(row["stage_rows"])
        row["pure_cpu_host_us"] = sum(v["host_wall_us"] for k, v in row["stage_totals"].items() if k in CPU_STAGES)
        row["unassigned_host_us"] = row["whole_wall_us"] - sum(v["host_wall_us"] for v in row["stage_totals"].values())
    del result
    return row


def profiler_operation_rows(averages):
    """Extract supported profiler fields without inventing missing device timing."""
    rows = []
    for event in averages:
        device_total = getattr(event, "device_time_total", None)
        if device_total is None:
            device_total = getattr(event, "cuda_time_total", None)
        rows.append({"name": event.key, "calls": event.count,
                     "device_type": str(getattr(event, "device_type", "Unknown")),
                     "cpu_total_us": event.cpu_time_total, "cpu_self_us": event.self_cpu_time_total,
                     "device_total_us": device_total})
    return rows


def profiler_trace_device_activities(trace):
    """Classify actual kernel/copy/memset records, excluding GPU annotation ranges."""
    categories = {"kernel", "gpu_memcpy", "gpu_memset"}
    counts = {category: 0 for category in categories}
    durations = {category: 0.0 for category in categories}
    activities = {}
    annotation_count = 0
    for event in trace["traceEvents"]:
        if event.get("ph") != "X":
            continue
        category = event.get("cat")
        if category == "gpu_user_annotation":
            annotation_count += 1
        if category not in categories:
            continue
        duration = float(event["dur"])
        counts[category] += 1
        durations[category] += duration
        row = activities.setdefault((category, event["name"]), {
            "category": category, "name": event["name"], "calls": 0, "duration_us": 0.0})
        row["calls"] += 1
        row["duration_us"] += duration
    return {"device_leaf_activity_count": sum(counts.values()),
            "kernel_activity_count": counts["kernel"], "kernel_duration_us": durations["kernel"],
            "memcpy_activity_count": counts["gpu_memcpy"], "memcpy_duration_us": durations["gpu_memcpy"],
            "memset_activity_count": counts["gpu_memset"], "memset_duration_us": durations["gpu_memset"],
            "excluded_gpu_annotation_count": annotation_count,
            "device_leaf_activities": sorted(activities.values(), key=lambda row: row["duration_us"], reverse=True)}


def profiler_trace_stage_activities(trace, prefix="kvzap_batch::"):
    """Attribute asynchronous leaf work through its submitting CPU operation.

    Stage annotations must be non-nested ``prefix + call + '::' + label`` on
    the submitting CPU thread. Device timestamps are never compared to CPU
    scope timestamps: External id, or runtime correlation as a fallback, links
    each device activity to that thread's scope. Missing links stay unassigned.
    CPU scope, runtime API and device activity durations are separate clocks.
    """
    from bisect import bisect_right

    events = [event for event in trace["traceEvents"] if event.get("ph") == "X"]
    scopes = {}
    for event in events:
        if event.get("cat") != "user_annotation" or not event.get("name", "").startswith(prefix):
            continue
        call, separator, label = event["name"][len(prefix):].partition("::")
        if not separator or not call.isdecimal() or not label:
            continue
        owner = (int(call), label)
        scopes.setdefault((event["pid"], event["tid"]), []).append(
            (float(event["ts"]), float(event["ts"]) + float(event["dur"]), owner, event))
    for thread in scopes:
        scopes[thread].sort(key=lambda row: row[0])
    starts = {thread: [row[0] for row in rows] for thread, rows in scopes.items()}

    def cpu_scope(event):
        thread = (event.get("pid"), event.get("tid"))
        rows = scopes.get(thread, ())
        index = bisect_right(starts.get(thread, ()), float(event.get("ts", 0))) - 1
        if index >= 0 and float(event["ts"]) < rows[index][1]:
            return rows[index][2]
        return None

    # External ids may occur on both a CPU op and its child runtime API. Any
    # actual conflicting ownership remains unknown instead of choosing a stage.
    external = {}
    correlations = {}
    runtime_events = []
    for event in events:
        if event.get("cat") not in {"cpu_op", "cuda_runtime"}:
            continue
        owner = cpu_scope(event)
        args = event.get("args", {})
        if owner is not None and "External id" in args:
            external.setdefault(str(args["External id"]), set()).add(owner)
        if event.get("cat") == "cuda_runtime":
            runtime_events.append((event, owner))
            if owner is not None and "correlation" in args:
                correlations.setdefault(str(args["correlation"]), set()).add(owner)

    def single_owner(mapping, key):
        owners = mapping.get(str(key), ()) if key is not None else ()
        return next(iter(owners)) if len(owners) == 1 else None

    def bucket():
        return {"scope_calls": 0, "cpu_scope_wall_us": 0.0, "device": {}, "cuda_runtime": {}}

    def add_counter(counters, category, event, *, with_bytes=False):
        row = counters.setdefault(category, {"calls": 0, "duration_us": 0.0})
        row["calls"] += 1
        row["duration_us"] += float(event["dur"])
        if with_bytes:
            size = event.get("args", {}).get("bytes")
            row.setdefault("known_bytes", 0)
            row.setdefault("activities_with_bytes", 0)
            row.setdefault("activities_without_bytes", 0)
            if isinstance(size, (int, float)):
                row["known_bytes"] += size
                row["activities_with_bytes"] += 1
            else:
                row["activities_without_bytes"] += 1

    phases, stages, calls = {}, {}, {}

    def owner_buckets(owner):
        call, stage = owner if owner is not None else (None, "unassigned")
        phase = "unassigned" if call is None else "initialization" if call == 0 else "decode"
        call_stages = calls.setdefault(call, {})
        return (phases.setdefault(phase, bucket()), stages.setdefault(stage, bucket()),
                call_stages.setdefault(stage, bucket()))

    for rows in scopes.values():
        for _, _, owner, event in rows:
            for row in owner_buckets(owner):
                row["scope_calls"] += 1
                row["cpu_scope_wall_us"] += float(event["dur"])

    runtime_totals = {}
    runtime_names = {}
    for event, owner in runtime_events:
        if owner is None:
            owner = single_owner(external, event.get("args", {}).get("External id"))
        name = event["name"]
        category = ("synchronization_api" if "Synchronize" in name else
                    "launch_copy_api" if name.startswith(("cudaLaunch", "cuLaunch", "cudaMemcpy",
                                                          "cuMemcpy", "cudaMemset", "cuMemset")) else
                    "other_api")
        add_counter(runtime_totals, category, event)
        add_counter(runtime_names, name, event)
        for row in owner_buckets(owner):
            add_counter(row["cuda_runtime"], category, event)

    device_totals, unassigned_names = {}, {}
    for event in events:
        category = event.get("cat")
        if category not in {"kernel", "gpu_memcpy", "gpu_memset"}:
            continue
        args = event.get("args", {})
        owner = single_owner(external, args.get("External id"))
        if owner is None:
            owner = single_owner(correlations, args.get("correlation"))
        add_counter(device_totals, category, event, with_bytes=True)
        for row in owner_buckets(owner):
            add_counter(row["device"], category, event, with_bytes=True)
        if owner is None:
            add_counter(unassigned_names, category + "::" + event["name"], event, with_bytes=True)

    return {
        "association": "GPU External id -> CPU op/runtime -> same-thread non-nested stage; runtime correlation fallback; never GPU/CPU timestamp containment",
        "scope_count": sum(len(rows) for rows in scopes.values()),
        "external_id_conflicts": sum(len(owners) > 1 for owners in external.values()),
        "device_totals": device_totals, "cuda_runtime_totals": runtime_totals,
        "cuda_runtime_by_name": runtime_names,
        "by_phase": phases, "by_stage": stages,
        "by_call": [{"decode_call": call, "stages": calls[call]}
                    for call in sorted(calls, key=lambda call: -1 if call is None else call)],
        "unassigned_device_activities": unassigned_names,
        "scope": "Profiler diagnostic only; leaf device durations are activity sums, not latency or HBM bytes; CPU/runtime/device times overlap and must not be added",
    }


def torch_profiler_diagnostic(layer, n, ops, persistent, trace_path):
    """Small diagnostic trace; never used as a performance benchmark."""
    try:
        def record(label, function):
            with torch.profiler.record_function("kvzap::" + label):
                return function()
        torch.cuda.synchronize()
        with torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU,
                                               torch.profiler.ProfilerActivity.CUDA],
                                    record_shapes=False, profile_memory=False, with_stack=False) as profile:
            result = run_profile_sequence(layer, n, ops, persistent, record)
            torch.cuda.synchronize()
        profile.export_chrome_trace(str(trace_path))
        del result
        events = profile.events()
        cuda_events = [event for event in events if "cuda" in str(event.device_type).lower()]
        operations = profiler_operation_rows(profile.key_averages())
        cpu_operations = [row for row in operations if row["device_type"].lower().endswith("cpu")]
        classified = profiler_trace_device_activities(json.loads(trace_path.read_text()))
        activities = {}
        for event in cuda_events:
            duration = event.time_range.elapsed_us()
            row = activities.setdefault(event.name, {"name": event.name, "calls": 0, "duration_us": 0.0})
            row["calls"] += 1
            row["duration_us"] += duration
        return {"status": "Verified" if classified["device_leaf_activity_count"] else "Unknown", "decode_calls": n,
                "trace": str(trace_path), "cuda_activity_count": len(cuda_events),
                "cuda_memcpy_activity_count": classified["memcpy_activity_count"],
                "cuda_memcpy_duration_us": classified["memcpy_duration_us"],
                "error": None if classified["device_leaf_activity_count"] else "Profiler trace returned no actual device kernel/copy/memset activities; device attribution unavailable",
                "scoped_operations": [row for row in cpu_operations if row["name"].startswith("kvzap::")],
                "cuda_annotation_operations": [row for row in operations if row["name"].startswith("kvzap::") and "cuda" in row["device_type"].lower()],
                "top_cpu_operations": sorted(cpu_operations, key=lambda row: row["cpu_self_us"], reverse=True)[:15],
                "top_device_operations": sorted(cpu_operations, key=lambda row: row["device_total_us"] or 0, reverse=True)[:15],
                "cuda_activities_including_annotations": sorted(activities.values(), key=lambda row: row["duration_us"], reverse=True),
                **classified,
                "scope": "Profiler diagnostic only; scoped_operations are CPU record_function rows with inclusive child-device activity; nested operators overlap. Actual device counts/durations use Chrome categories kernel/gpu_memcpy/gpu_memset, excluding gpu_user_annotation. cuda_activity_count and cuda_activities_including_annotations retain raw CUDA events including annotation ranges; never sum those as kernel time"}
    except Exception as error:
        return {"status": "Unknown", "decode_calls": n, "error": repr(error),
                "scope": "Profiler failed; manual CPU/event diagnostics retained; no device-kernel attribution claimed"}


def profile_layer(layer, n, ops, persistent, warmup, trials, profiler_steps, trace_path):
    resident_baseline = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    correctness = validate_profile_path(layer, n, ops, persistent)
    for _ in range(warmup):
        result = run_sequence(layer, "persistent", n, ops, persistent)
        del result
        result = run_profile_sequence(layer, n, ops, persistent, lambda label, function: function())
        del result
    torch.cuda.synchronize()
    groups = []
    for trial in range(trials):
        order = ("control", "instrumented") if trial % 2 == 0 else ("instrumented", "control")
        rows = [profile_trial(layer, mode, n, ops, persistent) for mode in order]
        groups.append({"trial_index": trial, "order": list(order), "samples": rows})
    summary = {}
    for mode in ("control", "instrumented"):
        rows = [sample for group in groups for sample in group["samples"] if sample["path"] == mode]
        item = {key: summarize([row[key] for row in rows]) for key in
                ("whole_wall_us", "whole_cuda_interval_us", "ending_sync_host_us")}
        if mode == "instrumented":
            item["pure_cpu_host_us"] = summarize([row["pure_cpu_host_us"] for row in rows])
            item["unassigned_host_us"] = summarize([row["unassigned_host_us"] for row in rows])
            labels = sorted({label for row in rows for label in row["stage_totals"]})
            item["stages"] = {}
            for label in labels:
                totals = [row["stage_totals"].get(label, {"calls": 0, "host_wall_us": 0.0, "cuda_interval_us": None}) for row in rows]
                item["stages"][label] = {"host_wall_us": summarize([v["host_wall_us"] for v in totals]),
                                        "calls_per_trial": [v["calls"] for v in totals],
                                        "cuda_interval_us": None if label in CPU_STAGES else
                                        summarize([v["cuda_interval_us"] or 0.0 for v in totals])}
        summary[mode] = item
    output = {"layer": layer["layer"], "decode_calls": n, "correctness_exact_hook_path": correctness,
              "resident_replay_baseline_bytes": resident_baseline,
              "summary": summary, "paired_trials": groups,
              "instrumentation_overhead_wall_us": summarize([
                  next(x for x in group["samples"] if x["path"] == "instrumented")["whole_wall_us"] -
                  next(x for x in group["samples"] if x["path"] == "control")["whole_wall_us"] for group in groups])}
    if profiler_steps:
        output["torch_profiler"] = torch_profiler_diagnostic(layer, min(profiler_steps, n), ops, persistent, trace_path)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "bench", "profile"))
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--layers", type=int, nargs="+")
    parser.add_argument("--prefixes", type=int, nargs="+", default=[8, 32, 128])
    parser.add_argument("--validated", type=Path)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--trials", type=int, default=6)
    parser.add_argument("--profiler-steps", type=int, default=8, help="Diagnostic only; zero disables Torch Profiler")
    parser.add_argument("--profiler-layer", type=int, default=17)
    parser.add_argument("--position-mode", choices=("python", "tensor"), default="python",
                        help="CPU position bookkeeping; tensor preserves the same GPU K/V operations")
    parser.add_argument("--compare-position-modes", action="store_true",
                        help="Bench only: additionally pair Python/Tensor persistent trajectories in alternating order")
    parser.add_argument("--write-mode", choices=("concat", "direct"), default="concat",
                        help="Persistent K/V update: concat reference or one final destination with direct writes")
    parser.add_argument("--compare-write-modes", action="store_true",
                        help="Bench only: additionally pair Tensor concat/direct persistent trajectories")
    args = parser.parse_args()
    if args.warmup < 0 or args.trials < 1 or args.profiler_steps < 0:
        parser.error("warmup/profiler steps must be nonnegative and trials must be positive")
    if args.compare_position_modes and (args.action != "bench" or args.position_mode != "tensor"):
        parser.error("position-mode comparison requires bench --position-mode tensor and a matching correctness proof")
    if args.compare_write_modes and (args.action != "bench" or args.position_mode != "tensor" or args.write_mode != "direct"):
        parser.error("write-mode comparison requires bench --position-mode tensor --write-mode direct")
    if (args.compare_position_modes or args.compare_write_modes) and args.trials % 2:
        parser.error("paired mode comparison requires an even trial count to balance order")
    evidence = torch.load(args.input, map_location="cpu", weights_only=True)
    if evidence.get("profile") != "kvzap_native_post_hook":
        raise ValueError("only native KVzap post-hook inputs are supported")
    prefixes = selected_prefixes(args.prefixes, evidence["decode_steps"])
    layers = evidence["layers"] if args.layers is None else args.layers
    if not layers or len(set(layers)) != len(layers) or not set(layers).issubset(evidence["layers"]):
        raise ValueError("requested layers must be unique existing capture layers")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-persistent-profile-1" if args.action == "profile" else "kvzap-persistent-baseline-1",
              "status": "RUNNING", "action": args.action,
              "input": str(args.input.resolve()), "input_bytes": args.input.stat().st_size,
              "input_mtime_ns": args.input.stat().st_mtime_ns, "profile": evidence["profile"],
              "position_mode": args.position_mode,
              "write_mode": args.write_mode,
              "environment": environment(), "prefixes": prefixes, "layers": layers,
              "request_id": evidence["request_id"], "context_tokens": evidence["context_tokens"], "results": []}
    try:
        if args.action in {"bench", "profile"}:
            if args.validated is None:
                raise ValueError("benchmark requires a saved same-input PASS correctness result")
            proof = json.loads(args.validated.read_text())
            for key in ("input", "input_bytes", "input_mtime_ns", "profile", "environment"):
                if proof.get(key) != report[key]:
                    raise ValueError(f"correctness proof differs in {key}")
            if proof.get("position_mode", "python") != args.position_mode:
                raise ValueError("correctness proof differs in position_mode")
            if proof.get("write_mode", "concat") != args.write_mode:
                raise ValueError("correctness proof differs in write_mode")
            if proof.get("action") != "check" or proof.get("status") != "PASS":
                raise ValueError("correctness proof did not pass")
            if not set(layers).issubset(proof["layers"]) or max(prefixes) > max(proof["prefixes"]):
                raise ValueError("correctness proof does not cover the requested trajectory")
            report.update({"validated": str(args.validated.resolve()),
                           "settings": {"warmup": args.warmup, "trials": args.trials,
                                        "compare_position_modes": args.compare_position_modes,
                                        "compare_write_modes": args.compare_write_modes}})
            if args.action == "profile":
                report["settings"].update({"profiler_steps": args.profiler_steps, "profiler_layer": args.profiler_layer})
        ops = load_research("sparse_kv_gather")
        persistent = load_research("sparse_kv_persistent")
        with torch.inference_mode():
            for layer_id in layers:
                gc.collect()
                torch.cuda.empty_cache()
                layer = load_layer(evidence, layer_id, max(prefixes), position_mode=args.position_mode,
                                   write_mode=args.write_mode)
                if args.action == "check":
                    result = check_layer(layer, ops, persistent)
                elif args.action == "bench":
                    result = benchmark_layer(layer, prefixes, ops, persistent, args.warmup, args.trials,
                                             args.compare_position_modes, args.compare_write_modes)
                else:
                    result = profile_layer(layer, max(prefixes), ops, persistent, args.warmup, args.trials,
                                           args.profiler_steps if layer_id == args.profiler_layer else 0,
                                           args.output / f"layer_{layer_id}_profiler_trace.json")
                report["results"].append(result)
                del layer
                print(json.dumps({args.action: "LAYER_DONE", "layer": layer_id}), flush=True)
        report["measurement_contract"] = {
            "start": "post-prefill dense source and native selection ready; initial post-prefill packing charged only to persistent",
            "steps": "real append/current Attention/post-hook logical commit; P128 -> current P129; physical DROP removal paid by next real update",
            "end": "N current Attention outputs and logical native post-hook commits; no physical compaction for nonexistent N+1",
            "included": "candidate CPU selectors/positions, selector uploads, length/offset metadata, K/V allocations/filter/concat/direct-write/gather, FA and checkpoints",
            "excluded": "model/capture, source reconstruction and H2D staging, native frontend/adapter verification, independent dense oracle",
            "source_staging": "contiguous original source snapshot for every step resident one layer at a time; substantial replay overhead, not deployed persistent-cache storage",
            "baseline_source_maintenance": "Boolean/Index start with ready dense sources; producing/appending those raw caches is excluded, while persistent packed updates are paid; crossover is conditional on ready-source replay, not full deployed lifecycle",
            "timing": "fresh whole trajectory per trial; cumulative CUDA intervals and synchronized wall; initialization diagnostic and barrier at each requested prefix shared by all paths; medians of real cumulative totals",
            "order": "three-path cyclic rotations then reversals; six trials balance each position",
            "position_mode": "CPU Python tuples/set/scalar iteration or CPU int64 Tensor batch operations; mode recorded explicitly; position-mode comparison keeps the selected K/V write_mode unchanged",
            "position_mode_comparison": "optional additional paired Python/Tensor persistent trajectories, alternating order with common prefix barriers; includes initialization and actual position/index processing and uploads; correctness check compares selectors, K/V, positions, counts and FA against Python reference",
            "write_mode": "concat reference retains filtered/per-head intermediates and final concat; direct allocates final K/V once and uses existing Torch index_select(out=destination) or copy_ plus new-row copy_; no custom CUDA compilation",
            "write_mode_comparison": "optional paired concat/direct with the same CPU Tensor bookkeeping, all destination layout/allocation and writes charged; copy totals expected to change and separately checked; same-set K/V/positions/FA checked against original Python concat reference",
            "copy_bytes": "K/V pair payload written by explicit copy operations; may count history multiple times; not measured HBM read/write transactions",
            "memory": "separate untimed fresh sequence after empty_cache; reports resident replay baseline, peak increment and last live state; not model VRAM savings",
            "limits": "PyTorch paths with explicit position_mode, not GPU performance limit; saved native sparse-model trajectory; fixed real Decode call count; no original Cache takeover, serving latency, energy, Full-KV or hardware benefit claim",
        }
        if args.action == "profile":
            report["measurement_contract"].update({
                "included": "persistent initialization and update, CPU selection/positions, selector uploads, metadata and FA; instrumentation recorded separately against unchanged control; no intermediate prefix checkpoints",
                "timing": "fresh paired control versus instrumented trajectories, alternating order; no per-stage fence; synchronize only at whole-trajectory end; old benchmark checkpoint protocol is unchanged",
                "order": "control/instrumented order alternates each trial; four trials give each candidate first position twice",
                "memory": "resident replay-input allocated/reserved baseline only; no new peak-memory window in this diagnostic action",
                "manual_stages": "pure CPU perf spans plus GPU submission-inclusive CUDA intervals and host call spans; per-stage events exercised before timing; residual includes instrumentation/control and ending synchronization",
                "attribution": "blocking uploads and max.item host spans may wait for earlier work; CPU spans can overlap GPU; never add CPU wall and GPU intervals into a common percent or isolated kernel claim",
                "profiler": "optional small first-N diagnostic only on the selected layer; requires actual CUDA activities for device attribution; scoped totals include children and nested operators overlap",
            })
        report["status"] = "PASS"
    except Exception as error:
        report["status"], report["error"] = "FAIL", repr(error)
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({args.action: "PASS", "output": str(args.output)}), flush=True)


if __name__ == "__main__":
    main()
