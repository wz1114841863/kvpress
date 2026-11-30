"""CPU checks for private append sources and precomputed Consumer output gates."""

import importlib.util
from pathlib import Path

import pytest
import torch


_spec = importlib.util.spec_from_file_location(
    "kvzap_incremental_reference", Path(__file__).parents[1] / "tools/run_kvzap_incremental_reference.py"
)
reference = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reference)
ops = reference.load_research("sparse_kv_gather")
attention = reference.load_research("sparse_kv_attention")


def source(tokens=7, heads=3, dim=4):
    # Every original head/position/component identifies a distinct record.
    keys = torch.arange(heads * tokens * dim, dtype=torch.float32).reshape(1, heads, tokens, dim)
    return keys, keys + 1000


def test_private_source_append_preserves_all_history_and_storage():
    keys, values = source()
    state = reference.DenseSource(keys[:, :, :3], values[:, :, :3], max_append=4)
    pointers = state.keys.data_ptr(), state.values.data_ptr()
    for start, stop in ((3, 5), (5, 7)):
        old_k, old_v = state.keys[:, :start].clone(), state.values[:, :start].clone()
        state.append(keys[:, :, start:stop], values[:, :, start:stop], tuple(range(start, stop)))
        assert pointers == (state.keys.data_ptr(), state.values.data_ptr())
        assert torch.equal(state.keys[:, :start], old_k)
        assert torch.equal(state.values[:, :start], old_v)
        assert torch.equal(state.keys[:, :stop, 0], keys[0, :, :stop])
        assert torch.equal(state.values[:, :stop, 0], values[0, :, :stop])
        assert state.lengths_cuda.tolist() == [stop] * keys.shape[1]
        actual = state.materialize()
        for observed, expected in zip(actual, (keys, values)):
            assert torch.equal(observed, expected[0, :, :stop].reshape(-1, keys.shape[-1]).unsqueeze(1))
    pair_record_bytes = keys.shape[-1] * keys.element_size() * 2
    assert state.copy_bytes == {"source_initial": 3 * 3 * pair_record_bytes,
                                "source_append": 3 * 4 * pair_record_bytes, "gather": 0}
    account = state.accounting()
    assert account["capacity_tokens_per_head"] == account["live_tokens_per_head"] == 7
    assert account["unused_kv_slots"] == 0


def test_candidates_own_separate_source_and_mask_storage():
    keys, values = source(3)
    sources = [reference.DenseSource(keys, values, max_append=2) for _ in range(3)]
    assert len({state.keys.data_ptr() for state in sources}) == 3
    assert len({state.values.data_ptr() for state in sources}) == 3
    assert all(state.keys.data_ptr() != keys.data_ptr() for state in sources)
    selected = torch.ones(3, 3, dtype=torch.bool)
    for state in sources:
        state.selected_mask(selected)
    assert len({state.mask.data_ptr() for state in sources}) == 3
    sources[0].keys[1, 0, 0].fill_(-100)
    sources[0].mask.zero_()
    assert torch.equal(keys, source(3)[0])
    for state in sources[1:]:
        assert torch.equal(state.keys[:, :3, 0], keys[0])
        assert bool(state.mask[:, :3].all())


@pytest.mark.parametrize("path", ["boolean", "index"])
def test_gather_skips_inter_head_capacity_padding_and_uses_exact_selection(path):
    keys, values = source()
    state = reference.DenseSource(keys[:, :, :3], values[:, :, :3], max_append=6)
    state.keys[:, 3:].fill_(float("nan"))
    state.values[:, 3:].fill_(float("nan"))
    state.append(keys[:, :, 3:5], values[:, :, 3:5], (3, 4))
    masks = [torch.ones(3, 5, dtype=torch.bool),
             torch.tensor([[True, False, True, False, True],
                           [False, True, False, True, False],
                           [True, False, False, False, True]])]
    expected_bytes = 0
    for selected in masks:
        packed, (cu_q, cu_k, maximum) = state.gather(selected, path, ops)
        expected = tuple(torch.cat([tensor[0, h, :5][selected[h]] for h in range(3)]).unsqueeze(1)
                         for tensor in (keys, values))
        assert all(torch.equal(a, b) for a, b in zip(packed, expected))
        assert all(bool(torch.isfinite(tensor).all()) for tensor in packed)
        assert not bool(state.mask[:, 5:].any())
        lengths = selected.sum(1).tolist()
        assert cu_q.tolist() == [0, 1, 2, 3]
        assert cu_k.tolist() == [0, lengths[0], sum(lengths[:2]), sum(lengths)]
        assert maximum == max(lengths)
        expected_bytes += packed[0].numel() * packed[0].element_size() * 2
    assert state.copy_bytes["gather"] == expected_bytes


