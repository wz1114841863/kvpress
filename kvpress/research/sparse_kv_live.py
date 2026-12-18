"""Current GPU producer -> native post KEEP -> next Attention, on one stream.

Production execution has no future Q/K/V registration or decision tape. The
explicit P4_graph diagnostic can bind an immutable recorded DROP source only.
It reuses C's slot layout, update kernels and Attention Consumer. Current
inputs are copied into fixed execution slots. The default staged path is the
frozen control. Optional fused supply handles current strided Q/K/V and the
borrowed predecessor DROP in one kernel, followed by the existing Graph. This
is two Host submissions. An explicitly bound fixed producer instead captures
that same supply kernel into the backend Graph; producer work stays outside.
"""

import importlib.util
from pathlib import Path
import sys

import torch


def _reuse_module():
    name = "sparse_kv_slot_reuse"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


_reuse = _reuse_module()
SlotReusePagedKV = _reuse.SlotReusePagedKV


def _current_rows(context, keys, values):
    """Adapt the same current-row strides for Full and Sparse, never history."""
    for tensor in (keys, values):
        if (tensor.shape != (1, context.heads, 1, context.dim) or tensor.dtype != context.state.keys.dtype or
                tensor.device != context.state.keys.device):
            raise ValueError("current K/V must contain exactly one device row per head")
        if tensor.untyped_storage().data_ptr() in context.storage:
            raise ValueError("current K/V aliases writable execution storage")
    sources = []
    for tensor in (keys, values):
        tensor.record_stream(context.owner)
        if not tensor.is_contiguous():
            context.current_row_materialization_bytes += tensor.numel() * tensor.element_size()
        sources.append(tensor.contiguous())
    return sources


def _execute_fused(context, call, query, keys, values, measure):
    """Current inputs only: one strided fill, then unchanged update/Attention.

Sources must be ready and remain unmodified until the owner stream has read
them. No pointer table is uploaded; the launch receives current tensor pointers.
The previous post's DROP is strongly held until its read has been submitted.
    """
    run = measure if measure else lambda label, function: function()

    def ready():
        context._owner_check()
        if (context.phase != "ready" or call != context.call + 1 or call > context.capacity or
                context.published_call != call - 1):
            raise ValueError("current input requires the next call and its published predecessor")
        for tensor, shape in ((query, context.query_shape),
                              (keys, (1, context.heads, 1, context.dim)),
                              (values, (1, context.heads, 1, context.dim))):
            if (tensor.shape != shape or tensor.dtype != context.state.keys.dtype or
                    tensor.device != context.state.keys.device):
                raise ValueError("current source shape/dtype/device differs")
            if tensor.untyped_storage().data_ptr() in context.storage:
                raise ValueError("current source aliases writable execution storage")
        if not context.full and call > 1:
            if (context.pending_drop_cuda is None or
                    context.pending_mature_position != context.initial_tokens + call - 130):
                raise ValueError("current DROP requires the predecessor maturity boundary")
        context.phase = "executing"

    run("cpu_ready_check", ready)
    context.last_predecessor = context.post_version

    def fill():
        drop = None if context.full or call == 1 else context.pending_drop_cuda
        for tensor in (query, keys, values):
            tensor.record_stream(context.owner)
        if drop is not None:
            drop.record_stream(context.owner)
        context.supply.fill(context, query, keys, values, drop)
        if not context.full:
            # The allocator lifetime is recorded above. The consumer KEEP now
            # remains the last consumed decision even after the next post.
            context.pending_drop_cuda = None

    run("fused_current_supply", fill)
    if context.use_graph:
        if context.graph is None:
            run("first_input_graph_setup", context._build_graph)
        run("graph_replay", context.graph.replay)
        output = context.graph_output
    else:
        output = context._device_step(measure)
    if context.full:
        context.state.tokens += 1
    else:
        context.state.appended += 1
        context.state.total_tokens += 1
    context.call, context.phase = call, "await_post"
    return output


