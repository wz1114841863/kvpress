#!/usr/bin/env python3
"""Frozen versus streaming Graph execution, including each saved-trace feeder.

All paths start with the same CPU selections and common resident Q/K/V.
Frozen's internal tape and Streaming's driver-owned GPU tape each pay for
preparation/upload; the previous per-step CPU feeder remains a control.
Common Adapter/QKV preparation is measured separately, not called free or an
online producer. Optional initialization observations preserve construction
operations; update kernels, input handoff and Consumer are unchanged.
The opt-in native KEEP comparison changes only saved-output preparation:
recorded mature DROP events instead of extraction from complete Snapshots.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
import gc
import itertools
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_kvzap_streaming_validation as validation

frozen, base = validation.frozen, validation.base
GPU_KEEP_PATH = "sparse_stream_gpu_graph"
REUSE_PATH = "sparse_stream_reuse_graph"
REGISTERED_FULL = "full_stream_registered_graph"
REGISTERED_SPARSE = "sparse_stream_registered_graph"
REGISTERED_PATHS = (REGISTERED_FULL, REGISTERED_SPARSE)
NATIVE_KEEP_PATH = "sparse_stream_native_keep_graph"
REGISTERED_EXECUTION_PATHS = (*REGISTERED_PATHS, NATIVE_KEEP_PATH)
PATHS = (*validation.PATHS, GPU_KEEP_PATH)
MODE = "native_streaming_gpu_keep_comparison_v2"
PAIRS = (("full_stream_graph", "full_slot_graph"),
         ("sparse_stream_graph", "sparse_slot_graph"),
         ("sparse_stream_graph", "full_stream_graph"),
         ("sparse_slot_graph", "full_slot_graph"),
         (GPU_KEEP_PATH, "sparse_slot_graph"),
         (GPU_KEEP_PATH, "sparse_stream_graph"),
         (GPU_KEEP_PATH, "full_stream_graph"))
METRICS = ("synchronized_wall_us", "cuda_interval_us")
STAGES = {"state_create", "context_create", "cpu_feeder_keep_extract", "feeder_keep_h2d",
          "cpu_ready_check", "input_qkv_staging", "keep_device_handoff", "graph_replay",
          "first_input_graph_setup", "cpu_post_commit", "final_drain",
          "cpu_feeder_tape_prepare", "feeder_tape_h2d", "cpu_feeder_row_views",
          "feeder_device_row", "cpu_source_registration", "source_table_h2d", "producer_fill",
          "cpu_native_post_validate", "cpu_native_drop_stack", "cpu_native_drop_to_keep"}
_graph = None
_streaming = None
_reuse = None
_registered = None
INITIALIZATION_DIAGNOSTICS = False


class InitializationRecorder:
    """Nested initialization-only spans; no per-stage synchronization.

    Leaf CUDA intervals include submission gaps, not pure device busy time.
    Inclusive/self Host spans include diagnostic event submission overhead.
    The runner removes this callback before U1, leaving Decode uninstrumented.
    """

    initialization_only = True
    gpu_stages = {"init_gather", "init_source_copy", "init_index_upload", "init_table_upload",
                  "init_length_upload", "slot_bases", "slot_position_allocate", "slot_position_upload",
                  "slot_recent_upload", "feeder_tape_h2d", "source_table_h2d"}

    def __init__(self, *, gpu_events=True):
        self.step, self.used = 0, 0
        self.rows, self.stack = [], []
        self.events = [(torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True))
                       for _ in range(64)] if gpu_events else []
        # Outside the measured request, like the existing StageRecorder.
        for start, end in self.events:
            start.record()
            end.record()
        if self.events:
            torch.cuda.current_stream().synchronize()

    def __call__(self, label, function):
        if self.step != 0:
            return function()
        index = len(self.rows)
        parent = self.stack[-1] if self.stack else None
        row = {"decode_call": 0, "stage": label, "parent": parent, "depth": len(self.stack),
               "child_host_us": 0.0, "event_index": None}
        self.rows.append(row)
        self.stack.append(index)
        start = time.perf_counter_ns()
        try:
            if self.events and label in self.gpu_stages:
                row["event_index"] = self.used
                self.used += 1
                self.events[row["event_index"]][0].record()
            before = time.perf_counter_ns()
            result = function()
            after = time.perf_counter_ns()
            if row["event_index"] is not None:
                self.events[row["event_index"]][1].record()
            row["host_wall_us"] = (after - before) / 1000
            row["host_inclusive_us"] = (time.perf_counter_ns() - start) / 1000
            row["host_self_us"] = row["host_inclusive_us"] - row["child_host_us"]
            if parent is not None:
                self.rows[parent]["child_host_us"] += row["host_inclusive_us"]
            return result
        finally:
            self.stack.pop()

    def resolve(self):
        # Called only after the existing complete-trajectory drain.
        for row in self.rows:
            index = row.pop("event_index", None)
            row["cuda_interval_us"] = (None if index is None else
                self.events[index][0].elapsed_time(self.events[index][1]) * 1000)
        return self.rows


def initialization_breakdown(rows, checkpoint):
    """Exclusive Host accounting: nested parents and leaves cannot double count."""
    totals = {}
    for row in rows:
        entry = totals.setdefault(row["stage"], {"calls": 0, "host_self_us": 0.0,
            "host_call_us": 0.0, "cuda_interval_us": None})
        entry["calls"] += 1
        entry["host_self_us"] += row["host_self_us"]
        entry["host_call_us"] += row["host_wall_us"]
        if row["cuda_interval_us"] is not None:
            entry["cuda_interval_us"] = (entry["cuda_interval_us"] or 0.0) + row["cuda_interval_us"]
    covered = sum(row["host_inclusive_us"] for row in rows if row["parent"] is None)
    exclusive = sum(row["host_self_us"] for row in rows)
    if abs(covered - exclusive) > 1e-5 or any(row["host_self_us"] < 0 for row in rows):
        raise AssertionError("initialization nesting does not reconcile")
    return {"stages": totals, "covered_host_us": covered,
        "checkpoint_wait_us": checkpoint["checkpoint_sync_wait_us"],
        "unscoped_host_us": checkpoint["synchronized_wall_us"] - covered - checkpoint["checkpoint_sync_wait_us"],
        "complete_initialization_wall_us": checkpoint["synchronized_wall_us"],
        "scope": "sum exclusive Host stages + checkpoint wait + unscoped Host = measured init; "
                 "GPU intervals overlap Host and are not additive; allocation/metadata contain implementation choices; "
                 "KEEP tape and future source registration are replay-specific; no online producer measured"}


def compact_measurement_proof(proof, expected):
    """Keep the validated contract and execution bills, not per-step proof trees.

    The original validation artifact remains on disk. This is a projection of
    an already checked PASS, not a replacement for numerical validation.
    Leaf accounting/feeder dictionaries have no references to their parents.
    """
    keys = ("status", "action", "execution_mode", "contract", "input", "input_bytes",
            "input_mtime_ns", "profile", "environment", "consumer", "declared_max_append",
            "paths", "page_size", "steps", "layers")
    result = {key: proof[key] for key in keys}
    result["results"] = []
    for layer_id in expected["layers"]:
        row = next(row for row in proof["results"] if row["layer"] == layer_id)
        result["results"].append({"layer": layer_id,
            "paths": {path: {"accounting": row["paths"][path]["accounting"]}
                      for path in expected["paths"]},
            "feeder": {path: row["feeder"][path] for path in expected["paths"]}})
    return result


def load_measurement_proof(path, expected, *, compact=False):
    """Load/check once; charge proof preparation separately as shared offline work."""
    start = time.perf_counter_ns()
    proof = json.loads(path.read_text())
    loaded = time.perf_counter_ns()
    base.validate_benchmark_proof(proof, expected, action="stream-validate",
                                  execution_mode=expected["execution_mode"])
    if proof.get("contract") != expected["contract"]:
        raise ValueError("saved-decision feeder contract differs")
    checked = time.perf_counter_ns()
    collected = 0
    if compact:
        retained = compact_measurement_proof(proof, expected)
        del proof
        released = time.perf_counter_ns()
        collected = gc.collect()
        proof = retained
    else:
        released = checked
    end = time.perf_counter_ns()
    return proof, {"mode": "compact" if compact else "full", "source": str(path.resolve()),
        "source_bytes": path.stat().st_size, "read_parse_wall_us": (loaded - start) / 1000,
        "contract_check_wall_us": (checked - loaded) / 1000,
        "projection_release_wall_us": (released - checked) / 1000,
        "release_gc_wall_us": (end - released) / 1000 if compact else 0.0,
        "release_gc_collected": collected, "total_wall_us": (end - start) / 1000,
        "scope": "common offline validation-artifact loading/checking/release; add once to complete replay, not per candidate; original proof retained on disk; no candidate GC or construction fee subtracted"}


@contextmanager
def graph_setup_diagnostics():
    """Time existing framework calls, without skipping GC or changing capture.

    Single-threaded measurement-process diagnostic only. Patches are temporary
    Python wrappers; no dependency file or CUDA operation is changed. Formal
    timing runs omit this context. Durations are Host spans, not GPU busy time.
    """
    records, patches = [], []
    active = None

    def replace(owner, name, wrapped):
        patches.append((owner, name, getattr(owner, name)))
        setattr(owner, name, wrapped)

    def timed_call(original, label):
        def call(*args, **kwargs):
            if active is None:
                return original(*args, **kwargs)
            start = time.perf_counter_ns()
            try:
                return original(*args, **kwargs)
            finally:
                active["phases_host_us"][label] += (time.perf_counter_ns() - start) / 1000
                active["calls"][label] += 1
        return call

    original_enter, original_exit = torch.cuda.graph.__enter__, torch.cuda.graph.__exit__
    labels = ("pre_capture_sync", "explicit_gc", "allocator_empty_cache", "capture_begin", "capture_end")

    def enter(context):
        nonlocal active
        if active is not None:
            raise RuntimeError("nested graph setup diagnostics are unsupported")
        active = {"phases_host_us": dict.fromkeys(labels, 0.0), "calls": dict.fromkeys(labels, 0),
                  "start_ns": time.perf_counter_ns()}
        try:
            value = original_enter(context)
        except BaseException:
            active = None
            raise
        active["body_start_ns"] = time.perf_counter_ns()
        return value

    def leave(context, *args):
        nonlocal active
        body_end = time.perf_counter_ns()
        try:
            return original_exit(context, *args)
        finally:
            end = time.perf_counter_ns()
            row = active
            active = None
            row["context_host_wall_us"] = (end - row.pop("start_ns")) / 1000
            row["phases_host_us"]["record_body"] = (body_end - row.pop("body_start_ns")) / 1000
            row["phases_host_us"]["other_context"] = (
                row["context_host_wall_us"] - sum(row["phases_host_us"].values()))
            row["capture_api_and_body_host_us"] = sum(row["phases_host_us"][label]
                for label in ("capture_begin", "record_body", "capture_end"))
            row["framework_cleanup_and_context_host_us"] = sum(row["phases_host_us"][label]
                for label in ("pre_capture_sync", "allocator_empty_cache", "other_context"))
            records.append(row)

    try:
        for owner, name, label in ((torch.cuda, "synchronize", "pre_capture_sync"),
                (gc, "collect", "explicit_gc"), (torch.cuda, "empty_cache", "allocator_empty_cache"),
                (torch.cuda.CUDAGraph, "capture_begin", "capture_begin"),
                (torch.cuda.CUDAGraph, "capture_end", "capture_end")):
            replace(owner, name, timed_call(getattr(owner, name), label))
        replace(torch.cuda.graph, "__enter__", enter)
        replace(torch.cuda.graph, "__exit__", leave)
        yield records
    finally:
        for owner, name, original in reversed(patches):
            setattr(owner, name, original)


def load_runtimes():
    global _graph, _streaming, _reuse, _registered
    if _graph is None:
        _graph = base.load_research("sparse_kv_graph")
        _streaming = base.load_research("sparse_kv_streaming")
    if (REUSE_PATH in PATHS or any(p in PATHS for p in REGISTERED_EXECUTION_PATHS)) and _reuse is None:
        _reuse = base.load_research("sparse_kv_slot_reuse")
    if any(p in PATHS for p in REGISTERED_EXECUTION_PATHS) and _registered is None:
        _registered = base.load_research("sparse_kv_registered")


def comparison_prefixes(steps):
    return sorted({n for n in (1, 4, 128, 130, 257, 512, 1024, 2048, 4096, steps)
                   if 1 <= n <= steps})


def recorder():
    if INITIALIZATION_DIAGNOSTICS:
        return InitializationRecorder()
    return frozen.diagnostic.StageRecorder(0, cpu_stages=STAGES, gpu_stages=set())


def prepare_gpu_keep_rows(layer, device, measure=None, *, return_tape=False):
    """Driver-owned replay tape, using the frozen extraction/stack/upload rules.

    This is saved-input preparation, not an online predictor. Each measured
    sample pays for its own single tape; registered replay owns it thereafter. Keep
    the U1 all-KEEP row in the preparation bill even though Streaming uses its
    internal U1 sentinel, and prepare the same row views as Frozen up front.
    """
    load_runtimes()
    run = measure if measure else lambda label, function: function()

    def prepare():
        source = SimpleNamespace(heads=layer["initial"]["keys"].shape[1],
            initial_tokens=layer["initial"]["keys"].shape[2], frames=tuple(layer["steps"]))
        if len(source.frames) != layer["max_append"]:
            raise ValueError("GPU replay feeder must cover the same reservation as Frozen")
        if getattr(measure, "initialization_only", False):
            rows = run("cpu_keep_extract_rows", lambda: [
                _graph.GraphKVExecution.cpu_keep(source, call)
                for call in range(1, layer["max_append"] + 1)])
            return run("cpu_keep_stack", lambda: torch.stack(rows))
        return torch.stack([_graph.GraphKVExecution.cpu_keep(source, call)
                            for call in range(1, layer["max_append"] + 1)])

    decisions = run("cpu_feeder_tape_prepare", prepare)
    tape = run("feeder_tape_h2d", lambda: decisions.to(device))
    if return_tape:
        return tape
    return run("cpu_feeder_row_views", lambda: tuple(tape.unbind(0)))


def prepare_native_keep_tape(layer, device, measure=None):
    """Charged replay of saved native post outputs, not online prediction.

    U1 uses the already committed Prefill state and an all-KEEP sentinel.
    Ut consumes Decode post(t-1): one mature DROP at L+t-130, inverted to KEEP.
    Prepare all B rows even for N<B; post(B) is committed but not consumed here.
    No scores, Snapshot extraction, or fallback are used in this builder.
    """
    run = measure if measure else lambda label, function: function()
    heads, length = layer["initial"]["keys"].shape[1:3]
    budget, frames = layer["max_append"], layer["steps"]

    def prepare():
        def validate_posts():
            if budget < 1 or len(frames) != budget or length < 128:
                raise ValueError("native KEEP replay requires the complete W128 reservation")
            drops = []
            for predecessor in range(1, budget):
                frame = frames[predecessor - 1]
                event = frame.get("native_post_hook")
                if (frame.get("call_index") != predecessor or
                        frame.get("post_version") != 2 * predecessor + 1 or not isinstance(event, dict)):
                    raise ValueError("native KEEP replay is missing its predecessor post")
                drop = event.get("matured_drop_mask")
                if (event.get("matured_start") != length + predecessor - 129 or
                        event.get("score_buffer_length") != 128 or
                        not isinstance(drop, torch.Tensor) or drop.device.type != "cpu" or
                        drop.dtype != torch.bool or tuple(drop.shape) != (1, heads, 1)):
                    raise ValueError("native KEEP replay requires one W128 mature Bool DROP per head")
                drops.append(drop)
            return drops

        drops = run("cpu_native_post_validate", validate_posts)
        stacked = run("cpu_native_drop_stack", lambda: torch.stack(drops)) if drops else None

        def convert():
            keep = torch.ones((budget, heads), dtype=torch.bool)
            if stacked is not None:
                torch.logical_not(stacked.reshape(budget - 1, heads), out=keep[1:])
            return keep
        return run("cpu_native_drop_to_keep", convert)

    decisions = run("cpu_feeder_tape_prepare", prepare)
    return run("feeder_tape_h2d", lambda: decisions.to(device))


def run_sequence(layer, path, n, modules, checkpoint=None, observe=None, measure=None):
    """The measured runner: complete native feeder and symmetric final drain."""
    if path not in PATHS or not 1 <= n <= len(layer["steps"]):
        raise ValueError("invalid streaming comparison path or prefix")
    load_runtimes()
    run = measure if measure else lambda label, function: function()
    if measure is not None:
        measure.step = 0
    initial, full = layer["initial"], path.startswith("full_")
    stream = "_stream_" in path
    registered = path in REGISTERED_EXECUTION_PATHS
    reuse = path in {REUSE_PATH, REGISTERED_SPARSE, NATIVE_KEEP_PATH}
    gpu_feeder = path in {GPU_KEEP_PATH, REUSE_PATH, REGISTERED_SPARSE, NATIVE_KEEP_PATH}
    budget = layer["max_append"]

    def create_state():
        diagnostic = {"measure": measure} if getattr(measure, "initialization_only", False) else {}
        if full:
            return base.DenseSource(initial["keys"], initial["values"], budget, **diagnostic)
        if reuse:
            return _reuse.SlotReusePagedKV.create(
                initial["keys"], initial["values"], initial["selected"], initial["protected"],
                max_append=budget, **diagnostic)
        return modules["paged"].NativeLocalPagedKV.create(
            initial["keys"], initial["values"], initial["selected"], initial["protected"], max_append=budget)

    state = run("state_create", create_state)
    # Unlike Frozen, the streaming context does not own future inputs. The
    # driver prepares/pays for exactly one tape before the init checkpoint.
    if path == NATIVE_KEEP_PATH:
        gpu_rows = prepare_native_keep_tape(layer, state.keys.device, measure)
    else:
        gpu_rows = prepare_gpu_keep_rows(layer, state.keys.device, measure,
                                        return_tape=registered) if gpu_feeder else None

    def create_context():
        if not stream:
            # Frozen CPU extraction, stack/H2D and graph construction remain
            # inside this original constructor, including its original U1 copy.
            return _graph.GraphKVExecution(state, layer, path)
        spec = layer["steps"][0]
        if registered:
            execution = (_registered.RegisteredFullExecution if full else
                         _registered.RegisteredSparseExecution)
            sources = tuple((row["query"], row["new_keys"], row["new_values"]) for row in layer["steps"])
            return execution(state, mode="full_stream_graph" if full else "sparse_stream_graph",
                q_heads=spec["query"].shape[1], scale=spec["scale"], capacity_budget=budget,
                initial_post_version=initial["post_version"], sources=sources, keep_tape=gpu_rows,
                measure=measure)
        mode = "sparse_stream_graph" if gpu_feeder else path
        execution = (_reuse.SlotReuseExecution if reuse else
                     _streaming.StreamingKVExecution)
        return execution(state, mode=mode, q_heads=spec["query"].shape[1],
            scale=spec["scale"], capacity_budget=budget, initial_post_version=initial["post_version"])

    context = run("context_create", create_context)
    runtime = {"path": "full" if full else "local_paged", "state": state, "resident": context,
               "post_version": initial["post_version"], "post_selected_cpu": initial["selected"],
               "copy_bytes": state.copy_bytes if full else state.total_copy_bytes}
    feeder = {"current_keep_extractions": 0, "keep_h2d_payload_bytes": 0,
              "initial_full_decision_tape_bytes": 0 if stream or full else context.decision_upload_bytes}
    if gpu_feeder:
        feeder.update(initial_full_decision_tape_bytes=budget * state.heads,
                      initial_keep_rows_prepared=budget, initial_keep_row_views=0 if registered else budget,
                      current_keep_device_rows=0)
    if path == NATIVE_KEEP_PATH:
        feeder.update(keep_source="saved_native_post_matured_drop_mask",
                      native_post_rows_prepared=budget - 1,
                      native_drop_payload_bytes=(budget - 1) * state.heads,
                      native_drop_to_keep="cpu_batched_logical_not_then_charged_h2d")
    if registered:
        feeder.update(registered_source_rows=budget, source_table_h2d_payload_bytes=budget * 5 * 8,
                      producer_fill_calls=n, input_copy_submissions=0,
                      producer_kind="immutable_gpu_replay_sources_not_online_predictor")
        if not full:
            feeder["current_keep_device_rows"] = n - 1
    if checkpoint:
        checkpoint(0)
    if getattr(measure, "initialization_only", False):
        # No callback/event submissions in first Graph construction or Decode.
        measure = None
        run = lambda label, function: function()
    output = None
    for call, step in enumerate(itertools.islice(iter(layer["steps"]), n), 1):
        if measure is not None:
            measure.step = call
        output = None
        if registered:
            output = context.execute(call, runtime["post_version"], measure=measure)
        elif stream:
            mature = None if full or call == 1 else context.initial_tokens + call - 130
            keep = None
            if mature is not None:
                if gpu_feeder:
                    keep = run("feeder_device_row", lambda: gpu_rows[call - 1])
                    feeder["current_keep_device_rows"] += 1
                else:
                    keep_cpu = run("cpu_feeder_keep_extract", lambda:
                                   runtime["post_selected_cpu"][:, mature].contiguous())
                    keep = run("feeder_keep_h2d", lambda: keep_cpu.to(state.keys.device))
                    feeder["current_keep_extractions"] += 1
                    feeder["keep_h2d_payload_bytes"] += keep_cpu.numel() * keep_cpu.element_size()
            output = context.execute(call, runtime["post_version"], step["query"], step["new_keys"],
                step["new_values"], keep_cuda=keep, mature_position=mature, measure=measure)
        else:
            output = context.execute(call, runtime["post_version"], measure)

        def commit():
            context.commit_post(call, step["post_version"])
            runtime["post_version"] = step["post_version"]
            runtime["post_selected_cpu"] = step["post_selected_cpu"]
        run("cpu_post_commit", commit)
        if observe is not None:
            if not full:
                runtime["last_task"] = context.inspection_task()
            if int(context.position_cuda.item()) != context.initial_tokens + call:
                raise AssertionError("device position did not advance exactly once")
            observe(runtime, step, output, None)
        if checkpoint and call != n:
            checkpoint(call)

    def drain():
        if stream:
            context.finish()
        else:
            if context.phase != "ready":
                raise AssertionError("frozen request must commit its final post before drain")
            context.owner.synchronize()
    run("final_drain", drain)
    # The terminal checkpoint includes finish/drain for every path. No N+1
    # update or observer/accounting readback enters ordinary timing.
    if checkpoint:
        checkpoint(n)
    if observe is not None:
        frozen.account(runtime)
    # Retain driver storage through the terminal memory/accounting observation,
    # just as Frozen retains its internal tape, then release with this result.
    return {"runtime": runtime, "output": output, "feeder": feeder, "feeder_storage": gpu_rows}


def phase_results(groups, prefixes):
    """Difference each sample before summaries/pairing; steady starts after U1."""
    end = prefixes[-1]
    phases = ("initialization", "first_output", "first_step", "steady_decode", "complete")
    phase_groups = {phase: [] for phase in phases}
    for group in groups:
        rows = {phase: [] for phase in phases}
        for sample in group["samples"]:
            initial = sample["initialization"]
            points = {row["decode_calls"]: row for row in sample["prefixes"]}
            first, final = points[1], points[end]
            for phase, left, right in (("initialization", initial, None), ("first_output", first, None),
                    ("first_step", first, initial), ("steady_decode", final, first), ("complete", final, None)):
                value = {key: left[key] - (0 if right is None else right[key]) for key in METRICS}
                rows[phase].append({"path": sample["path"], "prefixes": [{"decode_calls": end, **value}]})
        for phase in phases:
            phase_groups[phase].append({"trial_index": group["trial_index"], "samples": rows[phase]})
    summaries = {}
    for path in PATHS:
        summaries[path] = {}
        for phase in phases:
            values = [sample["prefixes"][0] for group in phase_groups[phase]
                      for sample in group["samples"] if sample["path"] == path]
            summaries[path][phase] = {key: base.summarize([row[key] for row in values]) for key in METRICS}
            if phase == "steady_decode" and end > 1:
                summaries[path][phase]["decode_calls"] = end - 1
                summaries[path][phase]["average_wall_us_per_decode"] = base.summarize(
                    [row[METRICS[0]] / (end - 1) for row in values])
                summaries[path][phase]["average_cuda_interval_us_per_decode"] = base.summarize(
                    [row[METRICS[1]] / (end - 1) for row in values])
    # N=1 has no steady interval; avoid undefined 0/0 paired ratios.
    paired = {phase: frozen.previous.paired(rows, [end], PAIRS)
              for phase, rows in phase_groups.items() if phase != "steady_decode" or end > 1}
    return {"timing": summaries, "paired_comparisons": paired,
            "scope": "sample-wise differences; initialization includes frozen build but streaming build occurs in U1; first_output includes both; steady is terminal minus U1, includes current feeder/staging/execution and final drain, never build_host subtraction from CUDA intervals"}


def validate_layer(evidence, registered, steps, modules):
    # Preserve original validation records and compare this new runner against
    # those exact canonical checks before allowing its performance measurement.
    reference = validation.validate_layer(evidence, registered, steps, modules)
    layer = {**registered, "steps": registered["steps"][:steps]}
    result = {"layer": layer["layer"], "reference": reference, "paths": {},
              "hooks": {}, "without_observer": {}, "feeder": {}, "events": reference["events"]}
    for variant in PATHS:
        if variant == REUSE_PATH or variant in REGISTERED_EXECUTION_PATHS:
            validate_reuse_layer(evidence, registered, steps, modules, result, variant)
            continue
        reference_path = "sparse_stream_graph" if variant == GPU_KEEP_PATH else variant
        canonical = "full" if variant.startswith("full_") else "local_paged"
        for hooked in (False, True):
            def runner(prepared, unused, n, loaded, checkpoint=None, observe=None):
                return run_sequence(registered, variant, n, loaded, checkpoint, observe,
                                    recorder() if hooked else None)
            checked = base.validate_isolated_layer(evidence, layer, modules, paths=(canonical,),
                                                  runner=runner, cold_witness=True)["paths"][canonical]
            if checked != reference["paths"][reference_path]:
                raise AssertionError(f"{variant}: measured runner differs from frozen/streaming oracle")
            result["hooks" if hooked else "paths"][variant] = checked
        final = run_sequence(registered, variant, steps, modules)
        runtime, state = final["runtime"], final["runtime"]["state"]
        context = runtime["resident"]
        step = layer["steps"][-1]
        raw = next(itertools.islice(base.iter_native_frames(evidence, layer["layer"]), steps, None))
        selected = torch.ones_like(step["selected_cpu"]) if canonical == "full" else step["selected_cpu"]
        if canonical != "full":
            base._check_positions(state.positions, selected)
        if int(context.position_cuda.item()) != context.initial_tokens + steps:
            raise AssertionError("unobserved device position differs")
        lengths = (state.tokens,) * state.heads if canonical == "full" else state.lengths_cpu
        result["without_observer"][variant] = modules["attention"].validate_attention(step["query"],
            raw["keys"].to(state.keys.device).contiguous(), raw["values"].to(state.keys.device).contiguous(),
            selected, *state.materialize(), lengths, step["scale"], actual_output=final["output"])
        actual = frozen.account(runtime)
        if actual != reference["execution_accounting"][reference_path]:
            raise AssertionError("complete execution accounting differs from correctness-only entry")
        result["paths"][variant] = {**result["paths"][variant], "accounting": actual}
        result["feeder"][variant] = final["feeder"]
        if variant == GPU_KEEP_PATH:
            # Independently derive rows from preceding post snapshots, rather
            # than the current Attention snapshot used by the frozen helper.
            length = registered["initial"]["keys"].shape[2]
            expected_rows = [torch.ones(state.heads, dtype=torch.bool)] + [
                registered["steps"][call - 2]["post_selected_cpu"][:, length + call - 130]
                for call in range(2, registered["max_append"] + 1)]
            if not torch.equal(torch.stack(final["feeder_storage"]).cpu(), torch.stack(expected_rows)):
                raise AssertionError("GPU replay rows differ from predecessor post decisions")
            if any(hasattr(context, name) for name in ("frames", "inputs", "decision_tape", "decision_rows")):
                raise AssertionError("streaming context retained the future feeder")
            result["gpu_feeder_equivalence"] = {"status": "PASS", "prepared_rows": len(expected_rows),
                                                 "consumed_maturity_rows": steps - 1}
        if "_stream_" in variant and context.phase != "closed":
            raise AssertionError("streaming request was not closed/drained")
        del final, runtime, state, context, raw
        gc.collect()
    result["measured_runner_equivalence"] = "PASS"
    return result


def inspect_reuse_state(state, selected, previous=None):
    """Untimed identity oracle. Reorder copies only AFTER actual Attention.

