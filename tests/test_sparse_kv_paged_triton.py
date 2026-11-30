"""Actual GPU functionality; skip explicitly when CUDA/Triton is unavailable.

No Attention/latency benchmark. CPU rules and source rows are independent
oracles; snapshots, all-pool byte reads and witnesses are validation-only.
"""

import importlib.util

import pytest
import torch

from tests.test_sparse_kv_paged import paged, native_batch_initial_snapshot, apply_local_cpu_plans


pytestmark = pytest.mark.skipif(
    not torch.cuda.is_available() or importlib.util.find_spec("triton") is None,
    reason="requires existing CUDA and Triton; never installs or falls back")


def setup_state(initial=640, steps=258):
    generator = torch.Generator().manual_seed(20261124)
    source = tuple(torch.randn(1, 8, initial + steps, 128, generator=generator).to(torch.bfloat16)
                   for _ in range(2))
    selected, protected = native_batch_initial_snapshot(initial)
    state = paged.NativeLocalPagedKV.create(
        *(x[:, :, :initial].contiguous().cuda() for x in source), selected, protected, max_append=steps)
    return state, source, selected


def pools(state):
    return state.keys.view(-1, 128), state.values.view(-1, 128), state.position_pool


def assert_bytes(left, right):
    assert torch.equal(left.cpu().contiguous().view(torch.uint8), right.contiguous().view(torch.uint8))


