#!/usr/bin/env python3
"""Live-input Full/Sparse isolated service comparison, not model decode timing.

The native KVzap model produces one common trajectory. Both private backends
consume current GPU Q/K/V; only Sparse receives native mature DROP. Validation
is a separate action. Timing fences isolate each service and change scheduling:
their sum is NOT an online request latency or proof of end-to-end break-even.
Explicit --sparse-takeover is validation-only: selected Decode outputs drive the model.
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import time

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.run_kvzap_software_loop import capture_prefix, load_research, native_modules, select_capture_request
from tools.run_kvzap_incremental_reference import DenseSource
from tools.run_kvzap_streaming_comparison import inspect_reuse_state

SCHEMA = "kvzap-live-isolated-service-1"
PATHS = ("full", "sparse")
COMPARE_PATHS = ("staged_full", "staged_sparse", "fused_full", "fused_sparse")


def difference_stats(actual, reference):
    delta = (actual.float() - reference.float()).abs()
    return {"exact": torch.equal(actual, reference), "max_abs": float(delta.max()),
            "mean_abs": float(delta.mean()), "rms": float(delta.square().mean().sqrt()),
            "reference_abs_max": float(reference.float().abs().max())}


class TakeoverDiagnostics:
    """Untimed first-Decode attribution; references never drive the model.

    Keep actual layer inputs/outputs and logits on CPU. Evaluate native fake-key
    Attention on private K/V copies, plus explicit-mask SDPA on the same pristine
    records. Do not replace a runtime output or change the existing error gate.
    """

    def __init__(self, model):
        self.call = -1
        self.tensors, self.rows, self.handles = {}, [], []
        self.handles.append(model.register_forward_pre_hook(self._begin, with_kwargs=True))
        for layer, block in enumerate(model.model.layers):
            def before(module, args, kwargs, layer=layer):
                self.save(f"layer{layer}/hidden", kwargs["hidden_states"][:, -1:])
            def after(module, args, output, layer=layer):
                self.save(f"layer{layer}/projected_actual", output[0][:, -1:])
            def block_after(module, args, output, layer=layer):
                value = output if isinstance(output, torch.Tensor) else output[0]
                self.save(f"layer{layer}/block_output", value[:, -1:])
            self.handles.extend((block.self_attn.register_forward_pre_hook(before, with_kwargs=True),
                                 block.self_attn.register_forward_hook(after),
                                 block.register_forward_hook(block_after)))

    def _begin(self, module, args, kwargs):
        self.call += 1
        self.save("input_ids", kwargs["input_ids"])

    def save(self, name, value):
        if self.call in (0, 1):
            self.tensors[f"u{self.call}/{name}"] = value.detach().cpu().clone()

    def selected_attention(self, original, module, query, key, value, mask, dropout, kwargs, pair, sparse):
        if self.call != 1:
            return
        from transformers.integrations.sdpa_attention import sdpa_attention_forward

        if mask is not None or dropout != 0 or module.sliding_window is not None:
            raise ValueError("first-Decode diagnosis requires the existing unwindowed unmasked consumer")
        selected = pair.adapter.current.selected.to(query.device)
        raw_key, raw_value = pair.raw
        indices = torch.where((~selected)[None])
        old_mask = getattr(module, "masked_key_indices", None)
        fake_key = raw_key.clone()
        try:
            module.masked_key_indices = indices
            native = original(module, query.clone(), fake_key, raw_value.clone(), mask, dropout, **kwargs)[0]
        finally:
            module.masked_key_indices = old_mask
        groups = query.shape[1] // raw_key.shape[1]
        explicit_mask = selected.repeat_interleave(groups, dim=0)[None, :, None, :]
        explicit = sdpa_attention_forward(module, query, raw_key, raw_value, explicit_mask,
                                          dropout=dropout, **kwargs)[0]
        scale = float(kwargs.get("scaling", module.scaling))
        fp32 = pair.attention.dense_reference(query.float(), raw_key.float(), raw_value.float(),
                                              selected, scale).transpose(1, 2)
        outputs = {"native_copy": native, "explicit_sdpa": explicit,
                   "sparse": sparse.transpose(1, 2), "fp32_rounded": fp32.to(query.dtype)}
        stem = f"layer{module.layer_idx}/"
        for name, tensor in {"query": query, "raw_key": raw_key, "raw_value": raw_value,
                             "selected": selected, "fake_key": fake_key, "fp32": fp32, **outputs}.items():
            self.save(stem + name, tensor)
        projections = {}
        for name, tensor in outputs.items():
            projected = torch.nn.functional.linear(tensor.reshape(1, 1, -1), module.o_proj.weight,
                                                    module.o_proj.bias)
            projections[name] = projected
            self.save(stem + "projected_" + name, projected)
        fake_scores = torch.matmul(query.float(), fake_key.float().repeat_interleave(groups, dim=1)
                                   .transpose(-1, -2)) * scale
        dropped = ~explicit_mask
        fake_mass = torch.softmax(fake_scores, dim=-1).masked_fill(~dropped, 0).sum(-1)
        allowed = next(row["allowed_max_abs_error"] for row in reversed(pair.checks)
                       if row["call"] == 1 and row["path"] == "sparse")
        self.rows.append({"layer": module.layer_idx, "call": 1,
            "attention_vs_fp32_rounded": {name: difference_stats(t, outputs["fp32_rounded"])
                                         for name, t in outputs.items()},
            "attention_vs_native": {name: difference_stats(t, native) for name, t in outputs.items()},
            "projection_vs_native": {name: difference_stats(t, projections["native_copy"])
                                     for name, t in projections.items()},
            "original_allowed_max_abs_error": allowed,
            "original_gate_by_output": {name: difference_stats(t, outputs["fp32_rounded"])["max_abs"] <= allowed
                                        for name, t in outputs.items()},
            "dropped_records": int((~selected).sum()), "fake_dropped_probability_max": float(fake_mass.max()),
            "fake_dropped_score_max": float(fake_scores[dropped].max()) if bool(dropped.any()) else None,
            "native_mask_restored": getattr(module, "masked_key_indices", None) is old_mask})

    def logits(self, logits):
        self.save("logits", logits)

    def close(self, output):
        for handle in self.handles:
            handle.remove()
        torch.save(self.tensors, output / "first_decode_tensors.pt")
        (output / "first_decode_diagnostics.json").write_text(json.dumps({"rows": self.rows,
            "scope": "Same current input local references; actual layer propagation and logits. No performance data. "
                     "Only Prefill and first Decode are retained; no reference output drives generation."}, indent=2) + "\n")


def arm_order(round_index, layer, call, paths=PATHS):
    if len(paths) == 1:
        return paths
    if paths == COMPARE_PATHS:
        # Across four rounds each arm occupies every position and each ordered
        # adjacent pair occurs once. Cold process effects remain in the bill.
        orders = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
        return tuple(paths[i] for i in orders[(round_index + layer + call) % 4])
    return PATHS if (round_index + layer + call) % 2 == 0 else PATHS[::-1]


class ServiceRecorder:
    """Paired wall/event intervals with source-ready waits kept unassigned.

