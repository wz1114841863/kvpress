"""Actual live GPU handoff/update kernels; synthetic producer and reader stub.

These tests cannot establish a real predictor or FlashAttention result. Current
inputs and decisions are produced during the loop, not registered in advance.
"""

import sys
from types import SimpleNamespace
import weakref

import pytest
import torch

from tests.test_sparse_kv_paged import native_batch_initial_snapshot
from tests.test_sparse_kv_paged_triton import pytestmark
from tests.test_sparse_kv_slot_reuse import unordered_reader
from tools.run_kvzap_incremental_reference import DenseSource
from tools.run_kvzap_software_loop import load_research
from tools.run_kvzap_streaming_comparison import inspect_reuse_state


live = load_research("sparse_kv_live")


def current_reader(query, keys, values, *, cache_seqlens, block_table, **kwargs):
    if block_table is not None:
        return unordered_reader(query, keys, values, cache_seqlens=cache_seqlens,
                                block_table=block_table, **kwargs)
    rank = torch.arange(keys.shape[1], device=query.device)
    mask = rank[None, :] < cache_seqlens[:, None]
    result = query.float()
    for tensor, divisor in ((keys, 8), (values, 16)):
        totals = torch.where(mask[:, :, None], tensor[:, :, 0].float(), 0).sum(1)
        result = result + totals[:, None, None] / divisor
    return result


def initialize(monkeypatch, mode="sparse_stream_eager", capacity=257, fused_supply=False):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=current_reader))
    selected, protected = native_batch_initial_snapshot(640)
    generator = torch.Generator(device="cuda").manual_seed(42)
    source = tuple(torch.randn((1, 8, 640, 128), generator=generator, device="cuda",
                               dtype=torch.bfloat16) / 16 for _ in range(2))
    state = live.SlotReusePagedKV.create(*source, selected, protected, max_append=capacity)
    context = live.LiveKVExecution(state, mode=mode, q_heads=32, scale=128 ** -0.5,
                                  capacity_budget=capacity, fused_supply=fused_supply)
    return context, source, selected


def produce_current(call):
    # The current producer creates strided Q/K/V and the native-shaped DROP on
    # GPU. It neither knows the actual eventual stop nor allocates a future tape.
    query = torch.full((1, 64, 1, 256), call / 256, dtype=torch.bfloat16, device="cuda")[:, ::2, :, ::2]
    heads = torch.arange(8, device="cuda")
    row = heads[:, None].float() / 32 + torch.arange(128, device="cuda")[None, :] / 256 + call / 512
    keys = row.to(torch.bfloat16)[None, :, None, :].expand(1, 8, 3, 128).clone()[:, :, 1:2]
    values = (row / 2).to(torch.bfloat16)[None, :, None, :].expand(1, 8, 3, 128).clone()[:, :, 1:2]
    drop = (heads + call).remainder(3).eq(0).reshape(1, 8, 1)
    return query, keys, values, drop


@pytest.mark.parametrize("mode,actual", [("sparse_stream_eager", 4), ("sparse_stream_graph", 0),
                                        ("sparse_stream_graph", 4), ("sparse_stream_graph", 130)])
