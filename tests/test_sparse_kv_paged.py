"""CPU checks of the bounded paged layout, without FlashAttention or a model."""

import importlib.util
from pathlib import Path
import sys

import pytest
import torch


_spec = importlib.util.spec_from_file_location(
    "sparse_kv_paged", Path(__file__).parents[1] / "kvpress/research/sparse_kv_paged.py",
)
paged = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = paged
_spec.loader.exec_module(paged)


def source(tokens, heads=2, dim=2):
    keys = torch.arange(heads * tokens * dim, dtype=torch.float32).reshape(1, heads, tokens, dim)
    return keys, keys + 10000


def snapshot(tokens, window=128, *, current=False, mixed=False):
    protected = torch.zeros(2, tokens, dtype=torch.bool)
    count = min(tokens, window + int(current))
    if count:
        protected[:, -count:] = True
    selected = torch.ones_like(protected)
    if mixed:
        positions = torch.arange(tokens)
        selected[0] = positions.remainder(3) != 0
        selected[1] = positions.remainder(5) != 0
        selected |= protected
    return selected, protected


def assert_exact(state, keys, values, selected):
    expected_positions = tuple(torch.where(row)[0] for row in selected)
    assert all(torch.equal(a, b) for a, b in zip(state.positions, expected_positions))
    assert all(torch.equal(a, b) for a, b in zip(state.serials, expected_positions))
    packed = state.materialize()
    for actual, raw in zip(packed, (keys, values)):
        expected = torch.cat([raw[0, h, selected[h]] for h in range(2)]).unsqueeze(1)
        assert torch.equal(actual, expected)
        assert actual.is_contiguous()
    assert state.lengths_cpu == tuple(int(row.sum()) for row in selected)
    assert state.lengths_cuda.dtype == torch.int32 and state.lengths_cuda.is_contiguous()
    assert tuple(state.lengths_cuda.tolist()) == state.lengths_cpu
    return packed


def test_initial_pages_have_dense_logical_prefix_and_honest_reservation():
    keys, values = source(600)
    selected, protected = snapshot(600, mixed=True)
    state = paged.PagedKV.create(keys, values, selected, protected, max_append=257)
    assert_exact(state, keys, values, selected)
    assert state.keys.shape[1:] == (256, 1, 2)
    assert state.values.shape == state.keys.shape
    assert state.block_table.dtype == torch.int32
    for h, start in enumerate(state.page_starts):
        assert state.block_table[h, :state.capacity_pages[h]].tolist() == list(range(start, start + state.capacity_pages[h]))
    accounting = state.accounting()
    assert accounting["kv_pool_bytes"] == state.keys.numel() * 4 * 2
    assert accounting["live_records"] == int(selected.sum())
    assert accounting["allocated_record_slots"] == accounting["live_records"] + accounting["tail_page_empty_slots"] + accounting["reserved_unused_page_slots"]
    assert accounting["max_append"] == 257
    assert state.last_copy_bytes["initial_payload"] == int(selected.sum()) * 2 * 4 * 2
    assert sum(state.last_copy_bytes.values()) == state.last_copy_bytes["initial_payload"]


