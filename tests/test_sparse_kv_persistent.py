"""Focused CPU checks for persistent updates, without a model or FA dependency."""

import importlib.util
from pathlib import Path
import sys

import pytest
import torch


_spec = importlib.util.spec_from_file_location(
    "sparse_kv_persistent", Path(__file__).parents[1] / "kvpress/research/sparse_kv_persistent.py"
)
persistent = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = persistent
_spec.loader.exec_module(persistent)


def source(tokens=5):
    # Each head/position/component has a distinguishable, exactly representable value.
    k = torch.arange(2 * tokens * 2, dtype=torch.float32).reshape(1, 2, tokens, 2)
    return k, k + 100


def fake_flatten_helper(cache, new_rows, lengths, offsets):
    """CPU oracle for the external ABI, never evidence of CUDA execution."""
    assert lengths.dtype == offsets.dtype == torch.int32
    counts, starts = lengths.tolist(), offsets.tolist()
    assert starts == [0, *torch.tensor(counts).cumsum(0).tolist()]
    return torch.cat([torch.cat((cache[starts[h]:starts[h + 1]], new_rows[h:h + 1]))
                      for h in range(len(counts))])


def expected(k, v, selected):
    return tuple(torch.cat([x[0, h, selected[h]] for h in range(2)]).unsqueeze(1) for x in (k, v))


def test_initial_packing_preserves_unequal_head_positions_and_values():
    k, v = source()
    mask = torch.tensor([[True, False, True, False, True], [False, True, True, True, True]])
    state = persistent.pack_initial(k, v, mask)
    assert state.lengths == (3, 4)
    assert state.positions == state.serials == ((0, 2, 4), (1, 2, 3, 4))
    ek, ev = expected(k, v, mask)
    assert torch.equal(state.keys, ek) and torch.equal(state.values, ev)
    assert state.copy_bytes["initial_gather"] == 7 * 2 * 4 * 2


def test_multiple_updates_only_need_previous_packed_data_and_new_records():
    k, v = source(7)
    # Initialize at a post-hook boundary. Head 0 already dropped record 1.
    initial = torch.tensor([[True, False, True, True], [True, True, True, True]])
    state = persistent.pack_initial(k[:, :, :4].contiguous(), v[:, :, :4].contiguous(), initial)
    snapshots = [
        torch.tensor([[True, False, True, True, True], [False, True, True, True, True]]),
        torch.tensor([[True, False, False, True, True, True], [False, True, True, True, True, True]]),
        torch.tensor([[True, False, False, True, True, True, True], [False, True, False, True, True, True, True]]),
    ]
    for position, selected in enumerate(snapshots, 4):
        selectors = persistent.transition_selection(state.positions, selected, (position,))
        previous = state
        old_keys = state.keys.clone()
        state = persistent.update_packed(
            state, selectors, k[:, :, position:position + 1].contiguous(),
            v[:, :, position:position + 1].contiguous(), (position,),
        )
        ek, ev = expected(k[:, :, :position + 1], v[:, :, :position + 1], selected)
        assert torch.equal(state.keys, ek) and torch.equal(state.values, ev)
        assert state.positions == tuple(tuple(torch.where(row)[0].tolist()) for row in selected)
        assert state.keys.is_contiguous() and state.values.is_contiguous()
        assert state.keys.data_ptr() != previous.keys.data_ptr()
        assert torch.equal(previous.keys, old_keys)
        # This intentionally simple representation copies retained history through
        # head concat and final flattening; persistence is not zero-copy append.
        payload = state.keys.numel() * state.keys.element_size() * 2
        assert state.copy_bytes["head_concat"] == state.copy_bytes["flatten_concat"] == payload


def test_all_keep_uses_no_old_filter_copy_but_still_copies_history():
    k, v = source(4)
    state = persistent.pack_initial(k[:, :, :3].contiguous(), v[:, :, :3].contiguous(), torch.ones(2, 3, dtype=torch.bool))
    selected = torch.ones(2, 4, dtype=torch.bool)
    state = persistent.update_packed(
        state, persistent.transition_selection(state.positions, selected, (3,)),
        k[:, :, 3:].contiguous(), v[:, :, 3:].contiguous(), (3,),
    )
    assert state.copy_bytes["old_filter"] == 0
    assert state.copy_bytes["head_concat"] > 0
    ek, ev = expected(k, v, selected)
    assert torch.equal(state.keys, ek) and torch.equal(state.values, ev)


