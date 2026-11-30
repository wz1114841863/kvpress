"""A correctness: real producer/update kernels and Graph; reader is a stub.

Checks changing/strided Q, exact KV, predecessor KEEP, asynchronous old readers,
early stop with larger capacity, rejection before mutation, and source lifetime.
Actual FlashAttention and timing use the saved-input comparison entry separately.
"""
import gc
import sys
from types import SimpleNamespace
import weakref

import pytest
import torch

from tests.test_sparse_kv_paged_triton import pytestmark, assert_bytes
from tests.test_sparse_kv_resident import prepared
from tests.test_sparse_kv_slot_reuse import unordered_reader
from tools import run_kvzap_streaming_comparison as comparison


def reader(query, keys, values, *, cache_seqlens, block_table, **kwargs):
    if block_table is not None:
        return unordered_reader(query, keys, values, cache_seqlens=cache_seqlens,
                                block_table=block_table, **kwargs)
    rank = torch.arange(keys.shape[1], device=query.device)
    mask = rank[None, :] < cache_seqlens[:, None]
    result = query.float()
    for pool, divisor in ((keys, 8), (values, 16)):
        total = torch.where(mask[:, :, None, None], pool.float(), 0).sum(1)
        result = result + total[:, None] / divisor
    return result


def make_context(monkeypatch, full, capacity=130):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=reader))
    monkeypatch.setattr(comparison, "PATHS", ("full_stream_graph", comparison.REUSE_PATH,
                                             *comparison.REGISTERED_PATHS))
    comparison.load_runtimes()
    unused, source, layer = prepared(capacity)
    del unused
    for call, row in enumerate(layer["steps"], 1):
        # Both head and channel strides differ from contiguous storage. Values
        # change per step, exposing capture accidentally reusing the first Q.
        row["query"] = torch.full((1, 64, 1, 256), call / 128,
                                  dtype=torch.bfloat16, device="cuda")[:, ::2, :, ::2]
    initial = layer["initial"]
    state = (comparison.base.DenseSource(initial["keys"], initial["values"], capacity) if full else
             comparison._reuse.SlotReusePagedKV.create(initial["keys"], initial["values"],
                 initial["selected"], initial["protected"], max_append=capacity))
    cls = (comparison._registered.RegisteredFullExecution if full else
           comparison._registered.RegisteredSparseExecution)
    tape = None if full else comparison.prepare_gpu_keep_rows(layer, "cuda", return_tape=True)
    context = cls(state, mode="full_stream_graph" if full else "sparse_stream_graph", q_heads=32,
        scale=128 ** -0.5, capacity_budget=capacity, sources=[
            (row["query"], row["new_keys"], row["new_values"]) for row in layer["steps"]], keep_tape=tape)
    return context, source, layer


@pytest.mark.parametrize("full,actual", [(True, 0), (False, 0), (True, 4), (False, 4),
                                       (True, 130), (False, 130)])