@pytest.mark.parametrize("mixed", [False, True])
def test_long_native_updates_only_rewrite_tail_and_keep_sealed_pages(mixed):
    initial, steps = 640, 258
    keys, values = source(initial + steps)
    initial_mask, initial_protected = snapshot(initial, mixed=mixed)
    state = paged.PagedKV.create(keys[:, :, :initial].contiguous(), values[:, :, :initial].contiguous(),
                                initial_mask, initial_protected, max_append=steps)
    pool_address = state.keys.data_ptr(), state.values.data_ptr()
    original_keys, original_values = keys.clone(), values.clone()
    saw_drop = False
    saw_cross_page_tail = False
    for step in range(1, steps + 1):
        tokens = initial + step
        selected, protected = snapshot(tokens, current=True, mixed=mixed)
        cold_pages = state.cold_pages
        previous_cold = [(state.keys[start:start + pages].clone(), state.values[start:start + pages].clone())
                         for start, pages in zip(state.page_starts, cold_pages)]
        previous_tail = state.tail_positions
        new_k, new_v = keys[:, :, tokens - 1:tokens].contiguous(), values[:, :, tokens - 1:tokens].contiguous()
        old_new_k, old_new_v = new_k.clone(), new_v.clone()
        result = state.update(selected, protected, new_k, new_v, (tokens - 1,))
        assert result is state
        assert (state.keys.data_ptr(), state.values.data_ptr()) == pool_address
        for h, (start, pages) in enumerate(zip(state.page_starts, cold_pages)):
            assert torch.equal(state.keys[start:start + pages], previous_cold[h][0])
            assert torch.equal(state.values[start:start + pages], previous_cold[h][1])
        for h, old in enumerate(previous_tail):
            saw_drop |= bool((~selected[h].index_select(0, old)).any())
        assert all(len(tail) <= 256 - 1 + 128 + 1 for tail in state.tail_positions)
        saw_cross_page_tail |= any(len(tail) > 256 for tail in state.tail_positions)
        expected_write_rows = sum(len(old) for old in previous_tail) + 2
        assert state.last_copy_bytes["tail_concat"] <= expected_write_rows * 2 * 4 * 2
        assert state.last_copy_bytes["tail_write"] == state.last_copy_bytes["tail_concat"]
        assert state.last_copy_bytes["initial_payload"] == 0
        assert_exact(state, keys[:, :, :tokens], values[:, :, :tokens], selected)
        assert torch.equal(new_k, old_new_k) and torch.equal(new_v, old_new_v)
    assert torch.equal(keys, original_keys) and torch.equal(values, original_values)
    assert saw_cross_page_tail
    if mixed:
        assert saw_drop
    else:
        assert state.max_tail_tokens == (384, 384)
        assert state.max_update_rows == (385, 385)
        assert state.cold_pages == (3, 3)
        assert any(not event["initial"] and event["sealed_pages"] == 1 for event in state.seal_events)
        assert state.last_copy_bytes["tail_gather"] == 0


def test_repeated_materialized_reads_do_not_modify_state_or_copy_ledger():
    keys, values = source(600)
    selected, protected = snapshot(600, mixed=True)
    state = paged.PagedKV.create(keys, values, selected, protected, max_append=4)
    before = state.accounting()
    first = state.materialize()
    second = state.materialize()
    assert all(torch.equal(a, b) for a, b in zip(first, second))
    assert before == state.accounting()
    assert_exact(state, keys, values, selected)


def test_multi_record_append_and_initially_empty_old_head():
    keys, values = source(5)
    selected = torch.tensor([[False, False, False], [True, True, True]])
    protected = torch.zeros_like(selected)
    state = paged.PagedKV.create(keys[:, :, :3].contiguous(), values[:, :, :3].contiguous(),
                                selected, protected, max_append=2)
    selected = torch.cat((selected, torch.ones(2, 2, dtype=torch.bool)), dim=1)
    protected = torch.zeros_like(selected)
    protected[:, -2:] = True
    state.update(selected, protected, keys[:, :, 3:].contiguous(), values[:, :, 3:].contiguous(), (3, 4))
    assert_exact(state, keys, values, selected)
    assert state.appended == 2
    assert state.last_copy_bytes["tail_write"] == (2 + 5) * 2 * 4 * 2


@pytest.mark.parametrize("kind", ["sealed", "mature_tail", "resurrection"])
def test_rejects_mature_revocation_and_drop_resurrection_without_partial_update(kind):
    keys, values = source(601)
    selected, protected = snapshot(600, mixed=kind == "resurrection")
    state = paged.PagedKV.create(keys[:, :, :600].contiguous(), values[:, :, :600].contiguous(),
                                selected, protected, max_append=1)
    next_s, next_p = snapshot(601, current=True, mixed=kind == "resurrection")
    if kind == "sealed":
        next_s[1, int(state.cold_positions[1][0])] = False
    elif kind == "mature_tail":
        next_s[1, int(state.tail_positions[1][0])] = False
    else:
        assert not selected[1, 0]
        next_s[1, 0] = True
    before_k, before_v = state.keys.clone(), state.values.clone()
    before = state.accounting()
    message = "cannot resurrect" if kind == "resurrection" else "cannot be revoked"
    with pytest.raises(ValueError, match=message):
        state.update(next_s, next_p, keys[:, :, -1:].contiguous(), values[:, :, -1:].contiguous(), (600,))
    # Unused torch.empty slots can contain NaNs; compare their exact bits too.
    assert torch.equal(state.keys.view(torch.uint8), before_k.view(torch.uint8))
    assert torch.equal(state.values.view(torch.uint8), before_v.view(torch.uint8))
    assert before == state.accounting()