def test_transition_rejects_resurrection_of_missing_historical_record():
    with pytest.raises(ValueError, match="cannot resurrect"):
        persistent.transition_selection(((0, 2), (0, 1, 2)), torch.ones(2, 4, dtype=torch.bool), (3,))


def test_transition_rejects_unselected_new_protected_record():
    selected = torch.ones(2, 4, dtype=torch.bool)
    selected[1, 3] = False
    with pytest.raises(ValueError, match="protected and selected"):
        persistent.transition_selection(((0, 1, 2), (0, 1, 2)), selected, (3,))


def test_filtered_copy_count_and_empty_old_head_are_exact():
    k, v = source(3)
    initial = torch.tensor([[True, True], [True, False]])
    state = persistent.pack_initial(k[:, :, :2].contiguous(), v[:, :, :2].contiguous(), initial)
    selected = torch.tensor([[False, True, True], [False, False, True]])
    state = persistent.update_packed(
        state, persistent.transition_selection(state.positions, selected, (2,)),
        k[:, :, 2:].contiguous(), v[:, :, 2:].contiguous(), (2,),
    )
    assert state.positions == ((1, 2), (2,))
    assert state.copy_bytes["old_filter"] == 1 * 2 * 4 * 2
    ek, ev = expected(k, v, selected)
    assert torch.equal(state.keys, ek) and torch.equal(state.values, ev)


@pytest.mark.parametrize("drop_heads", [(), (0,), (0, 1)])
def test_optional_stage_measurement_preserves_update_and_conditional_order(drop_heads):
    k, v = source(5)
    previous = persistent.pack_initial(
        k[:, :, :4].contiguous(), v[:, :, :4].contiguous(), torch.ones(2, 4, dtype=torch.bool),
    )
    selected = torch.ones(2, 5, dtype=torch.bool)
    for head in drop_heads:
        selected[head, head + 1] = False
    selectors = persistent.transition_selection(previous.positions, selected, (4,))
    args = (previous, selectors, k[:, :, 4:].contiguous(), v[:, :, 4:].contiguous(), (4,))
    ordinary = persistent.update_packed(*args)
    calls = []

    def measure(label, function):
        calls.append(label)
        return function()

    measured = persistent.update_packed(*args, measure=measure)
    assert torch.equal(measured.keys, ordinary.keys)
    assert torch.equal(measured.values, ordinary.values)
    assert measured.positions == ordinary.positions
    assert measured.lengths == ordinary.lengths
    assert measured.copy_bytes == ordinary.copy_bytes
    expected_calls = []
    for head in range(2):
        expected_calls.append("cpu_index_processing")
        if head in drop_heads:
            expected_calls.extend(("index_upload", "old_filter"))
        expected_calls.extend(("cpu_position_update", "head_concat"))
    expected_calls.append("flatten_concat")
    assert calls == expected_calls
    assert previous.positions == (tuple(range(4)), tuple(range(4)))
    assert torch.equal(previous.keys, torch.cat([k[0, h, :4] for h in range(2)]).unsqueeze(1))


def test_optional_stage_measurement_does_not_hide_invalid_new_record_order():
    k, v = source(4)
    previous = persistent.pack_initial(
        k[:, :, :3].contiguous(), v[:, :, :3].contiguous(), torch.ones(2, 3, dtype=torch.bool),
    )
    selectors = (torch.ones(3, dtype=torch.bool),) * 2
    for measure in (None, lambda label, function: function()):
        with pytest.raises(ValueError, match="new record identities"):
            persistent.update_packed(
                previous, selectors, k[:, :, 3:].contiguous(), v[:, :, 3:].contiguous(), (2,), measure=measure,
            )


