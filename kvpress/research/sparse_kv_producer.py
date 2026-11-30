"""Bounded Qwen3 5.0 outlets and an optional same-stream KVzap score frontend.

Only current Decode QKV and one original mature DROP are stored. The producer
owns the outlets until all same-stream readers drain. Adapters are local to
selected attention instances; original selection and post boundaries remain.
"""
from types import MethodType
import time

import torch
from transformers.cache_utils import DynamicLayer


class BackendOwnedCacheLayer(DynamicLayer):
    """Single-request Decode metadata; historical KV belongs to the A+C backend.

    Installed only after native Prefill and its backend copy/selection finish
    enqueueing on the owner stream. The original-position extent is independent
    of the one-row current outlet exposed to the selector. No fallback, crop,
    beam search, offload or second request is supported by this bounded adapter.
    """

    def __init__(self, pair):
        super().__init__()
        self.pair = pair
        self.keys, self.values = pair.producer.qkv[1:]
        self.device, self.dtype = self.keys.device, self.keys.dtype
        self.is_initialized = True
        self.logical_tokens = pair.initial_tokens

    def get_seq_length(self):
        return self.logical_tokens

    def update(self, key_states, value_states, cache_kwargs=None):
        producer = self.pair.producer
        if (producer.closed or key_states is not self.keys or value_states is not self.values
                or producer.current_call != self.pair.call + 1
                or self.logical_tokens + 1 != self.pair.initial_tokens + producer.current_call):
            raise ValueError("backend-owned cache requires the next published current QKV outlet")
        self.logical_tokens += 1
        return self.keys, self.values

    def _unsupported(self, *args, **kwargs):
        raise NotImplementedError("backend-owned cache is limited to one uninterrupted single-request Decode")

    lazy_initialization = crop = reset = reorder_cache = _unsupported
    batch_repeat_interleave = batch_select_indices = offload = prefetch = _unsupported


def handoff_selected_cache(cache, adapters):
    """Release only selected native histories, retaining logical model positions.

    Existing Prefill phase completion fences account for readiness. No new
    per-layer synchronization, allocator flush or copy is introduced here.
    """
    if type(cache).__name__ != "DynamicCache" or cache.offloading:
        raise ValueError("handoff requires the audited non-offloaded DynamicCache")
    for layer, adapter in adapters.items():
        pair, source = adapter.pair, cache.layers[layer]
        adapter.slots.owner_check()
        if (adapter.backend_takeover not in {"full", "sparse"} or pair.call != 0
                or type(source) is not DynamicLayer or source.get_seq_length() != pair.initial_tokens
                or pair.initial is not None or len(pair.contexts) != 1
                or any(c.phase != "ready" or c.call != 0 for c in pair.contexts.values())):
            raise ValueError("native history can be released only after the initial backend owns its records")
    released = 0
    for layer, adapter in adapters.items():
        source = cache.layers[layer]
        released += sum(t.untyped_storage().nbytes() for t in (source.keys, source.values))
        cache.layers[layer] = BackendOwnedCacheLayer(adapter.pair)
        adapter.pair.current_only = True
    return {"selected_layers": list(adapters), "released_native_storage_bytes": released,
            "scope": "native Prefill references released; outlet bytes already charged; allocator reuse is measured separately"}