def test_declared_reservation_exhaustion_is_explicit():
    keys, values = source(602)
    selected, protected = snapshot(600)
    state = paged.PagedKV.create(keys[:, :, :600].contiguous(), values[:, :, :600].contiguous(),
                                selected, protected, max_append=1)
    selected, protected = snapshot(601, current=True)
    state.update(selected, protected, keys[:, :, 600:601].contiguous(), values[:, :, 600:601].contiguous(), (600,))
    selected, protected = snapshot(602, current=True)
    with pytest.raises(ValueError, match="reservation exhausted"):
        state.update(selected, protected, keys[:, :, 601:].contiguous(), values[:, :, 601:].contiguous(), (601,))


def test_final_keep_in_unsealed_tail_cannot_reenter_protection():
    keys, values = source(602)
    selected, protected = snapshot(600)
    state = paged.PagedKV.create(keys[:, :, :600].contiguous(), values[:, :, :600].contiguous(),
                                selected, protected, max_append=2)
    # Finalize a larger prefix without filling another cold page, then attempt
    # to protect part of that final prefix again within the old window bound.
    selected, protected = snapshot(601, window=100)
    state.update(selected, protected, keys[:, :, 600:601].contiguous(), values[:, :, 600:601].contiguous(), (600,))
    selected, protected = snapshot(602, current=True)
    with pytest.raises(ValueError, match="protected again"):
        state.update(selected, protected, keys[:, :, -1:].contiguous(), values[:, :, -1:].contiguous(), (601,))


def test_new_records_must_be_the_selected_protected_contiguous_suffix():
    keys, values = source(601)
    selected, protected = snapshot(600)
    state = paged.PagedKV.create(keys[:, :, :600].contiguous(), values[:, :, :600].contiguous(),
                                selected, protected, max_append=1)
    selected, protected = snapshot(601, current=True)
    with pytest.raises(ValueError, match="contiguous end"):
        state.update(selected, protected, keys[:, :, -1:].contiguous(), values[:, :, -1:].contiguous(), (599,))
    selected[0, -1] = False
    with pytest.raises(ValueError, match="protected records must be selected"):
        state.update(selected, protected, keys[:, :, -1:].contiguous(), values[:, :, -1:].contiguous(), (600,))


@pytest.mark.parametrize("page_size", [0, 128, 257])
def test_page_geometry_must_match_consumer_contract(page_size):
    keys, values = source(4)
    selected, protected = snapshot(4, window=2)
    with pytest.raises(ValueError, match="multiple of 256"):
        paged.PagedKV.create(keys, values, selected, protected, max_append=1, page_size=page_size)


def native_batch_initial_snapshot(tokens):
    """Different retained histories with the exact native 128-record suffix."""
    protected = torch.zeros(8, tokens, dtype=torch.bool)
    protected[:, -128:] = True
    selected = protected.clone()
    old = torch.arange(tokens - 128)
    rules = (
        torch.ones_like(old, dtype=torch.bool), old.remainder(2) == 0,
        torch.zeros_like(old, dtype=torch.bool), old < 255,
        old < 256, old < 127, old.remainder(3) == 1, old < 511,
    )
    for head, mask in enumerate(rules):
        selected[head, :tokens - 128] = mask
    return selected, protected


def assert_native_batch_exact(state, reference, keys, values, selected):
    positions = tuple(torch.where(row)[0] for row in selected)
    assert all(torch.equal(actual, expected) for actual, expected in zip(state.positions, positions))
    assert all(torch.equal(actual, expected) for actual, expected in zip(state.positions, reference.positions))
    assert state.lengths_cpu == reference.lengths_cpu == tuple(int(row.sum()) for row in selected)
    assert state.cold_pages == reference.cold_pages
    assert torch.equal(state.lengths_cuda, reference.lengths_cuda)
    for actual, old, raw in zip(state.materialize(), reference.materialize(), (keys, values)):
        expected = torch.cat([raw[0, h, selected[h]] for h in range(8)]).unsqueeze(1)
        assert torch.equal(actual, expected) and torch.equal(actual, old)
        assert actual.is_contiguous()