def test_append_capacity_failure_preserves_existing_source():
    keys, values = source(5)
    state = reference.DenseSource(keys[:, :, :3], values[:, :, :3], max_append=1)
    old_k, old_v = state.keys[:, :3].clone(), state.values[:, :3].clone()
    old_counts = dict(state.copy_bytes)
    with pytest.raises(ValueError, match="capacity"):
        state.append(keys[:, :, 3:], values[:, :, 3:], (3, 4))
    assert state.tokens == 3 and state.lengths_cuda.tolist() == [3, 3, 3]
    assert torch.equal(state.keys[:, :3], old_k) and torch.equal(state.values[:, :3], old_v)
    assert state.copy_bytes == old_counts


@pytest.mark.parametrize("positions", [(4, 5), (3, 5), (4, 3)])
def test_append_rejects_noncontiguous_original_positions(positions):
    keys, values = source(5)
    state = reference.DenseSource(keys[:, :, :3], values[:, :, :3], max_append=2)
    with pytest.raises(ValueError, match="contiguous original record identities"):
        state.append(keys[:, :, 3:], values[:, :, 3:], positions)
    assert state.tokens == 3 and state.copy_bytes["source_append"] == 0


def constant_attention_inputs():
    query = torch.zeros(1, 4, 1, 8, dtype=torch.bfloat16)
    keys = torch.zeros(1, 2, 3, 8, dtype=query.dtype)
    values = torch.ones_like(keys)
    values[:, 1] = 2
    selected = torch.tensor([[True, False, True], [False, True, True]])
    packed = tuple(torch.cat([tensor[0, h, selected[h]] for h in range(2)]).unsqueeze(1)
                   for tensor in (keys, values))
    output = torch.ones_like(query)
    output[:, 2:] = 2
    return query, keys, values, selected, packed, output


def test_precomputed_output_uses_independent_zero_error_gate_without_calling_fa(monkeypatch):
    query, keys, values, selected, packed, output = constant_attention_inputs()

    def unexpected_fa(*args, **kwargs):
        raise AssertionError("precomputed output must not launch another FA call")

    monkeypatch.setattr(attention, "flash_attention", unexpected_fa)
    stats = attention.validate_attention(query, keys, values, selected, *packed, (2, 2), 8 ** -0.5,
                                          actual_output=output)
    assert stats["finite"] and stats["copied_kv_exact"]
    assert stats["max_abs_error"] == stats["pytorch_max_abs_error"] == stats["allowed_max_abs_error"] == 0


@pytest.mark.parametrize("fault", ["value", "nonfinite", "dtype", "shape"])
def test_precomputed_output_rejects_numerical_and_type_faults(fault):
    query, keys, values, selected, packed, output = constant_attention_inputs()
    error = AssertionError
    if fault == "value":
        output = output + 1
    elif fault == "nonfinite":
        output[0, 0, 0, 0] = float("nan")
    elif fault == "dtype":
        output, error = output.float(), ValueError
    else:
        output, error = output.flatten(), ValueError
    with pytest.raises(error):
        attention.validate_attention(query, keys, values, selected, *packed, (2, 2), 8 ** -0.5,
                                       actual_output=output)


