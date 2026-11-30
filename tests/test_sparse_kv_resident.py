"""Actual update kernels with an asynchronous reader stub; no FA performance claim."""
import sys
from types import SimpleNamespace

import pytest
import torch

from tests.test_sparse_kv_paged_triton import setup_state, paged, pytestmark
from tests.test_sparse_kv_paged import native_batch_initial_snapshot
from tools import run_kvzap_resident_comparison as comparison


def prepared(steps=130):
    state, source, selected = setup_state(640, steps)
    _, protected = native_batch_initial_snapshot(640)
    initial = {"keys": source[0][:, :, :640].contiguous().cuda(),
               "values": source[1][:, :, :640].contiguous().cuda(),
               "selected": selected, "protected": protected, "post_version": 1}
    query = torch.zeros(1, 32, 1, 128, dtype=torch.bfloat16, device="cuda")
    rows = []
    for call in range(1, steps + 1):
        current = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), 1)
        selected = current.clone()
        selected[:, 639 + call - 128] = (torch.arange(8) + call).remainder(3) != 0
        rows.append({"call_index": call, "new_positions": (639 + call,), "post_version": 2 * call + 1,
                     "selected_cpu": current, "post_selected_cpu": selected, "query": query,
                     "scale": 128 ** -0.5,
                     "new_keys": source[0][:, :, 639 + call:640 + call].contiguous().cuda(),
                     "new_values": source[1][:, :, 639 + call:640 + call].contiguous().cuda()})
    return state, source, {"layer": 0, "initial": initial, "steps": rows, "max_append": steps}


@pytest.mark.parametrize("mode", ["full_bound", "resident_cpu", "device_eager", "resident_device"])
def test_registered_lifecycle_without_device_readback(mode, monkeypatch):
    stream = torch.cuda.Stream()
    reads = []
    with torch.cuda.stream(stream):
        unused, source, layer = prepared()
        del unused

        def reader(q, keys, values, **kwargs):
            assert torch.cuda.current_stream() == stream
            reads.append(kwargs["cache_seqlens"].clone())  # Real asynchronous old-reader work.
            assert (kwargs["block_table"] is None) == (mode == "full_bound")
            return q.clone()

        monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=reader))
        with monkeypatch.context() as guard:
            def checkpoint(call):
                if call == 0:
                    # Initial packing legitimately inspects initial counts.
                    for name in ("cpu", "item", "tolist", "nonzero"):
                        original = getattr(torch.Tensor, name)
                        def no_readback(tensor, *args, _original=original, **kwargs):
                            if tensor.is_cuda:
                                raise AssertionError("GPU inspection entered update/Consumer execution")
                            return _original(tensor, *args, **kwargs)
                        guard.setattr(torch.Tensor, name, no_readback)
            result = comparison.run_sequence(layer, mode, 130, {"paged": paged}, checkpoint=checkpoint)
        stream.synchronize()
        runtime, state = result["runtime"], result["runtime"]["state"]
        for call, (lengths, step) in enumerate(zip(reads, layer["steps"]), 1):
            expected = torch.full((8,), 640 + call) if mode == "full_bound" else step["selected_cpu"].sum(1)
            assert torch.equal(lengths.cpu(), expected)
        mask = torch.ones_like(layer["steps"][-1]["selected_cpu"]) if mode == "full_bound" else layer["steps"][-1]["selected_cpu"]
        for actual, raw in zip(state.materialize(), source):
            expected = torch.cat([raw[0, h, mask[h]] for h in range(8)]).unsqueeze(1)
            assert torch.equal(actual.cpu(), expected)
        if mode != "full_bound":
            comparison.base._check_positions(state.positions, mask)
        stats = comparison.account(runtime)
        # Extended execution metadata must not replace the canonical storage
        # ledger fields consumed by the existing validator.
        canonical = comparison.base.batch_accounting(runtime)
        assert {k: stats[k] for k in canonical} == canonical
        assert stats["last_committed_post_version"] == 261
        assert stats["decision_tape_bytes"] == (1040 if mode in {"device_eager", "resident_device"} else 0)
        assert stats["private_input_staging_bytes"] == 0
        context = runtime["resident"]
        with pytest.raises(ValueError, match="capacity"):
            context.execute(131, 261)
        if mode != "full_bound":
            drops = layer["initial"]["selected"].sum().item() + 130 * 8 - mask.sum().item()
            assert stats["cumulative_logical_kv_write_bytes"]["tail_shift"] == drops * 128 * 512


@pytest.mark.parametrize("fault", ["call", "predecessor", "stream", "post_missing", "post_version"])
def test_dynamic_contract_rejects_invalid_handoff(fault, monkeypatch):
    state, _, layer = prepared(2)
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=lambda q, *a, **k: q.clone()))
    context = comparison.resident.ResidentKVExecution(state, layer, "resident_device")
    if fault in {"post_missing", "post_version"}:
        context.execute(1, 1)
    before = state.keys.clone(), state.values.clone(), state.lengths_cuda.clone()
    stream = torch.cuda.Stream() if fault == "stream" else torch.cuda.current_stream()
    with torch.cuda.stream(stream), pytest.raises(ValueError):
        if fault == "post_version":
            context.commit_post(1, 5)
        else:
            context.execute(2 if fault in {"call", "post_missing"} else 1, 3 if fault == "predecessor" else 1)
    for actual, saved in zip((state.keys, state.values, state.lengths_cuda), before):
        assert torch.equal(actual, saved)


@pytest.mark.parametrize("fault", ["alias", "future_position", "future_version"])
def test_registration_checks_whole_borrowed_input_contract(fault, monkeypatch):
    state, _, layer = prepared(2)
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=lambda q, *a, **k: q))
    if fault == "alias":
        layer["steps"][1]["new_keys"] = state.keys.view(-1, 128)[:8].view(1, 8, 1, 128)
    elif fault == "future_position":
        layer["steps"][1]["new_positions"] = (999,)
    else:
        layer["steps"][1]["post_version"] = 7
    with pytest.raises(ValueError):
        comparison.resident.ResidentKVExecution(state, layer, "resident_cpu")


def test_cpu_contract_never_preloads_future_decisions(monkeypatch):
    state, _, layer = prepared(2)
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=lambda q, *a, **k: q.clone()))
    layer["steps"][1]["selected_cpu"] = None
    context = comparison.resident.ResidentKVExecution(state, layer, "resident_cpu")
    context.execute(1, 1)
    context.commit_post(1, 3)
    layer["steps"][1]["selected_cpu"] = layer["steps"][0]["post_selected_cpu"]
    layer["steps"][1]["selected_cpu"] = torch.cat((layer["steps"][1]["selected_cpu"], torch.ones(8, 1, dtype=torch.bool)), 1)
    context.execute(2, 3)
    assert context.decision_tape is None