@pytest.mark.parametrize("scenario", ["mixed", "all_keep", "empty_old", "multi_new"])
def test_tensor_positions_match_python_reference_across_updates(scenario):
    k, v = source(8)
    selected = torch.tensor([[True, False, True, True], [True, True, True, True]])
    python_state = persistent.pack_initial(k[:, :, :4].contiguous(), v[:, :, :4].contiguous(), selected)
    tensor_state = persistent.pack_initial(
        k[:, :, :4].contiguous(), v[:, :, :4].contiguous(), selected, position_mode="tensor",
    )
    assert tensor_state.serials is tensor_state.positions
    assert all(row.dtype == torch.int64 and row.device.type == "cpu" for row in tensor_state.positions)
    assert tuple(tuple(row.tolist()) for row in tensor_state.positions) == python_state.positions
    assert tensor_state.lengths == python_state.lengths
    assert tensor_state.copy_bytes == python_state.copy_bytes
    assert torch.equal(tensor_state.keys, python_state.keys)
    assert torch.equal(tensor_state.values, python_state.values)
    schedules = {
        "mixed": [((4,), ((0, 2), (1, 0))), ((5,), ((0, 3), (1, 1))), ((6,), ())],
        "all_keep": [((4,), ()), ((5,), ()), ((6,), ())],
        "empty_old": [((4,), tuple((h, p) for h in range(2) for p in range(4))),
                      ((5,), ((0, 4),))],
        "multi_new": [((4, 5), ((0, 0), (1, 2))), ((6, 7), ((0, 2), (0, 3), (1, 0), (1, 1)))],
    }
    for new_positions, drops in schedules[scenario]:
        selected = torch.cat((selected, torch.ones(2, len(new_positions), dtype=torch.bool)), dim=1)
        for head, position in drops:
            selected[head, position] = False
        python_selectors = persistent.transition_selection(python_state.positions, selected, new_positions)
        tensor_selectors = persistent.transition_selection(tensor_state.positions, selected, new_positions)
        assert all(torch.equal(a, b) for a, b in zip(python_selectors, tensor_selectors))
        previous = tensor_state
        old_keys = previous.keys.clone()
        old_positions = tuple(row.clone() for row in previous.positions)
        start, end = new_positions[0], new_positions[-1] + 1
        new_k, new_v = k[:, :, start:end].contiguous(), v[:, :, start:end].contiguous()
        python_state = persistent.update_packed(python_state, python_selectors, new_k, new_v, new_positions)
        tensor_state = persistent.update_packed(tensor_state, tensor_selectors, new_k, new_v, new_positions)
        expected_k, expected_v = expected(k[:, :, :end], v[:, :, :end], selected)
        assert torch.equal(tensor_state.keys, python_state.keys) and torch.equal(tensor_state.keys, expected_k)
        assert torch.equal(tensor_state.values, python_state.values) and torch.equal(tensor_state.values, expected_v)
        assert tuple(tuple(row.tolist()) for row in tensor_state.positions) == python_state.positions
        assert tensor_state.serials is tensor_state.positions
        assert tensor_state.lengths == python_state.lengths
        assert tensor_state.copy_bytes == python_state.copy_bytes
        assert tensor_state.keys.is_contiguous() and tensor_state.values.is_contiguous()
        assert tensor_state.keys.data_ptr() != previous.keys.data_ptr()
        assert torch.equal(previous.keys, old_keys)
        assert all(torch.equal(a, b) for a, b in zip(previous.positions, old_positions))


def test_tensor_positions_reject_resurrection_and_unselected_new_record():
    missing_positions = (torch.tensor([0, 2]), torch.tensor([0, 1, 2]))
    with pytest.raises(ValueError, match="cannot resurrect"):
        persistent.transition_selection(missing_positions, torch.ones(2, 4, dtype=torch.bool), (3,))
    positions = (torch.arange(3), torch.arange(3))
    selected = torch.ones(2, 4, dtype=torch.bool)
    selected[1, 3] = False
    with pytest.raises(ValueError, match="protected and selected"):
        persistent.transition_selection(positions, selected, (3,))


@pytest.mark.parametrize("positions", [(0, 0, 2), (2, 0, 1), (-1, 1, 2), (0, 1, 3)])
def test_tensor_positions_reject_duplicate_unordered_or_out_of_domain_ids(positions):
    previous_positions = (torch.tensor(positions), torch.arange(3))
    with pytest.raises(ValueError):
        persistent.transition_selection(previous_positions, torch.ones(2, 4, dtype=torch.bool), (3,))