class SameStreamKVzapFrontend:
    """One prepared KVzap MLP and a W128 score ring for one existing LivePair.

    The original DMS hook still owns native mask/ratio and post publication.
    Mature scores are borrowed until the next post; tracing must copy if retained.
    The optional FIFO/re-score oracle runs only in correctness validation.
    """

    def __init__(self, pair, press, *, device, dtype, validate=False):
        if (press.sliding_window_size != 128 or not press.decoding or press.drop_mask_transform is not None
                or press.threshold is None or press.press.model_type != "mlp" or pair.initial_tokens <= 128
                or pair.producer is None):
            raise ValueError("prepared frontend requires KVzap MLP/W128, dense Prefill and fixed current producer")
        self.pair, self.press, self.validate = pair, press, validate
        self.device, self.dtype = torch.device(device), dtype
        self.owner = torch.cuda.current_stream(self.device) if self.device.type == "cuda" else None
        start = time.perf_counter_ns()
        self.predictor = press.press.kvzap_model.layers[pair.layer].to(device=self.device, dtype=dtype).eval()
        self.input_dim = self.predictor[0].in_features
        if self.predictor[-1].out_features != 8:
            raise ValueError("prepared frontend requires eight KV heads")
        self.window = torch.empty((1, 8, 128), device=self.device, dtype=dtype)
        # Keep the old score valid for the existing trace callback after ring overwrite.
        self.mature_score = torch.empty((1, 8, 1), device=self.device, dtype=dtype)
        self.cursor, self.post_call = 0, -1
        self.score_exact_checks = self.window_exact_checks = 0
        self.oracle_window = None
        if self.owner is not None:
            self.owner.synchronize()
        self.setup_wall_us = (time.perf_counter_ns() - start) / 1000

    def begin(self, hidden):
        call = self.pair.call
        q_len = self.pair.initial_tokens if call == 0 else 1
        if (call != self.post_call + 1 or hidden.shape != (1, q_len, self.input_dim)
                or hidden.device != self.device or hidden.dtype != self.dtype
                or (self.owner is not None and torch.cuda.current_stream(self.device) != self.owner)):
            raise ValueError("prepared frontend requires the next contiguous call on its owner stream")
        return self.pair.initial_tokens + call, call == 0

    def score(self, module, hidden, keys, values, kwargs):
        extent = (1 if self.pair.call and getattr(self.pair, "current_only", False)
                  else self.pair.initial_tokens + self.pair.call)
        if keys.shape[2] != extent:
            raise ValueError("prepared frontend native cache extent differs from current call")
        scores = self.predictor(hidden).transpose(1, 2)
        if self.validate:
            q_len = hidden.shape[1]
            reference = self.press.press.score(module, hidden, keys[:, :, -q_len:], values[:, :, -q_len:], None, kwargs)
            if not torch.equal(scores, reference):
                raise AssertionError("prepared MLP scores differ from original KVzap score")
            self.score_exact_checks += 1
        return scores

    def mature(self, scores):
        call = self.pair.call
        if call == 0:
            matured = scores[..., :-128]
            drop = matured < self.press.threshold
            self.window.copy_(scores[..., -128:])
            start = 0
        else:
            old = self.window[..., self.cursor:self.cursor + 1]
            self.mature_score.copy_(old)
            matured = self.mature_score
            drop = self.pair.producer.drop_output(matured)
            torch.lt(matured, self.press.threshold, out=drop)
            old.copy_(scores)
            self.cursor = (self.cursor + 1) % 128
            start = self.pair.initial_tokens + call - 129
        if self.validate:
            self._validate_window(scores, matured, drop)
        self.post_call = call
        return matured, drop, start

    def _validate_window(self, scores, matured, drop):
        """Observation only; never supplies the actual decision or ring state."""
        call = self.pair.call
        if self.validate:
            fifo = scores if call == 0 else torch.cat((self.oracle_window, scores), dim=-1)
            if (not torch.equal(matured, fifo[..., :-128]) or
                    not torch.equal(drop, fifo[..., :-128] < self.press.threshold)):
                raise AssertionError("score ring changed the native mature score or DROP")
            self.oracle_window = fifo[..., -128:].clone()
            logical = torch.cat((self.window[..., self.cursor:], self.window[..., :self.cursor]), dim=-1)
            if not torch.equal(logical, self.oracle_window):
                raise AssertionError("score ring differs from native chronological window")
            self.window_exact_checks += 1

    def report(self):
        return {"layer": self.pair.layer, "post_call": self.post_call, "cursor": self.cursor,
                "score_window_bytes": self.window.numel() * self.window.element_size(),
                "mature_score_bytes": self.mature_score.numel() * self.mature_score.element_size(),
                "setup_wall_us": self.setup_wall_us, "score_exact_checks": self.score_exact_checks,
                "window_exact_checks": self.window_exact_checks,
                "validation_oracle": self.validate, "future_score_table_bytes": 0}