@pytest.mark.parametrize("call,mature", [(1, None), (2, 3968), (130, 4096)])
def test_native_batch_compiler_uses_current_ready_maturity_and_predecessor(call, mature):
    from types import SimpleNamespace

    extent = 4096 + call - 1
    state = SimpleNamespace(heads=2, total_tokens=extent, appended=call - 1)
    selected = torch.ones(2, extent + 1, dtype=torch.bool)
    if mature is not None:
        selected[:, mature] = torch.tensor([False, True])
        selected[:, mature - 1] = torch.tensor([True, False])
    step = {"call_index": call, "new_positions": (extent,), "selected_cpu": selected,
            "post_version": 99, "post_selected_cpu": torch.zeros_like(selected)}
    runtime = {"state": state, "post_version": 97}
    task = reference.compile_native_batch_task(runtime, step)
    assert task["mature_position"] == mature
    assert task["keep_cpu"].tolist() == ([True, True] if mature is None else [False, True])
    assert task["source_extent"] == task["new_position"] == extent
    assert task["predecessor_post_version"] == 97
    assert task["call_index"] == call and state.appended == call - 1


@pytest.mark.parametrize("fault", ["call", "position", "snapshot_shape"])
def test_native_batch_compiler_rejects_wrong_current_boundary(fault):
    from types import SimpleNamespace

    runtime = {"state": SimpleNamespace(heads=2, total_tokens=4097, appended=1), "post_version": 3}
    step = {"call_index": 2, "new_positions": (4097,), "selected_cpu": torch.ones(2, 4098, dtype=torch.bool)}
    if fault == "call":
        step["call_index"] = 3
    elif fault == "position":
        step["new_positions"] = (4098,)
    else:
        step["selected_cpu"] = torch.ones(2, 4097, dtype=torch.bool)
    with pytest.raises(ValueError):
        reference.compile_native_batch_task(runtime, step)


@pytest.mark.parametrize("call", [1, 2, 130, 257])
def test_contiguous_task_matches_batch_predecessor_rule(call):
    from types import SimpleNamespace

    extent = 4096 + call - 1
    selected = torch.ones(2, extent + 1, dtype=torch.bool)
    selected[0, extent - 129] = False
    step = {"call_index": call, "new_positions": (extent,), "selected_cpu": selected,
            "post_version": 999, "post_selected_cpu": torch.zeros_like(selected)}
    paged = {"state": SimpleNamespace(heads=2, total_tokens=extent, appended=call - 1), "post_version": 2 * call - 1}
    contiguous = {"state": SimpleNamespace(lengths=(4000, 4096)), "total_tokens": extent,
                  "appended": call - 1, "post_version": paged["post_version"]}
    a = reference.compile_native_batch_task(paged, step)
    b = reference.compile_native_contiguous_task(contiguous, step)
    assert torch.equal(a.pop("keep_cpu"), b.pop("keep_cpu"))
    assert a == b