@pytest.mark.parametrize("drop_heads", [(), (0,), (0, 1)])
def test_tensor_position_measurement_matches_plain_update_and_copy_counts(drop_heads):
    k, v = source(5)
    previous = persistent.pack_initial(
        k[:, :, :4].contiguous(), v[:, :, :4].contiguous(), torch.ones(2, 4, dtype=torch.bool),
        position_mode="tensor",
    )
    selected = torch.ones(2, 5, dtype=torch.bool)
    for head in drop_heads:
        selected[head, head + 1] = False
    selectors = persistent.transition_selection(previous.positions, selected, (4,))
    args = (previous, selectors, k[:, :, 4:].contiguous(), v[:, :, 4:].contiguous(), (4,))
    ordinary = persistent.update_packed(*args)
    calls = []

    def measure(label, function):
        calls.append(label)
        return function()

    measured = persistent.update_packed(*args, measure=measure)
    assert torch.equal(measured.keys, ordinary.keys) and torch.equal(measured.values, ordinary.values)
    assert all(torch.equal(a, b) for a, b in zip(measured.positions, ordinary.positions))
    assert measured.lengths == ordinary.lengths
    assert measured.copy_bytes == ordinary.copy_bytes
    expected_calls = []
    for head in range(2):
        expected_calls.append("cpu_index_processing")
        if head in drop_heads:
            expected_calls.extend(("index_upload", "old_filter"))
        expected_calls.extend(("cpu_position_update", "head_concat"))
    assert calls == expected_calls + ["flatten_concat"]
    assert all(torch.equal(row, torch.arange(4)) for row in previous.positions)


@pytest.mark.parametrize("backend", ["torch", "helper"])
def test_native_257_updates_preserve_raw_records_and_deferred_drop(monkeypatch, backend):
    # Long synthetic coverage of both newborn KEEP/DROP. This is a CPU ABI
    # substitute, not a real helper/GPU/algorithm-quality test.
    calls = []

    def helper(cache, new_rows, lengths, offsets):
        calls.append((cache.data_ptr(), lengths.data_ptr(), offsets.data_ptr(), lengths.clone(), offsets.clone()))
        return fake_flatten_helper(cache, new_rows, lengths, offsets)

    monkeypatch.setattr(persistent, "_check_helper_device", lambda keys: None)
    monkeypatch.setattr(persistent, "_append_flatten_cuda", helper)
    initial_tokens, steps = 300, 257
    k, v = source(initial_tokens + steps)
    selected = torch.ones(2, initial_tokens, dtype=torch.bool)
    selected[0, :initial_tokens - 128:2] = False
    state = persistent.pack_initial(k[:, :, :initial_tokens].contiguous(), v[:, :, :initial_tokens].contiguous(),
                                    selected, position_mode="tensor")
    post = selected
    for call in range(1, steps + 1):
        position = initial_tokens + call - 1
        selected = torch.cat((post, torch.ones(2, 1, dtype=torch.bool)), dim=1)
        mature = None if call == 1 else position - 129
        keep = torch.ones(2, dtype=torch.bool) if mature is None else selected[:, mature].contiguous()
        old_k, old_v = state.keys.clone(), state.values.clone()
        previous = state
        before_calls = len(calls)
        state, cu_k, uploads = persistent.update_native_packed(
            previous, keep, k[:, :, position:position + 1].contiguous(), v[:, :, position:position + 1].contiguous(),
            position, mature_position=mature, append_backend=backend)
        expected_k, expected_v = expected(k[:, :, :position + 1], v[:, :, :position + 1], selected)
        assert torch.equal(state.keys, expected_k) and torch.equal(state.values, expected_v)
        assert all(torch.equal(pos, torch.where(mask)[0]) for pos, mask in zip(state.positions, selected))
        assert state.lengths == tuple(selected.sum(1).tolist())
        assert cu_k.dtype == torch.int32 and cu_k.tolist() == [0, *selected.sum(1).cumsum(0).tolist()]
        assert torch.equal(previous.keys, old_k) and torch.equal(previous.values, old_v)
        kept_old = sum(state.lengths) - 2
        pair_bytes = 2 * 4 * 2
        assert state.copy_bytes["old_filter"] == (0 if bool(keep.all()) else kept_old * pair_bytes)
        assert uploads["index"] == (0 if bool(keep.all()) else kept_old * 8)
        assert uploads["lengths_offsets"] == (2 + 2 * 3) * 4
        payload = sum(state.lengths) * pair_bytes
        if backend == "helper":
            assert len(calls) == before_calls + 2
            first, second = calls[-2:]
            assert first[1:3] == second[1:3]  # Exactly the same K/V metadata storage.
            assert first[3].tolist() == [n - 1 for n in state.lengths]
            assert torch.equal(first[3], second[3]) and torch.equal(first[4], second[4])
            if bool(keep.all()):
                assert first[0] == previous.keys.data_ptr() and second[0] == previous.values.data_ptr()
            assert state.copy_bytes["helper_append"] == payload
            assert state.copy_bytes["head_concat"] == state.copy_bytes["flatten_concat"] == 0
        else:
            assert state.copy_bytes["helper_append"] == 0
            assert state.copy_bytes["head_concat"] == state.copy_bytes["flatten_concat"] == payload
        # The NEW decision is after the above Attention set, visible next step.
        post = selected.clone()
        post[:, position + 1 - 129] = torch.tensor([call % 2 == 0, call % 3 != 0])