class FixedSingleKVzapFrontend(SameStreamKVzapFrontend):
    """Opt-in fused W128/post path for the single-reader, mask-free experiment.

    Prefill retains the original hook and initial Packing. Decode uses the same
    predictor and stream; only ring operations and Host post dispatch change.
    Binding is immutable for this request. No score overlap or earlier DROP
    visibility is introduced. The A+C consumer and its entry checks are intact.
    """

    def __init__(self, pair, press, *, device, dtype, validate=False):
        if (torch.device(device).type != "cuda" or dtype != torch.bfloat16
                or press.threshold != -4 or pair.paths != ("sparse",)
                or pair.recorder is not None or press.trace_callback is not None or press.stage_callback is not None
                or pair.layer not in press.native_mask_disabled_layers):
            raise ValueError("fixed selection requires single Sparse CUDA BF16/-4, without tracing")
        super().__init__(pair, press, device=device, dtype=dtype, validate=validate)
        from kvpress.research.sparse_kv_producer_triton import mature
        self.update_window = mature
        self.consumer = self.module = None
        self.producer = pair.producer
        self.drop = self.producer.drop
        self.decode_posts = 0

    def bind_after_prefill(self, module):
        p, pair = self.producer, self.pair
        c = pair.contexts["sparse"]
        if (self.consumer is not None or pair.call != 0 or self.post_call != 0
                or tuple(pair.contexts) != ("sparse",) or p.readers != [c]
                or c.producer is not p or not c.fused_supply or not c.use_graph
                or c.phase != "ready" or c.call != 0 or c.published_call != 0 or c.post_version != 1
                or p.current_call != 0 or p.post_call != 0 or p.closed
                or p.owner != self.owner or c.owner != self.owner
                or c.initial_tokens != pair.initial_tokens or c.capacity != pair.capacity
                or p.capacity != c.capacity or p.initial_tokens != c.initial_tokens
                or c.heads != 8 or self.drop.shape != (1, 8, 1)
                or self.drop.dtype != torch.bool or self.drop.device != self.window.device
                or self.drop.untyped_storage().data_ptr() in c.storage
                or getattr(module, "masked_key_indices", None) is not None):
            raise ValueError("fixed selection must bind one ready Prefill consumer")
        p.owner_check()
        self.consumer, self.module = c, module

    def _check_decode(self, module, hidden):
        """Check the live transition once, before any overwrite of old DROP."""
        c, p, call = self.consumer, self.producer, self.pair.call
        if (c is None or module is not self.module or p.closed
                or torch.cuda.current_device() != self.window.device.index
                or torch.cuda.current_stream(self.window.device) != self.owner
                or not 0 < call <= c.capacity or call != self.post_call + 1
                or self.cursor != (call - 1) % 128
                or c.call != call or p.current_call != call or c.phase != "await_post"
                or c.published_call != call - 1 or p.post_call != call - 1
                or c.post_version != 2 * call - 1
                or hidden.shape != (1, 1, self.input_dim)
                or hidden.dtype != self.dtype or hidden.device != self.window.device):
            raise ValueError("fixed selection requires next post on owner stream after its reader")

    def forward_hook(self, module, inputs, kwargs, output):
        if self.pair.call == 0:
            if self.consumer is not None or self.post_call != -1:
                raise ValueError("fixed selection requires a fresh Prefill")
            result = self.press.forward_hook(module, inputs, kwargs, output)
            self.bind_after_prefill(module)
            return result
        hidden = kwargs["hidden_states"]
        self._check_decode(module, hidden)
        # Ordinary execution neither extracts Cache KV nor constructs an event.
        scores = (self.score(module, hidden, *self.producer.qkv[1:], kwargs) if self.validate
                  else self.predictor(hidden).transpose(1, 2))
        self.update_window(self.window, scores, self.mature_score, self.drop, self.cursor)
        self.cursor = (self.cursor + 1) % 128
        if self.validate:
            self._validate_window(scores, self.mature_score, self.drop)
        call = self.pair.call
        start = self.pair.initial_tokens + call - 129
        # All GPU writes are ordered after U(call)'s read of post(call-1).
        # These scalars publish post(call) for U(call+1), not for this Attention.
        c = self.consumer
        c.pending_drop_cuda = self.drop
        c.pending_mature_position = start
        c.published_call = call
        c.post_version, c.phase = 2 * call + 1, "ready"
        self.producer.post_call = self.post_call = call
        self.decode_posts += 1
        if self.validate:
            self.pair.observe_post(dict(cache_len=self.pair.initial_tokens + call, prefilling=False,
                q_len=1, matured_start=start, matured_drop_mask=self.drop, score_buffer_length=128))
        return output

    def report(self):
        return dict(super().report(), selection_dispatch="fixed_single_fused_w128_v1",
                    decode_posts=self.decode_posts, fused_maturity_launches=self.decode_posts)