@pytest.mark.parametrize("path", reference.CONTIGUOUS_PATHS)
def test_contiguous_runner_reads_current_snapshot_and_releases_old_backing(monkeypatch, path):
    from types import SimpleNamespace
    import weakref

    persistent = reference.load_research("sparse_kv_persistent")
    keys, values = source(tokens=302, heads=2, dim=4)
    initial_s = torch.ones(2, 300, dtype=torch.bool)
    selected1 = torch.cat((initial_s, torch.ones(2, 1, dtype=torch.bool)), 1)
    post1 = selected1.clone()
    post1[0, 172] = False
    selected2 = torch.cat((post1, torch.ones(2, 1, dtype=torch.bool)), 1)
    post2 = selected2.clone()
    post2[1, 173] = False
    query = torch.zeros(1, 4, 1, 4)
    rows = [{"call_index": call, "new_positions": (299 + call,), "selected_cpu": sel,
             "post_selected_cpu": post, "post_version": 2 * call + 1, "query": query, "scale": 0.5,
             "new_keys": keys[:, :, 299 + call:300 + call].contiguous(),
             "new_values": values[:, :, 299 + call:300 + call].contiguous()}
            for call, sel, post in ((1, selected1, post1), (2, selected2, post2))]
    protected = torch.zeros_like(initial_s)
    protected[:, -128:] = True
    layer = {"initial": {"keys": keys[:, :, :300].contiguous(), "values": values[:, :, :300].contiguous(),
                          "selected": initial_s, "protected": protected, "post_version": 1},
             "max_append": 257, "steps": [*rows, object()]}
    old_refs, observed, checkpoints = [], [], []
    real_pack, real_update = persistent.pack_initial, persistent.update_native_packed

    def pack(*args, **kwargs):
        state = real_pack(*args, **kwargs)
        old_refs.append(weakref.ref(state.keys))
        return state

    def update(*args, **kwargs):
        result = real_update(*args, **kwargs)
        old_refs.append(weakref.ref(result[0].keys))
        return result

    def substitute(cache, new_rows, lengths, offsets):
        starts = offsets.tolist()
        return torch.cat([torch.cat((cache[starts[h]:starts[h + 1]], new_rows[h:h + 1])) for h in range(2)])

    def attention(q, k, v, cu_q, cu_k, max_len, scale):
        call = len(observed) + 1
        selection = rows[call - 1]["selected_cpu"]
        for actual, dense in ((k, keys), (v, values)):
            expected = torch.cat([dense[0, h, :300 + call][selection[h]] for h in range(2)]).unsqueeze(1)
            assert torch.equal(actual, expected)
        assert cu_q.tolist() == [0, 1, 2]
        assert cu_k.tolist() == [0, *selection.sum(1).cumsum(0).tolist()]
        assert max_len == int(selection.sum(1).max())
        # Initial and preceding packed outputs must not be pinned during FA.
        assert all(ref() is None for ref in old_refs[:-1])
        observed.append(call)
        return q.clone()

    monkeypatch.setattr(persistent, "pack_initial", pack)
    monkeypatch.setattr(persistent, "update_native_packed", update)
    monkeypatch.setattr(persistent, "_check_helper_device", lambda keys: None)
    monkeypatch.setattr(persistent, "_append_flatten_cuda", substitute)
    modules = {"persistent": persistent, "ops": SimpleNamespace(flash_attention_prepared=attention)}
    tasks = []

    def observe(runtime, step, output, prepared):
        tasks.append(runtime["last_task"])
        assert runtime["post_version"] == step["post_version"]
        assert all(torch.equal(p, torch.where(s)[0]) for p, s in zip(runtime["state"].positions, step["selected_cpu"]))

    result = reference.run_helper_sequence(layer, path, 2, modules, checkpoints.append, observe)
    assert observed == [1, 2] and checkpoints == [0, 1, 2]
    assert [t["predecessor_post_version"] for t in tasks] == [1, 3]
    assert [t["mature_position"] for t in tasks] == [None, 172]
    stats = reference.candidate_accounting(result["runtime"])
    # post2 is committed but its DROP is physically removed only by U3.
    assert 173 in result["runtime"]["state"].positions[1].tolist()
    assert stats["last_committed_post_version"] == 5
    assert stats["logical_post_selected_counts"] == post2.sum(1).tolist()
    del result
    assert all(ref() is None for ref in old_refs)