def apply_local_cpu_plans(pools, bases, plans, new_keys, new_values, new_position):
    """Test-only payload executor; reuse existing pools, never a GPU candidate.

    The third pool is an independent identity sidecar copied from the actual
    initial backing. No current/expected selection mask is available here.
    """
    for head, (base, plan) in enumerate(zip(bases, plans)):
        count = plan["shift_count"]
        if count:
            source = base + plan["shift_source"]
            staged = [pool[source:source + count].clone() for pool in pools]
        appended = (new_keys[0, head], new_values[0, head], torch.tensor([new_position]))
        for index, (pool, new) in enumerate(zip(pools, appended)):
            if count:
                destination = base + plan["shift_destination"]
                pool[destination:destination + count].copy_(staged[index])
            destination = base + plan["append_offset"]
            pool[destination:destination + 1].copy_(new)


@pytest.mark.parametrize("initial,steps", [(128, 4), (640, 258)])
def test_native_batch_matches_full_snapshots_through_maturity_and_seal(initial, steps, monkeypatch):
    """One task consumes only the preceding final decision, then appends KV."""
    keys, values = source(initial + steps, heads=8, dim=3)
    selected, protected = native_batch_initial_snapshot(initial)
    initial_keys, initial_values = (x[:, :, :initial].contiguous() for x in (keys, values))
    state = paged.NativeBatchPagedKV.create(initial_keys, initial_values, selected, protected,
                                           max_append=steps, page_size=256, window=128)
    reference = paged.PagedKV.create(initial_keys, initial_values, selected, protected, max_append=steps)
    local_pools = (state.keys.view(-1, 3).clone(), state.values.view(-1, 3).clone(), state.position_pool.clone())
    bases = [start * 256 for start in state.page_starts]
    local_cold, local_tail = state.cold_counts_cuda.tolist(), state.tail_counts_cuda.tolist()
    # Observe actual copy destinations: unchanged values alone would not catch
    # rewriting a KEEP prefix with identical bytes. Include the identity pool.
    storages = {pool.untyped_storage().data_ptr(): (index, 3 if index < 2 else 1)
                for index, pool in enumerate(local_pools)}
    copy_calls = []
    real_copy = torch.Tensor.copy_

    def observe_copy(destination, source, *args, **kwargs):
        storage = storages.get(destination.untyped_storage().data_ptr())
        if storage is not None:
            index, width = storage
            copy_calls.append((index, destination.storage_offset() // width, destination.numel() // width))
        return real_copy(destination, source, *args, **kwargs)

    monkeypatch.setattr(torch.Tensor, "copy_", observe_copy)
    initial_pool = state.keys.data_ptr(), state.values.data_ptr()
    original_keys, original_values = keys.clone(), values.clone()
    saw_keep = saw_drop = saw_seal = saw_first_decode_maturity = saw_cross_page_shift = False
    assert_native_batch_exact(state, reference, initial_keys, initial_values, selected)
    for call in range(1, steps + 1):
        old_extent, extent = initial + call - 1, initial + call
        mature = None if call == 1 else old_extent - 129
        keep = torch.ones(8, dtype=torch.bool)
        if mature is not None:
            keep = (torch.arange(8) + call).remainder(3) != 0
            keep[0], keep[2], keep[3] = True, False, True
        selected = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
        if mature is not None:
            assert bool(selected[:, mature].all())  # Previously protected, never already dropped.
            selected[:, mature] = keep
            saw_keep |= bool(keep.any())
            saw_drop |= bool((~keep).any())
        protected = torch.zeros_like(selected)
        protected[:, -129:] = True
        if call == 130:
            assert mature == initial  # Birth at call1, post129 matures, Attention130 consumes.
            assert bool(selected[0, initial]) and not bool(selected[2, initial])
            saw_first_decode_maturity = True
        cold_before = state.cold_pages
        witnesses = [(state.keys[start:start + pages].clone(), state.values[start:start + pages].clone())
                     for start, pages in zip(state.page_starts, cold_before)]
        new_k, new_v = (x[:, :, old_extent:extent].contiguous() for x in (keys, values))
        before_new = new_k.clone(), new_v.clone()
        plans = [paged.plan_native_local_update(cold, tail, decision, first_update=call == 1)
                 for cold, tail, decision in zip(local_cold, local_tail, keep.tolist())]
        expected_writes = []
        for head, (base, length, decision) in enumerate(zip(bases, state.lengths_cpu, keep.tolist())):
            if mature is not None:
                assert int(local_pools[2][base + plans[head]["mature_offset"]]) == mature
            if not decision:
                start = base + length - 129
                saw_cross_page_shift |= start // 256 != (start + 127) // 256
            for pool in range(3):
                if not decision:
                    expected_writes.append((pool, base + length - 129, 128))
                expected_writes.append((pool, base + length - int(not decision), 1))
        copy_calls.clear()
        apply_local_cpu_plans(local_pools, bases, plans, new_k, new_v, old_extent)
        assert copy_calls == expected_writes  # No KEEP rewrite, prefix touch or extra seal copy.
        local_cold = [plan["cold_after"] for plan in plans]
        local_tail = [plan["tail_after"] for plan in plans]
        result = state.update_native(keep, new_k, new_v, old_extent,
                                     call_index=call, mature_position=mature)
        reference.update(selected, protected, new_k, new_v, (old_extent,))
        assert result is state
        assert (state.keys.data_ptr(), state.values.data_ptr()) == initial_pool
        for start, pages, (before_k, before_v) in zip(state.page_starts, cold_before, witnesses):
            assert torch.equal(state.keys[start:start + pages].view(torch.uint8), before_k.view(torch.uint8))
            assert torch.equal(state.values[start:start + pages].view(torch.uint8), before_v.view(torch.uint8))
        saw_seal |= state.cold_pages != cold_before
        assert_native_batch_exact(state, reference, keys[:, :, :extent], values[:, :, :extent], selected)
        assert local_cold == state.cold_counts_cuda.tolist()
        assert local_tail == state.tail_counts_cuda.tolist()
        for head, (base, plan) in enumerate(zip(bases, plans)):
            positions = torch.where(selected[head])[0]
            assert plan["length_after"] == len(positions)
            assert torch.equal(local_pools[2][base:base + len(positions)], positions)
            for pool, raw in zip(local_pools[:2], (keys, values)):
                assert torch.equal(pool[base:base + len(positions)], raw[0, head].index_select(0, positions))
        assert torch.equal(new_k, before_new[0]) and torch.equal(new_v, before_new[1])
        if initial == 640 and call == 2:
            assert state.cold_pages[3] == 1  # 255 initial final KEEP + first mature KEEP seals.
    assert torch.equal(keys, original_keys) and torch.equal(values, original_values)
    assert saw_keep and saw_drop
    if steps == 258:
        assert saw_first_decode_maturity and saw_seal and saw_cross_page_shift


@pytest.mark.parametrize("first_update", [True, False])
def test_local_plan_all_tail_remainders_match_ordered_record_sets(first_update):
    """Exhaust the 256 mature remainders, including both sides of page seals."""
    for cold_count in (0, 256, 768):
        for remainder in range(256):
            cold = list(range(cold_count))
            final = list(range(cold_count, cold_count + remainder))
            start = cold_count + remainder
            protected = list(range(start, start + (128 if first_update else 129)))
            old = cold + final + protected
            new_record = len(old)
            for keep in ((True,) if first_update else (True, False)):
                plan = paged.plan_native_local_update(cold_count, len(final + protected), keep,
                                                      first_update=first_update)
                expected = cold + final + (protected if keep else protected[1:]) + [new_record]
                actual = old + [-1]
                count = plan["shift_count"]
                if count:
                    src, dst = plan["shift_source"], plan["shift_destination"]
                    actual[dst:dst + count] = actual[src:src + count]
                actual[plan["append_offset"]] = new_record
                assert actual[:plan["length_after"]] == expected
                assert plan["mature_offset"] == (None if first_update else protected[0])
                # Derive sealing from record categories, independently of the
                # planner's count/offset arithmetic. Only complete final pages seal.
                final_after = cold + final + (protected[:1] if keep and not first_update else [])
                sealed = len(final_after) // 256 * 256
                assert plan["cold_after"] == sealed
                assert plan["tail_after"] == len(expected) - sealed
                assert plan["promoted_count"] == sealed - cold_count
                assert 129 <= plan["tail_after"] <= 384


@pytest.mark.parametrize("cold,tail,keep,first,message", [
    (-256, 129, True, False, "counts"),
    (1, 129, True, False, "counts"),
    (0, 128, True, False, "counts"),
    (0, 385, True, False, "counts"),
    (0, 384, True, True, "counts"),
    (0, 128, False, True, "first update"),
    (0, 129, 0.5, False, "final bool"),
])
def test_local_plan_rejects_wrong_profile_or_nonfinal_decision(cold, tail, keep, first, message):
    with pytest.raises(ValueError, match=message):
        paged.plan_native_local_update(cold, tail, keep, first_update=first)


@pytest.mark.parametrize("kind,message", [
    ("keep_dtype", "keep must be CPU bool"),
    ("keep_shape", "keep must be CPU bool"),
    ("call", "call index"),
    ("mature", "mature position"),
    ("position", "new position"),
    ("first_drop", "first update cannot drop"),
    ("capacity", "append reservation"),
    ("new_shape", "new K/V"),
    ("new_dtype", "new K/V"),
])
def test_native_batch_rejects_bad_task_headers_before_any_write(kind, message):
    keys, values = source(162, heads=8, dim=2)
    selected, protected = native_batch_initial_snapshot(160)
    state = paged.NativeBatchPagedKV.create(keys[:, :, :160].contiguous(), values[:, :, :160].contiguous(),
                                           selected, protected, max_append=0 if kind == "capacity" else 2)
    keep, call, mature, position = torch.ones(8, dtype=torch.bool), 1, None, 160
    if kind == "keep_dtype":
        keep = keep.to(torch.int64)
    elif kind == "keep_shape":
        keep = keep[:-1]
    elif kind == "call":
        call = 2
    elif kind == "mature":
        mature = 31
    elif kind == "position":
        position = 159
    elif kind == "first_drop":
        keep[3] = False
    new_k, new_v = keys[:, :, 160:161].contiguous(), values[:, :, 160:161].contiguous()
    if kind == "new_shape":
        new_k, new_v = new_k[:, :-1].contiguous(), new_v[:, :-1].contiguous()
    elif kind == "new_dtype":
        new_k, new_v = new_k.double(), new_v.double()
    tensors = state.keys, state.values, state.block_table, state.lengths_cuda
    before = [x.clone() for x in tensors]
    accounting = state.accounting()
    with pytest.raises(ValueError, match=message):
        state.update_native(keep, new_k, new_v, position,
                            call_index=call, mature_position=mature)
    assert all(torch.equal(actual.view(torch.uint8), old.view(torch.uint8)) for actual, old in zip(tensors, before))
    assert state.accounting() == accounting


def test_native_batch_rejects_wrong_maturity_after_first_update_without_partial_write():
    keys, values = source(162, heads=8, dim=2)
    selected, protected = native_batch_initial_snapshot(160)
    state = paged.NativeBatchPagedKV.create(keys[:, :, :160].contiguous(), values[:, :, :160].contiguous(),
                                           selected, protected, max_append=2)
    keep = torch.ones(8, dtype=torch.bool)
    state.update_native(keep, keys[:, :, 160:161].contiguous(), values[:, :, 160:161].contiguous(), 160,
                        call_index=1, mature_position=None)
    tensors = state.keys, state.values, state.block_table, state.lengths_cuda
    before = [x.clone() for x in tensors]
    accounting = state.accounting()
    with pytest.raises(ValueError, match="mature position"):
        state.update_native(keep, keys[:, :, 161:162].contiguous(), values[:, :, 161:162].contiguous(), 161,
                            call_index=2, mature_position=31)  # Correct position is 161-129=32.
    assert all(torch.equal(actual.view(torch.uint8), old.view(torch.uint8)) for actual, old in zip(tensors, before))
    assert state.accounting() == accounting