class BranchedScoreKVzapFrontend(FixedSingleKVzapFrontend):
    """Decode-only early scoring, consumed by the unchanged fixed post hook.

    pre_serial is the scheduling control; pre_aux runs only the original MLP
    on a side stream. Neither pre-hook touches the score ring, DROP, KV or post
    versions. Per-call MLP output allocation is retained and fully charged.
    """

    def __init__(self, *args, mode, observe_calls=(), **kwargs):
        if mode not in {"pre_serial", "pre_aux"}:
            raise ValueError("score branch requires pre_serial or pre_aux")
        super().__init__(*args, **kwargs)
        start = time.perf_counter_ns()
        self.mode, self.mlp = mode, self.predictor
        # Keep the frozen FixedSingle post implementation unchanged. Its score
        # call consumes this request's pre-produced output instead of rerunning
        # the MLP. Prefill still calls the original module normally.
        self.predictor = self._consume_scores
        self.score_stream = torch.cuda.Stream(device=self.device) if mode == "pre_aux" else self.owner
        self.input_ready = self.score_ready = None
        if mode == "pre_aux":
            self.input_ready, self.score_ready = (torch.cuda.Event() for _ in range(2))
            self.input_ready.record(self.owner)
            self.score_ready.record(self.owner)
            self.score_stream.wait_stream(self.owner)
        self.pending_hidden = self.pending_scores = self.pending_call = None
        self.score_launches = self.score_joins = 0
        self.closed = False
        self._observations = {}
        for call in sorted(set(observe_calls)):
            if 0 < call <= self.pair.capacity:
                events = {name: torch.cuda.Event(enable_timing=True) for name in
                          ("ready", "score_start", "score_done", "main_start", "main_end", "join_done", "post_done")}
                for event in events.values():
                    event.record(self.owner)
                self._observations[call] = dict(events=events, complete=False)
        self.owner.synchronize()  # Setup only: weights/events ready, not a per-step fence.
        self.score_setup_wall_us = (time.perf_counter_ns() - start) / 1000

    def forward_pre_hook(self, module, inputs, kwargs):
        if self.closed:
            raise ValueError("score branch is closed")
        call = self.pair.call + 1
        if call == 0:  # Dense Prefill and original Prefill scoring are unchanged.
            return
        hidden, c, p = kwargs["hidden_states"], self.consumer, self.producer
        if (self.pending_call is not None or c is None or module is not self.module
                or torch.cuda.current_device() != self.device.index
                or torch.cuda.current_stream(self.device) != self.owner or p.closed
                or not 0 < call <= self.pair.capacity or call != self.post_call + 1
                or c.phase != "ready" or c.call != call - 1 or c.published_call != call - 1
                or p.current_call != call - 1 or p.post_call != call - 1
                or hidden.shape != (1, 1, self.input_dim) or hidden.dtype != self.dtype
                or hidden.device != self.device):
            raise ValueError("score pre-hook requires next ready call, same owner and no pending score")
        row = self._observations.get(call)
        start = time.perf_counter_ns() if row is not None else None
        if row is not None:
            row["events"]["ready"].record(self.owner)
        # Mark in flight before submission so exceptions still retain inputs
        # until close() drains both streams.
        self.pending_call, self.pending_hidden = call, hidden
        if self.mode == "pre_aux":
            self.input_ready.record(self.owner)
            self.score_stream.wait_event(self.input_ready)
            hidden.record_stream(self.score_stream)
        with torch.cuda.stream(self.score_stream):
            if row is not None:
                row["events"]["score_start"].record(self.score_stream)
            self.pending_scores = self.mlp(hidden)
            if row is not None:
                row["events"]["score_done"].record(self.score_stream)
            if self.mode == "pre_aux":
                self.score_ready.record(self.score_stream)
        self.score_launches += 1
        if row is not None:
            row["events"]["main_start"].record(self.owner)
            row["pre_hook_host_us"] = (time.perf_counter_ns() - start) / 1000

    def _consume_scores(self, hidden):
        if self.closed:
            raise ValueError("score branch is closed")
        if self.pair.call == 0:
            return self.mlp(hidden)
        if (self.pending_call != self.pair.call or self.pending_hidden is not hidden
                or self.pending_scores is None
                or torch.cuda.current_stream(self.device) != self.owner):
            raise ValueError("post requires its own pending score and identical hidden input")
        row = self._observations.get(self.pair.call)
        start = time.perf_counter_ns() if row is not None else None
        if self.mode == "pre_aux":
            self.owner.wait_event(self.score_ready)  # Device dependency, no Host wait.
            self.pending_scores.record_stream(self.owner)
        if row is not None:
            row["events"]["join_done"].record(self.owner)
            row["join_submit_host_us"] = (time.perf_counter_ns() - start) / 1000
        scores = self.pending_scores
        self.pending_hidden = self.pending_scores = self.pending_call = None
        self.score_joins += 1
        return scores

    def forward_hook(self, module, inputs, kwargs, output):
        row = self._observations.get(self.pair.call)
        start = time.perf_counter_ns() if row is not None else None
        if row is not None:
            row["events"]["main_end"].record(self.owner)
        result = super().forward_hook(module, inputs, kwargs, output)
        if row is not None:
            row["events"]["post_done"].record(self.owner)
            row["post_hook_host_us"] = (time.perf_counter_ns() - start) / 1000
            row["complete"] = True
        return result

    def close(self):
        if self.closed:
            return
        # Also safe after an exception before post joins the score branch.
        self.score_stream.synchronize()
        if self.score_stream != self.owner:
            self.owner.synchronize()
        self.pending_hidden = self.pending_scores = self.pending_call = None
        self.closed = True

    def report(self):
        return dict(super().report(), score_execution=self.mode,
                    score_launches=self.score_launches, score_joins=self.score_joins,
                    pending_score=self.pending_call is not None,
                    score_setup_wall_us=self.score_setup_wall_us, score_branch_closed=self.closed,
                    score_output_allocation="original MLP per-call output, no reusable score slot",
                    functional_counter_scope="Decode only; auxiliary setup records two events and one stream wait",
                    functional_event_records=2 * self.score_launches if self.mode == "pre_aux" else 0,
                    functional_stream_waits=2 * self.score_launches if self.mode == "pre_aux" else 0)

    def finish_diagnostics(self):
        if not self.closed:
            raise ValueError("score diagnostics require request drain")
        rows = []
        for call, row in self._observations.items():
            if call > self.score_joins:
                continue
            if not row["complete"]:
                raise AssertionError("incomplete score diagnostic interval")
            e = row["events"]
            offsets = {name: e["ready"].elapsed_time(event) * 1000 for name, event in e.items()}
            overlap = max(0., min(offsets["score_done"], offsets["main_end"])
                          - max(offsets["score_start"], offsets["main_start"]))
            rows.append(dict(call=call, offsets_us=offsets, interval_overlap_us=overlap,
                score_interval_us=offsets["score_done"] - offsets["score_start"],
                main_interval_us=offsets["main_end"] - offsets["main_start"],
                score_late_at_post_us=max(0., offsets["score_done"] - offsets["main_end"]),
                join_interval_us=offsets["join_done"] - offsets["main_end"],
                ready_to_post_us=offsets["post_done"],
                pre_hook_host_us=row["pre_hook_host_us"], post_hook_host_us=row["post_hook_host_us"],
                join_submit_host_us=row["join_submit_host_us"]))
        return dict(mode=self.mode, rows=rows, diagnostic_events=7 * len(self._observations),
                    scope="Selected instrumented device spans, not pure kernel activity or ordinary latency. "
                          "Overlap of spans does not prove concurrent kernels. Join includes submission gaps; "
                          "first Graph setup can drain the score stream. Functional events remain in ordinary mode.")