@pytest.mark.parametrize("path", ["batch_paged", "local_paged"])
def test_batch_sequence_compiles_only_executed_tasks_before_current_post_commit(monkeypatch, path):
    from types import SimpleNamespace

    compiled = []
    real_compile = reference.compile_native_batch_task

    class State:
        def __init__(self):
            self.heads, self.total_tokens, self.appended = 2, 256, 0
            self.keys = self.values = torch.zeros(2, 512, 1, 4)
            self.lengths_cuda = torch.tensor([256, 256], dtype=torch.int32)
            self.block_table = torch.tensor([[0, 1], [2, 3]], dtype=torch.int32)
            self.total_copy_bytes = {}

        def update_native(self, keep, keys, values, position, *, call_index, mature_position):
            assert position == self.total_tokens and call_index == self.appended + 1
            self.appended += 1
            self.total_tokens += 1

    state = State()
    selected1 = torch.ones(2, 257, dtype=torch.bool)
    post1 = selected1.clone()
    post1[0, 128] = False
    selected2 = torch.cat((post1, torch.ones(2, 1, dtype=torch.bool)), dim=1)
    query = torch.zeros(1, 4, 1, 4)
    steps = [{"call_index": i, "new_positions": (255 + i,), "selected_cpu": selected,
              "post_selected_cpu": post, "post_version": version, "query": query, "scale": 0.5,
              "new_keys": torch.zeros(1, 2, 1, 4), "new_values": torch.zeros(1, 2, 1, 4)}
             for i, selected, post, version in ((1, selected1, post1, 3), (2, selected2, selected2, 5))]
    # Accessing a future step as a mapping fails; no task may be precompiled.
    layer = {"initial": {"keys": query, "values": query, "selected": torch.ones(2, 256, dtype=torch.bool),
                          "protected": torch.ones(2, 256, dtype=torch.bool), "post_version": 1},
             "max_append": 257, "steps": [*steps, object()]}

    def compile_task(runtime, step):
        task = real_compile(runtime, step)
        compiled.append(task)
        return task

    factory = SimpleNamespace(create=lambda *a, **kw: state)
    modules = {"paged": SimpleNamespace(NativeBatchPagedKV=factory, NativeLocalPagedKV=factory),
               "attention": SimpleNamespace(flash_capacity_cache_attention=lambda *a, **kw: query)}
    monkeypatch.setattr(reference, "compile_native_batch_task", compile_task)
    checkpoints = []
    runner = reference.run_batch_sequence if path == "batch_paged" else reference.run_local_sequence
    result = runner(layer, path, 2, modules, checkpoint=checkpoints.append)
    assert checkpoints == [0, 1, 2]
    assert [task["predecessor_post_version"] for task in compiled] == [1, 3]
    assert [task["mature_position"] for task in compiled] == [None, 128]
    assert compiled[1]["keep_cpu"].tolist() == [False, True]
    assert result["runtime"]["post_version"] == 5
    assert result["runtime"]["post_selected_cpu"] is selected2


def test_capacity_reader_uses_resident_lengths_and_full_reserved_table_without_item(monkeypatch):
    import sys
    from types import SimpleNamespace

    captured = []

    def fa(query, keys, values, **kwargs):
        captured.append((query, keys, values, kwargs))
        return torch.zeros_like(query)

    def forbidden_item(*args, **kwargs):
        raise AssertionError("capacity reader must not read device lengths back to Host")

    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=fa))
    monkeypatch.setattr(torch.Tensor, "item", forbidden_item)
    query = torch.arange(24, dtype=torch.float32).reshape(1, 6, 1, 4)
    lengths = torch.tensor([129, 257], dtype=torch.int32)
    table = torch.tensor([[0, 1, 0], [2, 3, 4]], dtype=torch.int32)
    full = torch.randn(2, 512, 1, 4)
    paged = torch.randn(5, 256, 1, 4)
    original = [x.clone() for x in (query, lengths, table, full, paged)]
    assert attention.flash_capacity_cache_attention(query, full, full, lengths, 0.5).shape == query.shape
    assert attention.flash_capacity_cache_attention(query, paged, paged, lengths, 0.5,
                                                   block_table=table).shape == query.shape
    for q, keys, values, kwargs in captured:
        assert q.shape == (2, 1, 3, 4)
        assert kwargs["cache_seqlens"] is lengths
        assert kwargs["causal"] is True and kwargs["window_size"] == (-1, -1)
        assert all(kwargs[k] is None for k in ("k", "v", "rotary_cos", "rotary_sin"))
    assert captured[0][3]["block_table"] is None
    assert captured[1][3]["block_table"] is table and table.shape[1] == 3
    assert all(torch.equal(x, y) for x, y in zip((query, lengths, table, full, paged), original))
