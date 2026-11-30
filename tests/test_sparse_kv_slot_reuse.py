"""C candidate: actual Triton updates and Graph, no FA performance claims."""
import gc
import sys
from types import SimpleNamespace
import weakref

import pytest
import torch

from tests.test_sparse_kv_paged_triton import pytestmark, assert_bytes
from tests.test_sparse_kv_resident import prepared
from tools import run_kvzap_streaming_comparison as comparison


def unordered_reader(query, keys, values, *, cache_seqlens, block_table, **kwargs):
    """Capture-safe reader over all valid rows; does not assume newest is last."""
    rank = torch.arange(block_table.shape[1] * 256, device=query.device)
    pages = block_table[:, rank // 256].to(torch.int64)
    rows = pages * 256 + rank % 256
    mask = rank[None, :] < cache_seqlens[:, None]
    result = query.float()
    for pool, divisor in ((keys, 8), (values, 16)):
        data = pool.view(-1, 128)[rows]
        total = torch.where(mask[:, :, None], data.float(), 0).sum(1)
        result = result + total[:, None, None] / divisor
    return result


def initialize(monkeypatch, steps, mode="sparse_stream_graph"):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=unordered_reader))
    monkeypatch.setattr(comparison, "PATHS", ("full_stream_graph", comparison.GPU_KEEP_PATH, comparison.REUSE_PATH))
    comparison.load_runtimes()
    unused, source, layer = prepared(steps)
    del unused
    initial = layer["initial"]
    state = comparison._reuse.SlotReusePagedKV.create(initial["keys"], initial["values"],
        initial["selected"], initial["protected"], max_append=steps)
    context = comparison._reuse.SlotReuseExecution(state, mode=mode, q_heads=32,
        scale=128 ** -0.5, capacity_budget=steps)
    return context, state, source, layer


@pytest.mark.parametrize("mode,actual", [("sparse_stream_eager", 4), ("sparse_stream_graph", 0),
                                        ("sparse_stream_graph", 4), ("sparse_stream_graph", 130),
                                        ("sparse_stream_graph", 257)])
def test_reuse_lifecycle_unordered_reader_and_no_readback(mode, actual, monkeypatch):
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        context, state, source, layer = initialize(monkeypatch, 257, mode)
        gpu_keep = comparison.prepare_gpu_keep_rows(layer, state.keys.device)
        outputs = []
        with monkeypatch.context() as guard:
            for name in ("cpu", "item", "tolist", "nonzero"):
                original = getattr(torch.Tensor, name)

                def no_readback(tensor, *args, _original=original, **kwargs):
                    if tensor.is_cuda:
                        raise AssertionError("candidate execution read back GPU state")
                    return _original(tensor, *args, **kwargs)

                guard.setattr(torch.Tensor, name, no_readback)
            for call, step in enumerate(layer["steps"][:actual], 1):
                output = context.execute(call, 2 * call - 1, step["query"], step["new_keys"], step["new_values"],
                    keep_cuda=None if call == 1 else gpu_keep[call - 1],
                    mature_position=None if call == 1 else 640 + call - 130)
                outputs.append(output.clone())  # Old asynchronous reader before next overwrite.
                context.commit_post(call, step["post_version"])
            context.finish()
        for call, output in enumerate(outputs, 1):
            mask = layer["steps"][call - 1]["selected_cpu"]
            expected = torch.zeros(8, 1, 4, 128)
            for raw, divisor in zip(source, (8, 16)):
                totals = torch.stack([raw[0, h, :mask.shape[1]][mask[h]].float().sum(0) for h in range(8)])
                expected += totals[:, None, None] / divisor
            torch.testing.assert_close(output.cpu().reshape_as(expected), expected, atol=1e-5, rtol=0)
        selected = layer["steps"][actual - 1]["selected_cpu"] if actual else layer["initial"]["selected"]
        packed, _, _ = comparison.inspect_reuse_state(state, selected)
        for output, raw in zip(packed, source):
            expected = torch.cat([raw[0, h, :selected.shape[1]][selected[h]] for h in range(8)]).unsqueeze(1)
            assert torch.equal(output.cpu(), expected)
        assert int(context.position_cuda.cpu()) == 640 + actual
        assert context.post_version == actual * 2 + 1
        assert state.accounting()["total_logical_kv_write_bytes"]["tail_shift"] == 0
        if actual:
            assert context.snapshot_bytes > 0 if context.use_graph else context.snapshot_bytes == 0


def test_write_only_changes_new_slot_and_publish_follows_data(monkeypatch):
    context, state, source, layer = initialize(monkeypatch, 130, "sparse_stream_eager")
    previous = state.positions
    for call, step in enumerate(layer["steps"], 1):
        keep = (torch.ones(8, dtype=torch.bool) if call == 1 else
                layer["steps"][call - 2]["post_selected_cpu"][:, 640 + call - 130])
        state.keep_cuda.copy_(keep)
        before = tuple(x.cpu().clone() for x in (state.keys, state.values, state.position_pool))
        lengths = state.lengths_cuda.cpu().clone()
        recent = state.recent_slots_cuda.cpu()
        ring = (128 + call - 1) % 129
        state._kernels.write(state, step["new_keys"], step["new_values"], context.position_cuda)
        assert torch.equal(state.lengths_cuda.cpu(), lengths)
        assert int(context.position_cuda.cpu()) == 639 + call
        for head, start in enumerate(state.page_starts):
            rank = int(lengths[head]) if keep[head] else int(recent[head, ring])
            row = start * 256 + rank
            for expected, raw in zip(before[:2], source):
                expected.view(-1, 128)[row] = raw[0, head, 639 + call]
            before[2][row] = 639 + call
        for actual, expected in zip((state.keys, state.values, state.position_pool), before):
            assert_bytes(actual, expected)
        state._kernels.publish(state, context.position_cuda)
        state.appended += 1
        state.total_tokens += 1
        _, _, previous = comparison.inspect_reuse_state(state, step["selected_cpu"], previous)


def test_measured_runner_accounting_release_and_invalid_predecessor(monkeypatch):
    context, state, source, layer = initialize(monkeypatch, 4)
    step = layer["steps"][0]
    before = state.position_pool.cpu().clone()
    with pytest.raises(ValueError):
        context.execute(1, 3, step["query"], step["new_keys"], step["new_values"])
    assert_bytes(state.position_pool, before)
    del context, state, source
    gc.collect()
    torch.cuda.synchronize()
    baseline = torch.cuda.memory_allocated()
    stages = comparison.recorder()
    result = comparison.run_sequence(layer, comparison.REUSE_PATH, 4, {"paged": comparison._reuse._paged}, measure=stages)
    runtime, ctx = result["runtime"], result["runtime"]["resident"]
    stats = comparison.frozen.account(runtime)
    assert stats["last_committed_post_version"] == 9
    assert stats["cumulative_logical_kv_write_bytes"]["new_kv_write"] == 4 * 8 * 128 * 4
    assert stats["decision_device_handoff_payload_bytes"] == 32
    assert result["feeder"]["initial_full_decision_tape_bytes"] == 32
    assert ctx.phase == "closed"
    ref = weakref.ref(ctx)
    del result, runtime, ctx
    gc.collect()
    torch.cuda.synchronize()
    assert ref() is None
    assert torch.cuda.memory_allocated() == baseline
