"""Bounded C candidate, separate from the frozen ordered Paged implementation.

Each head has a dense live prefix in arbitrary physical order. A recent-slot
map replaces the ordered 128-row tail shift. Only single-query, full-window,
already-RoPE'd attention is supported. There is no reader-side reordering.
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
        spec.loader.exec_module(module)
    return sys.modules[name]


_paged = _module("sparse_kv_paged")
_streaming = _module("sparse_kv_streaming")


class SlotReusePagedKV:
    """Same initial gather/reservation/table as PagedKV; no immutable-page claim."""

    @classmethod
    def create(cls, keys, values, selected, protected, *, max_append, measure=None):
        # Optional observation only: preserve the old initialization, including
        # its temporary Paged state and repeated position uploads.
        run = measure if measure is not None else lambda label, function: function()
        _paged._source_shape(keys, values)
        if (keys.device.type != "cuda" or keys.dtype != torch.bfloat16 or
                (keys.shape[1], keys.shape[-1]) != (8, 128) or keys.shape[2] < 128):
            raise ValueError("slot reuse requires CUDA BF16 H8/D128 and initial W128")
        if torch.cuda.current_device() != keys.device.index:
            raise ValueError("slot reuse requires the owning device")
        if _paged._snapshot(selected, protected, 8, keys.shape[2]) != (128,) * 8:
            raise ValueError("slot reuse requires the complete initial protected suffix")
        initial = run("initial_paged_state", lambda: _paged.PagedKV.create(
            keys, values, selected, protected, max_append=max_append, measure=measure))
        state = cls()
        for name in ("keys", "values", "block_table", "lengths_cuda", "page_size", "heads", "dim",
                     "max_append", "appended", "total_tokens", "page_starts", "capacity_pages",
                     "initial_selected_counts", "window_counts"):
            setattr(state, name, getattr(initial, name))
        state.initial_tokens = keys.shape[2]
        state.row_bases_cuda = run("slot_bases", lambda: torch.tensor(
            state.page_starts, dtype=torch.int64, device=keys.device) * 256)
        state.position_pool = run("slot_position_allocate", lambda: torch.full(
            (state.keys.shape[0] * 256,), -1, dtype=torch.int64, device=keys.device))
        recent = run("slot_recent_cpu", lambda: torch.full((8, 129), -1, dtype=torch.int64))
        positions = run("slot_positions_reconstruct", lambda: initial.positions)
        for head, pos in enumerate(positions):
            start = state.page_starts[head] * 256
            run("slot_position_upload", lambda: state.position_pool[start:start + len(pos)].copy_(pos.to(keys.device)))

            def prepare_recent():
                recent[head, :128] = torch.arange(len(pos) - 128, len(pos))

            run("slot_recent_cpu", prepare_recent)
        state.recent_slots_cuda = run("slot_recent_upload", lambda: recent.to(keys.device))
        state.keep_cuda = run("slot_keep_allocate", lambda: torch.empty(8, dtype=torch.bool, device=keys.device))
        state._kernels = _module("sparse_kv_slot_reuse_triton")
        state._initial_payload = sum(state.initial_selected_counts) * 128 * 4
        state.metadata_upload_bytes = (initial.metadata_upload_bytes + 8 * 8 +
                                       sum(state.initial_selected_counts) * 8 + recent.numel() * 8)
        return state

    lengths_cpu = _paged.NativeBatchPagedKV.lengths_cpu
    positions = _paged.NativeBatchPagedKV.positions
    serials = _paged.NativeBatchPagedKV.serials
    materialize = _paged.NativeBatchPagedKV.materialize

    @property
    def total_copy_bytes(self):
        records = self.appended * self.heads
        return {"initial_payload": self._initial_payload, "new_kv_write": records * self.dim * 4,
                "position_write": records * 8, "recent_slot_write": records * 8,
                "historical_kv_read": 0, "tail_stage": 0, "tail_shift": 0}

    def accounting(self):
        lengths = self.lengths_cpu
        active = sum((n + 255) // 256 for n in lengths)
        allocated, live = sum(self.capacity_pages), sum(lengths)
        metadata = (self.block_table, self.lengths_cuda, self.row_bases_cuda,
                    self.position_pool, self.recent_slots_cuda, self.keep_cuda)
        return {"layout": "dense_prefix_slot_reuse", "page_size": 256,
                "allocated_pages": allocated, "active_pages": active,
                "allocated_record_slots": allocated * 256, "live_records": live,
                "tail_page_empty_slots": active * 256 - live,
                "reserved_unused_page_slots": (allocated - active) * 256,
                "kv_pool_bytes": self.keys.numel() * self.keys.element_size() * 2,
                "live_kv_payload_bytes": live * self.dim * 4,
                "gpu_metadata_bytes": sum(x.numel() * x.element_size() for x in metadata),
                "recent_slot_bytes": self.recent_slots_cuda.numel() * 8, "scratch_bytes": 0,
                "cpu_position_bytes": 0, "metadata_upload_payload_bytes": self.metadata_upload_bytes,
                "window_counts": list(self.window_counts), "max_append": self.max_append,
                "appended": self.appended, "lengths": list(lengths),
                "total_logical_kv_write_bytes": self.total_copy_bytes,
                "scope": "logical payload only, not HBM traffic; mature KEEP records stay in their slots; no cold-page invariant; inspection only outside execution"}


class SlotReuseExecution(_streaming.StreamingKVExecution):
    """Reuse the exact current-input execute/post/finish contract and staging.

