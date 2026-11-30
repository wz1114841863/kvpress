"""CPU checks that Paged profiling leaves the lifecycle and payload unchanged."""

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import weakref

import pytest
import torch


_spec = importlib.util.spec_from_file_location(
    "paged_profile_existing_tests", Path(__file__).with_name("test_sparse_kv_paged.py"),
)
existing = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(existing)
paged = existing.paged


def assert_same_state(plain, measured, keys, values, selected):
    existing.assert_exact(plain, keys, values, selected)
    existing.assert_exact(measured, keys, values, selected)
    assert plain.accounting() == measured.accounting()
    assert plain.seal_events == measured.seal_events
    assert torch.equal(plain.block_table, measured.block_table)
    for field in ("cold_positions", "tail_positions", "tail_protected"):
        assert all(torch.equal(a, b) for a, b in zip(getattr(plain, field), getattr(measured, field)))


@pytest.mark.parametrize("mixed", [False, True])
def test_profile_hooks_preserve_long_maturity_and_page_seal_lifecycle(mixed):
    initial, steps = 640, 258
    keys, values = existing.source(initial + steps)
    selected, protected = existing.snapshot(initial, mixed=mixed)
    calls = []

    def measure(label, function):
        calls.append(label)
        return function()

    source = (keys[:, :, :initial].contiguous(), values[:, :, :initial].contiguous())
    plain = paged.PagedKV.create(*source, selected, protected, max_append=steps)
    measured = paged.PagedKV.create(*source, selected, protected, max_append=steps, measure=measure)
    assert_same_state(plain, measured, *source, selected)
    assert {"cpu_init_plan", "init_allocate", "init_gather", "init_table_upload", "init_length_upload"} <= set(calls)
    calls.clear()
    saw_drop = saw_seal = False
    for step in range(1, steps + 1):
        extent = initial + step
        selected, protected = existing.snapshot(extent, current=True, mixed=mixed)
        old_tail = plain.tail_positions
        old_pages = plain.cold_pages
        witnesses = [(measured.keys[start:start + pages].clone(), measured.values[start:start + pages].clone())
                     for start, pages in zip(measured.page_starts, old_pages)]
        new_k, new_v = (raw[:, :, extent - 1:extent].contiguous() for raw in (keys, values))
        plain.update(selected, protected, new_k, new_v, (extent - 1,))
        result = measured.update(selected, protected, new_k, new_v, (extent - 1,), measure=measure)
        assert result is measured
        for start, pages, (before_k, before_v) in zip(measured.page_starts, old_pages, witnesses):
            assert torch.equal(measured.keys[start:start + pages], before_k)
            assert torch.equal(measured.values[start:start + pages], before_v)
        saw_drop |= any(bool((~selected[h].index_select(0, tail)).any()) for h, tail in enumerate(old_tail))
        saw_seal |= any(measured.last_sealed_pages)
        assert_same_state(plain, measured, keys[:, :, :extent], values[:, :, :extent], selected)
    assert saw_seal
    assert {"cpu_validate", "cpu_plan", "cpu_commit", "tail_concat", "tail_write", "length_upload"} <= set(calls)
    if mixed:
        assert saw_drop
        assert {"index_upload", "tail_gather"} <= set(calls)
    else:
        assert not saw_drop and "tail_gather" not in calls


def test_invalid_later_head_does_not_partially_update_under_profiling():
    keys, values = existing.source(601)
    selected, protected = existing.snapshot(600)
    labels = []

    def measure(label, function):
        labels.append(label)
        return function()

    state = paged.PagedKV.create(keys[:, :, :600].contiguous(), values[:, :, :600].contiguous(),
                                selected, protected, max_append=1, measure=measure)
    selected, protected = existing.snapshot(601, current=True)
    selected[1, int(state.cold_positions[1][0])] = False
    before_k, before_v, before_accounting = state.keys.clone(), state.values.clone(), state.accounting()
    labels.clear()
    with pytest.raises(ValueError, match="cannot be revoked"):
        state.update(selected, protected, keys[:, :, -1:].contiguous(), values[:, :, -1:].contiguous(),
                     (600,), measure=measure)
    assert torch.equal(state.keys.view(torch.uint8), before_k.view(torch.uint8))
    assert torch.equal(state.values.view(torch.uint8), before_v.view(torch.uint8))
    assert state.accounting() == before_accounting
    assert "cpu_validate" in labels and "cpu_plan" in labels
    assert not {"tail_gather", "tail_concat", "tail_write", "length_upload"} & set(labels)


