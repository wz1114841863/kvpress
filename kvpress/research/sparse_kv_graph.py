"""Single-step CUDA Graph and matched eager execution over fixed input slots.

The graph contains only update -> length publication -> existing Attention.
Q/K/V staging, the unchanged device KEEP copy and native post bookkeeping
remain outside it and are charged on every call. Saved decisions are a
conditional replay producer, never an online predictor or future selection.
"""

import importlib.util
from pathlib import Path
import sys
import time

import torch


def _module(name):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            del sys.modules[name]
            raise
    return sys.modules[name]


class GraphKVExecution(_module("sparse_kv_resident").ResidentKVExecution):
    def __init__(self, state, layer, mode, measure=None):
        if mode not in {"full_slot_eager", "full_slot_graph", "sparse_slot_eager", "sparse_slot_graph"}:
            raise ValueError("unknown fixed-slot execution mode")
        self.use_graph = mode.endswith("_graph")
        super().__init__(state, layer, "full_bound" if mode.startswith("full_") else "resident_device")
        self.mode = mode
        if (self.heads, self.dim) != (8, 128) or state.keys.dtype != torch.bfloat16:
            raise ValueError("fixed-slot execution requires BF16 H8/D128")
        self.kernels = _module("sparse_kv_paged_triton") if self.full else state._kernels
        self.query_slot, self.key_slot, self.value_slot = (
            torch.empty_like(x, memory_format=torch.contiguous_format) for x in self.inputs[0])
        self.query_view = self.query_slot[0, :, 0].reshape(self.heads, 1, self.groups, self.dim)
        self.position_cuda = torch.full((), self.initial_tokens, device=state.keys.device, dtype=torch.int64)
        self.graph = None
        self.graph_output = None
        self.build_timing_us = {}
        self.snapshot_bytes = 0
        if self.use_graph:
            self._build_graph()

    def _stage_inputs(self, call):
        query, keys, values = self.inputs[call - 1]
        self.query_slot.copy_(query)
        self.key_slot.copy_(keys)
        self.value_slot.copy_(values)

    def _device_step(self, measure=None):
        run = measure if measure else lambda label, function: function()
        state = self.state
        if self.full:
            run("full_key_append", lambda: self.kernels.full_append(
                state.keys, self.key_slot, self.position_cuda, state.capacity))
            run("full_value_append", lambda: self.kernels.full_append(
                state.values, self.value_slot, self.position_cuda, state.capacity))
            run("full_commit_counts", lambda: self.kernels.full_commit(state, self.position_cuda))
        else:
            run("local_stage_drop", lambda: self.kernels.stage_drop(state))
            run("local_write_append", lambda: self.kernels.write_append_device(
                state, self.key_slot, self.value_slot, self.position_cuda))
            run("local_commit_counts", lambda: self.kernels.commit_counts_device(state, self.position_cuda))
        output = run("attention", lambda: self.flash(
            self.query_view, state.keys, state.values, k=None, v=None, rotary_cos=None, rotary_sin=None,
            cache_seqlens=state.lengths_cuda, block_table=None if self.full else state.block_table,
            softmax_scale=self.scale, causal=True, window_size=(-1, -1)))
        return run("cpu_consumer_output", lambda: output.reshape(self.query_shape))

    def _build_graph(self):
        """Charge construction; every warmup/capture uses and restores legal U1.

        Snapshot storage is temporary, but deliberately allocated inside setup
        so peak measurement includes it. The graph never captures the snapshot
        or restoration copies. There is exactly one graph per context.
        """
        start = time.perf_counter_ns()
        state = self.state
        mutable = (state.keys, state.values, state.lengths_cuda, self.position_cuda)
        if not self.full:
            mutable += (state.position_pool, state.cold_counts_cuda, state.tail_counts_cuda,
                        state._last_promoted_cuda)
        before = time.perf_counter_ns()
        saved = tuple(x.clone() for x in mutable)
        self.snapshot_bytes = sum(x.numel() * x.element_size() for x in saved)
        self._stage_inputs(1)
        if not self.full:
            state.keep_cuda.copy_(self.decision_rows[0])
        self.owner.synchronize()
        self.build_timing_us["snapshot_and_initial_inputs"] = (time.perf_counter_ns() - before) / 1000

        def restore():
            for live, initial in zip(mutable, saved):
                live.copy_(initial)

        stream = torch.cuda.Stream(device=state.keys.device)
        stream.wait_stream(self.owner)
        before = time.perf_counter_ns()
        with torch.cuda.stream(stream):
            for _ in range(3):
                output = self._device_step()
                restore()
            del output
        stream.synchronize()
        self.build_timing_us["warmup_with_three_resets"] = (time.perf_counter_ns() - before) / 1000

        before = time.perf_counter_ns()
        self.graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(self.graph, stream=stream):
            self.graph_output = self._device_step()
        stream.synchronize()
        self.build_timing_us["capture"] = (time.perf_counter_ns() - before) / 1000

        before = time.perf_counter_ns()
        self.owner.wait_stream(stream)
        restore()
        self.owner.synchronize()
        del saved
        self.build_timing_us["final_reset"] = (time.perf_counter_ns() - before) / 1000
        self.build_timing_us["total"] = (time.perf_counter_ns() - start) / 1000

    def execute(self, call, predecessor_post_version, measure=None):
        run = measure if measure else lambda label, function: function()

        def ready():
            if (self.phase != "ready" or call != self.call + 1 or call > self.capacity or
                    predecessor_post_version != self.post_version):
                raise ValueError("update requires the next ready predecessor and available capacity")
            if (torch.cuda.current_device() != self.state.keys.device.index or
                    torch.cuda.current_stream(self.state.keys.device) != self.owner):
                raise ValueError("registered execution requires its owning stream")
            self.phase = "executing"

        run("cpu_ready_check", ready)
        self.last_predecessor = predecessor_post_version
        # The prior reader, staging and update share one stream. An external
        # reader must enqueue its use before the next call reuses these slots.
        run("input_qkv_staging", lambda: self._stage_inputs(call))
        if not self.full:
            run("keep_device_handoff", lambda: self.state.keep_cuda.copy_(self.decision_rows[call - 1]))
        if self.use_graph:
            run("graph_replay", self.graph.replay)
            output = self.graph_output
        else:
            output = self._device_step(measure)
        if self.full:
            self.state.tokens += 1
        else:
            self.state.appended += 1
            self.state.total_tokens += 1
        self.call, self.phase = call, "await_post"
        return output

    def refresh_accounting(self):
        extra = super().refresh_accounting()
        staging = sum(x.numel() * x.element_size() for x in (self.query_slot, self.key_slot, self.value_slot))
        return {**extra,
                "private_input_staging_bytes": staging,
                "cumulative_input_staging_payload_bytes": self.call * staging,
                "device_position_bytes": self.position_cuda.numel() * self.position_cuda.element_size(),
                "captured_graph_count": int(self.use_graph),
                "graph_replay_count": self.call if self.use_graph else 0,
                "graph_warmup_iterations": 3 if self.use_graph else 0,
                "graph_initial_restore_count": 4 if self.use_graph else 0,
                "graph_temporary_snapshot_bytes": self.snapshot_bytes,
                "graph_setup_snapshot_write_bytes": self.snapshot_bytes,
                "graph_setup_restore_write_bytes": self.snapshot_bytes * 4,
                "graph_setup_input_staging_bytes": staging if self.use_graph else 0,
                "graph_setup_keep_copy_bytes": self.heads if self.use_graph and not self.full else 0,
                "input_contract": "D_conditional_device_replay",
                "execution_scope": "fixed input slots; current Q/K/V staging and KEEP copy charged outside one-step graph; same device-position ABI for eager/graph; construction charged; no online producer or request-exit timing"}