class FixedProducerSlots:
    def __init__(self, *, device, initial_tokens, capacity):
        self.owner = torch.cuda.current_stream(device)
        self.initial_tokens, self.capacity = initial_tokens, capacity
        self.qkv = (torch.empty((1, 32, 1, 128), device=device, dtype=torch.bfloat16),
                    torch.empty((1, 8, 1, 128), device=device, dtype=torch.bfloat16),
                    torch.empty((1, 8, 1, 128), device=device, dtype=torch.bfloat16))
        self.value_projection = self.qkv[2].view(1, 1, 1024)
        self.drop = torch.zeros((1, 8, 1), device=device, dtype=torch.bool)
        self.current_call = self.post_call = 0
        self.readers = []
        self.closed = False
        self.payload_bytes = sum(x.numel() * x.element_size() for x in (*self.qkv, self.drop))

    def owner_check(self):
        if self.closed or torch.cuda.current_stream(self.qkv[0].device) != self.owner:
            raise ValueError("producer requires its live owner stream")

    def begin_current(self, call):
        self.owner_check()
        if (call != self.current_call + 1 or self.post_call != call - 1 or call > self.capacity
                or not self.readers or any(r.phase != "ready" or r.call != call - 1 for r in self.readers)):
            raise ValueError("cannot overwrite QKV before preceding readers and post")

    def publish_current(self, call):
        self.current_call = call  # writes enqueued; not a claim of CPU-visible GPU completion

    def drop_output(self, scores):
        self.owner_check()
        if (self.current_call != self.post_call + 1 or scores.shape != self.drop.shape
                or any(r.phase != "await_post" or r.call != self.current_call for r in self.readers)):
            raise ValueError("cannot overwrite DROP before all predecessor consumers")
        return self.drop

    def commit_post(self, call):
        self.owner_check()
        if (call != self.current_call or call != self.post_call + 1
                or any(r.phase != "ready" or r.published_call != call for r in self.readers)):
            raise ValueError("producer post must follow all consumer acknowledgements")
        self.post_call = call

    def close(self):
        # Also used on exceptions: all native and Graph readers must drain before
        # restoring forwards or releasing a source still captured by a Graph.
        self.owner.synchronize()
        self.closed = True
        self.readers.clear()