def test_native_batch_profile_preserves_258_step_maturity_payload_and_seal():
    initial, steps = 640, 258
    keys, values = existing.source(initial + steps, heads=8, dim=3)
    selected, protected = existing.native_batch_initial_snapshot(initial)
    source = (keys[:, :, :initial].contiguous(), values[:, :, :initial].contiguous())
    plain = paged.NativeBatchPagedKV.create(*source, selected, protected, max_append=steps)
    measured = paged.NativeBatchPagedKV.create(*source, selected, protected, max_append=steps)
    original = keys.clone(), values.clone()
    expected_labels = [
        "cpu_update_validate", "keep_upload", "index_plan", "tail_gather", "tail_form",
        "valid_plan", "valid_rows_sync", "destination_plan", "tail_writeback",
        "gpu_state_commit", "cpu_update_commit",
    ]
    labels = []

    def measure(label, function):
        labels.append(label)
        return function()

    saw_keep = saw_drop = saw_seal = saw_decode_maturity = False
    for call in range(1, steps + 1):
        old_extent, extent = initial + call - 1, initial + call
        mature = None if call == 1 else old_extent - 129
        keep = torch.ones(8, dtype=torch.bool)
        if mature is not None:
            keep = (torch.arange(8) + call).remainder(3) != 0
            keep[0], keep[2], keep[3] = True, False, True
            saw_keep |= bool(keep.any())
            saw_drop |= bool((~keep).any())
        selected = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
        if mature is not None:
            assert bool(selected[:, mature].all())
            selected[:, mature] = keep
        if call == 130:
            assert mature == initial
            assert bool(selected[0, initial]) and not bool(selected[2, initial])
            saw_decode_maturity = True
        old_cold = measured.cold_pages
        witnesses = [(measured.keys[start:start + pages].clone(),
                      measured.values[start:start + pages].clone())
                     for start, pages in zip(measured.page_starts, old_cold)]
        new_k, new_v = (raw[:, :, old_extent:extent].contiguous() for raw in (keys, values))
        plain.update_native(keep, new_k, new_v, old_extent, call_index=call, mature_position=mature)
        labels.clear()
        result = measured.update_native(keep, new_k, new_v, old_extent,
            call_index=call, mature_position=mature, measure=measure)
        assert result is measured and labels == expected_labels
        existing.assert_native_batch_exact(measured, plain, keys[:, :, :extent], values[:, :, :extent], selected)
        assert measured.accounting() == plain.accounting()
        assert torch.equal(measured.block_table, plain.block_table)
        assert torch.equal(measured.position_pool, plain.position_pool)
        for start, pages, (before_k, before_v) in zip(measured.page_starts, old_cold, witnesses):
            assert torch.equal(measured.keys[start:start + pages].view(torch.uint8), before_k.view(torch.uint8))
            assert torch.equal(measured.values[start:start + pages].view(torch.uint8), before_v.view(torch.uint8))
        saw_seal |= old_cold != measured.cold_pages
    assert saw_keep and saw_drop and saw_seal and saw_decode_maturity
    assert torch.equal(keys, original[0]) and torch.equal(values, original[1])