def _fused_accounting(context, result):
    if context.fused_supply:
        result.update(
            input_contract="current_gpu_fused_supply",
            fused_supply_kernel_count=context.call,
            external_input_copy_submissions=0,
            keep_publication_kernel_count=0,
            borrowed_pending_drop_payload_bytes=(0 if context.full or context.pending_drop_cuda is None
                                                 else context.pending_drop_cuda.numel()),
            execution_scope="current inputs with source lifetime checks; fused Q/K/V fill and DROP-to-KEEP; "
                            "existing update/Attention Graph submitted afterwards; all work retained",
            scope="current Q/K/V plus predecessor DROP; one supply kernel then existing Graph; "
                  "no future registration or device pointer upload; not a single-Graph or speed claim")
    return result


class _FixedProducerConsumer:
    """Optional stable producer binding; the frozen unbound path is unchanged."""

    producer = None
    diagnostic_drop_tape = None

    def bind_diagnostic_drop_tape(self, tape):
        """P4_graph only: immutable oracle source, never an online selector.

        The same-stream Graph latches predecessor DROP before staging current
        DROP into the original outlet. Logical post publication is unchanged.
        """
        self._owner_check()
        p = self.producer
        if (self.full or p is None or not self.fused_supply or not self.use_graph
                or self.call or self.graph is not None or self.phase != "ready"
                or self.published_call != 0 or self.post_version != 1 or p.current_call or p.post_call
                or p.closed or p.readers != [self] or self.diagnostic_drop_tape is not None):
            raise ValueError("diagnostic DROP tape requires one fresh fixed Sparse reader")
        if (tape.shape != (self.capacity, self.heads) or tape.dtype != torch.bool
                or tape.device != self.state.keys.device or not tape.is_contiguous()
                or tape.untyped_storage().data_ptr() in self.storage
                or tape.untyped_storage().data_ptr() in {
                    t.untyped_storage().data_ptr() for t in (*p.qkv, p.drop)}):
            raise ValueError("diagnostic DROP tape shape/device/storage differs")
        tape.record_stream(self.owner)
        self.diagnostic_drop_tape = tape  # Strong ownership through Graph drain.

    def bind_producer(self, producer):
        self._owner_check()
        if (not self.fused_supply or not self.use_graph or self.call or self.graph is not None
                or self.producer is not None or producer.owner != self.owner
                or producer.capacity != self.capacity or producer.initial_tokens != self.initial_tokens):
            raise ValueError("fixed producer requires a fresh matching fused Graph context")
        for tensor, shape in zip(producer.qkv, (self.query_shape, self.key_slot.shape, self.value_slot.shape)):
            if (tensor.shape != shape or tensor.dtype != self.state.keys.dtype
                    or tensor.device != self.state.keys.device
                    or tensor.untyped_storage().data_ptr() in self.storage):
                raise ValueError("fixed producer shape/device/dtype or storage differs")
        if producer.drop.untyped_storage().data_ptr() in self.storage:
            raise ValueError("fixed DROP aliases consumer state")
        self.producer = producer
        producer.readers.append(self)

    def _device_step(self, measure=None):
        if self.producer is not None:
            # Bind the SAME actual DROP pointer even at U1. The existing kernel
            # uses device Position to mask U1; Python must not capture a sentinel.
            self.supply.fill(self, *self.producer.qkv, None if self.full else self.producer.drop)
        return super()._device_step(measure)

    def execute_fixed(self, call, *, measure=None):
        run = measure if measure else lambda label, function: function()

        def ready():
            self._owner_check()
            p = self.producer
            if (p is None or self.phase != "ready" or call != self.call + 1 or call > self.capacity
                    or self.published_call != call - 1 or p.current_call != call or p.post_call != call - 1):
                raise ValueError("fixed consumption requires current QKV and the published predecessor")
            self.phase = "executing"

        run("cpu_ready_check", ready)
        self.last_predecessor = self.post_version
        if self.graph is None:
            run("first_input_graph_setup", self._build_graph)
            binding = getattr(self, "output_view_binding", None)
            if binding is not None:
                binding()
        run("graph_replay", self.graph.replay)
        if self.full:
            self.state.tokens += 1
        else:
            self.state.appended += 1
            self.state.total_tokens += 1
        self.call, self.phase = call, "await_post"
        return self.graph_output

    def _fixed_accounting(self, result):
        if self.producer is not None:
            result.update(input_contract="fixed_current_producer_single_graph_v1",
                          fixed_producer_payload_bytes=self.producer.payload_bytes,
                          shared_producer_storage=True, graph_replay_count=self.call,
                          fused_supply_kernel_count=self.call, external_supply_submissions=0,
                          external_input_copy_submissions=0,
                          graph_setup_fill_kernel_count=4 if self.graph is not None else 0,
                          graph_setup_input_staging_bytes=(4 * sum(t.numel() * t.element_size()
                              for t in self.producer.qkv) if self.graph is not None else 0),
                          graph_setup_keep_copy_bytes=32 if self.graph is not None and not self.full else 0,
                          keep_publication_kernel_count=0, borrowed_pending_drop_payload_bytes=0,
                          execution_scope="fixed current QKV and predecessor DROP -> captured fill -> unchanged update/FA",
                          scope="one backend Graph submission; QKV/predictor remain outside and are charged separately")
            if self.diagnostic_drop_tape is not None:
                result.update(decision_tape_bytes=self.diagnostic_drop_tape.numel(),
                    diagnostic_drop_supply="graph_fill_current_outlet_v1",
                    graph_drop_staging_calls=self.call, graph_drop_staging_bytes=self.call * self.heads,
                    graph_setup_drop_staging_calls=4 if self.graph is not None else 0,
                    graph_drop_extra_nodes=0, graph_drop_snapshot_bytes=self.producer.drop.numel(),
                    scope="P4_graph oracle diagnostic: captured fill stages current DROP after reading predecessor; "
                          "original post publishes it for the next call; no future QKV")
        return result