def test_registered_producer_lifecycle_and_no_host_input_operations(monkeypatch, full, actual):
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        context, source, layer = make_context(monkeypatch, full, 257)
        outputs = []
        with monkeypatch.context() as guard:
            for name in ("cpu", "item", "tolist", "nonzero"):
                original = getattr(torch.Tensor, name)

                def no_readback(tensor, *args, _original=original, **kwargs):
                    if tensor.is_cuda:
                        raise AssertionError("GPU readback in registered replay")
                    return _original(tensor, *args, **kwargs)

                guard.setattr(torch.Tensor, name, no_readback)
            # Registration has happened; the hot path must not inspect/record
            # source metadata again. Capture legitimately restores its state.
            guard.setattr(context, "_validate_views", lambda *a: pytest.fail("revalidated source"))
            guard.setattr(torch.Tensor, "record_stream", lambda *a: pytest.fail("recorded source again"))
            for call, step in enumerate(layer["steps"][:actual], 1):
                output = context.execute(call, 2 * call - 1)
                outputs.append(output.clone())  # Queue the old reader before slot reuse.
                context.commit_post(call, step["post_version"])
            context.finish()
        for call, output in enumerate(outputs, 1):
            selected = layer["steps"][call - 1]["selected_cpu"]
            if full:
                selected = torch.ones_like(selected)
            expected = torch.full((8, 1, 4, 128), call / 128)
            for raw, divisor in zip(source, (8, 16)):
                totals = torch.stack([raw[0, h, :selected.shape[1]][selected[h]].float().sum(0)
                                      for h in range(8)])
                expected += totals[:, None, None] / divisor
            torch.testing.assert_close(output.cpu().reshape_as(expected), expected, atol=1e-5, rtol=0)
        selected = layer["steps"][actual - 1]["selected_cpu"] if actual else layer["initial"]["selected"]
        if full:
            selected = torch.ones_like(selected)
            packed = context.state.materialize()
        else:
            packed, _, _ = comparison.inspect_reuse_state(context.state, selected)
        for values, raw in zip(packed, source):
            expected = torch.cat([raw[0, h, :selected.shape[1]][selected[h]] for h in range(8)]).unsqueeze(1)
            assert torch.equal(values.cpu(), expected)
        assert int(context.position_cuda.cpu()) == 640 + actual
        assert context.post_version == 2 * actual + 1
        if actual:
            assert torch.equal(context.query_slot, layer["steps"][actual - 1]["query"])
            if not full:
                expected_keep = layer["steps"][actual - 2]["post_selected_cpu"][:, 640 + actual - 130]
                assert torch.equal(context.state.keep_cuda.cpu(), expected_keep)


@pytest.mark.parametrize("full", [True, False])
def test_registered_ownership_errors_and_measured_runner(monkeypatch, full):
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        context, source, layer = make_context(monkeypatch, full, 4)
        initial_position = context.position_cuda.cpu().clone()
        for call, post in ((2, 1), (1, 3), (5, 1)):
            with pytest.raises(ValueError):
                context.execute(call, post)
        with torch.cuda.stream(torch.cuda.Stream()), pytest.raises(ValueError, match="owning"):
            context.execute(1, 1)
        assert_bytes(context.position_cuda.reshape(-1), initial_position.reshape(-1))
        refs = [weakref.ref(tensor) for tensor in context.sources[0]]
        del layer, source
        gc.collect()
        assert all(ref() is not None for ref in refs)
        context.execute(1, 1)
        with pytest.raises(ValueError):
            context.execute(2, 3)  # Missing post.
        context.commit_post(1, 3)
        context.finish()
        del context
        gc.collect()
        assert all(ref() is None for ref in refs)

        unused, source, layer = make_context(monkeypatch, full, 4)
        del unused, source
        gc.collect()
        torch.cuda.synchronize()
        baseline = torch.cuda.memory_allocated()
        path = comparison.REGISTERED_FULL if full else comparison.REGISTERED_SPARSE
        stages = []

        def record(label, function):
            stages.append(label)
            return function()

        result = comparison.run_sequence(layer, path, 4, {}, measure=record)
        stats = comparison.frozen.account(result["runtime"])
        assert stats["last_committed_post_version"] == 9
        assert stats["producer_fill_kernel_count"] == 4
        assert stats["external_input_copy_submissions"] == 0
        assert stats["replay_source_pointer_table_bytes"] == 4 * 5 * 8
        assert stages.count("cpu_source_registration") == stages.count("source_table_h2d") == 1
        assert stages.count("graph_replay") == 4
        assert not {"input_qkv_staging", "keep_device_handoff", "feeder_device_row"}.intersection(stages)
        if not full:
            assert result["feeder"]["initial_full_decision_tape_bytes"] == 32
        del result
        gc.collect()
        torch.cuda.synchronize()
        assert torch.cuda.memory_allocated() == baseline