@pytest.mark.parametrize("fault", ["call", "mature", "first_drop", "capacity"])
def test_native_batch_profile_rejects_bad_task_before_data_stages(fault):
    keys, values = existing.source(162, heads=8, dim=2)
    selected, protected = existing.native_batch_initial_snapshot(160)
    state = paged.NativeBatchPagedKV.create(keys[:, :, :160].contiguous(), values[:, :, :160].contiguous(),
        selected, protected, max_append=0 if fault == "capacity" else 2)
    keep, call, mature = torch.ones(8, dtype=torch.bool), 1, None
    if fault == "call":
        call = 2
    elif fault == "mature":
        mature = 31
    elif fault == "first_drop":
        keep[3] = False
    labels = []

    def measure(label, function):
        labels.append(label)
        return function()

    tensors = (state.keys, state.values, state.block_table, state.lengths_cuda, state.position_pool,
               state.cold_counts_cuda, state.tail_counts_cuda)
    before = [tensor.clone() for tensor in tensors]
    account = state.accounting()
    with pytest.raises(ValueError):
        state.update_native(keep, keys[:, :, 160:161].contiguous(), values[:, :, 160:161].contiguous(),
            160, call_index=call, mature_position=mature, measure=measure)
    assert labels == ["cpu_update_validate"]
    assert all(torch.equal(actual.view(torch.uint8), old.view(torch.uint8))
               for actual, old in zip(tensors, before))
    assert state.accounting() == account


@pytest.mark.parametrize("is_paged", [False, True])
def test_capacity_consumer_profile_preserves_gqa_full_table_and_readonly_arguments(monkeypatch, is_paged):
    # CPU plumbing with a mocked FA entry, not CUDA/Attention numerical evidence.
    spec = importlib.util.spec_from_file_location(
        "batch_profile_attention", Path(__file__).parents[1] / "kvpress/research/sparse_kv_attention.py",
    )
    attention = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(attention)
    query = torch.arange(32, dtype=torch.bfloat16).reshape(1, 8, 1, 4)
    shape = (5, 256, 1, 4) if is_paged else (2, 640, 1, 4)
    keys, values = torch.zeros(shape, dtype=query.dtype), torch.ones(shape, dtype=query.dtype)
    lengths = torch.tensor([513, 129], dtype=torch.int32)
    table = torch.tensor([[2, 1, 4, 3], [0, 3, 1, 4]], dtype=torch.int32) if is_paged else None
    tensors = [query, keys, values, lengths] + ([] if table is None else [table])
    before = [tensor.clone() for tensor in tensors]
    calls, labels = [], []

    def consume(q, cache_k, cache_v, **kwargs):
        calls.append((q, cache_k, cache_v, kwargs))
        return q.clone()

    def measure(label, function):
        labels.append(label)
        return function()

    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=consume))
    plain = attention.flash_capacity_cache_attention(query, keys, values, lengths, 0.5, block_table=table)
    measured = attention.flash_capacity_cache_attention(query, keys, values, lengths, 0.5,
                                                       block_table=table, measure=measure)
    assert torch.equal(plain, query) and torch.equal(measured, plain)
    assert labels == ["cpu_consumer_prepare", "consumer_query_layout", "attention", "cpu_consumer_output"]
    assert len(calls) == 2
    for q, cache_k, cache_v, kwargs in calls:
        assert q.shape == (2, 1, 4, 4)
        assert torch.equal(q.reshape_as(query), query)
        assert cache_k is keys and cache_v is values
        assert kwargs["cache_seqlens"] is lengths and kwargs["block_table"] is table
        assert kwargs["k"] is kwargs["v"] is kwargs["rotary_cos"] is kwargs["rotary_sin"] is None
        assert kwargs["softmax_scale"] == 0.5 and kwargs["causal"] is True
        assert kwargs["window_size"] == (-1, -1)
    assert all(torch.equal(actual, old) for actual, old in zip(tensors, before))