class LiveKVExecution(_FixedProducerConsumer, _reuse.SlotReuseExecution):
    """One pending native Decode decision, separate from the consumed KEEP.

Prefill selection and initial packing must already be complete. A real GPU
producer supplies only current Q/K/V; its post callback subsequently publishes
the final mature DROP vector, without changing its selection. The next call
consumes its complement. All producers, execution and output readers must use
the owner stream. No cross-stream readiness protocol is implemented here.
"""

    def __init__(self, state, *, fused_supply=False, **kwargs):
        super().__init__(state, **kwargs)
        self.fused_supply = fused_supply
        if fused_supply:
            self.supply = _reuse._streaming._graph._module("sparse_kv_live_triton")
            self.pending_drop_cuda = None
        else:
            self.pending_keep_cuda = torch.empty(self.heads, dtype=torch.bool, device=state.keys.device)
        self.published_call = 0
        self.pending_mature_position = None
        self.current_row_materialization_bytes = 0

    def _owner_check(self):
        if (torch.cuda.current_device() != self.state.keys.device.index or
                torch.cuda.current_stream(self.state.keys.device) != self.owner):
            raise ValueError("live producer handoff requires its owning stream")

    def execute(self, call, query, keys, values, *, measure=None):
        if self.producer is not None:
            raise ValueError("bound producer must use execute_fixed")
        if self.fused_supply:
            return _execute_fused(self, call, query, keys, values, measure)
        self._owner_check()
        if (self.phase != "ready" or call != self.call + 1 or call > self.capacity or
                self.published_call != call - 1):
            raise ValueError("current input requires the next call and its published predecessor")
        run = measure if measure else lambda label, function: function()
        sources = run("current_row_adaptation", lambda: _current_rows(self, keys, values))
        return super().execute(
            call, self.post_version, query, *sources,
            keep_cuda=None if call == 1 else self.pending_keep_cuda,
            mature_position=None if call == 1 else self.pending_mature_position,
            measure=measure)

    def publish_post(self, call, *, matured_start, matured_drop_mask, score_buffer_length, measure=None):
        """Publish post(t) for U(t+1); never apply it to the current Attention.

Host metadata identifies the boundary, not the selection. In fused mode the
native DROP is borrowed without a GPU operation and must remain immutable until
the next supply kernel reads it. The default control writes pending KEEP here.
The terminal post is still published, but finish invents no extra update.
        """
        self._owner_check()
        if (self.phase != "await_post" or call != self.call or self.published_call != call - 1):
            raise ValueError("post must follow its current Attention exactly once")
        expected = self.initial_tokens + call - 129
        if (not isinstance(matured_start, int) or matured_start != expected or score_buffer_length != 128):
            raise ValueError("native post must publish the current W128 maturity boundary")
        if (not isinstance(matured_drop_mask, torch.Tensor) or
                matured_drop_mask.device != self.state.keys.device or matured_drop_mask.dtype != torch.bool or
                matured_drop_mask.shape != (1, self.heads, 1)):
            raise ValueError("native final DROP must be a device bool [1, KV heads, 1] tensor")
        if (matured_drop_mask.untyped_storage().data_ptr() in self.storage or
                (not self.fused_supply and matured_drop_mask.untyped_storage().data_ptr() ==
                 self.pending_keep_cuda.untyped_storage().data_ptr())):
            raise ValueError("native DROP must not alias writable execution storage")
        if self.producer is not None and matured_drop_mask is not self.producer.drop:
            raise ValueError("fixed producer cannot replace its captured DROP tensor")
        run = measure if measure else lambda label, function: function()

        def publish_keep():
            matured_drop_mask.record_stream(self.owner)
            torch.logical_not(matured_drop_mask.reshape(self.heads), out=self.pending_keep_cuda)

        def borrow_drop():
            self.pending_drop_cuda = matured_drop_mask

        def commit():
            self.pending_mature_position = matured_start
            self.published_call = call
            self.commit_post(call, 2 * call + 1)

        if self.fused_supply:
            run("keep_device_borrow", borrow_drop)
        else:
            run("keep_gpu_publish", publish_keep)
        run("cpu_post_commit", commit)

    def refresh_accounting(self):
        result = super().refresh_accounting()
        result.update({"live_pending_keep_bytes": 0 if self.fused_supply else self.pending_keep_cuda.numel(),
                       "native_posts_published": self.published_call,
                       "current_row_materialization_payload_bytes": self.current_row_materialization_bytes,
                       "scope": "same-stream functional handoff; current-row copies retained; no performance claim"})
        return self._fixed_accounting(result) if self.producer is not None else _fused_accounting(self, result)