def test_current_gpu_producer_post_chain_and_early_stop(monkeypatch, mode, actual):
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        context, source, selected = initialize(monkeypatch, mode)
        pending_address = context.pending_keep_cuda.data_ptr()
        witnesses = []
        with monkeypatch.context() as guard:
            for name in ("cpu", "item", "tolist", "nonzero"):
                original = getattr(torch.Tensor, name)

                def no_readback(tensor, *args, _original=original, **kwargs):
                    if tensor.is_cuda:
                        raise AssertionError("live handoff read back GPU data")
                    return _original(tensor, *args, **kwargs)

                guard.setattr(torch.Tensor, name, no_readback)
            for call in range(1, actual + 1):
                query, keys, values, drop = produce_current(call)
                output = context.execute(call, query, keys, values)
                # Validation witnesses are queued on the owning stream before
                # publication/next overwrite. They never drive the backend.
                witnesses.append((query.clone(), keys.clone(), values.clone(), output.clone()))
                context.publish_post(call, matured_start=640 + call - 129,
                                     matured_drop_mask=drop, score_buffer_length=128)
                assert context.pending_keep_cuda.data_ptr() == pending_address
            context.finish()
        raw = tuple(t.cpu() for t in source)
        for call, (query, keys, values, output) in enumerate(witnesses, 1):
            raw = tuple(torch.cat((old, new.cpu()), dim=2) for old, new in zip(raw, (keys, values)))
            selected = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
            expected = query.cpu().reshape(8, 1, 4, 128).float()
            for tensor, divisor in zip(raw, (8, 16)):
                sums = torch.stack([tensor[0, head][selected[head]].float().sum(0) for head in range(8)])
                expected += sums[:, None, None] / divisor
            torch.testing.assert_close(output.cpu().reshape_as(expected), expected, atol=2e-4, rtol=0)
            if call != actual:
                selected[:, 640 + call - 129] = (torch.arange(8) + call).remainder(3) != 0
        canonical, _, _ = inspect_reuse_state(context.state, selected)
        for tensor, original in zip(canonical, raw):
            expected = torch.cat([original[0, head][selected[head]] for head in range(8)]).unsqueeze(1)
            assert torch.equal(tensor.cpu(), expected)
        assert context.call == actual and context.published_call == actual
        assert context.post_version == actual * 2 + 1 and context.phase == "closed"
        assert int(context.position_cuda.cpu()) == 640 + actual
        assert context.refresh_accounting()["decision_tape_bytes"] == 0
        assert context.refresh_accounting()["registered_future_input_views"] == 0
        for name in ("sources", "source_table", "inputs", "frames", "decision_tape", "decision_rows"):
            assert not hasattr(context, name)
        if actual:
            assert torch.equal(context.pending_keep_cuda.cpu(), (torch.arange(8) + actual).remainder(3) != 0)
            assert torch.equal(context.state.keep_cuda.cpu(),
                               (torch.ones(8, dtype=torch.bool) if actual == 1 else
                                (torch.arange(8) + actual - 1).remainder(3) != 0))


@pytest.mark.parametrize("fused_supply", [False, True])
def test_invalid_publication_and_stream_do_not_advance_state(monkeypatch, fused_supply):
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        context, _, _ = initialize(monkeypatch, capacity=2, fused_supply=fused_supply)
        query, keys, values, drop = produce_current(1)
        with pytest.raises(ValueError, match="post must"):
            context.publish_post(1, matured_start=512, matured_drop_mask=drop, score_buffer_length=128)
        with torch.cuda.stream(torch.cuda.Stream()), pytest.raises(ValueError, match="owning stream"):
            context.execute(1, query, keys, values)
        context.execute(1, query, keys, values)
        before = context.state.keep_cuda.clone()
        with pytest.raises(ValueError, match="predecessor"):
            context.execute(2, query, keys, values)
        with pytest.raises(ValueError, match="boundary"):
            context.publish_post(1, matured_start=513, matured_drop_mask=drop, score_buffer_length=128)
        with pytest.raises(ValueError, match="device bool"):
            context.publish_post(1, matured_start=512, matured_drop_mask=drop.float(), score_buffer_length=128)
        with torch.cuda.stream(torch.cuda.Stream()), pytest.raises(ValueError, match="owning stream"):
            context.publish_post(1, matured_start=512, matured_drop_mask=drop, score_buffer_length=128)
        assert context.phase == "await_post" and context.published_call == 0
        assert torch.equal(before, context.state.keep_cuda)
        context.publish_post(1, matured_start=512, matured_drop_mask=drop, score_buffer_length=128)
        with pytest.raises(ValueError, match="post must"):
            context.publish_post(1, matured_start=512, matured_drop_mask=drop, score_buffer_length=128)
        context.finish()
        with pytest.raises(ValueError, match="predecessor"):
            context.execute(2, query, keys, values)