@pytest.mark.parametrize("consumer", ["varlen", "kvcache"])
def test_consumer_hooks_preserve_gqa_and_actual_metadata_plumbing_on_cpu(monkeypatch, consumer):
    # This checks CPU plumbing only. Shared CUDA validation and the FA kernel
    # are replaced; it does not claim that CPU execution validates real FA.
    spec = importlib.util.spec_from_file_location(
        "paged_profile_attention", Path(__file__).parents[1] / "kvpress/research/sparse_kv_attention.py",
    )
    attention = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(attention)
    query = torch.arange(8 * 4, dtype=torch.bfloat16).reshape(1, 8, 1, 4)
    keys = torch.zeros(5, 256, 1, 4, dtype=query.dtype)
    values = torch.ones_like(keys)
    lengths = torch.tensor([513, 129], dtype=torch.int32)
    table = torch.tensor([[2, 1, 4, 3], [0, 3, 1, 4]], dtype=torch.int32)
    calls, labels = [], []

    def consume(q, cache_k, cache_v, **kwargs):
        calls.append((q, cache_k, cache_v, kwargs))
        return q.clone()

    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(
        flash_attn_varlen_func=consume, flash_attn_with_kvcache=consume))
    monkeypatch.setattr(attention, "_cache_consumer_inputs", lambda *args, **kwargs: (2, 4, 4, 513))

    def measure(label, function):
        labels.append(label)
        return function()

    plain = attention.flash_paged_attention(query, keys, values, table, lengths, 0.5, consumer=consumer)
    measured = attention.flash_paged_attention(query, keys, values, table, lengths, 0.5,
                                               consumer=consumer, measure=measure)
    assert torch.equal(plain, query) and torch.equal(measured, plain)
    assert len(calls) == 2 and labels.count("attention") == 1
    for left, right in zip(calls[0][:3], calls[1][:3]):
        assert torch.equal(left, right)
    assert calls[0][3].keys() == calls[1][3].keys()
    for name, left in calls[0][3].items():
        right = calls[1][3][name]
        assert torch.equal(left, right) if isinstance(left, torch.Tensor) else left == right
    kwargs = calls[1][3]
    assert torch.equal(kwargs["block_table"], table[:, :3])
    assert kwargs["causal"] is True and kwargs["window_size"] == (-1, -1)
    assert {"consumer_query_layout", "cpu_consumer_output"} <= set(labels)
    if consumer == "varlen":
        assert calls[1][0].shape == (2, 4, 4)
        assert torch.equal(kwargs["cu_seqlens_q"], torch.tensor([0, 1, 2], dtype=torch.int32))
        assert torch.equal(kwargs["cu_seqlens_k"], torch.tensor([0, 513, 642], dtype=torch.int32))
        assert kwargs["max_seqlen_q"] == 1 and kwargs["max_seqlen_k"] == 513
        assert "consumer_metadata" in labels
    else:
        assert calls[1][0].shape == (2, 1, 4, 4)
        assert kwargs["k"] is kwargs["v"] is kwargs["rotary_cos"] is kwargs["rotary_sin"] is None
        assert torch.equal(kwargs["cache_seqlens"], lengths)


def profile_timing_helpers():
    spec = importlib.util.spec_from_file_location(
        "paged_profile_timing_helpers", Path(__file__).with_name("test_sparse_kv_persistent_timing.py"),
    )
    helpers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helpers)
    return helpers


def test_custom_paged_stage_classes_use_events_only_for_device_calls_without_stage_fences(monkeypatch):
    helpers = profile_timing_helpers()
    events = helpers.mock_events(monkeypatch)
    syncs = []
    monkeypatch.setattr(torch.cuda, "synchronize", lambda: syncs.append("initialization"))
    recorder = helpers.baseline.StageRecorder(2, cpu_stages={"cpu_plan"},
                                             gpu_stages={"tail_write", "consumer_length_sync"})
    for event in events:
        event.synchronize = lambda: syncs.append("unexpected_event_fence")
    assert len(events) == 4 and all(event.records == 1 for event in events)
    recorder.step = 130
    marker = object()
    assert recorder("cpu_plan", lambda: marker) is marker
    assert recorder.used == 0 and all(event.records == 1 for event in events)
    assert recorder("tail_write", lambda: marker) is marker
    assert recorder("consumer_length_sync", lambda: 513) == 513
    assert recorder.used == 2 and all(event.records == 2 for event in events)
    rows = recorder.resolve()
    assert [row["decode_call"] for row in rows] == [130, 130, 130]
    assert [row["cuda_interval_us"] for row in rows] == [None, 125, 125]
    assert all(row["host_wall_us"] >= 0 for row in rows)
    assert syncs == ["initialization"]
    with pytest.raises(ValueError, match="unregistered diagnostic stage"):
        recorder("cpu_selection", lambda: None)