@pytest.mark.parametrize("fault", ["first_drop", "mature_boundary", "mature_rank", "new_position", "shape"])
def test_native_update_rejects_misaligned_record_and_boundary(fault):
    k, v = source(303)
    previous = persistent.pack_initial(k[:, :, :301].contiguous(), v[:, :, :301].contiguous(),
                                      torch.ones(2, 301, dtype=torch.bool), position_mode="tensor")
    keep, mature, position = torch.tensor([False, True]), 172, 301
    if fault == "first_drop":
        mature = None
    elif fault == "mature_boundary":
        mature += 1
    elif fault == "mature_rank":
        previous.positions[0][172] = 171
    elif fault == "new_position":
        position, mature = 302, 173
    else:
        keep = torch.ones(3, dtype=torch.bool)
    with pytest.raises(ValueError):
        persistent.update_native_packed(previous, keep, k[:, :, 301:302].contiguous(),
                                        v[:, :, 301:302].contiguous(), position,
                                        mature_position=mature, append_backend="torch")


def test_real_helper_guard_rejects_cpu_and_nondefault_or_wrong_device(monkeypatch):
    from types import SimpleNamespace

    with pytest.raises(ValueError, match="CUDA BF16"):
        persistent._check_helper_device(torch.zeros(1, 8, 1, 128, dtype=torch.bfloat16))
    keys = SimpleNamespace(device=torch.device("cuda:0"), dtype=torch.bfloat16, shape=(1, 8, 1, 128))
    monkeypatch.setattr(torch.cuda, "current_device", lambda: 0)
    monkeypatch.setattr(torch.cuda, "default_stream", lambda device: "default")
    monkeypatch.setattr(torch.cuda, "current_stream", lambda device: "other")
    with pytest.raises(ValueError, match="default CUDA stream"):
        persistent._check_helper_device(keys)
    monkeypatch.setattr(torch.cuda, "current_stream", lambda device: "default")
    persistent._check_helper_device(keys)
    monkeypatch.setattr(torch.cuda, "current_device", lambda: 1)
    with pytest.raises(ValueError, match="matching device"):
        persistent._check_helper_device(keys)


@pytest.mark.parametrize("write_mode", ["concat", "direct"])
def test_tensor_positions_reject_invalid_new_order_in_plain_and_hooked_updates(write_mode):
    k, v = source(4)
    previous = persistent.pack_initial(
        k[:, :, :3].contiguous(), v[:, :, :3].contiguous(), torch.ones(2, 3, dtype=torch.bool),
        position_mode="tensor",
    )
    for measure in (None, lambda label, function: function()):
        with pytest.raises(ValueError, match="new record identities"):
            persistent.update_packed(
                previous, (torch.ones(3, dtype=torch.bool),) * 2,
                k[:, :, 3:].contiguous(), v[:, :, 3:].contiguous(), (2,), measure=measure,
                write_mode=write_mode,
            )


