"""A: registered replay sources -> fixed slots -> unchanged update/Attention.

This is explicitly a saved-input GPU producer, not an online predictor. It
owns references to the immutable replay sources until finish/drain. Source
registration, pointer-table upload and the separate KEEP tape are charged.
Actual stop N remains independent of capacity B; the replay fixture still
contains future data. No claim of an online, future-free producer is made.
"""
import torch

from sparse_kv_slot_reuse import SlotReuseExecution
from sparse_kv_streaming import StreamingKVExecution, _graph


class _RegisteredInputs:
    """Shared input contract for Full and Sparse; no arbitrary per-step Tensor.

    Sources must be ready on the owning stream before registration, remain
    immutable, and stay alive until all submitted work/readers drain. A caller
    using another producer stream must establish readiness before registering.
    Downstream readers must queue on the owner before the next execute call.
    """

    def __init__(self, state, *, sources, keep_tape=None, measure=None, **kwargs):
        if not kwargs.get("mode", "").endswith("_graph"):
            raise ValueError("registered producer requires Graph execution")
        super().__init__(state, **kwargs)
        self.producer = _graph._module("sparse_kv_registered_triton")
        run = measure if measure else lambda label, function: function()

        def register():
            self.sources = tuple(tuple(row) for row in sources)
            if len(self.sources) != self.capacity or not self.sources:
                raise ValueError("replay source count must equal the positive declared capacity")
            addresses = []
            for query, keys, values in self.sources:
                self._validate_views(query, keys, values)
                addresses.append([query.data_ptr(), keys.data_ptr(), values.data_ptr(),
                                  query.stride(1), query.stride(3)])
                # Once per registered source, not on every replay. In addition
                # to these allocator records, the source references are owned.
                for tensor in (query, keys, values):
                    tensor.record_stream(self.owner)
            if self.full:
                if keep_tape is not None:
                    raise ValueError("Full must not consume Sparse decisions")
            else:
                if (not isinstance(keep_tape, torch.Tensor) or
                        keep_tape.shape != (self.capacity, self.heads) or
                        keep_tape.dtype != torch.bool or keep_tape.device != state.keys.device or
                        not keep_tape.is_contiguous() or
                        keep_tape.untyped_storage().data_ptr() in self.storage):
                    raise ValueError("expected independent contiguous device KEEP tape [B,H]")
                keep_tape.record_stream(self.owner)
            self.keep_tape = keep_tape
            return torch.tensor(addresses, dtype=torch.int64)

        table = run("cpu_source_registration", register)
        self.source_table = run("source_table_h2d", lambda: table.to(state.keys.device))

    def _device_step(self, measure=None):
        run = measure if measure else lambda label, function: function()
        run("producer_fill", lambda: self.producer.fill(self))
        return super()._device_step(measure)

    def execute(self, call, predecessor_post_version, measure=None):
        run = measure if measure else lambda label, function: function()

        def ready():
            if (self.phase != "ready" or call != self.call + 1 or call > self.capacity or
                    predecessor_post_version != self.post_version):
                raise ValueError("update requires next predecessor and available registered input")
            if (torch.cuda.current_device() != self.state.keys.device.index or
                    torch.cuda.current_stream(self.state.keys.device) != self.owner):
                raise ValueError("registered execution requires its owning stream")
            self.phase = "executing"

        run("cpu_ready_check", ready)
        self.last_predecessor = predecessor_post_version
        if self.graph is None:
            # Inherited warmups/capture each fill legal U1, then restore the
            # position and backend state. There is no extra Host staging copy.
            run("first_input_graph_setup", self._build_graph)
        run("graph_replay", self.graph.replay)
        if self.full:
            self.state.tokens += 1
        else:
            self.state.appended += 1
            self.state.total_tokens += 1
        self.call, self.phase = call, "await_post"
        return self.graph_output

    def refresh_accounting(self):
        result = super().refresh_accounting()
        result.update(
            registered_future_input_views=self.capacity * 3,
            replay_source_pointer_table_bytes=self.source_table.numel() * self.source_table.element_size(),
            decision_tape_bytes=0 if self.full else self.keep_tape.numel(),
            producer_fill_kernel_count=self.call,
            external_input_copy_submissions=0,
            input_contract="registered_gpu_replay_producer",
            execution_scope="charged immutable replay source registration and pointer upload; "
                "producer fill + unchanged backend in one Graph; owner-stream inputs/readers; "
                "future replay data retained, not an online predictor; capacity distinct from actual stop")
        return result


class RegisteredFullExecution(_RegisteredInputs, StreamingKVExecution):
    pass


class RegisteredSparseExecution(_RegisteredInputs, SlotReuseExecution):
    pass