def test_paged_profile_trial_retains_cpu_and_device_clocks_as_separate_fields(monkeypatch):
    helpers = profile_timing_helpers()
    helpers.mock_events(monkeypatch)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: None)
    spec = importlib.util.spec_from_file_location(
        "paged_profile_driver", Path(__file__).parents[1] / "tools/run_kvzap_incremental_reference.py",
    )
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    calls = []

    def control(*args):
        calls.append("control")
        return {"runtime": {"path": "paged"}, "output": None}

    def instrumented(layer, modules, measure):
        calls.append("instrumented")
        measure("cpu_plan", lambda: None)
        measure("tail_write", lambda: None)
        measure("consumer_length_sync", lambda: None)
        return {"runtime": {"path": "paged"}, "output": None}

    monkeypatch.setattr(driver, "run_candidate_sequence", control)
    monkeypatch.setattr(driver, "run_paged_profile_sequence", instrumented)
    monkeypatch.setattr(driver, "candidate_accounting", lambda runtime: {"written_bytes": 123})
    layer = {"initial": {"keys": torch.zeros(1, 2, 1, 1)}, "steps": [{}, {}]}
    plain = driver.paged_profile_trial(layer, None, "control")
    measured = driver.paged_profile_trial(layer, None, "instrumented")
    assert calls == ["control", "instrumented"]
    assert plain["accounting"] == measured["accounting"] == {"written_bytes": 123}
    assert plain["whole_cuda_interval_us"] == measured["whole_cuda_interval_us"] == 125
    assert "stage_totals" not in plain
    assert measured["pure_cpu_host_us"] == measured["stage_totals"]["cpu_plan"]["host_wall_us"]
    assert measured["stage_totals"]["cpu_plan"]["cuda_interval_us"] is None
    assert measured["stage_totals"]["tail_write"]["cuda_interval_us"] == 125
    assert measured["stage_totals"]["consumer_length_sync"]["cuda_interval_us"] == 125