def project_fixed(module, hidden, position_embeddings, slots, rotate_half):
    """Same operations/dtypes as Qwen3, with only final outputs redirected."""
    shape = (*hidden.shape[:-1], -1, module.head_dim)
    q = module.q_norm(module.q_proj(hidden).view(shape)).transpose(1, 2)
    k = module.k_norm(module.k_proj(hidden).view(shape)).transpose(1, 2)
    torch.ops.aten.linear.out(hidden, module.v_proj.weight, module.v_proj.bias, out=slots.value_projection)
    cos, sin = (x.unsqueeze(1) for x in position_embeddings)
    torch.add(q * cos, rotate_half(q) * sin, out=slots.qkv[0])
    torch.add(k * cos, rotate_half(k) * sin, out=slots.qkv[1])
    return slots.qkv


class Qwen3ProducerAdapter:
    """Instance-scoped Decode adaptation and symmetric source-cost observation.

Dynamic control calls the original forward. Both modes use the same temporary
Cache.update observation boundary so QKV production is not hidden before ready.
No tensor source or decision is registered for any future step.
    """
    def __init__(self, module, pair, *, fixed, validate, sparse_takeover=False, backend_takeover=None):
        from transformers import __version__
        if (__version__ != "5.0.0" or type(module).__name__ != "Qwen3Attention" or module.training
                or module.config._attn_implementation != "sdpa" or module.sliding_window is not None
                or module.q_proj.weight.shape != (4096, 4096) or module.k_proj.weight.shape != (1024, 4096)
                or module.v_proj.bias is not None or module.q_proj.weight.dtype != torch.bfloat16):
            raise ValueError("producer adapter requires the audited Qwen3-8B Transformers 5.0.0 inference profile")
        self.module, self.pair, self.validate = module, pair, validate
        if sparse_takeover and not (fixed and validate):
            raise ValueError("minimal sparse takeover is fixed-producer correctness validation only")
        if backend_takeover is not None and (backend_takeover not in {"full", "sparse"}
                or not fixed or sparse_takeover or pair.paths != (backend_takeover,)):
            raise ValueError("single takeover requires exactly one matching fixed backend")
        self.backend_takeover = backend_takeover
        self.sparse_takeover = sparse_takeover
        self.backend_attention_calls = 0
        self.sparse_attention_calls = self.native_prefill_calls = self.projection_input_exact_checks = 0
        self.native_decode_calls = 0
        self.takeover_output = None
        self.original = module.forward
        self.globals = self.original.__func__.__globals__
        self.had_forward = "forward" in module.__dict__
        self.original_attr = module.__dict__.get("forward")
        self.qkv_exact_checks = 0
        self.call = 0
        self.output_window = False
        start = time.perf_counter_ns()
        self.slots = (FixedProducerSlots(device=module.q_proj.weight.device,
                                        initial_tokens=pair.initial_tokens, capacity=pair.capacity) if fixed else None)
        if self.slots is not None:
            self.slots.owner.synchronize()
        self.setup_wall_us = (time.perf_counter_ns() - start) / 1000
        pair.producer = self.slots

        def wrapped(_module, hidden_states, position_embeddings, attention_mask=None,
                    past_key_values=None, cache_position=None, **kwargs):
            return self.forward(hidden_states, position_embeddings, attention_mask,
                                past_key_values, cache_position, **kwargs)
        module.forward = MethodType(wrapped, module)

    def _begin(self, stage):
        r = self.pair.recorder
        if r is not None:
            r.ready(self.module.layer_idx, self.call, stage + "_input_ready")
            r.begin(self.module.layer_idx, self.call, "qkv_producer" if stage == "qkv" else "native_shadow", stage)

    def _end(self):
        if self.pair.recorder is not None:
            self.pair.recorder.end()

    def native_attention(self, function):
        if getattr(self, "sparse_takeover", False) or getattr(self, "backend_takeover", None):
            if self.call:
                self.native_decode_calls += 1
                raise AssertionError("takeover Decode must not call the native fake-key Attention")
            self.native_prefill_calls += 1
        self._begin("attention")
        result = function()
        self._end()
        self._begin("output_projection")
        self.output_window = True
        return result

    def sparse_attention(self, output):
        return self.backend_attention(output)

    def backend_attention(self, output):
        """Return this call's existing C Graph result to Qwen's output projection.

        Validation reads below are intentional, not an online timing path. The
        Graph output remains borrowed until o_proj reads it on the owner stream;
        the next replay occurs only on the next model call on that same stream.
        """
        path = getattr(self, "backend_takeover", None) or ("sparse" if self.sparse_takeover else None)
        if (path is None or self.call <= 0
                or self.takeover_output is not None
                or output is not self.pair.contexts[path].graph_output
                or self.pair.contexts[path].phase != "await_post"
                or output.shape != (1, 32, 1, 128)
                or output.dtype != self.slots.qkv[0].dtype or output.device != self.slots.qkv[0].device
                or getattr(self.module, "masked_key_indices", None) is not None):
            raise AssertionError("Sparse takeover requires the current unmasked Graph output")
        self.slots.owner_check()
        self.takeover_output = output
        self.backend_attention_calls = getattr(self, "backend_attention_calls", 0) + 1
        if path == "sparse":
            self.sparse_attention_calls += 1
        # Backend [B,Hq,Q,D] -> Transformers [B,Q,Hq,D], preserving GQA head order.
        return output.transpose(1, 2), None

    def forward(self, hidden, positions, mask, cache, cache_position, **kwargs):
        if cache is None or type(cache).__name__ != "DynamicCache":
            raise ValueError("audited producer requires a native DynamicCache")
        self.call = self.pair.call + 1
        decode = self.call > 0
        if decode and hidden.shape != (1, 1, 4096):
            raise ValueError("fixed producer requires one current Decode token")
        original_update = cache.update
        had_update, original_attr = "update" in cache.__dict__, cache.__dict__.get("update")

        def observed_update(*args, **kw):
            self._end()  # QKV including direct outlet production/publication
            self._begin("cache_update")
            result = original_update(*args, **kw)
            self._end()
            return result

        cache.update = observed_update
        self._begin("qkv")
        try:
            if self.slots is None or not decode:
                result = self.original(hidden_states=hidden, position_embeddings=positions, attention_mask=mask,
                                       past_key_values=cache, cache_position=cache_position, **kwargs)
            else:
                s, m = self.slots, self.module
                s.begin_current(self.call)
                q, k, v = project_fixed(m, hidden, positions, s, self.globals["rotate_half"])
                if self.validate:
                    shape = (*hidden.shape[:-1], -1, m.head_dim)
                    rq = m.q_norm(m.q_proj(hidden).view(shape)).transpose(1, 2)
                    rk = m.k_norm(m.k_proj(hidden).view(shape)).transpose(1, 2)
                    rv = m.v_proj(hidden).view(shape).transpose(1, 2)
                    rq, rk = self.globals["apply_rotary_pos_emb"](rq, rk, *positions)
                    if not all(torch.equal(a, b) for a, b in zip((q, k, v), (rq, rk, rv))):
                        raise AssertionError("fixed QKV production differs from original operations")
                    self.qkv_exact_checks += 1
                s.publish_current(self.call)
                k, v = cache.update(k, v, m.layer_idx,
                                    {"sin": positions[1], "cos": positions[0], "cache_position": cache_position})
                attention = self.globals["ALL_ATTENTION_FUNCTIONS"][m.config._attn_implementation]
                output, weights = attention(m, q, k, v, mask, dropout=0.0, scaling=m.scaling,
                                             sliding_window=m.sliding_window, **kwargs)
                output = output.reshape(*hidden.shape[:-1], -1).contiguous()
                takeover = self.sparse_takeover or getattr(self, "backend_takeover", None)
                if takeover:
                    expected = self.takeover_output
                    if expected is None:
                        raise AssertionError("missing current backend output")
                    if self.validate and not torch.equal(output, expected.transpose(1, 2).reshape_as(output)):
                        raise AssertionError("o_proj input differs from the current Sparse Graph output")
                    if self.validate:
                        self.projection_input_exact_checks += 1
                result = m.o_proj(output), weights
                if takeover:
                    if self.validate and not bool(torch.isfinite(result[0]).all()):
                        raise AssertionError("nonfinite selected layer output after Sparse takeover")
                    self.takeover_output = None
            if self.output_window:
                self._end()
                self.output_window = False
            return result
        finally:
            if had_update:
                cache.update = original_attr
            else:
                del cache.update

    def close(self):
        if self.slots is not None:
            self.slots.close()
        else:
            torch.cuda.current_stream(self.module.q_proj.weight.device).synchronize()
        if self.had_forward:
            self.module.forward = self.original_attr
        else:
            del self.module.forward
