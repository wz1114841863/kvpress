"""Bounded streaming lifecycle checks with real updates and a GPU reader.

These tests do not run a model or measure latency. The capture-safe reader is
the existing functional substitute; real FlashAttention is checked separately.
"""

import gc
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import weakref

import pytest
import torch

from tests.test_sparse_kv_graph import context_inputs, live_reader, mutable_tensors
from tests.test_sparse_kv_paged_triton import assert_bytes, pytestmark
from tools.run_kvzap_incremental_reference import _check_positions


spec = importlib.util.spec_from_file_location(
    "sparse_kv_streaming_tested",
    Path(__file__).resolve().parents[1] / "kvpress/research/sparse_kv_streaming.py")
streaming = importlib.util.module_from_spec(spec)
spec.loader.exec_module(streaming)

GRAPH_MODES = ("full_stream_graph", "sparse_stream_graph")


def make_context(mode, capacity):
    state, source, layer = context_inputs(mode, capacity)
    context = streaming.StreamingKVExecution(
        state, mode=mode, q_heads=32, scale=128 ** -0.5,
        capacity_budget=capacity, initial_post_version=1)
    return context, state, source, layer


def current_arguments(mode, row, call):
    args = (call, 2 * call - 1, row["query"], row["new_keys"], row["new_values"])
    if mode.startswith("full") or call == 1:
        return args, {}
    mature = 640 + call - 130
    return args, {"keep_cuda": row["selected_cpu"][:, mature].contiguous().cuda(),
                  "mature_position": mature}


@pytest.mark.parametrize("mode", GRAPH_MODES)
@pytest.mark.parametrize("actual_steps", (0, 4, 130))
def test_unknown_stop_length_with_fixed_capacity(mode, actual_steps, monkeypatch):
    """The runtime receives no trajectory, and each current input arrives later."""
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    owner = torch.cuda.Stream()
    with torch.cuda.stream(owner), torch.inference_mode():
        context, state, source, layer = make_context(mode, 130)
        initial = [x.cpu().clone() for x in mutable_tensors(state)]
        initial_cold = () if context.full else state.cold_pages
        cold = [] if context.full else [
            (start, count, state.keys[start:start + count].clone(), state.values[start:start + count].clone())
            for start, count in zip(state.page_starts, initial_cold)]
        assert context.graph is None
        assert context.call == 0
        for name in ("inputs", "frames", "decision_tape", "decision_rows"):
            assert not hasattr(context, name)

        restored = []
        build = context._build_graph

        def observe_restore(*args, **kwargs):
            build(*args, **kwargs)
            # GPU-only witness, before the actual U1 changes the restored state.
            restored.extend(x.clone() for x in (*mutable_tensors(state), context.position_cuda))

        monkeypatch.setattr(context, "_build_graph", observe_restore)
        outputs = []
        with monkeypatch.context() as guard:
            for name in ("cpu", "item", "tolist", "nonzero"):
                original = getattr(torch.Tensor, name)

                def no_readback(tensor, *args, _original=original, **kwargs):
                    if tensor.is_cuda:
                        raise AssertionError("streaming execution must not inspect device state")
                    return _original(tensor, *args, **kwargs)

                guard.setattr(torch.Tensor, name, no_readback)
            for call, row in enumerate(layer["steps"][:actual_steps], 1):
                args, kwargs = current_arguments(mode, row, call)
                output = context.execute(*args, **kwargs)
                # Consume the reused output on its owner stream before U(t+1).
                outputs.append(output.clone())
                context.commit_post(call, row["post_version"])
        context.finish()
        assert context.phase == "closed"
        assert context.call == actual_steps
        assert context.post_version == 2 * actual_steps + 1
        assert int(context.position_cuda.cpu()) == 640 + actual_steps
        if actual_steps:
            assert context.graph is not None
            for actual, before in zip(restored[:-1], initial):
                assert_bytes(actual, before)
            assert int(restored[-1].cpu()) == 640
        else:
            assert context.graph is None and not restored
            for actual, before in zip(mutable_tensors(state), initial):
                assert_bytes(actual, before)

        for call, (actual, row) in enumerate(zip(outputs, layer["steps"]), 1):
            lengths = torch.full((8,), 640 + call) if context.full else row["selected_cpu"].sum(1)
            expected = (row["query"].cpu()[0, :, 0].reshape(8, 1, 4, 128).float()
                        + source[0][0, :, 639 + call, None, None].float() / 8
                        + source[1][0, :, 639 + call, None, None].float() / 16
                        + lengths[:, None, None, None].float() / 1024)
            torch.testing.assert_close(actual.cpu().reshape_as(expected), expected, rtol=0, atol=1e-6)
        selected = (layer["steps"][actual_steps - 1]["selected_cpu"] if actual_steps
                    else layer["initial"]["selected"])
        if context.full:
            selected = torch.ones_like(selected)
        for actual, raw in zip(state.materialize(), source):
            expected = torch.cat([raw[0, h].index_select(0, torch.where(selected[h])[0])
                                  for h in range(8)]).unsqueeze(1)
            assert torch.equal(actual.cpu(), expected)
        if not context.full:
            _check_positions(state.positions, selected)
            for start, count, keys, values in cold:
                assert torch.equal(state.keys[start:start + count], keys)
                assert torch.equal(state.values[start:start + count], values)
            if actual_steps == 130:
                assert any(now > before for now, before in zip(state.cold_pages, initial_cold))
                # Newborn position 640 has reached its actual native consumer boundary.
                assert torch.equal(selected[:, 640], layer["steps"][128]["post_selected_cpu"][:, 640])

        before = [x.cpu().clone() for x in (*mutable_tensors(state), context.position_cuda)]
        args, kwargs = current_arguments(mode, layer["steps"][0], 1)
        with pytest.raises(ValueError):
            context.execute(*args, **kwargs)
        with pytest.raises(ValueError):
            context.commit_post(actual_steps, 2 * actual_steps + 3)
        for actual, saved in zip((*mutable_tensors(state), context.position_cuda), before):
            assert_bytes(actual.flatten(), saved.flatten())