@pytest.fixture(scope="module")
def frozen_paged():
    path = Path(__file__).parents[1] / (
        "analysis/experiments/co_design_kvzap_paged_profile_20261117_r2/received/code/"
        "kvpress/research/sparse_kv_paged.py"
    )
    if not path.exists():
        pytest.skip("frozen Paged profile source is not present in this checkout")
    spec = importlib.util.spec_from_file_location("frozen_paged_before_cpu_dedup", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("counts", [(0, 0, 0, 0), (0, 1, 128, 512)])
def test_snapshot_accepts_each_heads_actual_contiguous_suffix(counts, frozen_paged):
    protected = torch.zeros(4, 512, dtype=torch.bool)
    for head, count in enumerate(counts):
        if count:
            protected[head, -count:] = True
    selected = torch.ones_like(protected)
    assert paged._snapshot(selected, protected, 4, 512) == counts
    assert frozen_paged._snapshot(selected, protected, 4, 512) == counts


@pytest.mark.parametrize("kind", ["gap", "unselected"])
def test_snapshot_rejects_invalid_protection_like_frozen_reference(kind, frozen_paged):
    selected = torch.ones(2, 8, dtype=torch.bool)
    protected = torch.zeros_like(selected)
    protected[1, -2:] = True
    if kind == "gap":
        protected[1, -2] = False
        protected[1, 0] = True
    else:
        selected[1, -1] = False
    errors = []
    for module in (frozen_paged, paged):
        with pytest.raises(ValueError) as error:
            module._snapshot(selected, protected, 2, 8)
        errors.append(str(error.value))
    assert errors[0] == errors[1]


@pytest.mark.parametrize("initial", [255, 256])
def test_count_reuse_preserves_empty_tail_all_keep_and_multi_record_append(initial, frozen_paged):
    keys, values = existing.source(initial + 5)
    selected = torch.ones(2, initial, dtype=torch.bool)
    selected[0] = False
    protected = torch.zeros_like(selected)
    states = [module.PagedKV.create(keys[:, :, :initial].contiguous(), values[:, :, :initial].contiguous(),
                                   selected, protected, max_append=5)
              for module in (frozen_paged, paged)]
    assert len(states[1].tail_positions[0]) == 0
    if initial == 256:
        assert len(states[1].tail_positions[1]) == 0 and states[1].cold_pages[1] == 1
    extent = initial
    saw_seal = False
    for count in (2, 1, 2):
        selected = torch.cat((selected, torch.ones(2, count, dtype=torch.bool)), dim=1)
        protected = torch.zeros_like(selected)
        protected[:, -count:] = True
        positions = tuple(range(extent, extent + count))
        new_k, new_v = (raw[:, :, extent:extent + count].contiguous() for raw in (keys, values))
        extent += count
        for state in states:
            state.update(selected, protected, new_k, new_v, positions)
            assert state.last_copy_bytes["tail_gather"] == 0
        saw_seal |= any(states[1].last_sealed_pages)
        assert_same_state(*states, keys[:, :, :extent], values[:, :, :extent], selected)
    if initial == 255:
        assert saw_seal


@pytest.mark.parametrize("mixed", [False, True])
def test_cpu_dedup_matches_frozen_maturity_seals_and_data_operation_sequence(mixed, frozen_paged):
    initial, steps = 640, 258
    keys, values = existing.source(initial + steps)
    selected, protected = existing.snapshot(initial, mixed=mixed)
    labels = [[], []]

    def recorder(target):
        def measure(label, function):
            target.append(label)
            return function()
        return measure

    measures = [recorder(target) for target in labels]
    states = [module.PagedKV.create(keys[:, :, :initial].contiguous(), values[:, :, :initial].contiguous(),
                                   selected, protected, max_append=steps, measure=measure)
              for module, measure in zip((frozen_paged, paged), measures)]
    device_stages = {"init_allocate", "init_index_upload", "init_gather", "init_table_upload",
                     "init_length_upload", "index_upload", "tail_gather", "tail_concat", "tail_write", "length_upload"}
    assert [x for x in labels[0] if x in device_stages] == [x for x in labels[1] if x in device_stages]
    saw_drop = saw_seal = False
    for step in range(1, steps + 1):
        extent = initial + step
        selected, protected = existing.snapshot(extent, current=True, mixed=mixed)
        old_tail = states[1].tail_positions
        saw_drop |= any(bool((~selected[h].index_select(0, tail)).any()) for h, tail in enumerate(old_tail))
        new_k, new_v = (raw[:, :, extent - 1:extent].contiguous() for raw in (keys, values))
        for state, measure, target in zip(states, measures, labels):
            target.clear()
            state.update(selected, protected, new_k, new_v, (extent - 1,), measure=measure)
        assert [x for x in labels[0] if x in device_stages] == [x for x in labels[1] if x in device_stages]
        assert_same_state(*states, keys[:, :, :extent], values[:, :, :extent], selected)
        saw_seal |= any(states[1].last_sealed_pages)
    assert saw_seal and saw_drop == mixed


@pytest.mark.parametrize("kind", ["sealed", "mature_tail", "resurrection", "reprotect", "gap", "capacity", "identity"])
def test_cpu_dedup_rejects_old_invalid_inputs_without_partial_write(kind, frozen_paged):
    keys, values = existing.source(602)
    selected, protected = existing.snapshot(600, mixed=kind == "resurrection")
    states = [module.PagedKV.create(keys[:, :, :600].contiguous(), values[:, :, :600].contiguous(),
                                   selected, protected, max_append=1 if kind == "capacity" else 2)
              for module in (frozen_paged, paged)]
    extent = 601
    if kind in {"reprotect", "capacity"}:
        selected, protected = existing.snapshot(601, window=100 if kind == "reprotect" else 128)
        for state in states:
            state.update(selected, protected, keys[:, :, 600:601].contiguous(), values[:, :, 600:601].contiguous(), (600,))
        extent = 602
    selected, protected = existing.snapshot(extent, current=True, mixed=kind == "resurrection")
    if kind == "sealed":
        selected[1, int(states[1].cold_positions[1][0])] = False
    elif kind == "mature_tail":
        selected[1, int(states[1].tail_positions[1][0])] = False
    elif kind == "resurrection":
        selected[1, 0] = True
    elif kind == "gap":
        protected[1, -2] = False
        protected[1, 100] = True
    new_k, new_v = (raw[:, :, extent - 1:extent].contiguous() for raw in (keys, values))
    positions = (599,) if kind == "identity" else (extent - 1,)
    errors = []
    for state in states:
        before = state.keys.clone(), state.values.clone(), state.accounting()
        with pytest.raises(ValueError) as error:
            state.update(selected, protected, new_k, new_v, positions)
        errors.append(str(error.value))
        assert torch.equal(state.keys.view(torch.uint8), before[0].view(torch.uint8))
        assert torch.equal(state.values.view(torch.uint8), before[1].view(torch.uint8))
        assert state.accounting() == before[2]
    assert errors[0] == errors[1]


def incremental_timing_helpers():
    spec = importlib.util.spec_from_file_location(
        "paged_cpu_compare_timing_helpers", Path(__file__).with_name("test_kvzap_incremental_timing.py"),
    )
    helpers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helpers)
    return helpers