The production reader consumes the physical unsorted prefix directly. This
helper canonicalizes by the actual sidecar solely to reuse the unchanged
raw-mask K/V and numerical validator; it never supplies the numerical oracle.
"""
    positions, lengths = state.positions, state.lengths_cpu
    packed = state.materialize()
    canonical = [[], []]
    offset = 0
    recent = state.recent_slots_cuda.cpu()
    for head, (pos, length) in enumerate(zip(positions, lengths)):
        expected = torch.where(selected[head])[0]
        ordered, permutation = torch.sort(pos)
        if not torch.equal(ordered, expected):
            raise AssertionError("slot reuse lost, duplicated or changed a selected record")
        if previous is not None:
            old = previous[head]
            retained = selected[head, old]
            if not torch.equal(pos[torch.arange(len(old))[retained]], old[retained]):
                raise AssertionError("a retained record moved from its existing slot")
        count = 128 if state.appended == 0 else 129
        ids = torch.arange(state.total_tokens - count, state.total_tokens)
        entries = (ids - (state.initial_tokens - 128)) % 129
        slots = recent[head, entries]
        if bool(((slots < 0) | (slots >= length)).any()) or not torch.equal(pos[slots], ids):
            raise AssertionError("recent-slot map does not identify the native recent records")
        for out, physical in zip(canonical, packed):
            out.append(physical[offset:offset + length].index_select(0, permutation.to(physical.device)))
        offset += length
    return tuple(torch.cat(rows) for rows in canonical), lengths, positions


def validate_reuse_layer(evidence, registered, steps, modules, result, variant=REUSE_PATH):
    """Validate the actual measured runner, with/without instrumentation/observer."""
    initial_tokens = registered["initial"]["keys"].shape[2]
    full = variant.startswith("full_")
    for hooked in (False, True):
        frames = base.iter_native_frames(evidence, registered["layer"])
        next(frames)
        previous = [tuple(torch.where(row)[0] for row in registered["initial"]["selected"])]
        checks = []

        def observe(runtime, step, actual, unused):
            raw = next(frames)
            call = step["call_index"]
            if raw["call_index"] != call:
                raise AssertionError("raw oracle is at a different boundary")
            state, context = runtime["state"], runtime["resident"]
            selected = torch.ones_like(step["selected_cpu"]) if full else step["selected_cpu"]
            if full:
                packed, lengths = state.materialize(), (state.tokens,) * state.heads
            else:
                packed, lengths, pos = inspect_reuse_state(state, selected, previous[0])
                previous[0] = pos
                task = runtime["last_task"]
                mature = None if call == 1 else initial_tokens + call - 130
                expected_keep = (torch.ones(8, dtype=torch.bool) if call == 1 else
                                 registered["steps"][call - 2]["post_selected_cpu"][:, mature])
                if (task["mature_position"] != mature or task["predecessor_post_version"] != 2 * call - 1
                        or not torch.equal(task["keep_cpu"], expected_keep)):
                    raise AssertionError("slot reuse changed the predecessor decision or effective boundary")
            if variant in REGISTERED_EXECUTION_PATHS:
                for slot, name in ((context.query_slot, "query"), (context.key_slot, "new_keys"),
                                   (context.value_slot, "new_values")):
                    if not torch.equal(slot, step[name]):
                        raise AssertionError("registered producer filled stale or incorrect QKV")
            stats = modules["attention"].validate_attention(step["query"],
                *(raw[name].to(actual.device).contiguous() for name in ("keys", "values")),
                selected, *packed, lengths, step["scale"], actual_output=actual)
            checks.append({"call_index": call, **stats})

        final = run_sequence(registered, variant, steps, modules, observe=observe,
                             measure=recorder() if hooked else None)
        checked = {"status": "PASS", "checks": checks, "accounting": frozen.account(final["runtime"])}
        result["hooks" if hooked else "paths"][variant] = checked
        result["feeder"][variant] = final["feeder"]
        if hooked and checked != result["paths"][variant]:
            raise AssertionError("instrumentation changed slot reuse results or accounting")
        del final
        gc.collect()
    final = run_sequence(registered, variant, steps, modules)
    state, context = final["runtime"]["state"], final["runtime"]["resident"]
    step = registered["steps"][steps - 1]
    selected = torch.ones_like(step["selected_cpu"]) if full else step["selected_cpu"]
    if full:
        packed, lengths = state.materialize(), (state.tokens,) * state.heads
    else:
        packed, lengths, _ = inspect_reuse_state(state, selected)
    raw = next(itertools.islice(base.iter_native_frames(evidence, registered["layer"]), steps, None))
    result["without_observer"][variant] = modules["attention"].validate_attention(step["query"],
        *(raw[name].to(state.keys.device).contiguous() for name in ("keys", "values")),
        selected, *packed, lengths, step["scale"], actual_output=final["output"])
    if (frozen.account(final["runtime"]) != result["paths"][variant]["accounting"] or
            context.phase != "closed" or int(context.position_cuda.item()) != initial_tokens + steps):
        raise AssertionError("unobserved slot reuse execution differs or failed to drain")
    if variant in REGISTERED_EXECUTION_PATHS:
        if len(context.sources) != registered["max_append"]:
            raise AssertionError("registered replay source ownership differs")
        if not full:
            expected = [torch.ones(8, dtype=torch.bool)] + [
                registered["steps"][call - 2]["post_selected_cpu"][:, initial_tokens + call - 130]
                for call in range(2, registered["max_append"] + 1)]
            if not torch.equal(context.keep_tape.cpu(), torch.stack(expected)):
                raise AssertionError("registered KEEP tape differs from preceding post snapshots")
    elif any(hasattr(context, name) for name in ("frames", "inputs", "decision_tape", "decision_rows")):
        raise AssertionError("slot reuse retained the future feeder")
    result["slot_reuse_identity_contract"] = "exact set/values/positions; retained slots stable; recent map exact; no read-side reorder"


def timing_sample(layer, path, steps, modules, prefixes, measure=None, *, setup_diagnostics=False):
    events = {n: torch.cuda.Event(enable_timing=True) for n in (0, *prefixes)}
    begin = torch.cuda.Event(enable_timing=True)
    begin.record()
    for event in events.values():
        event.record()
    torch.cuda.synchronize()
    gc.collect()
    torch.cuda.empty_cache()
    begin.record()
    utc, start = time.time_ns(), time.perf_counter_ns()
    points = []

    def checkpoint(call):
        if call not in events:
            return
        event = events[call]
        event.record()
        sync_start = time.perf_counter_ns()
        event.synchronize()
        now = time.perf_counter_ns()
        points.append({"decode_calls": call, "synchronized_wall_us": (now - start) / 1000,
                       "cuda_interval_us": begin.elapsed_time(event) * 1000,
                       "checkpoint_sync_wait_us": (now - sync_start) / 1000})

    with graph_setup_diagnostics() if setup_diagnostics else nullcontext([]) as setup:
        value = run_sequence(layer, path, steps, modules, checkpoint=checkpoint, measure=measure)
    if [row["decode_calls"] for row in points] != [0, *prefixes]:
        raise AssertionError("missing measured checkpoint")
    row = {"path": path, "initialization": points[0], "prefixes": points[1:],
           "utc_start_ns": utc, "utc_end_ns": time.time_ns(),
           "accounting": frozen.account(value["runtime"]), "feeder": value["feeder"],
           "construction_timing_us": frozen.build_timing(value["runtime"])}
    if setup_diagnostics:
        row["graph_setup_diagnostics"] = setup
        row["capture_outside_context_host_us"] = (row["construction_timing_us"]["capture"]
            - sum(entry["context_host_wall_us"] for entry in setup))
    if measure is not None:
        resolved = measure.resolve()
        row["stages"] = resolved
        row["stage_totals"] = stage_totals(resolved)
        row["steady_stage_totals"] = stage_totals([entry for entry in resolved if entry["decode_call"] > 1])
        if getattr(measure, "initialization_only", False):
            row["initialization_breakdown"] = initialization_breakdown(resolved, points[0])
    del value
    return row


def stage_totals(rows):
    result = {}
    for row in rows:
        entry = result.setdefault(row["stage"], {"calls": 0, "host_wall_us": 0.0})
        entry["calls"] += 1
        entry["host_wall_us"] += row["host_wall_us"]
    return result


def check_sample(row, prior):
    if row["accounting"] != prior["paths"][row["path"]]["accounting"]:
        raise AssertionError("measurement accounting differs from correctness proof")
    if row["feeder"] != prior["feeder"][row["path"]]:
        raise AssertionError("measurement feeder charges differ from correctness proof")


def benchmark(layer, steps, modules, prior, trials, *, setup_diagnostics=False):
    prefixes = comparison_prefixes(steps)
    for path in PATHS:
        warm = run_sequence(layer, path, steps, modules)
        del warm
    entries = frozen.frozen.cache_entries()
    groups = []
    for trial, order in enumerate(base.balanced_orders(PATHS, trials)):
        rows = []
        for path in order:
            row = timing_sample(layer, path, steps, modules, prefixes, setup_diagnostics=setup_diagnostics)
            check_sample(row, prior)
            rows.append(row)
        groups.append({"trial_index": trial, "order": list(order), "samples": rows})
    memory = {}
    for path in PATHS:
        row = base.memory_sequence(layer, path, steps, modules, runner=run_sequence, accounting=frozen.account)
        if row["released_bytes"]["allocated"] != row["baseline_bytes"]["allocated"]:
            raise AssertionError("private backing or Graph pool leaked")
        if row["accounting"] != prior["paths"][path]["accounting"]:
            raise AssertionError("memory accounting differs from proof")
        memory[path] = row
    if entries != frozen.frozen.cache_entries():
        raise AssertionError("new JIT specialization during benchmark")
    return {"layer": layer["layer"], "trial_groups": groups, "phase_results": phase_results(groups, prefixes),
            "paired_comparisons": frozen.previous.paired(groups, prefixes, PAIRS), "memory": memory,
            "decode_intervals": frozen.interval_results(groups, prefixes, paths=PATHS, pairs=PAIRS),
            "compiled_entries_before_after": [entries, frozen.frozen.cache_entries()]}


def profile(layer, steps, modules, prior, trials, output, traces=False):
    prefixes = comparison_prefixes(steps)
    for path in PATHS:
        warm = run_sequence(layer, path, steps, modules)
        del warm
    entries = frozen.frozen.cache_entries()
    variants = tuple((path, hooked) for path in PATHS for hooked in (False, True))
    groups = []
    for trial, order in enumerate(base.balanced_orders(variants, trials)):
        rows = []
        for path, hooked in order:
            row = timing_sample(layer, path, steps, modules, prefixes, recorder() if hooked else None)
            check_sample(row, prior)
            row["instrumented"] = hooked
            rows.append(row)
        groups.append({"trial_index": trial, "samples": rows})
    trace_rows = {}
    if traces:
        for path in PATHS:
            def record(label, function):
                with torch.profiler.record_function(f"stream_comparison::{record.step}::{label}"):
                    return function()
            record.step = 0
            gc.collect()
            torch.cuda.synchronize()
            torch.cuda.empty_cache()
            with torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU,
                                                    torch.profiler.ProfilerActivity.CUDA]) as prof:
                value = run_sequence(layer, path, steps, modules, measure=record)
            destination = output / f"layer_{layer['layer']}_{path}_trace.json"
            prof.export_chrome_trace(str(destination))
            row = {"path": path, "trace": str(destination), "accounting": frozen.account(value["runtime"]),
                   "feeder": value["feeder"]}
            check_sample(row, prior)
            trace_rows[path] = row
            del value
    if entries != frozen.frozen.cache_entries():
        raise AssertionError("new JIT specialization during profile")
    return {"layer": layer["layer"], "paired_trials": groups, "traces": trace_rows,
            "compiled_entries_before_after": [entries, frozen.frozen.cache_entries()],
            "scope": ("initialization-only nested Host and leaf CUDA intervals; plain/hooked pairs; "
                      "no per-stage fences; exclusive Host stages reconcile to init with residual/checkpoint wait; "
                      "events include submission gaps and overlap Host; Decode and Graph construction uninstrumented"
                      if INITIALIZATION_DIAGNOSTICS else
                      "diagnostic Host spans only, plain/hooked disturbance pairs; initialization context span includes frozen graph build, build_timing_us overlaps it; graph_replay Host is submit not device busy; traces separately include setup/capture and legal replays; Host/API/CUDA overlap and must not be added")}


def first_jit(layer, modules):
    if frozen.frozen.cache_entries():
        raise ValueError("first_jit requires an empty task-specific Triton cache")
    rows = []
    for path in PATHS:
        torch.cuda.synchronize()
        before, entries = time.perf_counter_ns(), frozen.frozen.cache_entries()
        value = run_sequence(layer, path, 1, modules)
        elapsed = (time.perf_counter_ns() - before) / 1000
        rows.append({"path": path, "first_context_one_step_and_drain_wall_us": elapsed,
                     "construction_timing_us": frozen.build_timing(value["runtime"]),
                     "compiled_entries_before_after": [entries, frozen.frozen.cache_entries()]})
        del value
        gc.collect()
    return {"layer": layer["layer"], "rows": rows,
            "scope": ("fresh disk cache; old/new Full and C Sparse; includes source registration, "
                      "pointer/KEEP preparation and upload, producer/update first JIT, graph, U1 and drain; "
                      "common preparation/CUDA context excluded; not compiler-only timing"
                      if any(path in PATHS for path in REGISTERED_EXECUTION_PATHS) else
                      "fresh disk cache; first frozen Full/Sparse compile device ABIs, streaming reuses same kernels; includes state/context and graph, U1 and drain; common preparation/CUDA context excluded; not compiler-only timing")}


def prepare_common(evidence, layer_id, budget):
    begin, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
    begin.record()
    end.record()
    torch.cuda.synchronize()
    begin.record()
    start = time.perf_counter_ns()
    layer = base.prepare_layer(evidence, layer_id, budget,
                               native_post_events=NATIVE_KEEP_PATH in PATHS)
    layer["consumer"] = "capacity_kvcache"
    end.record()
    end.synchronize()
    wall = (time.perf_counter_ns() - start) / 1000
    tensors = [layer["initial"][name] for name in ("keys", "values")]
    tensors += [step[name] for step in layer["steps"] for name in ("query", "new_keys", "new_values")]
    return layer, {"synchronized_wall_us": wall, "cuda_interval_us": begin.elapsed_time(end) * 1000,
                   "common_qkv_h2d_payload_bytes": sum(t.numel() * t.element_size() for t in tensors),
                   "registered_feeder_frames": budget,
                   "scope": "one separately measured common saved-trace reconstruction/Adapter/initial+delta QKV H2D per layer; shared by all samples, not runtime-only improvement or online producer; add once to a single-request complete replay if including offline preparation"}


def main():
    global PATHS, PAIRS, MODE, INITIALIZATION_DIAGNOSTICS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("first_jit", "validate", "bench", "profile"))
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--validated", type=Path)
    parser.add_argument("--steps", type=int, default=257)
    parser.add_argument("--capacity-budget", type=int, default=257)
    parser.add_argument("--layers", type=int, nargs="+", default=[0, 17, 35])
    parser.add_argument("--trials", type=int)
    parser.add_argument("--profile-trials", type=int)
    parser.add_argument("--slot-reuse", action="store_true", help="bounded C: Full/GPU-KEEP ordered/GPU-KEEP slot-reuse")
    parser.add_argument("--registered-input", action="store_true", help="bounded A: old/new Full and C Sparse, charged GPU replay producer")
    parser.add_argument("--native-keep", action="store_true",
                        help="A Full / A+C Snapshot KEEP / A+C saved native post KEEP; all preparation charged")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--compact-proof", action="store_true",
                        help="check original proof, then retain only contract/accounting/feeder bills")
    parser.add_argument("--graph-setup-diagnostics", action="store_true",
                        help="separate diagnostic run: time existing GC/cleanup/capture Host calls")
    parser.add_argument("--initialization-diagnostics", action="store_true",
                        help="A+C init-only nested Host/leaf CUDA spans; Decode unchanged; validate/profile only")
    args = parser.parse_args()
    if sum((args.slot_reuse, args.registered_input, args.native_keep)) > 1:
        parser.error("choose one bounded comparison")
    if args.slot_reuse:
        PATHS = ("full_stream_graph", GPU_KEEP_PATH, REUSE_PATH)
        PAIRS = ((GPU_KEEP_PATH, "full_stream_graph"), (REUSE_PATH, GPU_KEEP_PATH),
                 (REUSE_PATH, "full_stream_graph"))
        MODE = "native_streaming_slot_reuse_comparison_v1"
    if args.registered_input:
        PATHS = ("full_stream_graph", REUSE_PATH, REGISTERED_FULL, REGISTERED_SPARSE)
        PAIRS = ((REUSE_PATH, "full_stream_graph"), (REGISTERED_FULL, "full_stream_graph"),
                 (REGISTERED_SPARSE, REUSE_PATH), (REGISTERED_SPARSE, REGISTERED_FULL))
        MODE = "native_registered_input_comparison_v1"
    if args.native_keep:
        PATHS = (*REGISTERED_PATHS, NATIVE_KEEP_PATH)
        PAIRS = ((REGISTERED_SPARSE, REGISTERED_FULL), (NATIVE_KEEP_PATH, REGISTERED_SPARSE),
                 (NATIVE_KEEP_PATH, REGISTERED_FULL))
        MODE = "native_post_keep_comparison_v1"
    args.trials = args.trials or (32 if args.registered_input else 30)
    args.profile_trials = args.profile_trials or (32 if args.registered_input else
                                                  24 if args.slot_reuse or args.native_keep else 20)
    if not 1 <= args.steps <= args.capacity_budget or "TRITON_CACHE_DIR" not in os.environ:
        parser.error("requires 1 <= steps <= capacity budget and task-specific Triton cache")
    cycle = len(PATHS) * 2
    if args.trials < cycle or args.trials % cycle or args.profile_trials < cycle * 2 or args.profile_trials % (cycle * 2):
        parser.error("trials must cover balanced forward/reverse cycles for all paths and plain/hooked variants")
    if args.action in {"bench", "profile"} and not args.validated:
        parser.error("measurement requires matching correctness proof")
    if args.action == "first_jit" and len(args.layers) != 1:
        parser.error("first_jit takes one representative layer")
    if args.trace and args.action != "profile":
        parser.error("--trace is only a separate profile diagnostic")
    if args.compact_proof and not args.validated:
        parser.error("--compact-proof requires the original --validated artifact")
    if args.graph_setup_diagnostics and args.action not in {"validate", "bench"}:
        parser.error("Graph setup diagnostics require validate or a separate bench run")
    if args.initialization_diagnostics and (not (args.registered_input or args.native_keep) or
            args.action not in {"validate", "profile"} or args.trace or args.graph_setup_diagnostics):
        parser.error("initialization diagnostics require registered validate/profile without trace/Graph diagnostics")
    INITIALIZATION_DIAGNOSTICS = args.initialization_diagnostics
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-streaming-comparison-2", "status": "RUNNING", "action": "stream-" + args.action,
              "execution_mode": MODE, "contract": "saved_cpu_decisions_gpu_feeder_control", "paths": list(PATHS),
              "steps": args.steps, "declared_max_append": args.capacity_budget, "layers": args.layers,
              "consumer": "capacity_kvcache", "page_size": 256, "input": str(args.input.resolve()),
              "input_bytes": args.input.stat().st_size, "input_mtime_ns": args.input.stat().st_mtime_ns,
              "trials": args.trials, "profile_trials": args.profile_trials, "results": []}
    if args.native_keep:
        report["contract"] = "saved_native_post_vs_snapshot_keep_control"
    report["graph_setup_diagnostics_enabled"] = args.graph_setup_diagnostics
    report["initialization_diagnostics_enabled"] = INITIALIZATION_DIAGNOSTICS
    try:
        with torch.cuda.device(0), torch.cuda.stream(torch.cuda.default_stream(0)), torch.inference_mode():
            report["environment"] = base.environment()
            start = time.perf_counter_ns()
            evidence = torch.load(args.input, map_location="cpu", weights_only=True)
            report["shared_trace_load_wall_us"] = (time.perf_counter_ns() - start) / 1000
            if (evidence.get("schema") != "kvzap-native-software-loop-delta-input-1" or
                    evidence.get("profile") != "kvzap_native_post_hook" or evidence.get("context_tokens") != 4096 or
                    evidence.get("window") != 128 or args.capacity_budget > evidence["decode_steps"] or
                    not args.layers or len(set(args.layers)) != len(args.layers) or
                    not set(args.layers).issubset(evidence["layers"])):
                raise ValueError("requires unchanged real 4k/native W128 trace")
            report["profile"] = evidence["profile"]
            proof = None
            if args.validated:
                proof, report["shared_proof_preparation"] = load_measurement_proof(
                    args.validated, report, compact=args.compact_proof)
            modules = base.candidate_modules()
            load_runtimes()
            for layer_id in args.layers:
                layer, common = prepare_common(evidence, layer_id, args.capacity_budget)
                if args.action == "first_jit":
                    result = first_jit(layer, modules)
                elif args.action == "validate":
                    with graph_setup_diagnostics() if args.graph_setup_diagnostics else nullcontext([]) as setup:
                        result = validate_layer(evidence, layer, args.steps, modules)
                    if args.graph_setup_diagnostics:
                        result["graph_setup_diagnostics"] = setup
                else:
                    prior = next(row for row in proof["results"] if row["layer"] == layer_id)
                    result = (benchmark(layer, args.steps, modules, prior, args.trials,
                                        setup_diagnostics=args.graph_setup_diagnostics) if args.action == "bench" else
                              profile(layer, args.steps, modules, prior, args.profile_trials, args.output, args.trace))
                result["common_preparation"] = common
                report["results"].append(result)
                (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
                print(json.dumps({"layer": layer_id, "action": args.action, "status": "LAYER_PASS"}), flush=True)
                del layer
                gc.collect()
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
        report["status"] = "PASS"
        report["scope"] = {
            "shared_preparation": "trace loading and Adapter/QKV H2D measured separately; immutable resident initial/delta QKV common; not online model/predictor or free feeder",
            "complete_candidate": "state allocation/packing, context/registration, each candidate's single tape preparation/stack/upload/row views or current CPU KEEP/H2D, slots/copies/checks, graph setup/reset, replay/post, terminal owner drain and common checkpoint fences",
            "fairness": "Frozen Sparse and GPU-feeder Streaming each pay for one identical BxH tape and use current GPU rows; original CPU-feeder Streaming retained as same-round control; same B/N/QKV and corresponding Full/Sparse layout/kernels/Consumer; saved decisions are not an online producer",
            "gpu_feeder": "driver owns the tape and cached row views until terminal observation; runtime receives only current row after predecessor post, U1 uses internal all-KEEP; no per-step KEEP CPU extraction/H2D in this path; preparation including unused U1 tape row is charged",
            "phases": "frozen graph in init, stream graph in U1; compare first_output cumulative and total; steady after U1 on both, never subtract Host build time from CUDA intervals",
            "intervals": "adjacent same-sample checkpoint differences; first interval includes U1 Graph build for streaming paths; later intervals use their actual step counts; every prefix retains the same full capacity/source reservation",
            "timing": "paired same-group wall/event; event interval includes Host idle/submission gaps, not pure device busy; JIT separate; diagnostic hooks/traces separate from uninstrumented totals",
            "unchanged": "frozen runtime, streaming runtime, algorithm decisions, P256/W128, three kernels, Consumer and dependency environment; no dynamic page management"}
        report["scope"]["proof"] = "full artifact always checked first; optional compact projection retains contract and per-path accounting/feeder bills; read/parse/release/GC separately charged as shared offline preparation; original evidence is not deleted"
        report["scope"]["graph_setup_diagnostic"] = "optional separate Host-call diagnostic; no skipped GC/cleanup/synchronization; GC, framework cleanup/context, capture API+body are disjoint within context; outer capture residual includes constructor/final stream fence; not GPU busy time or formal uninstrumented performance"
        if args.slot_reuse:
            report["scope"]["fairness"] = "same Streaming input contract, charged identical BxH GPU KEEP feeder for both Sparse paths, same QKV/B/N/Graph/Consumer; Full has no Sparse KEEP obligation"
            report["scope"]["unchanged"] = "Full and ordered Sparse runtime unchanged; candidate changes physical order/recent-slot state and two update kernels only; same selection/boundaries/P256/reservation/Consumer/environment; no online predictor or dynamic pages"
            report["scope"]["identity_validation"] = "canonical copies reordered only AFTER actual unsorted Attention, outside timing; raw source+mask independent numerical oracle and original error gate unchanged"
        if args.registered_input:
            report["scope"]["complete_candidate"] = "same state/context/build/drain charges; registered candidates additionally pay source validation/ownership, CPU pointer-table construction and H2D; Sparse pays one complete KEEP tape; producer fill is a real kernel inside every replay"
            report["scope"]["fairness"] = "old/new Full and old/new C Sparse; same saved CPU decisions, common ready GPU QKV, B/N, update and Consumer; Full receives the same registered QKV producer; source registration and all device fill work charged; conditional replay, not online producer"
            report["scope"]["gpu_feeder"] = "registered candidates retain immutable source Tensor references and Bx5 int64 pointer/stride table; device position selects current row into fixed slots; Sparse also retains charged BxH KEEP tape, U1 sentinel; no free producer or future-free initialization claim"
            report["scope"]["unchanged"] = "frozen Full/ordered/C runtime and update kernels, selection, effective boundary, Page reservation, Consumer and environment; no model integration or dynamic pages"
        if args.native_keep:
            report["scope"]["complete_candidate"] = "all A+C state/packing/context/source registration/build/drain charges retained; native Sparse pays event validation, DROP stacking, batched inversion, BxH allocation and H2D; snapshot Sparse retains its original per-row extraction/stack/upload"
            report["scope"]["fairness"] = "same-round A Full, A+C Snapshot Sparse and A+C native-post Sparse; same immutable QKV, B/N, Page layout, kernels, Graph and Consumer; all own KEEP preparation charged; common raw event references retained without precomputing KEEP; no subtraction from old measurements"
            report["scope"]["gpu_feeder"] = "same registered GPU producer and fixed slots; native BxH replay tape row0 all KEEP, Ut row from post(t-1) DROP inverse; post(B) not consumed; B rows charged even when N<B; CPU capture, future table and QKV source registration remain replay-only, not an online predictor"
            report["scope"]["unchanged"] = "A+C execution/two C update kernels plus producer fill, original selection and post-to-next-Attention boundary, initial packing/state, QKV registration, capacity/Page layout, Consumer and dependencies; no online integration, dynamic pages or KEEP handoff runtime change"
            report["scope"]["native_preparation_diagnostic"] = "ordinary profile parent cpu_feeder_tape_prepare includes its native children: do not add inclusive spans; initialization-diagnostics reports exclusive Host breakdown and upload event separately; instrumented and ordinary trials stay separate"
    except Exception as exc:
        report.update(status="FAIL", error=repr(exc))
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