@pytest.mark.parametrize("mode", ("full_stream_eager", "sparse_stream_eager"))
def test_streaming_eager_uses_same_current_input_contract(mode, monkeypatch):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    context, state, source, layer = make_context(mode, 4)
    for call, row in enumerate(layer["steps"][:2], 1):
        args, kwargs = current_arguments(mode, row, call)
        context.execute(*args, **kwargs)
        context.commit_post(call, row["post_version"])
    context.finish()
    assert context.graph is None
    selected = layer["steps"][1]["selected_cpu"]
    if context.full:
        selected = torch.ones_like(selected)
    for actual, raw in zip(state.materialize(), source):
        expected = torch.cat([raw[0, h].index_select(0, torch.where(selected[h])[0])
                              for h in range(8)]).unsqueeze(1)
        assert torch.equal(actual.cpu(), expected)


@pytest.mark.parametrize("fault", (
    "call", "predecessor", "maturity", "keep_dtype", "keep_missing", "stream",
    "missing_post", "finish_before_post", "post_version", "query_shape", "source_alias", "slot_alias", "capacity"))
def test_bad_current_handoff_rejected_before_mutation(fault, monkeypatch):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    context, state, _, layer = make_context("sparse_stream_graph", 2)
    row = layer["steps"][0]
    args, kwargs = current_arguments(context.mode, row, 1)
    context.execute(*args, **kwargs)
    if fault not in {"missing_post", "finish_before_post"}:
        context.commit_post(1, row["post_version"])
    row = layer["steps"][1]
    args, kwargs = current_arguments(context.mode, row, 2)
    args = list(args)
    if fault == "call":
        args[0] = 1
    elif fault == "predecessor":
        args[1] = 1
    elif fault == "maturity":
        kwargs["mature_position"] += 1
    elif fault == "keep_dtype":
        kwargs["keep_cuda"] = kwargs["keep_cuda"].to(torch.int32)
    elif fault == "keep_missing":
        kwargs["keep_cuda"] = None
    elif fault == "query_shape":
        args[2] = row["query"][:, :28]
    elif fault == "source_alias":
        args[3] = state.keys.view(-1, 128)[:8].view(1, 8, 1, 128)
    elif fault == "slot_alias":
        args[3] = context.key_slot
    elif fault == "capacity":
        context.execute(*args, **kwargs)
        context.commit_post(2, row["post_version"])
        args[0], args[1] = 3, 5
        kwargs["mature_position"] += 1
    tensors = (*mutable_tensors(state), context.position_cuda,
               context.query_slot, context.key_slot, context.value_slot, state.keep_cuda)
    before = [x.cpu().clone() for x in tensors]
    previous = context.call, context.post_version, context.phase
    owner = torch.cuda.Stream() if fault == "stream" else torch.cuda.current_stream()
    with torch.cuda.stream(owner), pytest.raises(ValueError):
        if fault == "post_version":
            context.commit_post(1, 7)
        elif fault == "finish_before_post":
            context.finish()
        else:
            context.execute(*args, **kwargs)
    assert (context.call, context.post_version, context.phase) == previous
    for actual, saved in zip(tensors, before):
        assert_bytes(actual.flatten(), saved.flatten())


@pytest.mark.parametrize("mode", GRAPH_MODES)
def test_current_sources_not_retained_and_private_storage_released(mode, monkeypatch):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    # The driver may own a trace, but the context must borrow only the current step.
    state, _, layer = context_inputs(mode, 4)
    gc.collect()
    torch.cuda.synchronize()
    baseline = torch.cuda.memory_allocated()
    context = streaming.StreamingKVExecution(
        state, mode=mode, q_heads=32, scale=128 ** -0.5, capacity_budget=4)
    for call, row in enumerate(layer["steps"][:2], 1):
        query, keys, values = (row[name].clone() for name in ("query", "new_keys", "new_values"))
        keep = None if context.full or call == 1 else row["selected_cpu"][:, 512].contiguous().cuda()
        references = [weakref.ref(x) for x in (query, keys, values)]
        if keep is not None:
            references.append(weakref.ref(keep))
        output = context.execute(call, 2 * call - 1, query, keys, values,
                                 keep_cuda=keep, mature_position=None if keep is None else 512)
        context.commit_post(call, row["post_version"])
        del query, keys, values, keep
        gc.collect()
        assert all(ref() is None for ref in references)
    context.finish()
    context_ref = weakref.ref(context)
    del output, context
    gc.collect()
    torch.cuda.synchronize()
    assert context_ref() is None
    assert torch.cuda.memory_allocated() == baseline


@pytest.mark.parametrize("mode", GRAPH_MODES)
def test_first_update_cannot_receive_a_decode_maturity_decision(mode, monkeypatch):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    context, state, _, layer = make_context(mode, 4)
    before = [x.cpu().clone() for x in (*mutable_tensors(state), context.position_cuda)]
    args, _ = current_arguments(mode, layer["steps"][0], 1)
    with pytest.raises(ValueError):
        context.execute(*args, keep_cuda=torch.zeros(8, dtype=torch.bool, device="cuda"),
                        mature_position=511)
    assert context.graph is None and context.call == 0
    for actual, saved in zip((*mutable_tensors(state), context.position_cuda), before):
        assert_bytes(actual.flatten(), saved.flatten())