def test_three_stages_preserve_sources_then_publish_counts():
    state, source, _ = setup_state(640, 2)
    state.update_native(torch.ones(8, dtype=torch.bool),
                        *(x[:, :, 640:641].contiguous().cuda() for x in source), 640,
                        call_index=1, mature_position=None)
    keep = torch.tensor([True, False, False, True, False, True, False, True])
    state.keep_cuda.copy_(keep)
    state.scratch_keys.fill_(float("nan"))
    state.scratch_values.fill_(float("nan"))
    state.scratch_positions.fill_(-12345)
    scratch_before = [x.cpu().clone() for x in (state.scratch_keys, state.scratch_values, state.scratch_positions)]
    before = [x.cpu().clone() for x in pools(state)]
    counts = [x.cpu().clone() for x in (state.cold_counts_cuda, state.tail_counts_cuda, state.lengths_cuda)]
    bases = [start * 256 for start in state.page_starts]
    plans = [paged.plan_native_local_update(c, t, retain) for c, t, retain in
             zip(counts[0].tolist(), counts[1].tolist(), keep.tolist())]
    state._kernels.stage_drop(state)
    for actual, expected in zip(pools(state), before):
        assert_bytes(actual, expected)  # Stage 1 never overwrites live records.
    for head, (base, retain, plan) in enumerate(zip(bases, keep.tolist(), plans)):
        for scratch, saved, old in zip((state.scratch_keys, state.scratch_values, state.scratch_positions),
                                       scratch_before, before):
            expected = saved[head] if retain else old[base + plan["shift_source"]:base + plan["shift_source"] + 128]
            assert_bytes(scratch[head], expected)
    new = [x[:, :, 641:642].contiguous() for x in source]
    state._kernels.write_append(state, *(x.cuda() for x in new), 641)
    apply_local_cpu_plans(before, bases, plans, *new, 641)
    for actual, expected in zip(pools(state), before):
        assert_bytes(actual, expected)
    for actual, expected in zip((state.cold_counts_cuda, state.tail_counts_cuda, state.lengths_cuda), counts):
        assert_bytes(actual, expected)  # Stage 2 still uses the complete old counts.
    state._kernels.commit_counts(state)
    assert state.cold_counts_cuda.cpu().tolist() == [p["cold_after"] for p in plans]
    assert state.tail_counts_cuda.cpu().tolist() == [p["tail_after"] for p in plans]
    assert state.lengths_cuda.cpu().tolist() == [p["length_after"] for p in plans]
    assert state.last_sealed_pages == tuple(p["promoted_count"] // 256 for p in plans)


@pytest.mark.parametrize("initial,steps,custom_stream", [(128, 4, True), (640, 258, False)])
def test_local_gpu_lifecycle_matches_raw_records(initial, steps, custom_stream, monkeypatch):
    stream = torch.cuda.Stream() if custom_stream else torch.cuda.current_stream()
    with torch.cuda.stream(stream):
        state, source, selected = setup_state(initial, steps)
        backing = [x.cpu().clone() for x in pools(state)]
        bases = [start * 256 for start in state.page_starts]
        cold, tail = state.cold_counts_cuda.cpu().tolist(), state.tail_counts_cuda.cpu().tolist()
        stable = ("keys", "values", "position_pool", "block_table", "lengths_cuda",
                  "scratch_keys", "scratch_values", "scratch_positions", "keep_cuda")
        addresses = [getattr(state, name).data_ptr() for name in stable]
        total_drops = 0
        saw_seal = saw_cross_page = False
        for call in range(1, steps + 1):
            extent = initial + call - 1
            keep = torch.ones(8, dtype=torch.bool)
            if call > 1:
                keep = (torch.arange(8) + call).remainder(3) != 0
                keep[0], keep[2], keep[3] = True, False, True
            plans = [paged.plan_native_local_update(c, t, r, first_update=call == 1)
                     for c, t, r in zip(cold, tail, keep.tolist())]
            new = [x[:, :, extent:extent + 1].contiguous() for x in source]
            apply_local_cpu_plans(backing, bases, plans, *new, extent)
            new_cuda = [x.cuda() for x in new]
            # No device-count readback/nonzero is allowed inside the real update.
            with monkeypatch.context() as context:
                for name in ("cpu", "item", "tolist", "nonzero"):
                    original = getattr(torch.Tensor, name)

                    def forbid_readback(tensor, *args, _original=original, **kwargs):
                        if tensor.device.type == "cuda":
                            raise AssertionError("local GPU update must not read device state back")
                        return _original(tensor, *args, **kwargs)

                    context.setattr(torch.Tensor, name, forbid_readback)
                state.update_native(keep, *new_cuda, extent, call_index=call,
                                    mature_position=None if call == 1 else extent - 129)
            for actual, expected in zip(pools(state), backing):
                assert_bytes(actual, expected)  # Includes every cold/prefix/unused pool byte.
            selected = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
            if call > 1:
                selected[:, extent - 129] = keep
            for head, (base, plan) in enumerate(zip(bases, plans)):
                positions = torch.where(selected[head])[0]
                assert torch.equal(backing[2][base:base + len(positions)], positions)
                for actual, raw in zip(backing[:2], source):
                    assert torch.equal(actual[base:base + len(positions)], raw[0, head].index_select(0, positions))
                saw_seal |= plan["promoted_count"] > 0
                if plan["shift_count"]:
                    start = plan["shift_destination"]
                    saw_cross_page |= start // 256 != (start + 127) // 256
            cold, tail = [p["cold_after"] for p in plans], [p["tail_after"] for p in plans]
            assert state.cold_counts_cuda.cpu().tolist() == cold
            assert state.tail_counts_cuda.cpu().tolist() == tail
            assert state.lengths_cpu == tuple(p["length_after"] for p in plans)
            assert [getattr(state, name).data_ptr() for name in stable] == addresses
            total_drops += keep.tolist().count(False)
            for actual, original in zip(new_cuda, new):
                assert_bytes(actual, original)
            if call == 130:
                assert bool(selected[0, initial]) and not bool(selected[2, initial])
        if steps == 258:
            assert saw_seal and saw_cross_page
        stats = state.accounting()
        copies = stats["total_logical_kv_write_bytes"]
        assert copies["tail_stage"] == copies["tail_shift"] == total_drops * 128 * 512
        assert copies["append"] == steps * 8 * 512
        assert stats["scratch_bytes"] == 2 * 8 * 128 * 128 * 2 + 8 * 128 * 8
    stream.synchronize()


@pytest.mark.parametrize("fault", ["first_drop", "maturity", "call", "alias", "scratch_alias", "stream", "capacity"])
def test_local_rejects_invalid_update_before_writing(fault):
    state, source, _ = setup_state(128, 1)
    before = [x.cpu().clone() for x in (*pools(state), state.lengths_cuda)]
    keep = torch.ones(8, dtype=torch.bool)
    new_k, new_v = (x[:, :, 128:129].contiguous().cuda() for x in source)
    call, mature = 1, None
    if fault == "first_drop":
        keep[0] = False
    elif fault == "maturity":
        mature = -1
    elif fault == "call":
        call = 2
    elif fault == "alias":
        new_k = state.keys.view(-1, 128)[:8].reshape(1, 8, 1, 128)
    elif fault == "scratch_alias":
        new_k = state.scratch_keys.view(-1, 128)[:8].reshape(1, 8, 1, 128)
    elif fault == "capacity":
        state.max_append = 0
    stream = torch.cuda.Stream() if fault == "stream" else torch.cuda.current_stream()
    with torch.cuda.stream(stream), pytest.raises(ValueError):
        state.update_native(keep, new_k, new_v, 128, call_index=call, mature_position=mature)
    for actual, expected in zip((*pools(state), state.lengths_cuda), before):
        assert_bytes(actual, expected)
    assert state.appended == 0 and state.total_tokens == 128


def test_local_retains_capacity_safety_without_rebuild_helpers():
    state, source, selected = setup_state(640, 2)
    _, protected = native_batch_initial_snapshot(640)
    legacy = paged.NativeBatchPagedKV.create(
        *(x[:, :, :640].contiguous() for x in source), selected, protected, max_append=2)
    for name in ("ranks_cuda", "capacity_rows_cuda", "_last_written_records", "_total_written_records"):
        assert not hasattr(state, name)
        assert hasattr(legacy, name)  # Original Batch still owns/uses its helpers.
    account, old = state.accounting(), legacy.accounting()
    owned_bytes = sum(x.numel() * x.element_size() for x in vars(state).values() if isinstance(x, torch.Tensor))
    assert owned_bytes == account["kv_pool_bytes"] + account["gpu_metadata_bytes"] + account["scratch_bytes"]
    assert old["gpu_metadata_bytes"] - account["gpu_metadata_bytes"] == 385 * 8 + 8 * 8 - 8
    assert old["metadata_upload_payload_bytes"] - account["metadata_upload_payload_bytes"] == 8 * 8
    assert state.capacity_pages == legacy.capacity_pages and state.max_append == legacy.max_append
    assert state.lengths_cpu == legacy.lengths_cpu and state.cold_pages == legacy.cold_pages
    assert all(torch.equal(a, b) for a, b in zip(state.positions, legacy.positions))


def test_local_update_to_consumer_needs_no_inspection_readback(monkeypatch):
    """Actual kernels and Consumer wrapper, with an asynchronous GPU reader stub.

    Real FlashAttention numerical evidence comes from local-validate separately.
    """
    import sys
    from types import SimpleNamespace
    from tests.test_kvzap_incremental_reference import reference, attention

    stream = torch.cuda.Stream()
    reads, expected_lengths = [], []
    with torch.cuda.stream(stream):
        state, source, selected = setup_state(640, 4)
        runtime = {"path": "local_paged", "state": state, "post_version": 1,
                   "post_selected_cpu": selected, "copy_bytes": state.total_copy_bytes}
        query = torch.zeros(1, 32, 1, 128, dtype=torch.bfloat16, device="cuda")
        steps = []
        for call in range(1, 5):
            current = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
            selected = current.clone()
            selected[:, 640 + call - 1 - 128] = (torch.arange(8) + call).remainder(3) != 0
            steps.append({"call_index": call, "new_positions": (639 + call,),
                          "selected_cpu": current, "post_selected_cpu": selected, "post_version": 2 * call + 1,
                          "query": query, "scale": 128 ** -0.5,
                          "new_keys": source[0][:, :, 639 + call:640 + call].contiguous().cuda(),
                          "new_values": source[1][:, :, 639 + call:640 + call].contiguous().cuda()})
            expected_lengths.append(current.sum(1))

        def reader(q, cache_keys, cache_values, **kwargs):
            assert torch.cuda.current_stream() == stream
            assert cache_keys is state.keys and cache_values is state.values
            assert kwargs["cache_seqlens"] is state.lengths_cuda and kwargs["block_table"] is state.block_table
            assert runtime["post_version"] == 2 * state.appended - 1  # Current post not yet committed.
            # These reads must execute before the next update can overwrite data.
            reads.append((state.lengths_cuda.clone(), state.position_pool.clone()))
            return q.clone()

        def forbidden(*args, **kwargs):
            raise AssertionError("inspection must not enter update -> Consumer execution")

        with monkeypatch.context() as guard:
            guard.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=reader))
            for name in ("positions", "lengths_cpu", "cold_pages", "last_sealed_pages"):
                guard.setattr(paged.NativeLocalPagedKV, name, property(forbidden))
            for name in ("materialize", "accounting"):
                guard.setattr(paged.NativeLocalPagedKV, name, forbidden)
            for name in ("cpu", "item", "tolist", "nonzero"):
                original = getattr(torch.Tensor, name)

                def no_readback(tensor, *args, _original=original, **kwargs):
                    if tensor.device.type == "cuda":
                        forbidden()
                    return _original(tensor, *args, **kwargs)

                guard.setattr(torch.Tensor, name, no_readback)
            for step in steps:
                output = reference.batch_candidate_step(runtime, step, {"attention": attention})
                assert output.shape == query.shape
        stream.synchronize()
    for (lengths, positions), expected, step in zip(reads, expected_lengths, steps):
        assert torch.equal(lengths.cpu().to(torch.int64), expected)
        positions = positions.cpu()
        for head, base in enumerate(state.page_starts):
            indices = torch.where(step["selected_cpu"][head])[0]
            assert torch.equal(positions[base * 256:base * 256 + len(indices)], indices)
    assert runtime["post_version"] == 9 and runtime["post_selected_cpu"] is steps[-1]["post_selected_cpu"]