One reusable event pair; no capacity-sized event/decision trajectory. Detail
events are diagnostic only, and their spans overlap the enclosing service.
Event allocation/priming is measurement-tool setup, recorded separately.
"""

    def __init__(self, owner, *, details=False):
        self.owner, self.details = owner, details
        self.rows, self.waits, self.active = [], [], None
        self.detail_depth = 0
        start = time.perf_counter_ns()
        self.events = [torch.cuda.Event(enable_timing=True) for _ in range(12)]
        for event in self.events:
            event.record(owner)
        owner.synchronize()
        self.setup_wall_us = (time.perf_counter_ns() - start) / 1000

    def ready(self, layer, call, boundary):
        start = time.perf_counter_ns()
        self.owner.synchronize()
        self.waits.append({"layer": layer, "call": call, "boundary": boundary,
                           "host_wait_us": (time.perf_counter_ns() - start) / 1000})

    def begin(self, layer, call, path, stage):
        if self.active is not None:
            raise ValueError("service windows must not overlap")
        self.active = {"layer": layer, "call": call, "path": path, "stage": stage,
                       "details": [], "start_ns": time.perf_counter_ns()}
        self.events[0].record(self.owner)

    def end(self):
        row = self.active
        if row is None:
            raise ValueError("no service window to finish")
        self.events[1].record(self.owner)
        submitted = time.perf_counter_ns()
        self.events[1].synchronize()
        end = time.perf_counter_ns()
        row.update(host_submit_us=(submitted - row["start_ns"]) / 1000,
                   host_end_wait_us=(end - submitted) / 1000,
                   synchronized_wall_us=(end - row.pop("start_ns")) / 1000,
                   cuda_interval_us=self.events[0].elapsed_time(self.events[1]) * 1000)
        self.active = None
        self.rows.append(row)
        return row

    def call(self, layer, call, path, stage, function):
        self.begin(layer, call, path, stage)
        result = function()
        self.end()
        return result

    def detail(self, label, function):
        if not self.details:
            return function()
        start = time.perf_counter_ns()
        depth = self.detail_depth
        self.detail_depth += 1
        try:
            with torch.profiler.record_function(label):
                result = function()
        finally:
            self.detail_depth -= 1
        self.active["details"].append({"stage": label, "depth": depth,
                                       "host_us": (time.perf_counter_ns() - start) / 1000})
        return result


def frontend_trace_activity(events):
    """Attribute device work by CPU launch correlation, retaining missing links.

    Device work can finish after its Host range; GPU timestamps alone cannot
    assign it. Durations are activities, not additional service wall time.
    """
    spans = [e for e in events if e.get("ph") == "X" and
             e.get("name", "").startswith("kvzap_frontend/")]

    def stage_for(event):
        matching = [s for s in spans if s.get("pid") == event.get("pid") and
                    s.get("tid") == event.get("tid") and
                    s["ts"] <= event["ts"] <= s["ts"] + s["dur"]]
        return min(matching, key=lambda s: s["dur"])["name"].split("/", 1)[1] if matching else "unattributed"

    launches, external, activity = {}, {}, {}
    for e in events:
        if e.get("ph") != "X":
            continue
        args = e.get("args", {})
        if e.get("cat") in {"cpu_op", "user_annotation"} and "External id" in args:
            external[args["External id"]] = stage_for(e)
        if e.get("cat") in {"cuda_runtime", "cuda_driver"} and "correlation" in args:
            launches[args["correlation"]] = stage_for(e)
    for e in events:
        if e.get("ph") != "X" or e.get("cat") not in {"kernel", "gpu_memcpy", "gpu_memset"}:
            continue
        args = e.get("args", {})
        stage = launches.get(args.get("correlation"), "unattributed")
        if stage == "unattributed":
            stage = external.get(args.get("External id"), stage)
        values = activity.setdefault(stage, {})
        name = e["cat"] + ":" + e["name"]
        value = values.setdefault(name, {"count": 0, "duration_us": 0.0})
        value["count"] += 1
        value["duration_us"] += e["dur"]
    return activity


class FrontendAttribution:
    """Selected-call diagnostic only; no score or execution-order changes."""

    def __init__(self, pair, module, owner, trace_dir):
        self.pair, self.owner, self.trace_dir = pair, owner, trace_dir
        self.rows, self.handles = [], []
        self.profile = self.span = self.row = None
        start = time.perf_counter_ns()
        self.events = [torch.cuda.Event(enable_timing=True) for _ in range(2)]
        for event in self.events:
            event.record(owner)
        owner.synchronize()
        self.handles = [module.register_forward_pre_hook(self.mlp_begin),
                        module.register_forward_hook(self.mlp_end)]
        self.setup_wall_us = (time.perf_counter_ns() - start) / 1000

    def begin(self):
        if self.pair.call not in self.pair.profile_calls:
            return
        self.row = {"round": self.pair.round_index, "layer": self.pair.layer,
                    "call": self.pair.call, "host_ranges_us": {}, "mlp_calls": 0}
        self.profile = torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU,
                                                        torch.profiler.ProfilerActivity.CUDA])
        self.profile.__enter__()

    def span_begin(self, name):
        if self.profile is None:
            return
        self.span = torch.profiler.record_function("kvzap_frontend/" + name)
        self.span.__enter__()
        self.span_name, self.span_start = name, time.perf_counter_ns()

    def span_end(self):
        if self.span is not None:
            self.row["host_ranges_us"][self.span_name] = (time.perf_counter_ns() - self.span_start) / 1000
            self.span.__exit__(None, None, None)
            self.span = None

    def stage(self, stage, phase):
        if phase == "begin":
            self.span_begin("predictor_prepare" if stage == "predictor" else stage)
        else:
            self.span_end()

    def mlp_begin(self, module, inputs):
        if self.profile is not None:
            self.span_end()
            self.events[0].record(self.owner)
            self.span_begin("mlp")
            self.row["mlp_calls"] += 1

    def mlp_end(self, module, inputs, output):
        if self.profile is not None:
            self.span_end()
            self.events[1].record(self.owner)
            self.span_begin("predictor_finalize")

    def end(self):
        if self.profile is None:
            return
        # Diagnostic wait/export is outside the enclosing producer timer.
        # Ordinary bench installs no hooks or additional CUDA events.
        self.events[1].synchronize()
        self.row["mlp_cuda_interval_us"] = self.events[0].elapsed_time(self.events[1]) * 1000
        self.profile.__exit__(None, None, None)
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        path = self.trace_dir / f"r{self.pair.round_index}_l{self.pair.layer}_u{self.pair.call}_frontend.json"
        self.profile.export_chrome_trace(str(path))
        self.profile = None
        self.row["trace"] = str(path)
        self.row["device_activity"] = frontend_trace_activity(json.loads(path.read_text())["traceEvents"])
        self.row["mlp_kernel_active_us"] = sum(v["duration_us"] for k, v in
            self.row["device_activity"].get("mlp", {}).items() if k.startswith("kernel:"))
        self.row["device_activity_status"] = "observed" if self.row["mlp_kernel_active_us"] > 0 else "missing"
        self.rows.append(self.row)
        self.row = None

    def close(self):
        self.span_end()
        if self.profile is not None:
            self.profile.__exit__(None, None, None)
            self.profile = None
        for handle in self.handles:
            handle.remove()
        self.handles.clear()


class LivePair:
    """One layer, bounded state, both controls on exactly the current input."""

    def __init__(self, *, layer, initial_tokens, capacity, round_index, validate,
                 recorder=None, trace_dir=None, profile_calls=(), fused_supply=False, compare_supply=False,
                 execution_paths=None, frontend_attribution=False, sparse_takeover=False):
        self.layer, self.initial_tokens, self.capacity = layer, initial_tokens, capacity
        self.round_index, self.validate, self.recorder = round_index, validate, recorder
        self.trace_dir, self.profile_calls = trace_dir, set(profile_calls)
        self.fused_supply = fused_supply
        self.paths = execution_paths if execution_paths is not None else (COMPARE_PATHS if compare_supply else PATHS)
        self.kinds = {path: "full" if path.endswith("full") else "sparse" for path in self.paths}
        self.fused_by_path = {path: path.startswith("fused_") if compare_supply else fused_supply
                              for path in self.paths}
        self.contexts, self.call = {}, -1
        self.initial = None
        self.checks, self.initial_checks, self.posts = [], [], []
        self.live = load_research("sparse_kv_live")
        self.ref = load_research("sparse_kv") if validate else None
        self.adapter = self.ref.NativeKVzapAdapter("live_pair", layer, 8) if validate else None
        self.attention = load_research("sparse_kv_attention") if validate else None
        self.raw, self.previous_positions = None, {}
        self.producer_detail = None
        self.producer = None
        self.frontend = None
        self.frontend_attribution = frontend_attribution
        self.commit_rows = []
        if sparse_takeover and (not validate or recorder is not None or compare_supply):
            raise ValueError("takeover is an untimed paired correctness check")
        self.sparse_takeover = sparse_takeover
        self.native_backing_exact_checks = self.mask_disabled_posts = 0

    def _takeover_reference_indices(self, event=None):
        # CPU correctness ledger only. It never feeds scores, DROP, Graph or the
        # model, and is separate from the disabled native cumulative GPU mask.
        current = self.adapter.current
        if current is None:
            return None
        selected = current.selected.clone()
        if event is not None:
            start = event["matured_start"]
            drop = event["matured_drop_mask"][0].cpu()
            selected[:, start:start + drop.shape[1]] &= ~drop
        return torch.where((~selected).unsqueeze(0))

    def _service(self, path, stage, function):
        trace = (self.trace_dir is not None and self.call in self.profile_calls and
                 stage in {"initialize", "step", "post"})
        context = (torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU,
                                                     torch.profiler.ProfilerActivity.CUDA]) if trace else nullcontext())
        with context as profile:
            result = (function() if self.recorder is None else
                      self.recorder.call(self.layer, self.call, path, stage, function))
        if trace:
            self.trace_dir.mkdir(parents=True, exist_ok=True)
            trace_path = self.trace_dir / f"r{self.round_index}_l{self.layer}_u{self.call}_{path}_{stage}.json"
            profile.export_chrome_trace(str(trace_path))
            # Actual Graph kernel activity, independently of Host API spans.
            # Keep names rather than guessing which version-specific FA name
            # belongs to Attention; the raw trace remains available for review.
            events = json.loads(trace_path.read_text()).get("traceEvents", [])
            activity = {}
            for event in events:
                if event.get("ph") == "X" and event.get("cat") in {"kernel", "gpu_memcpy", "gpu_memset"}:
                    key = event["cat"] + ":" + event["name"]
                    entry = activity.setdefault(key, {"count": 0, "duration_us": 0.0})
                    entry["count"] += 1
                    entry["duration_us"] += event["dur"]
            self.recorder.rows[-1]["device_activity"] = activity
            self.recorder.rows[-1]["device_activity_status"] = "observed" if activity else "missing"
            self.recorder.rows[-1]["trace"] = str(trace_path)
        return result

    def _detail(self, label, function):
        return function() if self.recorder is None else self.recorder.detail(label, function)

    def before_attention(self, query, key, value, scale, masked_indices=None, *, cache_positions=None):
        self.call += 1
        logical_tokens = self.initial_tokens + self.call
        current_only = self.call > 0 and getattr(self, "current_only", False)
        if key.shape[2] != (1 if current_only else logical_tokens):
            raise ValueError("native cache extent differs from the current call")
        if self.validate:
            if cache_positions is None:
                raise ValueError("validation needs the actual native cache_position")
            if self.sparse_takeover:
                if masked_indices is not None:
                    raise AssertionError("takeover consumer still has native masked indices")
                masked_indices = self._takeover_reference_indices()
            oracle = self.adapter.observe_attention(total_tokens=logical_tokens, new_positions=cache_positions,
                                                    masked_indices=None if self.call == 0 else masked_indices)
        if self.call == 0:
            # Borrow only until this Prefill's post callback. Native fake-key
            # rewriting cannot occur before the following Decode call.
            self.initial = (key, value, query.shape[1], scale)
            if self.validate:
                self.raw = (key.clone(), value.clone())
            return
        if self.recorder:
            self.recorder.ready(self.layer, self.call, "current_qkv_ready")
        outputs = {}
        for path in arm_order(self.round_index, self.layer, self.call, self.paths):
            def execute(path=path):
                c = self.contexts[path]
                measure = self._detail if self.recorder and self.recorder.details else None
                if self.producer is not None:
                    return c.execute_fixed(self.call, measure=measure)
                return c.execute(self.call, query, key[:, :, -1:], value[:, :, -1:], measure=measure)
            outputs[path] = self._service(path, "step", execute)
        if self.validate:
            # Independent pristine history, never copied from either candidate
            # or from fake-mutated historical native key rows.
            self.raw = tuple(torch.cat((old, new[:, :, -1:]), dim=2) for old, new in zip(self.raw, (key, value)))
            if self.sparse_takeover and not current_only:
                if not all(torch.equal(a, b) for a, b in zip(self.raw, (key, value))):
                    raise AssertionError("retained native backing was unexpectedly rewritten")
                self.native_backing_exact_checks += 1
            for path in self.paths:
                c = self.contexts[path]
                selected = torch.ones_like(oracle.selected) if self.kinds[path] == "full" else oracle.selected
                if self.kinds[path] == "full":
                    packed, lengths = c.state.materialize(), (c.state.tokens,) * 8
                else:
                    packed, lengths, self.previous_positions[path] = inspect_reuse_state(
                        c.state, selected, self.previous_positions.get(path))
                    task = c.inspection_task()
                    mature = None if self.call == 1 else self.initial_tokens + self.call - 130
                    expected = torch.ones(8, dtype=torch.bool) if self.call == 1 else selected[:, mature]
                    if (task["mature_position"] != mature or task["predecessor_post_version"] != 2 * self.call - 1 or
                            not torch.equal(task["keep_cpu"], expected)):
                        raise AssertionError("GPU KEEP differs from native selection/boundary")
                stats = self.attention.validate_attention(query, *self.raw, selected, *packed, lengths, scale,
                    actual_output=outputs[path], **({'on_numerical_error': self.on_numerical_error}
                        if getattr(self, 'on_numerical_error', None) is not None else {}))
                for slot, source in ((c.query_slot, query), (c.key_slot, key[:, :, -1:]), (c.value_slot, value[:, :, -1:])):
                    if not torch.equal(slot, source):
                        raise AssertionError("current Q/K/V staging changed data")
                self.checks.append({"path": path, "call": self.call, **stats})
        return outputs.get("sparse")

    def post(self, event, masked_indices=None):
        if (event["cache_len"] != self.initial_tokens + self.call or
                bool(event["prefilling"]) != (self.call == 0) or event["q_len"] != (self.initial_tokens if self.call == 0 else 1)):
            raise ValueError("unexpected native device publication boundary")
        if self.recorder:
            self.recorder.ready(self.layer, self.call, "native_post_ready")
        for path in arm_order(self.round_index, self.layer, self.call, self.paths):
            if self.call == 0:
                def initialize(path=path):
                    keys, values, q_heads, scale = self.initial
                    detail = self._detail if self.recorder and self.recorder.details else None
                    if self.kinds[path] == "full":
                        state = DenseSource(keys, values, self.capacity, measure=detail)
                        cls = self.live.LiveFullKVExecution
                    else:
                        def initial_selection():
                            drop = event["matured_drop_mask"]
                            if event["matured_start"] != 0 or drop.shape != (1, 8, self.initial_tokens - 128):
                                raise ValueError("initial DROP must cover exactly the mature Prefill prefix")
                            selected = torch.ones((8, self.initial_tokens), dtype=torch.bool)
                            selected[:, :-128] = ~drop[0].cpu()
                            protected = torch.zeros_like(selected)
                            protected[:, -128:] = True
                            return selected, protected
                        selected, protected = self._detail("initial_selection_readback", initial_selection)
                        state = self.live.SlotReusePagedKV.create(keys, values, selected, protected,
                                                                  max_append=self.capacity, measure=detail)
                        cls = self.live.LiveKVExecution
                    context = self._detail("context_create", lambda: cls(
                        state, mode=f"{self.kinds[path]}_stream_graph", q_heads=q_heads, scale=scale,
                        capacity_budget=self.capacity, fused_supply=self.fused_by_path[path]))
                    if self.producer is not None:
                        self._detail("bind_producer", lambda: context.bind_producer(self.producer))
                    return context
                self.contexts[path] = self._service(path, "initialize", initialize)
            else:
                c = self.contexts[path]
                kwargs = {} if self.kinds[path] == "full" else {k: event[k] for k in (
                    "matured_start", "matured_drop_mask", "score_buffer_length")}
                self._service(path, "post", lambda c=c, kwargs=kwargs: c.publish_post(
                    self.call, **kwargs, measure=self._detail if self.recorder and self.recorder.details else None))
        if self.producer is not None and self.call > 0:
            commit_start = time.perf_counter_ns() if self.frontend_attribution else None
            self.producer.commit_post(self.call)
            if commit_start is not None:
                self.commit_rows.append({"round": self.round_index, "layer": self.layer, "call": self.call,
                    "stage": "producer_commit", "host_call_us": (time.perf_counter_ns() - commit_start) / 1000,
                    "scope": "Shared final Host commit; outside per-path post and DMS; no added GPU fence"})
        if self.validate:
            self.observe_post(event, masked_indices)
        if self.call == 0:
            self.initial = None

    def observe_post(self, event, masked_indices=None):
        """Validation ledger only; never publishes or mutates an execution path."""
        if self.validate:
            if self.sparse_takeover:
                if masked_indices is not None:
                    raise AssertionError("native cumulative mask must remain absent in takeover layers")
                self.mask_disabled_posts += 1
                masked_indices = self._takeover_reference_indices(event)
            oracle = self.adapter.observe_post_hook(matured_start=event["matured_start"],
                matured_drop_mask=event["matured_drop_mask"], score_buffer_length=event["score_buffer_length"],
                masked_indices=masked_indices)
            if self.call == 0:
                for path in self.paths:
                    state = self.contexts[path].state
                    selected = torch.ones_like(oracle.selected) if self.kinds[path] == "full" else oracle.selected
                    if self.kinds[path] == "full":
                        packed, lengths = state.materialize(), (self.initial_tokens,) * 8
                    else:
                        packed, lengths, self.previous_positions[path] = inspect_reuse_state(state, selected)
                    for actual, raw in zip(packed, self.raw):
                        expected = torch.cat([raw[0, h, selected[h].to(raw.device)] for h in range(8)]).unsqueeze(1)
                        if not torch.equal(actual, expected):
                            raise AssertionError("initial backing differs from original records")
                    self.initial_checks.append({"path": path, "lengths": list(lengths), "exact_kv": True})
            self.posts.append({"call": self.call, "post_version": oracle.version,
                               "matured_start": event["matured_start"], "drop_count": int(event["matured_drop_mask"].sum()),
                               "drop_bits": event["matured_drop_mask"].cpu().tolist()})

    def native_stage(self, stage, phase):
        r = self.recorder
        if self.frontend is not None and stage == "setup" and phase == "begin":
            self.frontend.begin()
        if self.frontend is not None:
            self.frontend.stage(stage, phase)
        if r is None:
            if self.frontend is not None and stage == "native_ratio" and phase == "end":
                self.frontend.end()
            return
        if stage == "setup" and phase == "begin":
            r.ready(self.layer, self.call, "native_producer_input_ready")
            r.begin(self.layer, self.call, "native_producer", "producer")
        if r.details:
            index = ("setup", "predictor", "maturity", "native_mask_maintenance", "native_ratio").index(stage)
            if phase == "begin":
                r.events[2 + 2 * index].record(r.owner)
                self.producer_detail = time.perf_counter_ns()
            else:
                r.events[3 + 2 * index].record(r.owner)
                r.active["details"].append({"stage": stage, "host_us": (time.perf_counter_ns() - self.producer_detail) / 1000})
        if stage == "native_ratio" and phase == "end":
            row = r.end()
            if r.details:
                for i, detail in enumerate(row["details"]):
                    detail["cuda_interval_us"] = r.events[2 + 2 * i].elapsed_time(r.events[3 + 2 * i]) * 1000
                row["unattributed_host_submit_us"] = row["host_submit_us"] - sum(d["host_us"] for d in row["details"])
            if self.frontend is not None:
                self.frontend.end()

    def finish(self):
        if self.recorder:
            self.recorder.ready(self.layer, self.call, "terminal_readers_ready")
        for path in arm_order(self.round_index, self.layer, self.call, self.paths):
            self._service(path, "finish", self.contexts[path].finish)
        if self.validate and (len(self.initial_checks) != len(self.paths) or
                              len(self.checks) != self.call * len(self.paths) or
                              len(self.posts) != self.call + 1):
            raise AssertionError("incomplete paired correctness checks")
        result = {"layer": self.layer, "completed_calls": self.call,
                "checks": self.checks, "initial_checks": self.initial_checks, "posts": self.posts,
                "terminal": {path: {"phase": c.phase, "call": c.call, "post_version": c.post_version,
                                    "accounting": c.refresh_accounting(), "state": c.state.accounting(),
                                    "graph_setup_host_us": c.build_timing_us}
                             for path, c in self.contexts.items()}}
        if self.sparse_takeover:
            result["takeover_validation"] = {"native_backing_exact_checks": self.native_backing_exact_checks,
                                             "mask_disabled_posts": self.mask_disabled_posts}
        return result


def jit_entries():
    cache = os.environ.get("TRITON_CACHE_DIR")
    if not cache:
        raise ValueError("set a task-specific TRITON_CACHE_DIR; dependency environment is unchanged")
    return len(list(Path(cache).rglob("*.json")))


def check_proof(proof, contract, *, action, coverage):
    if (proof.get("schema") != SCHEMA or proof.get("status") != "PASS" or proof.get("action") != action or
            proof.get("contract") != contract or proof.get("completed_calls", -1) < coverage):
        raise ValueError("requires this live Full/Sparse interface's matching environment/input/capacity proof")
    results, n = proof.get("results", []), proof["completed_calls"]
    paths = contract["paths"]
    takeover = contract.get("attention_driver") == "selected_sparse_decode_v1"
    if len(results) != len(contract["layers"]) or {x["layer"] for x in results} != set(contract["layers"]):
        raise ValueError("paired proof layers differ")
    for result in results:
        if set(result.get("terminal", {})) != set(paths):
            raise ValueError("proof must cover every requested execution path")
        for path in paths:
            terminal = result.get("terminal", {}).get(path, {})
            accounting = terminal.get("accounting", {})
            if (terminal.get("phase") != "closed" or terminal.get("call") != n or
                    terminal.get("post_version") != 2 * n + 1 or
                    accounting.get("registered_future_input_views") != 0 or accounting.get("decision_tape_bytes") != 0):
                raise ValueError("paired terminal state or no-future-input contract is incomplete")
        if action == "validate":
            checks = result.get("checks", [])
            if (len(checks) != len(paths) * n or
                    {(r["path"], r["call"]) for r in checks} != {(p, i) for p in paths for i in range(1, n + 1)} or
                    len(result.get("initial_checks", [])) != len(paths) or
                    {r["path"] for r in result.get("initial_checks", [])} != set(paths) or
                    len(result.get("posts", [])) != n + 1 or
                    not all(r.get("finite") and r.get("copied_kv_exact") and
                            r["max_abs_error"] <= r["allowed_max_abs_error"] for r in checks)):
                raise ValueError("paired numerical validation is incomplete")
    if contract.get("input_supply") == "fixed_current_producer_single_graph_v1" and action == "validate":
        sources = proof.get("producer_outlets", [])
        control_checked = (proof.get("takeover", {}).get("shadow_control_checked") if takeover else
                           proof.get("producer_control_checked"))
        if (not control_checked or len(sources) != len(contract["layers"])
                or {x["layer"] for x in sources} != set(contract["layers"])
                or any(x.get("qkv_exact_checks") != n or x.get("drop_exact_checks") != n + 1
                       or x.get("current_call") != n or x.get("post_call") != n for x in sources)):
            raise ValueError("fixed producer lacks exact current production and dynamic-control proof")
    if contract.get("selection_frontend") == "prepared_same_stream_w128_v1" and action == "validate":
        frontends = proof.get("selection_frontends", [])
        if (len(frontends) != len(contract["layers"]) or {r["layer"] for r in frontends} != set(contract["layers"])
                or any(not r.get("validation_oracle") or r.get("post_call") != n or r.get("cursor") != n % 128
                       or r.get("score_exact_checks") != n + 1 or r.get("window_exact_checks") != n + 1
                       or r.get("score_window_bytes") != 2048 or r.get("mature_score_bytes") != 16
                       or r.get("future_score_table_bytes") != 0 for r in frontends)):
            raise ValueError("prepared frontend lacks original-score and chronological-window validation")
    if takeover:
        generation = proof.get("takeover", {}).get("generation_checks", [])
        if (action != "validate" or contract.get("selection_frontend") != "prepared_same_stream_w128_v1"
                or len(generation) != n + 1 or {x.get("call") for x in generation} != set(range(n + 1))
                or not all(x.get("logits_finite") for x in generation)
                or any(r.get("takeover_validation", {}) != {
                    "native_backing_exact_checks": n, "mask_disabled_posts": n + 1} for r in results)
                or any(x.get("sparse_attention_calls") != n or x.get("native_prefill_calls") != 1
                       or x.get("native_decode_calls") != 0 or x.get("projection_input_exact_checks") != n
                       for x in proof.get("producer_outlets", []))):
            raise ValueError("takeover lacks actual output routing, mask-free support or generation proof")


def compare_takeover_trajectory(control, token_ids, results):
    """Free-running trajectories may differ; this is not a same-hidden oracle."""
    original, actual = control["token_ids"][0][0], token_ids[0][0]
    first = next((i + 1 for i, (a, b) in enumerate(zip(original, actual)) if a != b), None)
    changes = []
    for result in results:
        old = next(r for r in control["results"] if r["layer"] == result["layer"])
        changed = [b["call"] for a, b in zip(old["posts"], result["posts"]) if a != b]
        changes.append({"layer": result["layer"], "different_posts": len(changed),
                        "first_different_post": changed[0] if changed else None})
    return {"token_ids_equal": original == actual, "first_different_token_1based": first,
            "posts": changes,
            "scope": "Different evolving hidden states after Attention replacement; diagnostic, not a "
                     "selection-equivalence gate. Exact score/FIFO/DROP checks use the same current hidden."}


def summarize_rows(rows):
    """Sum disjoint isolated windows; never add overlapping Host/event times."""
    result = {}
    for row in rows:
        key = f"round{row['round']}/layer{row['layer']}/{row['path']}"
        group = result.setdefault(key, {})
        stage = group.setdefault(row["stage"], {"windows": 0, "synchronized_wall_us": 0.0, "cuda_interval_us": 0.0})
        stage["windows"] += 1
        for metric in ("synchronized_wall_us", "cuda_interval_us"):
            stage[metric] += row[metric]
    return result


def measurement_proof_contract(contract, action):
    return dict(contract, paths=list(PATHS)) if action == "memory" else contract


def memory_snapshot():
    return {"allocated_bytes": torch.cuda.memory_allocated(),
            "reserved_bytes": torch.cuda.memory_reserved(),
            "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
            "peak_reserved_bytes": torch.cuda.max_memory_reserved()}


def run(args):
    from transformers import AutoModelForCausalLM, AutoTokenizer, __version__ as transformers_version
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
    import flash_attn
    import triton

    frontend_attribution = getattr(args, "frontend_attribution", False)
    same_stream_frontend = getattr(args, "same_stream_frontend", False)
    sparse_takeover = getattr(args, "sparse_takeover", False)
    takeover_diagnostics = getattr(args, "takeover_diagnostics", False)
    if takeover_diagnostics and (args.action != "validate" or not args.fixed_producer
                                 or not same_stream_frontend or args.rounds != 1 or args.decode_limit > 4):
        raise ValueError("takeover diagnosis requires one fixed/prepared validate round of at most four steps")
    if sparse_takeover and (args.action != "validate" or not args.fixed_producer
                           or not same_stream_frontend or frontend_attribution or args.rounds != 1):
        raise ValueError("sparse takeover requires one untimed validate round with fixed prepared frontend")
    if same_stream_frontend and not args.fixed_producer:
        raise ValueError("same-stream frontend requires fixed-producer")
    if same_stream_frontend and frontend_attribution and args.action == "validate":
        raise ValueError("separate exact frontend validation from profiling: the score oracle repeats the MLP")
    if frontend_attribution and (not args.fixed_producer or args.action not in {"validate", "bench", "profile"}):
        raise ValueError("frontend attribution requires fixed-producer validate/bench/profile")
    if (not 0 < args.decode_limit <= args.capacity_budget or args.context_tokens <= 128 or args.rounds < 1 or
            args.round_offset < 0):
        raise ValueError("require context>128, 0<N<=B and positive rounds")
    if args.action in {"validate", "first_jit", "memory"} and args.rounds != 1:
        raise ValueError("validation/JIT are independent single rounds")
    if args.action == "first_jit" and args.decode_limit != 1:
        raise ValueError("first_jit builds each path from one actual live input")
    memory_path = getattr(args, "memory_path", None)
    if (args.action == "memory") != (memory_path is not None) or (args.action == "memory" and args.compare_supply):
        raise ValueError("memory requires exactly one --memory-path and no four-context comparison")
    execution_paths = (memory_path,) if args.action == "memory" else None
    DMSPress, KVzapPress = native_modules()
    torch.cuda.set_device(args.device)
    owner = torch.cuda.current_stream()
    request = select_capture_request(args.input_jsonl, args.request_id)
    tokenizer_start = time.perf_counter_ns()
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    ids, source_total_tokens = capture_prefix(tokenizer, request, args.context_tokens)
    tokenizer_setup_us = (time.perf_counter_ns() - tokenizer_start) / 1000
    contract = {"model": str(args.model.resolve()), "predictor": str(args.predictor.resolve()),
                "request_source": str(args.input_jsonl.resolve()), "request_id": request["request_id"],
                "layers": args.layers, "context_tokens": args.context_tokens, "capacity_budget": args.capacity_budget,
                "threshold": args.threshold, "window": 128, "seed": args.seed,
                "torch": str(torch.__version__), "flash_attn": flash_attn.__version__, "triton": triton.__version__,
                "transformers": transformers_version, "prefill_token_ids": ids[0].tolist(),
                "gpu": torch.cuda.get_device_name(), "capability": list(torch.cuda.get_device_capability()),
                "paths": list(execution_paths or (COMPARE_PATHS if args.compare_supply else PATHS)),
                "consumer": "flash_attn_with_kvcache", "layout": "full_capacity_and_c_slot_reuse"}
    if args.fixed_producer:
        contract["input_supply"] = "fixed_current_producer_single_graph_v1"
    elif args.fused_supply:
        # Keep the frozen default contract unchanged; its proof cannot certify
        # the new supplier. Both paths always receive the same supply mode.
        contract["input_supply"] = "current_qkv_fused_with_borrowed_predecessor_drop_v1"
    if args.compare_supply:
        contract["input_supply"] = {path: ("fused_current" if path.startswith("fused_") else "staged")
                                    for path in COMPARE_PATHS}
        contract["order_protocol"] = "williams4_by_round_layer_call"
    if same_stream_frontend:
        contract["selection_frontend"] = "prepared_same_stream_w128_v1"
    if sparse_takeover:
        contract["attention_driver"] = "selected_sparse_decode_v1"
    observe_producer = args.fixed_producer or args.producer_accounting
    if observe_producer:
        if args.compare_supply or not (args.fixed_producer or args.fused_supply):
            raise ValueError("producer accounting pairs fixed or fused Full/Sparse, without four-context supply mode")
        contract["qkv_producer_accounting"] = "projection_to_outlet_then_native_cache_attention_output_v1"
    control = None
    if args.fixed_producer and args.action == "validate" and args.producer_control is None:
        raise ValueError("fixed-producer validation requires the matching dynamic --producer-control")
    if args.producer_control is not None:
        if not args.fixed_producer or args.action != "validate":
            raise ValueError("--producer-control is only for fixed-producer validation")
        control = json.loads(args.producer_control.read_text())
        expected = dict(contract, input_supply="current_qkv_fused_with_borrowed_predecessor_drop_v1")
        expected.pop("selection_frontend", None)  # Compare to the original native selector and producer.
        expected.pop("attention_driver", None)
        check_proof(control, expected, action="validate", coverage=args.decode_limit)
    initial_jit = jit_entries()
    validation_proof = None
    if args.action == "first_jit" and initial_jit:
        raise ValueError("first_jit requires an empty task-specific Triton cache")
    if args.action in {"bench", "profile", "memory"}:
        if args.validation is None or args.jit_proof is None:
            raise ValueError("bench/profile/memory require --validation and --jit-proof")
        validation_proof = json.loads(args.validation.read_text())
        proof_contract = measurement_proof_contract(contract, args.action)
        check_proof(validation_proof, proof_contract, action="validate", coverage=args.decode_limit)
        validation_tokens = validation_proof["token_ids"][0][0]
        # Retain only the identity prefix after the gate, not the full proof
        # object in the measurement process. The source artifact stays intact.
        del validation_proof
        check_proof(json.loads(args.jit_proof.read_text()), proof_contract, action="first_jit", coverage=1)
        if not initial_jit:
            raise ValueError("warm task Triton cache required for measurement")
    args.output.mkdir(parents=True, exist_ok=False)
    torch.manual_seed(args.seed)
    setup_start = time.perf_counter_ns()
    model = AutoModelForCausalLM.from_pretrained(args.model, torch_dtype=torch.bfloat16,
        attn_implementation="sdpa", local_files_only=True, low_cpu_mem_usage=True).to(args.device).eval()
    if (model.config.num_key_value_heads, model.config.head_dim) != (8, 128):
        raise ValueError("current backend requires Qwen Hkv8/D128")
    if not args.layers or len(set(args.layers)) != len(args.layers) or any(
            layer < 0 or layer >= model.config.num_hidden_layers for layer in args.layers):
        raise ValueError("layers must be distinct valid model layer indices")
    owner.synchronize()
    setup_wall_us = tokenizer_setup_us + (time.perf_counter_ns() - setup_start) / 1000
    modules = {layer: model.model.layers[layer].self_attn for layer in args.layers}
    all_rows, all_waits, results, round_tokens, round_wall, press_setup = [], [], [], [], [], []
    timer_setup = 0.0
    producer_reports = []
    producer_setup = []
    frontend_rows, frontend_setup, commit_rows, callback_rows = [], [], [], []
    selection_frontend_reports, selection_frontend_setup = [], []
    generation_checks = []
    memory_rows = []
    model_memory = memory_snapshot() if args.action == "memory" else None
    for round_index in range(args.round_offset, args.round_offset + args.rounds):
        validate = args.action == "validate"
        if args.action == "memory":
            owner.synchronize()
            memory_before = memory_snapshot()
            torch.cuda.reset_peak_memory_stats()
        recorder = None if validate or args.action == "memory" else ServiceRecorder(owner, details=args.action == "profile")
        timer_setup += 0 if recorder is None else recorder.setup_wall_us
        pairs = {layer: LivePair(layer=layer, initial_tokens=args.context_tokens, capacity=args.capacity_budget,
                round_index=round_index, validate=validate, recorder=recorder,
                trace_dir=args.output / "traces" if args.action == "profile" else None,
                profile_calls=args.profile_calls, fused_supply=args.fused_supply or args.fixed_producer,
                compare_supply=args.compare_supply, execution_paths=execution_paths,
                frontend_attribution=frontend_attribution, sparse_takeover=sparse_takeover) for layer in args.layers}
        positions = {}
        producers = {}
        prepared_frontends = {}
        drop_exact_checks = {layer: 0 for layer in args.layers}
        diagnostic = TakeoverDiagnostics(model) if takeover_diagnostics else None

        def before_module(module, inputs, kwargs):
            positions[module.layer_idx] = kwargs["cache_position"].detach().cpu().clone()

        handles = ([module.register_forward_pre_hook(before_module, with_kwargs=True) for module in modules.values()]
                   if validate else [])

        def observer(original):
            def observed(module, query, key, value, attention_mask, dropout=0.0, **kwargs):
                if torch.cuda.current_stream() != owner:
                    raise ValueError("live producer must use the owning stream")
                if module.layer_idx in pairs:
                    sparse_output = pairs[module.layer_idx].before_attention(query, key, value,
                        float(kwargs.get("scaling", module.scaling)), getattr(module, "masked_key_indices", None),
                        cache_positions=positions.get(module.layer_idx))
                    if diagnostic is not None and sparse_output is not None:
                        diagnostic.selected_attention(original, module, query, key, value, attention_mask,
                                                      dropout, kwargs, pairs[module.layer_idx], sparse_output)
                    if sparse_takeover and pairs[module.layer_idx].call > 0:
                        if diagnostic is not None:
                            diagnostic.save(f"layer{module.layer_idx}/attention_actual", sparse_output.transpose(1, 2))
                        return producers[module.layer_idx].sparse_attention(sparse_output)
                invoke = lambda: original(module, query, key, value, attention_mask, dropout, **kwargs)
                if module.layer_idx in producers:
                    result = producers[module.layer_idx].native_attention(invoke)
                    if diagnostic is not None:
                        diagnostic.save(f"layer{module.layer_idx}/attention_actual", result[0][:, -1:])
                    return result
                return invoke()
            return observed

        def device_callback(**event):
            layer = event["layer_idx"]
            if layer in pairs:
                start = time.perf_counter_ns() if frontend_attribution else None
                pairs[layer].post(event, getattr(modules[layer], "masked_key_indices", None))
                if sparse_takeover and layer in press.compression_ratios:
                    raise AssertionError("takeover must not compute the native mask ratio")
                if start is not None:
                    callback_rows.append({"round": round_index, "layer": layer, "call": pairs[layer].call,
                        "host_inclusive_us": (time.perf_counter_ns() - start) / 1000,
                        "scope": "Inclusive callback, including ready wait, all path posts/init and final commit; do not add to children"})

        def stage_callback(layer, stage, phase):
            if layer in pairs:
                pairs[layer].native_stage(stage, phase)

        def drop_output(layer, scores):
            adapter = producers.get(layer)
            return None if adapter is None else adapter.slots.drop_output(scores)

        def trace_check(**event):
            layer = event["layer_idx"]
            if layer in producers and event["matured_drop_mask"] is not None:
                if not torch.equal(event["matured_drop_mask"], event["matured_scores"] < args.threshold):
                    raise AssertionError("fixed DROP differs from original threshold selection")
                drop_exact_checks[layer] += 1

        originals = dict(ALL_ATTENTION_FUNCTIONS.items())
        for name, original in originals.items():
            ALL_ATTENTION_FUNCTIONS[name] = observer(original)
        press = DMSPress(press=KVzapPress(model_type="mlp", predictor_repo_id_override=str(args.predictor)),
            threshold=args.threshold, sliding_window_size=128, decoding=True, device_callback=device_callback,
            native_mask_disabled_layers=set(args.layers) if sparse_takeover else set(),
            stage_callback=stage_callback if not validate or frontend_attribution else None,
            decode_drop_output=drop_output if args.fixed_producer else None,
            trace_callback=trace_check if args.fixed_producer and validate else None)
        # Output-token logging is kept on device until the round finishes. This
        # log is not an input source and never feeds KEEP or backend state.
        generated = []
        round_start = time.perf_counter_ns()
        try:
            with torch.inference_mode(), press(model):
                owner.synchronize()
                press_setup.append((time.perf_counter_ns() - round_start) / 1000)
                producer_start = time.perf_counter_ns()
                if observe_producer:
                    producer_module = load_research("sparse_kv_producer")
                    for layer in args.layers:
                        producers[layer] = producer_module.Qwen3ProducerAdapter(
                            modules[layer], pairs[layer], fixed=args.fixed_producer, validate=validate,
                            sparse_takeover=sparse_takeover)
                    owner.synchronize()
                    producer_setup.append((time.perf_counter_ns() - producer_start) / 1000)
                if same_stream_frontend:
                    frontend_start = time.perf_counter_ns()
                    for layer, pair in pairs.items():
                        weight = modules[layer].q_proj.weight
                        prepared_frontends[layer] = producer_module.SameStreamKVzapFrontend(
                            pair, press, device=weight.device, dtype=weight.dtype, validate=validate)
                    press.selection_frontends.update(prepared_frontends)
                    selection_frontend_setup.append((time.perf_counter_ns() - frontend_start) / 1000)
                if frontend_attribution and args.action in {"validate", "profile"}:
                    for layer, pair in pairs.items():
                        pair.frontend = FrontendAttribution(pair, press.press.kvzap_model.layers[layer],
                                                           owner, args.output / "frontend_traces")
                        frontend_setup.append({"round": round_index, "layer": layer,
                                               "host_us": pair.frontend.setup_wall_us})
                output = model(input_ids=ids.to(args.device), use_cache=True, logits_to_keep=1)
                if diagnostic is not None:
                    diagnostic.logits(output.logits)
                if sparse_takeover:
                    generation_checks.append({"call": 0, "logits_finite": bool(torch.isfinite(output.logits).all())})
                for call in range(1, args.decode_limit + 1):
                    token = output.logits[:, -1].argmax(-1, keepdim=True)
                    generated.append(token)
                    output = model(input_ids=token, past_key_values=output.past_key_values,
                                   use_cache=True, logits_to_keep=1)
                    if diagnostic is not None:
                        diagnostic.logits(output.logits)
                    if sparse_takeover:
                        generation_checks.append({"call": call,
                                                  "logits_finite": bool(torch.isfinite(output.logits).all())})
                    if call == 1 or call % 256 == 0 or call == args.decode_limit:
                        print(json.dumps({"round": round_index, "live_step": call, "action": args.action}), flush=True)
                results.extend({"round": round_index, **pair.finish()} for pair in pairs.values())
                for pair in pairs.values():
                    commit_rows.extend(pair.commit_rows)
                    if pair.frontend is not None:
                        frontend_rows.extend(pair.frontend.rows)
                for layer, adapter in producers.items():
                    producer_reports.append({"round": round_index, "layer": layer,
                        "setup_wall_us": adapter.setup_wall_us,
                        "outlet_payload_bytes": 0 if adapter.slots is None else adapter.slots.payload_bytes,
                        "qkv_exact_checks": adapter.qkv_exact_checks,
                        "drop_exact_checks": drop_exact_checks[layer],
                        "current_call": None if adapter.slots is None else adapter.slots.current_call,
                        "post_call": None if adapter.slots is None else adapter.slots.post_call})
                    if sparse_takeover:
                        producer_reports[-1].update(
                            sparse_attention_calls=adapter.sparse_attention_calls,
                            native_prefill_calls=adapter.native_prefill_calls,
                            native_decode_calls=adapter.native_decode_calls,
                            projection_input_exact_checks=adapter.projection_input_exact_checks)
                selection_frontend_reports.extend({"round": round_index, **frontend.report()}
                                                  for frontend in prepared_frontends.values())
                for adapter in producers.values():
                    close_start = time.perf_counter_ns()
                    adapter.close()
                    next(r for r in reversed(producer_reports) if r["layer"] == adapter.module.layer_idx)[
                        "close_wall_us"] = (time.perf_counter_ns() - close_start) / 1000
                producers.clear()
            owner.synchronize()
            round_wall.append((time.perf_counter_ns() - round_start) / 1000)
            round_tokens.append(torch.cat(generated, dim=1).cpu().tolist())
            if args.action == "memory":
                memory_after = memory_snapshot()
                memory_rows.append({"round": round_index, "path": memory_path, "before": memory_before,
                    "after": memory_after,
                    "incremental_peak_allocated_bytes": memory_after["peak_allocated_bytes"] - memory_before["allocated_bytes"],
                    "incremental_peak_reserved_bytes": memory_after["peak_reserved_bytes"] - memory_before["reserved_bytes"]})
            if recorder:
                all_rows.extend({"round": round_index, **row} for row in recorder.rows)
                all_waits.extend({"round": round_index, **row} for row in recorder.waits)
        finally:
            if diagnostic is not None:
                diagnostic.close(args.output)
            for pair in pairs.values():
                if pair.frontend is not None:
                    pair.frontend.close()
            for adapter in producers.values():
                adapter.close()
            press.selection_frontends.clear()
            prepared_frontends.clear()
            for handle in handles:
                handle.remove()
            for name, original in originals.items():
                ALL_ATTENTION_FUNCTIONS[name] = original
        del output, generated, pairs, press
    failures = []
    if any(tokens != round_tokens[0] for tokens in round_tokens[1:]):
        failures.append("native trajectory differed across paired rounds")
    if args.action in {"bench", "profile", "memory"}:
        length = min(args.decode_limit, len(validation_tokens))
        if round_tokens[0][0][:length] != validation_tokens[:length]:
            failures.append("measurement trajectory differs from the validated token prefix")
    if args.fixed_producer and args.action == "validate":
        if any(r["qkv_exact_checks"] != args.decode_limit or r["drop_exact_checks"] != args.decode_limit + 1
               for r in producer_reports):
            failures.append("incomplete exact producer checks")
        if control is not None and not sparse_takeover:
            if round_tokens != control["token_ids"]:
                failures.append("fixed producer changed native generated tokens")
            old = {r["layer"]: r for r in control["results"]}
            for result in results:
                if result["posts"] != old[result["layer"]]["posts"]:
                    failures.append("fixed producer changed actual selection or post boundary")
    if same_stream_frontend and args.action == "validate":
        if (len(selection_frontend_reports) != len(args.layers) or
                any(r["score_exact_checks"] != args.decode_limit + 1 or
                    r["window_exact_checks"] != args.decode_limit + 1 or
                    r["post_call"] != args.decode_limit or r["cursor"] != args.decode_limit % 128
                    for r in selection_frontend_reports)):
            failures.append("incomplete exact original-score/ring validation")
    final_jit = jit_entries()
    if args.action in {"bench", "profile", "memory"} and final_jit != initial_jit:
        failures.append("new Triton compilation during measurement; separate JIT/validation gate required")
    if frontend_attribution:
        expected = args.rounds * len(args.layers)
        if len(commit_rows) != expected * args.decode_limit or len(callback_rows) != expected * (args.decode_limit + 1):
            failures.append("incomplete final commit/callback accounting")
        if args.action in {"validate", "profile"}:
            expected *= len(set(args.profile_calls) & set(range(args.decode_limit + 1)))
            if (len(frontend_rows) != expected or any(r["mlp_calls"] != 1 or
                    r["device_activity_status"] != "observed" for r in frontend_rows)):
                failures.append("frontend trace missing actual single MLP execution; do not infer zero GPU cost")
    summary = {"schema": SCHEMA, "status": "FAIL" if failures else "PASS", "failures": failures,
        "action": args.action, "contract": contract,
        "completed_calls": args.decode_limit, "rounds": args.rounds, "results": results,
        "source_total_tokens": source_total_tokens, "token_ids": round_tokens,
        "service_rows": all_rows, "source_ready_waits": all_waits,
        "isolated_service_sums": summarize_rows(all_rows), "jit_entries_before": initial_jit,
        "jit_entries_after": final_jit, "measurement_tool_setup_wall_us": timer_setup,
        "model_tokenizer_setup_wall_us": setup_wall_us, "whole_shadow_round_wall_us": round_wall,
        "native_press_predictor_setup_wall_us": press_setup,
        "scope": "Same live sparse-model trajectory, paired isolated service windows; NOT model E2E decode latency or a break-even measurement.",
        "charging": "Backend sums include initial state/packing, current-row adaptation/staging, first Graph, execute, KEEP publication/post and drain. Source-ready waits reported separately before each pair. Native producer reported separately and never billed to Full or added twice.",
        "producer": "Native producer totals include setup, predictor, maturity, legacy mask/ratio. Profile partitions are diagnostic nested spans. Legacy mask/ratio support the shadow model and are not proved necessary to the proposed backend. Host/event spans overlap and cannot be added.",
        "predictor_setup": "Native press registration and predictor loading are observed once per round, outside backend sums and never charged to Full. Per-layer to-device/dtype conversion occurs lazily inside the first Prefill predictor stage. These are cold producer observations; resident-weight amortization across requests is not measured.",
        "diagnostics": "Profile retains Graph execution and exports actual operator/kernel traces; it does not replace Graph with eager or infer Attention time from eager. First-step Graph includes auxiliary-stream warmup/restores and Host gaps. Host details are inclusive with depth; do not sum nested rows. Source waits/measurement setup/trace export are separate instrumentation, not free online work.",
        "limitations": "Native Cache/Attention still produce model trajectory. Initial Sparse selection readback is charged. No per-step CPU selection oracle in bench/profile. Native setup/mask synchronization remains. No private-candidate peak memory claim; both backends/model coexist. No cross-stream publication/dynamic pages/model takeover.",
        "validation": None if args.validation is None else str(args.validation),
        "jit_proof": None if args.jit_proof is None else str(args.jit_proof)}
    if takeover_diagnostics:
        summary["takeover_diagnostics"] = {
            "tensors": "first_decode_tensors.pt", "local_comparison": "first_decode_diagnostics.json",
            "scope": "Validation-only extra native-copy/explicit-mask calls and CPU captures. No timing conclusions."}
    if args.action == "memory":
        summary["memory"] = memory_rows
        summary["model_memory_before_round"] = model_memory
        summary["scope"] = "Independent single-backend memory process, without per-service timing fences; not latency evidence."
        summary["limitations"] = ("Peak includes the native model, native sparse shadow Cache/predictor and the selected "
            "backend at the listed layers, including first Graph snapshot/warmup/capture. It is not isolated backend "
            "storage or full-model sparse deployment memory. Reserved and allocated peaks are distinct; no other "
            "candidate backend coexists. Shared source/DROP preparation is retained.")
    if observe_producer:
        summary["producer_outlets"] = producer_reports
        summary["producer_adapter_setup_wall_us"] = producer_setup
        summary["producer_control_checked"] = control is not None and not failures and not sparse_takeover
        summary["producer_control"] = None if args.producer_control is None else str(args.producer_control)
        summary["qkv_accounting"] = ("QKV windows begin before projections and end before native cache.update; "
            "native cache, attention and output projection are separate shadow windows. DMS producer remains "
            "separate. Outlet allocation/binding, first Graph and waits remain charged. Shared QKV costs "
            "are not multiplied by consumer count. Whole shadow rounds are not single-path model latency.")
    if args.fixed_producer:
        summary["input_supply"] = ("Real current QKV written directly to fixed outlets; original mature DROP "
            "comparison writes a fixed outlet after Attention. Captured fill consumes predecessor DROP "
            "at the next call. One backend Graph replay; projections/predictor remain outside. "
            "No future input or decision table. Existing private input slots and fill traffic remain.")
    if frontend_attribution:
        summary["frontend_attribution"] = {
            "rows": frontend_rows, "setup": frontend_setup, "commit_rows": commit_rows,
            "callback_rows": callback_rows,
            "scope": "Measurement only; original score/window/mask/order unchanged. Bench adds Host commit/callback clocks only; validate/profile add selected-call hooks and traces.",
            "metrics": "MLP Host range and CUDA interval include launch gaps; kernel_active is trace activity only, not added to wall. Prepare includes original to/eval; finalize includes score view handling. Callback is inclusive; final commit is a shared Host child outside per-path post. Missing device correlation is explicitly unattributed.",
            "limitations": "Profiler/event/hook/export overhead remains in diagnostic whole wall; ordinary control is separate. No concurrent scoring or frontend simplification. Native fake-key work stays in native_shadow Attention; this frontend trace covers accumulated mask indices only."}
    if same_stream_frontend:
        summary["selection_frontends"] = selection_frontend_reports
        summary["selection_frontend_setup_wall_us"] = selection_frontend_setup
        summary["predictor_setup"] = (
            "Native press registration/loading remains separately charged. Selected MLP layers are moved "
            "to device/dtype and eval once in selection_frontend_setup_wall_us before Prefill; "
            "unadapted layers retain native lazy preparation. Per-layer setup reports are children, "
            "not additional costs. Prefill ring seeding remains in maturity. No preparation is free.")
        summary["selection_frontend_scope"] = (
            "Single request, dense Prefill then one token per call, owner stream. Original MLP prepared once; "
            "W128 score ring plus one mature-score scratch. D(t) still consumed only by U(t+1). "
            "Native mask/ratio remain in separate stage labels, fake-key in native Attention. "
            "Preparation is charged here (per-layer reports are children); Prefill seeding and ring writes "
            "remain in maturity. Exact re-score/FIFO oracle runs only during validate. "
            "No future scores, parallel predictor, model takeover or backend changes.")
        if frontend_attribution:
            summary["frontend_attribution"]["scope"] = (
                "Original selection and post boundary preserved; the contract explicitly identifies "
                "the prepared same-stream score ring. Bench adds only Host commit/callback clocks; "
                "profile adds selected-call hooks and traces.")
            summary["frontend_attribution"]["limitations"] = (
                "Diagnostic instrumentation remains in whole wall; ordinary control is separate. "
                "No concurrent scoring. Native fake-key work stays in native_shadow Attention; "
                "this frontend trace covers accumulated mask indices only.")
            summary["frontend_attribution"]["metrics"] = (
                "MLP Host range and CUDA interval include launch gaps; kernel_active is overlapping trace "
                "activity, not added to wall. Prepared predictor_prepare contains current metadata checks, "
                "not repeated to/eval; those costs are in selection_frontend_setup_wall_us. Callback is "
                "inclusive; commit is its shared Host child outside per-path post. Unlinked work stays unattributed.")
    if args.compare_supply or args.round_offset:
        summary["round_offset"] = args.round_offset
    if args.compare_supply:
        summary["four_path_comparison"] = ("Four private contexts receive the same current native-model inputs. "
            "Williams order applies to initialize/step/post/finish. Native producer and input-ready waits "
            "are shared and never charged four times. All context cold costs retained; process startup "
            "is separately recorded. Whole-process memory is not any path's private peak.")
    if args.fused_supply:
        summary["input_supply"] = ("One current strided Q/K/V supply kernel, also converting the borrowed "
            "predecessor GPU DROP to KEEP; then the existing Graph. No future source/decision table. "
            "Two Host submissions, not the replay-only A single-Graph. DROP stays immutable until consumed; "
            "terminal post is retained but not consumed. Supply, source lifetime and post costs are retained.")
    if sparse_takeover:
        summary["takeover"] = {
            "shadow_control_checked": control is not None,
            "generation_checks": generation_checks,
            "trajectory_vs_shadow": compare_takeover_trajectory(control, round_tokens, results),
            "scope": "Selected Decode layers return existing C Sparse Graph output to o_proj and the model. "
                     "Prefill and unselected layers remain native. Full runs only as a same-input validation "
                     "control. Native DynamicCache is retained; selected mask/ratio and fake-key are disabled. "
                     "CPU selection ledger, repeated score/FIFO oracle and numerical checks are validation-only."}
        summary["scope"] = "Selected-layer actual Sparse Decode takeover, correctness only; not a performance result."
        summary["limitations"] = (
            "Not full-model cache replacement: native DynamicCache and Full validation context remain. "
            "No mask/fake-key on selected Decode layers; original selection rules and delayed post boundary retained. "
            "Free generation can differ numerically from the native shadow control. No quality or speed claim.")
        summary["qkv_accounting"] = "Untimed validation: real QKV, retained native Cache, Sparse Attention and original o_proj."
        summary["selection_frontend_scope"] = (
            "Original prepared MLP/W128 ring produces current DROP; selected native mask/ratio support disabled. "
            "Exact original score and FIFO oracle remains validation-only. D(t) consumed by U(t+1), owner stream. "
            "Selected Sparse Attention drives the model; no future inputs, backend changes or score parallelism.")
        # Persist failed evidence too; semantic checks do not turn a failed run into PASS.
        if not failures:
            try:
                check_proof(summary, contract, action="validate", coverage=args.decode_limit)
            except ValueError as error:
                failures.append(str(error))
                summary["status"] = "FAIL"
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if failures:
        raise RuntimeError(f"{failures}; complete attempted results retained in {args.output}")
    print(json.dumps({"action": args.action, "status": "PASS", "output": str(args.output)}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("first_jit", "validate", "bench", "profile", "memory"))
    for name in ("model", "predictor", "input-jsonl", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--request-id")
    parser.add_argument("--layers", nargs="+", type=int, default=[0, 17, 35])
    parser.add_argument("--context-tokens", type=int, default=192)
    parser.add_argument("--capacity-budget", type=int, default=160)
    parser.add_argument("--decode-limit", type=int, default=130)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--round-offset", type=int, default=0,
                        help="Continue balanced ordering across independent measurement processes")
    parser.add_argument("--profile-calls", type=int, nargs="+", default=[0, 1, 2, 128, 130])
    parser.add_argument("--memory-path", choices=PATHS,
                        help="Memory-only single backend; require matching paired validation and JIT proof")
    parser.add_argument("--validation", type=Path)
    parser.add_argument("--jit-proof", type=Path)
    parser.add_argument("--threshold", type=float, default=-4.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="cuda:0")
    supply = parser.add_mutually_exclusive_group()
    supply.add_argument("--fused-supply", action="store_true",
                        help="Fuse current Q/K/V plus predecessor DROP supply for both Full and Sparse; keep staged default")
    supply.add_argument("--fixed-producer", action="store_true",
                        help="Fixed current QKV/DROP outlets and captured supply, symmetric Full/Sparse")
    parser.add_argument("--producer-accounting", action="store_true",
                        help="Observe native QKV/cache/Attention/output costs in the fused control")
    parser.add_argument("--producer-control", type=Path,
                        help="Matching dynamic producer validation for exact token and post comparison")
    parser.add_argument("--frontend-attribution", action="store_true",
                        help="Observe unchanged selector: selected-call MLP/stage traces and shared Host commit; bench keeps only commit/callback clocks")
    parser.add_argument("--same-stream-frontend", action="store_true",
                        help="Fixed-producer candidate: prepare original MLP once and retain a W128 score ring; native mask stays enabled")
    parser.add_argument("--sparse-takeover", action="store_true",
                        help="Validation only: selected Sparse Decode outputs drive the model; disable their native mask support")
    parser.add_argument("--takeover-diagnostics", action="store_true",
                        help="Untimed first-Decode native-copy/explicit-mask/Sparse and layer/logit captures")
    supply.add_argument("--compare-supply", action="store_true",
                        help="Pair staged/fused Full/Sparse on the same live trajectory; execution code unchanged")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