class LiveFullKVExecution(_FixedProducerConsumer, _reuse._streaming.StreamingKVExecution):
    """Matched current-input Full control; no predictor/KEEP work is required.

The external producer still acknowledges each completed layer call so both
paths follow the same input/output slot lifetime. This host post is not a
Sparse selection decision. DenseSource construction is owned by the caller.
"""

    _owner_check = LiveKVExecution._owner_check

    def __init__(self, state, *, fused_supply=False, **kwargs):
        if kwargs.get("mode") not in {"full_stream_eager", "full_stream_graph"}:
            raise ValueError("live Full execution requires a Full streaming mode")
        super().__init__(state, **kwargs)
        self.fused_supply = fused_supply
        if fused_supply:
            self.supply = _reuse._streaming._graph._module("sparse_kv_live_triton")
        self.published_call = 0
        self.current_row_materialization_bytes = 0

    def execute(self, call, query, keys, values, *, measure=None):
        if self.producer is not None:
            raise ValueError("bound producer must use execute_fixed")
        if self.fused_supply:
            return _execute_fused(self, call, query, keys, values, measure)
        self._owner_check()
        if (self.phase != "ready" or call != self.call + 1 or call > self.capacity or
                self.published_call != call - 1):
            raise ValueError("current input requires the next call and its published predecessor")
        run = measure if measure else lambda label, function: function()
        sources = run("current_row_adaptation", lambda: _current_rows(self, keys, values))
        return super().execute(call, self.post_version, query, *sources, measure=measure)

    def publish_post(self, call, *, measure=None):
        self._owner_check()
        if (self.phase != "await_post" or call != self.call or self.published_call != call - 1):
            raise ValueError("post must follow its current Attention exactly once")
        run = measure if measure else lambda label, function: function()

        def commit():
            self.published_call = call
            self.commit_post(call, 2 * call + 1)

        run("cpu_post_commit", commit)

    def refresh_accounting(self):
        result = super().refresh_accounting()
        result.update({"live_pending_keep_bytes": 0,
                       "native_posts_published": self.published_call,
                       "current_row_materialization_payload_bytes": self.current_row_materialization_bytes,
                       "scope": "same-stream Full control; identical current-row adaptation/staging; no KEEP producer"})
        return self._fixed_accounting(result) if self.producer is not None else _fused_accounting(self, result)