Construction differs only in the candidate's mutable state. Graph setup keeps
the same whole-pool snapshot, three warmups and four restores, charging all of
them. No stable-producer, dynamic allocation or consumer optimization is added.
"""

    def __init__(self, state, *, mode, q_heads, scale, capacity_budget, initial_post_version=1):
        from flash_attn import flash_attn_with_kvcache

        if mode not in {"sparse_stream_eager", "sparse_stream_graph"}:
            raise ValueError("slot reuse only supports the Sparse streaming modes")
        if (not isinstance(state, SlotReusePagedKV) or state.appended != 0 or
                capacity_budget != state.max_append or not isinstance(capacity_budget, int) or capacity_budget < 0):
            raise ValueError("capacity budget must match a fresh slot-reuse state")
        if torch.cuda.current_device() != state.keys.device.index:
            raise ValueError("slot reuse requires the owning device")
        if not isinstance(q_heads, int) or q_heads <= 0 or q_heads % state.heads:
            raise ValueError("query heads must form complete KV query groups")
        if not isinstance(initial_post_version, int) or initial_post_version < 1:
            raise ValueError("invalid initial post version")
        self.full, self.use_graph = False, mode.endswith("_graph")
        self.state, self.mode = state, mode
        self.owner = torch.cuda.current_stream(state.keys.device)
        self.initial_tokens, self.capacity = state.initial_tokens, capacity_budget
        self.post_version, self.call, self.phase = initial_post_version, 0, "ready"
        self.heads, self.dim, self.groups = state.heads, state.dim, q_heads // state.heads
        self.query_shape = (1, q_heads, 1, self.dim)
        self.scale, self.flash, self.kernels = scale, flash_attn_with_kvcache, state._kernels
        self.query_slot = torch.empty(self.query_shape, dtype=state.keys.dtype, device=state.keys.device)
        self.key_slot = torch.empty((1, self.heads, 1, self.dim), dtype=state.keys.dtype, device=state.keys.device)
        self.value_slot = torch.empty_like(self.key_slot)
        self.query_view = self.query_slot[0, :, 0].reshape(self.heads, 1, self.groups, self.dim)
        self.position_cuda = torch.full((), self.initial_tokens, dtype=torch.int64, device=state.keys.device)
        self.first_keep_cuda = torch.ones(self.heads, dtype=torch.bool, device=state.keys.device)
        self.mutable = (state.keys, state.values, self.query_slot, self.key_slot, self.value_slot,
                        state.position_pool, state.recent_slots_cuda, state.keep_cuda)
        self.storage = {tensor.untyped_storage().data_ptr() for tensor in self.mutable}
        self.graph, self.graph_output = None, None
        self.build_timing_us, self.snapshot_bytes = {}, 0

    def _device_step(self, measure=None):
        run = measure if measure else lambda label, function: function()
        state = self.state
        run("reuse_write", lambda: self.kernels.write(state, self.key_slot, self.value_slot, self.position_cuda))
        run("reuse_publish", lambda: self.kernels.publish(state, self.position_cuda))
        output = run("attention", lambda: self.flash(
            self.query_view, state.keys, state.values, k=None, v=None, rotary_cos=None, rotary_sin=None,
            cache_seqlens=state.lengths_cuda, block_table=state.block_table,
            softmax_scale=self.scale, causal=True, window_size=(-1, -1)))
        return run("cpu_consumer_output", lambda: output.reshape(self.query_shape))

    def _build_graph(self):
        start = time.perf_counter_ns()
        state = self.state
        mutable = (state.keys, state.values, state.lengths_cuda, self.position_cuda,
                   state.position_pool, state.recent_slots_cuda)
        if getattr(self, "diagnostic_drop_tape", None) is not None:
            # P4_graph writes this formerly read-only outlet. Restore it after
            # every warmup/capture exactly like the other mutable Graph state.
            mutable += (self.producer.drop,)
        before = time.perf_counter_ns()
        saved = tuple(tensor.clone() for tensor in mutable)
        self.snapshot_bytes = sum(tensor.numel() * tensor.element_size() for tensor in saved)
        self.owner.synchronize()
        self.build_timing_us["snapshot_and_ready_inputs"] = (time.perf_counter_ns() - before) / 1000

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
