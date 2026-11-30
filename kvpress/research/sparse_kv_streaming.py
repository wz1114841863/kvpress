"""Bounded current-step KV execution without a registered future trajectory.

The capacity budget is a resource limit, not the actual output length. The
caller supplies only ready current Q/K/V and the previous post's final mature
KEEP. Inputs and downstream readers use one owning stream. Saved-trace feeder
work is outside this class, but remains a real, separately accounted cost.

The frozen Graph execution device step is reused unchanged. Only Graph setup
is repeated here because it starts after the first real input arrives, rather
than looking up that input in a registered future sequence.
"""

import importlib.util
from pathlib import Path
import sys
import time

import torch


def _graph_module():
    name = "sparse_kv_graph"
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


_graph = _graph_module()


class StreamingKVExecution:
    """One request, fixed reservation, arbitrary actual stop within the budget.

    No future frames, Snapshot history, or KEEP tape is accepted or retained.
    Sources must be ready on the owner stream before ``execute``; the caller
    must enqueue any output reader on that stream before the next call. The
    original per-step Q/K/V and KEEP copies are deliberately retained.
    """

    _device_step = _graph.GraphKVExecution._device_step
    _validate_views = _graph.GraphKVExecution._validate_views
    commit_post = _graph.GraphKVExecution.commit_post

    def __init__(self, state, *, mode, q_heads, scale, capacity_budget, initial_post_version=1):
        from flash_attn import flash_attn_with_kvcache

        if mode not in {"full_stream_eager", "full_stream_graph", "sparse_stream_eager", "sparse_stream_graph"}:
            raise ValueError("unknown streaming execution mode")
        self.full, self.use_graph = mode.startswith("full_"), mode.endswith("_graph")
        if (state.keys.device.type != "cuda" or state.keys.dtype != torch.bfloat16
                or (state.heads, state.dim) != (8, 128)):
            raise ValueError("streaming execution requires CUDA BF16 H8/D128")
        if torch.cuda.current_device() != state.keys.device.index:
            raise ValueError("streaming execution requires the owning device")
        initial_tokens = state.tokens if self.full else state.total_tokens
        reservation = state.capacity - initial_tokens if self.full else state.max_append
        if (not isinstance(capacity_budget, int) or capacity_budget < 0 or capacity_budget != reservation
                or (not self.full and state.appended != 0)):
            raise ValueError("capacity budget must match a fresh state's append reservation")
        if not isinstance(q_heads, int) or q_heads <= 0 or q_heads % state.heads:
            raise ValueError("query heads must form complete KV query groups")
        if not isinstance(initial_post_version, int) or initial_post_version < 1:
            raise ValueError("initial post version must identify the established prefill state")

        self.state, self.mode = state, mode
        self.owner = torch.cuda.current_stream(state.keys.device)
        self.initial_tokens, self.capacity = initial_tokens, capacity_budget
        self.post_version, self.call, self.phase = initial_post_version, 0, "ready"
        self.heads, self.dim, self.groups = state.heads, state.dim, q_heads // state.heads
        self.query_shape = (1, q_heads, 1, self.dim)
        self.scale, self.flash = scale, flash_attn_with_kvcache
        self.kernels = _graph._module("sparse_kv_paged_triton") if self.full else state._kernels
        self.query_slot = torch.empty(self.query_shape, dtype=state.keys.dtype, device=state.keys.device)
        self.key_slot = torch.empty((1, self.heads, 1, self.dim), dtype=state.keys.dtype, device=state.keys.device)
        self.value_slot = torch.empty_like(self.key_slot)
        self.query_view = self.query_slot[0, :, 0].reshape(self.heads, 1, self.groups, self.dim)
        self.position_cuda = torch.full((), initial_tokens, dtype=torch.int64, device=state.keys.device)
        self.first_keep_cuda = None if self.full else torch.ones(self.heads, dtype=torch.bool, device=state.keys.device)
        self.mutable = (state.keys, state.values, self.query_slot, self.key_slot, self.value_slot)
        if not self.full:
            self.mutable += (state.position_pool, state.scratch_keys, state.scratch_values,
                             state.scratch_positions, state.keep_cuda)
        self.storage = {tensor.untyped_storage().data_ptr() for tensor in self.mutable}
        self.graph, self.graph_output = None, None
        self.build_timing_us = {}
        self.snapshot_bytes = 0

    def _build_graph(self):
        """Build using the already staged legal U1 and restore all live state.

        Keep the frozen whole-pool snapshot and four restores. Setup does not
        obtain or stage another input; the current call's charged handoff has
        already populated the slots. No future token is used for warmup.
        """
        start = time.perf_counter_ns()
        state = self.state
        mutable = (state.keys, state.values, state.lengths_cuda, self.position_cuda)
        if not self.full:
            mutable += (state.position_pool, state.cold_counts_cuda, state.tail_counts_cuda,
                        state._last_promoted_cuda)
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

    def execute(self, call, predecessor_post_version, query, keys, values, *,
                keep_cuda=None, mature_position=None, measure=None):
        """Consume one ready input; the new post must be committed afterwards.

        U1 has no predecessor Decode maturity and uses an internal all-KEEP
        sentinel. Later Sparse calls require final KEEP for L + call - 130.
        The producer associates that device vector with the supplied post
        version and position; the backend does not re-score or read it back.
        """
        run = measure if measure else lambda label, function: function()

        def ready():
            if (self.phase != "ready" or call != self.call + 1 or call > self.capacity
                    or predecessor_post_version != self.post_version):
                raise ValueError("update requires the next ready predecessor and available capacity")
            if (torch.cuda.current_device() != self.state.keys.device.index
                    or torch.cuda.current_stream(self.state.keys.device) != self.owner):
                raise ValueError("streaming execution requires its owning stream")
            self._validate_views(query, keys, values)
            if self.full or call == 1:
                if keep_cuda is not None or mature_position is not None:
                    raise ValueError("Full and the first Sparse update do not accept a maturity decision")
            else:
                if mature_position != self.initial_tokens + call - 130:
                    raise ValueError("mature position must belong to the predecessor post boundary")
                if (not isinstance(keep_cuda, torch.Tensor) or keep_cuda.device != self.state.keys.device
                        or keep_cuda.dtype != torch.bool or keep_cuda.shape != (self.heads,)
                        or not keep_cuda.is_contiguous()):
                    raise ValueError("current KEEP must be a contiguous device bool vector per KV head")
                if keep_cuda.untyped_storage().data_ptr() in self.storage:
                    raise ValueError("current KEEP must not alias writable execution storage")
            self.phase = "executing"

        run("cpu_ready_check", ready)
        self.last_predecessor = predecessor_post_version

        def stage_inputs():
            for slot, source in ((self.query_slot, query), (self.key_slot, keys), (self.value_slot, values)):
                # The context does not retain the caller's transient sources.
                # Protect their allocator lifetime until this stream's copy
                # completes, including sources allocated on another stream.
                source.record_stream(self.owner)
                slot.copy_(source)

        run("input_qkv_staging", stage_inputs)
        if not self.full:
            current_keep = self.first_keep_cuda if call == 1 else keep_cuda

            def handoff_keep():
                current_keep.record_stream(self.owner)
                self.state.keep_cuda.copy_(current_keep)

            run("keep_device_handoff", handoff_keep)
        if self.use_graph:
            if self.graph is None:
                run("first_input_graph_setup", self._build_graph)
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

    def finish(self):
        """Drain submitted readers/work before releasing or reusing backing.

        The caller queues downstream readers on the owner stream first. The
        final post is logical only: this method never invents an N+1 update.
        State is retained for terminal inspection; normal object destruction
        subsequently releases the execution slots and Graph pool.
        """
        if self.phase != "ready":
            raise ValueError("finish requires the last Attention's post to be committed")
        if (torch.cuda.current_device() != self.state.keys.device.index
                or torch.cuda.current_stream(self.state.keys.device) != self.owner):
            raise ValueError("finish requires the owning stream")
        self.owner.synchronize()
        self.phase = "closed"

    def inspection_task(self):
        """Untimed verification of the actual last mature input."""
        if self.full or not self.call:
            raise ValueError("no Sparse update is available for inspection")
        return {"call_index": self.call, "predecessor_post_version": self.last_predecessor,
                "mature_position": None if self.call == 1 else self.initial_tokens + self.call - 130,
                "keep_cpu": self.state.keep_cuda.cpu().clone()}

    def refresh_accounting(self):
        """Untimed terminal inspection, never part of the normal step."""
        state = self.state
        if self.full:
            state.copy_bytes["source_append"] = self.call * self.heads * self.dim * state.keys.element_size() * 2
        else:
            state._total_drop_count = sum(state.initial_selected_counts) + self.call * self.heads - sum(state.lengths_cpu)
            state._last_drop_count = int((~state.keep_cuda).sum().item()) if self.call else 0
        staging = sum(tensor.numel() * tensor.element_size()
                      for tensor in (self.query_slot, self.key_slot, self.value_slot))
        built = int(self.graph is not None)
        return {"registered_future_input_views": 0, "decision_tape_bytes": 0,
                "capacity_budget": self.capacity, "executed_calls": self.call,
                "private_input_staging_bytes": staging,
                "cumulative_input_staging_payload_bytes": self.call * staging,
                "decision_initial_h2d_payload_bytes": 0,
                "decision_device_handoff_payload_bytes": 0 if self.full else self.call * self.heads,
                "first_keep_sentinel_bytes": 0 if self.full else self.heads,
                "device_position_bytes": self.position_cuda.numel() * self.position_cuda.element_size(),
                "captured_graph_count": built, "graph_replay_count": self.call if self.use_graph else 0,
                "graph_warmup_iterations": 3 * built, "graph_initial_restore_count": 4 * built,
                "graph_temporary_snapshot_bytes": self.snapshot_bytes,
                "graph_setup_snapshot_write_bytes": self.snapshot_bytes,
                "graph_setup_restore_write_bytes": self.snapshot_bytes * 4,
                "graph_setup_input_staging_bytes": 0, "graph_setup_keep_copy_bytes": 0,
                "input_contract": "current_step_device_keep",
                "execution_scope": "current ready Q/K/V and predecessor device KEEP only; copies and source lifetime recording retained; lazy first-input Graph setup; finite capacity independent of actual stop; feeder work and predictor not hidden or implemented here"}
