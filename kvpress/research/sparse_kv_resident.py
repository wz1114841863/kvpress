"""Bounded eager execution over unchanged Local Triton kernels.

The saved Q/K/V views are registered and borrowed at initialization. No future
selection is inspected in CPU-origin mode. Device-origin mode explicitly pays
for a replay decision tape; it is a conditional producer, not an online model.
Only inspection methods read device state back. No GPU kernels are added here.
"""

import torch


class ResidentKVExecution:
    def __init__(self, state, layer, mode):
        from flash_attn import flash_attn_with_kvcache

        if mode not in {"full_bound", "resident_cpu", "device_eager", "resident_device"}:
            raise ValueError("unknown resident execution mode")
        self.state, self.mode = state, mode
        self.owner = torch.cuda.current_stream(state.keys.device)
        self.full = mode == "full_bound"
        self.initial_tokens = layer["initial"]["keys"].shape[2]
        self.capacity = layer["max_append"]
        self.post_version = layer["initial"]["post_version"]
        self.call = 0
        self.phase = "ready"
        self.flash = flash_attn_with_kvcache
        self.scale = layer["steps"][0]["scale"]
        self.heads, self.dim = state.heads, state.dim
        self.inputs = tuple((s["query"], s["new_keys"], s["new_values"]) for s in layer["steps"])
        self.frames = tuple(layer["steps"])
        if len(self.inputs) != self.capacity:
            raise ValueError("registered inputs must cover the declared reservation")
        self.query_shape = self.inputs[0][0].shape
        if (len(self.query_shape) != 4 or self.query_shape[0] != 1 or self.query_shape[2:] != (1, self.dim)
                or self.query_shape[1] % self.heads):
            raise ValueError("unsupported query/GQA shape")
        self.groups = self.query_shape[1] // self.heads
        self.mutable = (state.keys, state.values) if self.full else (
            state.keys, state.values, state.position_pool,
            state.scratch_keys, state.scratch_values, state.scratch_positions)
        self.storage = {x.untyped_storage().data_ptr() for x in self.mutable}
        for i, (frame, tensors) in enumerate(zip(self.frames, self.inputs), 1):
            if (frame["call_index"] != i or tuple(frame["new_positions"]) != (self.initial_tokens + i - 1,)
                    or frame["post_version"] != self.post_version + 2 * i or frame["scale"] != self.scale):
                raise ValueError("registered inputs violate native extent/version/configuration")
            self._validate_views(*tensors)
        # The original eight-byte slot remains the kernels' stable KEEP input.
        self.decision_tape = None
        self.decision_upload_bytes = 0
        if mode in {"device_eager", "resident_device"}:
            decisions = torch.stack([self.cpu_keep(i) for i in range(1, self.capacity + 1)])
            self.decision_tape = decisions.to(state.keys.device)
            self.decision_upload_bytes = decisions.numel()
            self.decision_rows = tuple(self.decision_tape.unbind(0))

    def _validate_views(self, query, keys, values):
        for tensor, shape in ((query, self.query_shape), (keys, (1, self.heads, 1, self.dim)),
                              (values, (1, self.heads, 1, self.dim))):
            if (tensor.shape != shape or tensor.dtype != self.state.keys.dtype or
                    tensor.device != self.state.keys.device or (tensor is not query and not tensor.is_contiguous())):
                raise ValueError("registered source shape/dtype/device/stride differs")
            if tensor.untyped_storage().data_ptr() in self.storage:
                raise ValueError("registered source aliases writable storage")

    def cpu_keep(self, call):
        if call == 1:
            return torch.ones(self.heads, dtype=torch.bool)
        extent = self.initial_tokens + call - 1
        selected = self.frames[call - 1]["selected_cpu"]
        if selected.device.type != "cpu" or selected.dtype != torch.bool or selected.shape != (self.heads, extent + 1):
            raise ValueError("expected current canonical CPU snapshot")
        return selected[:, extent - 129].contiguous()

    def execute(self, call, predecessor_post_version, measure=None):
        run = measure if measure else lambda label, function: function()

        def ready():
            if (self.phase != "ready" or call != self.call + 1 or call > self.capacity or
                    predecessor_post_version != self.post_version):
                raise ValueError("update requires the next ready predecessor and available capacity")
            if (torch.cuda.current_device() != self.state.keys.device.index or
                    torch.cuda.current_stream(self.state.keys.device) != self.owner):
                raise ValueError("registered execution requires its owning stream")
            if self.mode == "device_eager":
                # Ordinary device-input control retains per-call view/alias checks.
                self._validate_views(*self.inputs[call - 1])
            self.phase = "executing"

        run("cpu_ready_check", ready)
        q, k, v = self.inputs[call - 1]
        state = self.state
        position = self.initial_tokens + call - 1
        self.last_predecessor = predecessor_post_version
        if self.full:
            def append():
                state.keys[:, position:position + 1, 0].copy_(k[0])
                state.values[:, position:position + 1, 0].copy_(v[0])
                state.lengths_cuda.fill_(position + 1)
                state.tokens += 1
            run("source_append", append)
        else:
            if self.mode == "resident_cpu":
                keep = run("cpu_keep_extract", lambda: self.cpu_keep(call))
                run("keep_upload", lambda: state.keep_cuda.copy_(keep))
                state.metadata_upload_bytes += self.heads
            else:
                # The row is selected only after the preceding post was committed.
                run("keep_device_handoff", lambda: state.keep_cuda.copy_(self.decision_rows[call - 1]))
            run("local_stage_drop", lambda: state._kernels.stage_drop(state))
            run("local_write_append", lambda: state._kernels.write_append(state, k, v, position))
            run("local_commit_counts", lambda: state._kernels.commit_counts(state))
            state.appended += 1
            state.total_tokens += 1
        query = run("consumer_query_layout", lambda: q[0, :, 0].reshape(
            self.heads, 1, self.groups, self.dim).contiguous())
        output = run("attention", lambda: self.flash(
            query, state.keys, state.values, k=None, v=None, rotary_cos=None, rotary_sin=None,
            cache_seqlens=state.lengths_cuda, block_table=None if self.full else state.block_table,
            softmax_scale=self.scale, causal=True, window_size=(-1, -1)))
        output = run("cpu_consumer_output", lambda: output.reshape_as(q))
        self.call, self.phase = call, "await_post"
        return output

    def commit_post(self, call, version):
        if self.phase != "await_post" or call != self.call or version != self.post_version + 2:
            raise ValueError("post must follow its Attention and advance the native snapshot chain")
        self.post_version, self.phase = version, "ready"

    def inspection_task(self):
        """Validation only: actual kernel input, never a reconstructed KEEP."""
        return {"call_index": self.call, "predecessor_post_version": self.last_predecessor,
                "mature_position": None if self.call == 1 else self.initial_tokens + self.call - 130,
                "keep_cpu": self.state.keep_cuda.cpu().clone()}

    def refresh_accounting(self):
        """After the timed checkpoint only; derive copy counters from live state."""
        state = self.state
        if self.full:
            state.copy_bytes["source_append"] = self.call * self.heads * self.dim * state.keys.element_size() * 2
        else:
            state._total_drop_count = sum(state.initial_selected_counts) + self.call * self.heads - sum(state.lengths_cpu)
            state._last_drop_count = int((~state.keep_cuda).sum().item()) if self.call else 0
        return {"registered_input_views": len(self.inputs), "private_input_staging_bytes": 0,
                "decision_tape_bytes": self.decision_upload_bytes,
                "decision_initial_h2d_payload_bytes": self.decision_upload_bytes,
                "decision_device_handoff_payload_bytes": self.call * self.heads if self.decision_tape is not None else 0,
                "input_contract": "D_conditional_device_replay" if self.decision_tape is not None else "C_cpu_origin",
                "execution_scope": "borrowed immutable ready input views; initialization registration/decision preparation charged; one owner stream; no online predictor or request-exit timing"}