@pytest.mark.parametrize("execution,actual", [("eager", 4), ("graph", 0), ("graph", 4), ("graph", 130)])
@pytest.mark.parametrize("fused_supply", [False, True])
def test_full_sparse_share_live_inputs_without_future_or_readback(monkeypatch, execution, actual, fused_supply):
    """Same source/stride/staging; Full uses all records, Sparse native KEEP."""
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        sparse, source, sparse_selected = initialize(monkeypatch, "sparse_stream_" + execution, capacity=160,
                                                     fused_supply=fused_supply)
        full_state = DenseSource(*source, max_append=160)
        full = live.LiveFullKVExecution(full_state, mode="full_stream_" + execution,
                                       q_heads=32, scale=128 ** -0.5, capacity_budget=160,
                                       fused_supply=fused_supply)
        contexts = {"full": full, "sparse": sparse}
        witnesses, labels = [], []
        with monkeypatch.context() as guard:
            for name in ("cpu", "item", "tolist", "nonzero"):
                original = getattr(torch.Tensor, name)

                def no_readback(tensor, *args, _original=original, **kwargs):
                    if tensor.is_cuda:
                        raise AssertionError("matched live execution read back GPU data")
                    return _original(tensor, *args, **kwargs)

                guard.setattr(torch.Tensor, name, no_readback)
            for call in range(1, actual + 1):
                query, keys, values, drop = produce_current(call)
                outputs = {}
                for name in (("full", "sparse") if call % 2 else ("sparse", "full")):
                    def measure(label, function, path=name):
                        labels.append((path, label))
                        return function()

                    outputs[name] = contexts[name].execute(call, query, keys, values, measure=measure).clone()
                    if name == "full":
                        full.publish_post(call, measure=measure)
                    else:
                        sparse.publish_post(call, matured_start=640 + call - 129,
                                            matured_drop_mask=drop, score_buffer_length=128, measure=measure)
                witnesses.append((query.clone(), keys.clone(), values.clone(), outputs))
            for context in contexts.values():
                context.finish()
        raw = tuple(t.cpu() for t in source)
        for call, (query, keys, values, outputs) in enumerate(witnesses, 1):
            raw = tuple(torch.cat((old, new.cpu()), dim=2) for old, new in zip(raw, (keys, values)))
            sparse_selected = torch.cat((sparse_selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
            for name, selected in (("full", torch.ones_like(sparse_selected)), ("sparse", sparse_selected)):
                expected = query.cpu().reshape(8, 1, 4, 128).float()
                for tensor, divisor in zip(raw, (8, 16)):
                    sums = torch.stack([tensor[0, h][selected[h]].float().sum(0) for h in range(8)])
                    expected += sums[:, None, None] / divisor
                torch.testing.assert_close(outputs[name].cpu().reshape_as(expected), expected, atol=2e-4, rtol=0)
            if call != actual:
                sparse_selected[:, 640 + call - 129] = (torch.arange(8) + call).remainder(3) != 0
        sparse_packed, _, _ = inspect_reuse_state(sparse.state, sparse_selected)
        for name, packed, selected in (("full", full.state.materialize(), torch.ones_like(sparse_selected)),
                                       ("sparse", sparse_packed, sparse_selected)):
            for tensor, original in zip(packed, raw):
                expected = torch.cat([original[0, h][selected[h]] for h in range(8)]).unsqueeze(1)
                assert torch.equal(tensor.cpu(), expected)
            context = contexts[name]
            account = context.refresh_accounting()
            assert context.phase == "closed" and context.call == actual and context.post_version == 2 * actual + 1
            assert account["decision_tape_bytes"] == account["registered_future_input_views"] == 0
            assert account["current_row_materialization_payload_bytes"] == (0 if fused_supply else actual * 4096)
            assert account["cumulative_input_staging_payload_bytes"] == actual * 12288
            assert labels.count((name, "current_row_adaptation")) == (0 if fused_supply else actual)
            assert labels.count((name, "cpu_post_commit")) == actual
            if fused_supply:
                assert account["fused_supply_kernel_count"] == actual
                assert account["external_input_copy_submissions"] == 0
                assert account["keep_publication_kernel_count"] == 0
                assert labels.count((name, "fused_current_supply")) == actual
                for label in ("input_qkv_staging", "keep_device_handoff", "keep_gpu_publish"):
                    assert (name, label) not in labels
        assert labels.count(("sparse", "keep_gpu_publish")) == (0 if fused_supply else actual)
        assert labels.count(("sparse", "keep_device_borrow")) == (actual if fused_supply else 0)
        assert ("full", "keep_gpu_publish") not in labels
        assert not hasattr(full, "pending_keep_cuda")
        if fused_supply:
            assert not hasattr(sparse, "pending_keep_cuda")
        assert full.state.tokens == 640 + actual


@pytest.mark.parametrize("fused_supply", [False, True])
def test_full_rejects_wrong_stream_unpublished_input_and_sparse_mode(monkeypatch, fused_supply):
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        _, source, _ = initialize(monkeypatch, capacity=2)
        state = DenseSource(*source, max_append=2)
        with pytest.raises(ValueError, match="Full streaming mode"):
            live.LiveFullKVExecution(state, mode="sparse_stream_graph", q_heads=32,
                                     scale=128 ** -0.5, capacity_budget=2)
        context = live.LiveFullKVExecution(state, mode="full_stream_eager", q_heads=32,
                                          scale=128 ** -0.5, capacity_budget=2, fused_supply=fused_supply)
        query, keys, values, _ = produce_current(1)
        with pytest.raises(ValueError, match="post must"):
            context.publish_post(1)
        with torch.cuda.stream(torch.cuda.Stream()), pytest.raises(ValueError, match="owning stream"):
            context.execute(1, query, keys, values)
        context.execute(1, query, keys, values)
        with pytest.raises(ValueError, match="predecessor"):
            context.execute(2, query, keys, values)
        with torch.cuda.stream(torch.cuda.Stream()), pytest.raises(ValueError, match="owning stream"):
            context.publish_post(1)
        context.publish_post(1)
        with pytest.raises(ValueError, match="post must"):
            context.publish_post(1)
        context.finish()
        with pytest.raises(ValueError, match="predecessor"):
            context.execute(2, query, keys, values)


def test_fused_supply_changing_strides_and_borrowed_drop_lifetime(monkeypatch):
    """Only current sources exist; borrowing must not consume the new post early."""
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        sparse, source, _ = initialize(monkeypatch, "sparse_stream_graph", capacity=4, fused_supply=True)
        full = live.LiveFullKVExecution(DenseSource(*source, max_append=4), mode="full_stream_graph",
                                       q_heads=32, scale=128 ** -0.5, capacity_budget=4, fused_supply=True)
        previous_drop = None
        for call in range(1, 5):
            query, keys, values, decision = produce_current(call)
            current = []
            for index, tensor in enumerate((query, keys, values)):
                heads, dim = tensor.shape[1], tensor.shape[3]
                head_step, channel_step = 1 + (call + index) % 3, 1 + (2 * call + index) % 3
                backing = torch.full((1, heads * head_step + 1, call + 1, dim * channel_step + 1),
                                     float("nan"), dtype=tensor.dtype, device=tensor.device)
                view = backing[:, 1:1 + heads * head_step:head_step, 1:2, 1:1 + dim * channel_step:channel_step]
                view.copy_(tensor)
                assert view.storage_offset() > 0
                current.append(view)
            if previous_drop is not None:
                assert previous_drop() is not None
            for context in (full, sparse):
                context.execute(call, *current)
                for slot, original in zip((context.query_slot, context.key_slot, context.value_slot),
                                          (query, keys, values)):
                    assert torch.equal(slot, original)
            if previous_drop is not None:
                assert previous_drop() is None
            consumed = sparse.state.keep_cuda.clone()
            expected = (torch.ones(8, dtype=torch.bool, device="cuda") if call == 1 else
                        (torch.arange(8, device="cuda") + call - 1).remainder(3) != 0)
            assert torch.equal(consumed, expected)
            drop_backing = torch.empty((1, 16, 3), dtype=torch.bool, device="cuda")
            drop = drop_backing[:, 1::2, 1:2]
            drop.copy_(decision)
            sparse.publish_post(call, matured_start=640 + call - 129, matured_drop_mask=drop,
                                score_buffer_length=128)
            full.publish_post(call)
            assert sparse.pending_drop_cuda is drop
            assert torch.equal(sparse.state.keep_cuda, consumed)
            previous_drop = weakref.ref(drop)
            del drop, drop_backing
        sparse.finish()
        full.finish()
        assert previous_drop() is sparse.pending_drop_cuda
        assert sparse.state.appended == full.call == 4
        assert torch.equal(sparse.state.keep_cuda,
                           (torch.arange(8, device="cuda") + 3).remainder(3) != 0)


def test_fused_input_and_drop_alias_rejection_keeps_boundary(monkeypatch):
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        context, _, _ = initialize(monkeypatch, capacity=2, fused_supply=True)
        query, keys, values, drop = produce_current(1)
        for sources in ((context.query_slot, keys, values), (query, context.key_slot, values),
                        (query, keys, context.value_slot)):
            with pytest.raises(ValueError, match="alias"):
                context.execute(1, *sources)
            assert context.call == 0 and context.phase == "ready"
        context.execute(1, query, keys, values)
        consumed = context.state.keep_cuda.clone()
        with pytest.raises(ValueError, match="alias"):
            context.publish_post(1, matured_start=512, matured_drop_mask=context.state.keep_cuda.reshape(1, 8, 1),
                                 score_buffer_length=128)
        assert context.phase == "await_post" and context.published_call == 0
        assert torch.equal(context.state.keep_cuda, consumed)
        context.publish_post(1, matured_start=512, matured_drop_mask=drop, score_buffer_length=128)
        context.finish()


@pytest.mark.parametrize("full", [False, True])
def test_fixed_current_outlets_single_graph_and_drop_reuse(monkeypatch, full):
    producer = load_research("sparse_kv_producer")
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        sparse, source, selected = initialize(monkeypatch, "sparse_stream_graph", capacity=160, fused_supply=True)
        if full:
            context = live.LiveFullKVExecution(DenseSource(*source, 160), mode="full_stream_graph", q_heads=32,
                                               scale=128 ** -0.5, capacity_budget=160, fused_supply=True)
        else:
            context = sparse
        slots = producer.FixedProducerSlots(device=source[0].device, initial_tokens=640, capacity=160)
        context.bind_producer(slots)
        addresses = [t.data_ptr() for t in (*slots.qkv, slots.drop)]
        raw = source
        previous = None
        for call in range(1, 131):
            q, k, v, drop = produce_current(call)
            slots.begin_current(call)
            for target, actual in zip(slots.qkv, (q, k, v)):
                target.copy_(actual)  # synthetic current producer; not the real out adapter
            slots.publish_current(call)
            with pytest.raises(ValueError, match="before all predecessor"):
                slots.drop_output(drop)
            if call > 1:
                # Captured replay must work without entering the Python supply
                # launcher again. This catches "fill still outside Graph".
                with monkeypatch.context() as guard:
                    guard.setattr(context.supply, "fill", lambda *a, **kw: pytest.fail("external supply launch"))
                    output = context.execute_fixed(call)
            else:
                output = context.execute_fixed(call)
            raw = tuple(torch.cat((old, new), dim=2) for old, new in zip(raw, (k, v)))
            selected = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
            if previous is not None and not full:
                selected[:, 640 + call - 130] = ~previous[0, :, 0].cpu()
            mask = torch.ones_like(selected) if full else selected
            expected = q.float().reshape(8, 1, 4, 128)
            for tensor, divisor in zip(raw, (8, 16)):
                sums = torch.stack([tensor[0, h, mask[h].cuda()].float().sum(0) for h in range(8)])
                expected += sums[:, None, None] / divisor
            torch.testing.assert_close(output.reshape_as(expected), expected, atol=2e-4, rtol=0)
            if not full:
                assert torch.equal(context.state.keep_cuda.cpu(),
                                   torch.ones(8, dtype=torch.bool) if previous is None else ~previous[0, :, 0].cpu())
            with pytest.raises(ValueError, match="preceding readers and post"):
                slots.begin_current(call + 1)
            slots.drop_output(drop).copy_(drop)
            if full:
                context.publish_post(call)
            else:
                context.publish_post(call, matured_start=640 + call - 129,
                                     matured_drop_mask=slots.drop, score_buffer_length=128)
            slots.commit_post(call)
            previous = drop
            assert addresses == [t.data_ptr() for t in (*slots.qkv, slots.drop)]
        context.finish()
        assert context.call == 130 and int(context.position_cuda.cpu()) == 770
        account = context.refresh_accounting()
        assert account["graph_replay_count"] == 130 and account["external_supply_submissions"] == 0
        assert account["graph_setup_fill_kernel_count"] == 4
        assert account["graph_setup_input_staging_bytes"] == 4 * 12288
        assert account["graph_setup_keep_copy_bytes"] == (0 if full else 32)
        assert account["decision_tape_bytes"] == account["registered_future_input_views"] == 0
        slots.close()


def test_fixed_projection_matches_original_gpu_operations():
    from torch import nn
    producer = load_research("sparse_kv_producer")
    with torch.inference_mode():
        torch.manual_seed(13)
        # Actual GPU GEMMs and BF16 out operators, no model/predictor claim.
        model = SimpleNamespace(head_dim=128,
            q_proj=nn.Linear(4096, 4096, bias=False, device="cuda", dtype=torch.bfloat16),
            k_proj=nn.Linear(4096, 1024, bias=False, device="cuda", dtype=torch.bfloat16),
            v_proj=nn.Linear(4096, 1024, bias=False, device="cuda", dtype=torch.bfloat16),
            q_norm=nn.RMSNorm(128, device="cuda", dtype=torch.bfloat16),
            k_norm=nn.RMSNorm(128, device="cuda", dtype=torch.bfloat16))
        slots = producer.FixedProducerSlots(device="cuda", initial_tokens=192, capacity=5)
        rotate = lambda x: torch.cat((-x[..., 64:], x[..., :64]), dim=-1)
        pointers = [x.data_ptr() for x in slots.qkv]
        for _ in range(4):
            hidden = torch.randn(1, 1, 4096, device="cuda", dtype=torch.bfloat16)
            positions = tuple(torch.randn(1, 1, 128, device="cuda", dtype=torch.bfloat16) for _ in range(2))
            q = model.q_norm(model.q_proj(hidden).view(1, 1, 32, 128)).transpose(1, 2)
            k = model.k_norm(model.k_proj(hidden).view(1, 1, 8, 128)).transpose(1, 2)
            v = model.v_proj(hidden).view(1, 1, 8, 128).transpose(1, 2)
            cos, sin = [x.unsqueeze(1) for x in positions]
            expected = (q * cos + rotate(q) * sin, k * cos + rotate(k) * sin, v)
            actual = producer.project_fixed(model, hidden, positions, slots, rotate)
            assert all(torch.equal(a, b) for a, b in zip(expected, actual))
            assert pointers == [x.data_ptr() for x in actual]
        slots.close()