@pytest.mark.parametrize("scenario", ["all_keep", "partial", "empty_old", "multi_new"])
def test_direct_write_matches_concat_with_single_output_payload(scenario):
    k, v = source(8)
    source_k, source_v = k.clone(), v.clone()
    selected = torch.tensor([[True, False, True, True], [True, True, True, True]])
    concat_state = persistent.pack_initial(
        k[:, :, :4].contiguous(), v[:, :, :4].contiguous(), selected, position_mode="tensor",
    )
    direct_state = concat_state
    schedules = {
        "all_keep": [((4,), ()), ((5,), ())],
        "partial": [((4,), ((0, 2), (1, 0))), ((5,), ((0, 3), (1, 1)))],
        "empty_old": [((4,), tuple((h, p) for h in range(2) for p in range(4))),
                      ((5,), ((0, 4),))],
        "multi_new": [((4, 5), ((0, 0), (1, 2))), ((6, 7), ((0, 2), (0, 3), (1, 0), (1, 1)))],
    }
    for new_positions, drops in schedules[scenario]:
        selected = torch.cat((selected, torch.ones(2, len(new_positions), dtype=torch.bool)), dim=1)
        for head, position in drops:
            selected[head, position] = False
        concat_selectors = persistent.transition_selection(concat_state.positions, selected, new_positions)
        direct_selectors = persistent.transition_selection(direct_state.positions, selected, new_positions)
        assert all(torch.equal(a, b) for a, b in zip(concat_selectors, direct_selectors))
        previous = direct_state
        old_k, old_v = previous.keys.clone(), previous.values.clone()
        old_positions = tuple(row.clone() for row in previous.positions)
        start, end = new_positions[0], new_positions[-1] + 1
        new_k, new_v = k[:, :, start:end].contiguous(), v[:, :, start:end].contiguous()
        new_k_before, new_v_before = new_k.clone(), new_v.clone()
        concat_state = persistent.update_packed(
            concat_state, concat_selectors, new_k, new_v, new_positions,
        )
        direct_state = persistent.update_packed(
            direct_state, direct_selectors, new_k, new_v, new_positions, write_mode="direct",
        )
        expected_k, expected_v = expected(k[:, :, :end], v[:, :, :end], selected)
        assert torch.equal(direct_state.keys, concat_state.keys) and torch.equal(direct_state.keys, expected_k)
        assert torch.equal(direct_state.values, concat_state.values) and torch.equal(direct_state.values, expected_v)
        assert all(torch.equal(a, b) for a, b in zip(direct_state.positions, concat_state.positions))
        assert direct_state.lengths == concat_state.lengths
        assert direct_state.serials is direct_state.positions
        assert direct_state.keys.is_contiguous() and direct_state.values.is_contiguous()
        payload = direct_state.keys.numel() * direct_state.keys.element_size() * 2
        assert direct_state.copy_bytes == {
            "initial_gather": 0, "old_filter": 0, "head_concat": 0, "flatten_concat": 0,
            "direct_write": payload,
        }
        assert concat_state.copy_bytes["head_concat"] == concat_state.copy_bytes["flatten_concat"] == payload
        assert direct_state.keys.data_ptr() != previous.keys.data_ptr()
        assert direct_state.values.data_ptr() != previous.values.data_ptr()
        assert torch.equal(previous.keys, old_k) and torch.equal(previous.values, old_v)
        assert all(torch.equal(a, b) for a, b in zip(previous.positions, old_positions))
        assert torch.equal(new_k, new_k_before) and torch.equal(new_v, new_v_before)
        assert torch.equal(k, source_k) and torch.equal(v, source_v)


@pytest.mark.parametrize("drop_heads", [(), (0,), (0, 1)])
def test_direct_write_measurement_matches_plain_update(drop_heads):
    k, v = source(5)
    previous = persistent.pack_initial(
        k[:, :, :4].contiguous(), v[:, :, :4].contiguous(), torch.ones(2, 4, dtype=torch.bool),
        position_mode="tensor",
    )
    selected = torch.ones(2, 5, dtype=torch.bool)
    for head in drop_heads:
        selected[head, head + 1] = False
    selectors = persistent.transition_selection(previous.positions, selected, (4,))
    args = (previous, selectors, k[:, :, 4:].contiguous(), v[:, :, 4:].contiguous(), (4,))
    ordinary = persistent.update_packed(*args, write_mode="direct")
    calls = []

    def measure(label, function):
        calls.append(label)
        return function()

    measured = persistent.update_packed(*args, write_mode="direct", measure=measure)
    assert torch.equal(measured.keys, ordinary.keys) and torch.equal(measured.values, ordinary.values)
    assert all(torch.equal(a, b) for a, b in zip(measured.positions, ordinary.positions))
    assert measured.lengths == ordinary.lengths
    assert measured.copy_bytes == ordinary.copy_bytes
    assert calls.count("cpu_index_processing") == calls.count("cpu_position_update") == 2
    assert calls.count("cpu_output_layout") == calls.count("allocate_output") == 1
    assert calls.count("index_upload") == len(drop_heads)
    assert "direct_write" in calls
    assert not {"old_filter", "head_concat", "flatten_concat"}.intersection(calls)
    assert all(torch.equal(row, torch.arange(4)) for row in previous.positions)
