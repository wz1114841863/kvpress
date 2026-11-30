"""Synthetic Graph lifecycle tests with real Triton updates and a GPU reader.

The reader is deliberately capture-safe and reads live device lengths/KV on
every replay. It is not FlashAttention, a model trace, or performance evidence.
"""

import gc
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import weakref

import pytest
import torch

from tests.test_sparse_kv_paged_triton import assert_bytes, pytestmark
from tests.test_sparse_kv_resident import prepared
from tools.run_kvzap_incremental_reference import DenseSource, _check_positions


spec = importlib.util.spec_from_file_location(
    "sparse_kv_graph_tested", Path(__file__).resolve().parents[1] / "kvpress/research/sparse_kv_graph.py")
graph = importlib.util.module_from_spec(spec)
spec.loader.exec_module(graph)

MODES = ("full_slot_eager", "full_slot_graph", "sparse_slot_eager", "sparse_slot_graph")


def live_reader(query, keys, values, *, cache_seqlens, block_table, **kwargs):
    """No Python mutation or host readback is used to observe graph replays."""
    lengths = cache_seqlens.to(torch.int64)
    if block_table is None:
        rows = torch.arange(lengths.numel(), device=query.device) * keys.shape[1] + lengths - 1
    else:
        page = block_table.gather(1, ((lengths - 1) // 256).unsqueeze(1)).squeeze(1)
        rows = page.to(torch.int64) * 256 + (lengths - 1) % 256
    last_k = keys.view(-1, query.shape[-1]).index_select(0, rows)
    last_v = values.view(-1, query.shape[-1]).index_select(0, rows)
    return (query.float() + last_k[:, None, None].float() / 8
            + last_v[:, None, None].float() / 16 + lengths[:, None, None, None].float() / 1024)


def context_inputs(mode, steps):
    state, source, layer = prepared(steps)
    for call, row in enumerate(layer["steps"], 1):
        # Different addresses and contents expose a stale capture input.
        row["query"] = torch.full_like(row["query"], call / 128)
    if mode.startswith("full"):
        state = DenseSource(layer["initial"]["keys"], layer["initial"]["values"], steps)
    return state, source, layer


def mutable_tensors(state):
    names = ("keys", "values", "lengths_cuda", "position_pool", "cold_counts_cuda", "tail_counts_cuda",
             "_last_promoted_cuda")
    return tuple(getattr(state, name) for name in names if hasattr(state, name))


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("steps", (130, 513))
def test_fixed_inputs_keep_dynamic_position_and_reader_order(mode, steps, monkeypatch):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    stream = torch.cuda.Stream()
    with torch.cuda.stream(stream), torch.inference_mode():
        state, source, layer = context_inputs(mode, steps)
        initial = [x.cpu().clone() for x in mutable_tensors(state)]
        cold = [] if mode.startswith("full") else [
            (start, count, state.keys[start:start + count].clone(), state.values[start:start + count].clone())
            for start, count in zip(state.page_starts, state.cold_pages)]
        context = graph.GraphKVExecution(state, layer, mode)
        # Warmup and capture are mutations; all live state must be restored.
        for actual, saved in zip(mutable_tensors(state), initial):
            assert_bytes(actual, saved)
        assert int(context.position_cuda.cpu()) == 640
        assert context.call == 0 and context.post_version == 1
        outputs = []
        with monkeypatch.context() as guard:
            for name in ("cpu", "item", "tolist", "nonzero"):
                original = getattr(torch.Tensor, name)

                def no_readback(tensor, *args, _original=original, **kwargs):
                    if tensor.is_cuda:
                        raise AssertionError("Graph execution must not read back device state")
                    return _original(tensor, *args, **kwargs)

                guard.setattr(torch.Tensor, name, no_readback)
            for call, row in enumerate(layer["steps"], 1):
                output = context.execute(call, 2 * call - 1)
                # A real asynchronous reader consumes the reused output before
                # the next replay. There is no per-step fence or inspection.
                outputs.append(output.clone())
                context.commit_post(call, row["post_version"])
        stream.synchronize()
        for call, (actual, row) in enumerate(zip(outputs, layer["steps"]), 1):
            lengths = (torch.full((8,), 640 + call) if mode.startswith("full")
                       else row["selected_cpu"].sum(1))
            expected = (row["query"].cpu()[0, :, 0].reshape(8, 1, 4, 128).float()
                        + source[0][0, :, 639 + call, None, None].float() / 8
                        + source[1][0, :, 639 + call, None, None].float() / 16
                        + lengths[:, None, None, None].float() / 1024)
            torch.testing.assert_close(actual.cpu().reshape_as(expected), expected, rtol=0, atol=1e-6)
        selected = layer["steps"][-1]["selected_cpu"]
        if mode.startswith("full"):
            selected = torch.ones_like(selected)
        for actual, raw in zip(state.materialize(), source):
            expected = torch.cat([raw[0, h, selected[h]] for h in range(8)]).unsqueeze(1)
            assert torch.equal(actual.cpu(), expected)
        if not mode.startswith("full"):
            _check_positions(state.positions, selected)
            for start, count, old_k, old_v in cold:
                assert torch.equal(state.keys[start:start + count], old_k)
                assert torch.equal(state.values[start:start + count], old_v)
        assert context.call == steps and context.post_version == 2 * steps + 1
        assert int(context.position_cuda.cpu()) == 640 + steps
        with pytest.raises(ValueError):
            context.execute(steps + 1, 2 * steps + 1)


@pytest.mark.parametrize("mode", ("full_slot_graph", "sparse_slot_graph"))
@pytest.mark.parametrize("fault", ("call", "predecessor", "stream", "missing_post", "post_version"))
def test_graph_rejects_bad_handoff_before_mutation(mode, fault, monkeypatch):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    state, _, layer = context_inputs(mode, 4)
    context = graph.GraphKVExecution(state, layer, mode)
    if fault in ("missing_post", "post_version"):
        context.execute(1, 1)
    tensors = (*mutable_tensors(state), context.position_cuda)
    before = [x.cpu().clone() for x in tensors]
    stream = torch.cuda.Stream() if fault == "stream" else torch.cuda.current_stream()
    with torch.cuda.stream(stream), pytest.raises(ValueError):
        if fault == "post_version":
            context.commit_post(1, 5)
        else:
            context.execute(2 if fault in ("call", "missing_post") else 1,
                            3 if fault == "predecessor" else 1)
    for actual, saved in zip(tensors, before):
        assert_bytes(actual.flatten(), saved.flatten())


@pytest.mark.parametrize("mode", ("full_slot_graph", "sparse_slot_graph"))
def test_graph_context_release_does_not_retain_private_allocations(mode, monkeypatch):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    state, _, layer = context_inputs(mode, 4)
    gc.collect()
    torch.cuda.synchronize()
    before = torch.cuda.memory_allocated()
    context = graph.GraphKVExecution(state, layer, mode)
    output = context.execute(1, 1)
    context.commit_post(1, 3)
    torch.cuda.synchronize()
    reference = weakref.ref(context)
    del output, context
    gc.collect()
    torch.cuda.synchronize()
    assert reference() is None
    assert torch.cuda.memory_allocated() == before