def test_cpu_comparison_uses_explicit_alternating_fresh_variants_with_fixed_capacity(monkeypatch):
    helpers = incremental_timing_helpers()
    driver = helpers.reference
    events, actions = helpers.fake_cuda_events(monkeypatch)
    names = driver.CPU_COMPARE_PATHS
    orders = [list(names if i % 2 == 0 else names[::-1]) for i in range(4)]
    calls, states = [], []

    class State:
        pass

    def run(layer, path, n, modules, checkpoint=None):
        assert layer["max_append"] == 257 and n == 4
        assert path in names and all(reference() is None for reference in states)
        state = State()
        states.append(weakref.ref(state))
        calls.append(path)
        if checkpoint is not None:
            assert events and all(event.records >= 1 for event in events)
            for number in (0, 1, 2, 3, 4):
                checkpoint(number)
        return {"runtime": {"path": path, "state": state}, "output": None}

    def unused_default(*args, **kwargs):
        pytest.fail("explicit comparison runner was ignored")

    monkeypatch.setattr(driver, "run_candidate_sequence", unused_default)
    monkeypatch.setattr(driver, "candidate_accounting", lambda runtime: {"capacity": 257})
    summary, groups, initial = driver.measure_sequences(
        helpers.tiny_layer(), [1, 4], {}, 1, 4, paths=names, runner=run, orders=orders,
    )
    assert calls == list(names) + [name for order in orders for name in order]
    assert len(events) == 4 * 2 * 4 and actions.count("empty") == 4 * 2
    assert all(reference() is None for reference in states)
    assert set(summary) == set(initial) == set(names)
    assert [group["order"] for group in groups] == orders
    for group in groups:
        assert [sample["path"] for sample in group["samples"]] == group["order"]
        for sample in group["samples"]:
            assert sample["accounting"] == {"capacity": 257}
            assert sample["initialization"]["decode_calls"] == 0
            assert [row["decode_calls"] for row in sample["prefixes"]] == [1, 4]
            assert all(row["cuda_interval_us"] == 250 for row in sample["prefixes"])
    assert driver.PATHS == ("full", "boolean", "index", "tensor_concat", "paged")


def test_frozen_cpu_variant_changes_only_paged_module_without_global_replacement(frozen_paged):
    driver = incremental_timing_helpers().reference
    modules = {"paged": paged, "attention": object(), "ops": object(), "persistent": object()}
    original_class = paged.PagedKV
    original_global = sys.modules.get("kvzap_cpu_reference_paged")
    reference = driver.load_reference_paged(modules, Path(frozen_paged.__file__))
    another = driver.load_reference_paged(modules, Path(frozen_paged.__file__))
    assert reference.keys() == modules.keys()
    assert modules["paged"] is paged and paged.PagedKV is original_class
    assert reference["paged"].PagedKV is not original_class
    assert reference["paged"].PagedKV is not another["paged"].PagedKV
    assert all(reference[name] is modules[name] for name in modules if name != "paged")
    assert sys.modules.get("kvzap_cpu_reference_paged") is original_global
