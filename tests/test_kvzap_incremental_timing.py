"""CPU-only checks for isolated lifecycle measurement and its proof boundary."""

import importlib.util
from pathlib import Path
import weakref

import pytest


_spec = importlib.util.spec_from_file_location(
    "kvzap_incremental_timing", Path(__file__).parents[1] / "tools/run_kvzap_incremental_reference.py"
)
reference = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reference)


def test_five_path_orders_balance_every_position():
    orders = reference.balanced_orders(reference.PATHS, 10)
    assert len(orders) == len({tuple(order) for order in orders}) == 10
    for path in reference.PATHS:
        assert [sum(order[position] == path for order in orders) for position in range(5)] == [2] * 5


def benchmark_metadata():
    return {
        "input": "/saved/attention_inputs.pt", "input_bytes": 123456,
        "input_mtime_ns": 123456789, "profile": "kvzap_native_post_hook",
        "environment": {"torch": "2.7.0+cu128", "flash_attn": "2.8.3.post2"},
        "consumer": "varlen", "declared_max_append": 257,
        "paths": list(reference.PATHS), "layers": [0, 17, 35], "steps": 257,
        "execution_mode": reference.EXECUTION_MODE, "page_size": 256,
    }


def correctness_proof():
    return {**benchmark_metadata(), "status": "PASS", "action": "validate"}


def test_matching_isolated_proof_and_covered_layer_subset_are_accepted():
    expected = benchmark_metadata()
    expected["layers"] = [17]
    reference.validate_benchmark_proof(correctness_proof(), expected)


@pytest.mark.parametrize("field,value", [
    ("status", "FAIL"), ("action", "check"), ("execution_mode", "joint_oracle"),
    ("input", "/other/attention_inputs.pt"), ("input_bytes", 123),
    ("input_mtime_ns", 99), ("profile", "route_a"),
    ("environment", {"torch": "different"}), ("consumer", "kvcache"),
    ("declared_max_append", 128), ("steps", 128), ("layers", [0, 35]),
    ("page_size", 128),
    ("paths", ["full", "boolean", "index", "tensor_concat"]),
])
def test_benchmark_rejects_unmatched_correctness_proof(field, value):
    proof = correctness_proof()
    proof[field] = value
    with pytest.raises(ValueError):
        reference.validate_benchmark_proof(proof, benchmark_metadata())


def batch_benchmark_metadata():
    return {**benchmark_metadata(), "consumer": "capacity_kvcache",
            "paths": list(reference.BATCH_PATHS), "execution_mode": reference.BATCH_EXECUTION_MODE}


def helper_benchmark_metadata():
    return {**benchmark_metadata(), "paths": list(reference.HELPER_PATHS),
            "consumer": {p: "capacity_kvcache" if p in {"full", "batch_paged"} else "varlen"
                         for p in reference.HELPER_PATHS},
            "execution_mode": reference.HELPER_EXECUTION_MODE, "helper_comparison": "system",
            "stream": "cuda:0/default", "helper_extension": {"path": "/existing/helper.so", "bytes": 100,
                                                               "mtime_ns": 42, "torch_cxx11_abi": True}}


@pytest.mark.parametrize("change", [None, "old_proof", "extension", "stream", "append_comparison"])
def test_helper_proof_keeps_extension_stream_and_comparison_identity(change):
    expected = helper_benchmark_metadata()
    proof = {**expected, "status": "PASS", "action": "helper-validate"}
    if change is None:
        reference.validate_helper_proof(proof, expected)
        return
    if change == "old_proof":
        proof = correctness_proof()
    elif change == "extension":
        proof["helper_extension"] = {**expected["helper_extension"], "mtime_ns": 43}
    elif change == "stream":
        proof["stream"] = "other"
    else:
        proof["helper_comparison"] = "append"
    with pytest.raises(ValueError):
        reference.validate_helper_proof(proof, expected)


@pytest.mark.parametrize("paths", [reference.HELPER_PATHS, reference.CONTIGUOUS_PATHS])
def test_helper_orders_balance_positions_and_adjacent_direction(paths):
    orders = reference.balanced_orders(paths, 2 * len(paths))
    for path in paths:
        assert [sum(order[position] == path for order in orders) for position in range(len(paths))] == [2] * len(paths)
    assert orders[len(paths):] == [order[::-1] for order in orders[:len(paths)]]


def test_batch_benchmark_accepts_its_own_proof_and_rejects_old_protocol():
    expected = batch_benchmark_metadata()
    proof = {**expected, "status": "PASS", "action": "batch-validate"}
    expected["layers"] = [17]
    reference.validate_benchmark_proof(proof, expected, action="batch-validate",
                                       execution_mode=reference.BATCH_EXECUTION_MODE)
    with pytest.raises(ValueError):
        reference.validate_benchmark_proof(correctness_proof(), expected, action="batch-validate",
                                           execution_mode=reference.BATCH_EXECUTION_MODE)


@pytest.mark.parametrize("field,value", [
    ("action", "validate"), ("execution_mode", reference.EXECUTION_MODE),
    ("paths", list(reference.PATHS)), ("consumer", "varlen"),
])
def test_batch_benchmark_rejects_mixed_paths_consumer_or_execution_contract(field, value):
    expected = batch_benchmark_metadata()
    proof = {**expected, "status": "PASS", "action": "batch-validate", field: value}
    with pytest.raises(ValueError):
        reference.validate_benchmark_proof(proof, expected, action="batch-validate",
                                           execution_mode=reference.BATCH_EXECUTION_MODE)


def tiny_layer():
    return {
        "initial": {}, "steps": [{"call_index": i} for i in range(1, 5)],
        "declared_max_append": 257, "max_append": 257,
    }


def test_full_accounting_distinguishes_retained_records_from_sparse_reference():
    torch = reference.torch
    keys = torch.arange(2 * 4 * 4, dtype=torch.float32).reshape(1, 2, 4, 4)
    selected = torch.ones(2, 4, dtype=torch.bool)
    selected[0, 0] = False
    layer = {"max_append": 257, "consumer": "varlen", "initial": {
        "keys": keys, "values": keys + 100, "selected": selected, "post_version": 1}}
    runtime = reference.initialize_candidate(layer, "full", {})
    accounting = reference.candidate_accounting(runtime)
    assert accounting["logical_post_selected_counts"] == [4, 4]
    assert accounting["canonical_sparse_post_selected_counts"] == [3, 4]


def test_preparation_retains_only_initial_kv_and_real_new_record_deltas():
    torch = reference.torch
    keys = torch.arange(2 * 5 * 4, dtype=torch.bfloat16).reshape(1, 2, 5, 4)
    values = keys + 100
    frames, previous = [], None
    for call in range(3):
        tokens = 3 + call
        selected = torch.ones(2, tokens, dtype=torch.bool)
        if previous is not None:
            selected[:, :-1] = previous
        protected = torch.ones_like(selected) if call == 0 else torch.zeros_like(selected)
        if call:
            protected[:, -3:] = True
        drop = torch.zeros(1, 2, 1, dtype=torch.bool)
        drop[0, 0, 0] = call == 1
        post_selected = selected.clone()
        post_selected[:, call:call + 1] &= ~drop[0]
        post_protected = torch.zeros_like(selected)
        post_protected[:, -2:] = True

        def masked(mask):
            return None if bool(mask.all()) else torch.where((~mask).unsqueeze(0))

        frames.append({"layer": 0, "call_index": call, "query_position": tokens - 1,
                       "keys": keys[:, :, :tokens].contiguous(), "values": values[:, :, :tokens].contiguous(),
                       "query": torch.zeros(1, 4, 1, 4, dtype=torch.bfloat16), "scale": 0.5,
                       "new_positions": torch.arange(tokens) if call == 0 else torch.tensor([tokens - 1]),
                       "masked_before": masked(selected), "selected": selected, "protected": protected,
                       "post_selected": post_selected, "post_protected": post_protected,
                       "post_hook": {"matured_start": call, "matured_drop_mask": drop,
                                     "score_buffer_length": 2, "masked_indices": masked(post_selected)}})
        previous = post_selected
    evidence = {"schema": "kvzap-native-software-loop-input-1", "profile": "kvzap_native_post_hook",
                "sequence_instance": "cpu-delta-test", "frames": frames}
    layer = reference.prepare_layer(evidence, 0, 2, device="cpu")
    assert layer["max_append"] == 2 and len(layer["steps"]) == 2
    assert layer["initial"]["keys"].shape == (1, 2, 3, 4)
    for position, step in enumerate(layer["steps"], 3):
        assert "keys" not in step and "values" not in step
        assert step["new_keys"].shape == step["new_values"].shape == (1, 2, 1, 4)
        assert torch.equal(step["new_keys"], keys[:, :, position:position + 1])
        assert torch.equal(step["new_values"], values[:, :, position:position + 1])


def test_each_sequence_is_fresh_keeps_fixed_capacity_and_does_not_keep_output_history(monkeypatch):
    initialized = []
    outputs = []

    class Output:
        pass

    class State:
        def __init__(self):
            self.calls = []

    def initialize(layer, path, modules):
        assert layer["declared_max_append"] == 257
        runtime = {"path": path, "state": State(), "copy_bytes": {"writes": 0}}
        initialized.append(weakref.ref(runtime["state"]))
        return runtime

    def step(runtime, item, modules, observe=None):
        runtime["state"].calls.append(item["call_index"])
        result = Output()
        outputs.append(weakref.ref(result))
        return result

    monkeypatch.setattr(reference, "initialize_candidate", initialize)
    monkeypatch.setattr(reference, "candidate_step", step)
    checkpoints = []
    first = reference.run_candidate_sequence(tiny_layer(), "full", 1, {}, checkpoint=checkpoints.append)
    assert checkpoints == [0, 1]
    assert first["runtime"]["state"].calls == [1]
    del first
    assert initialized[0]() is None and outputs[0]() is None
    checkpoints.clear()
    second = reference.run_candidate_sequence(tiny_layer(), "paged", 4, {}, checkpoint=checkpoints.append)
    assert checkpoints == [0, 1, 2, 3, 4]
    assert second["runtime"]["state"].calls == [1, 2, 3, 4]
    assert all(output() is None for output in outputs[1:-1])
    assert outputs[-1]() is second["output"]


def fake_cuda_events(monkeypatch):
    events = []
    actions = []

    class Event:
        def __init__(self, enable_timing):
            assert enable_timing
            self.records = 0
            events.append(self)

        def record(self):
            self.records += 1

        def synchronize(self):
            assert self.records >= 2

        def elapsed_time(self, end):
            assert self.records >= 2 and end.records >= 2
            return 0.25

    monkeypatch.setattr(reference.torch.cuda, "Event", Event)
    monkeypatch.setattr(reference.torch.cuda, "synchronize", lambda: actions.append("sync"))
    monkeypatch.setattr(reference.torch.cuda, "empty_cache", lambda: actions.append("empty"))
    monkeypatch.setattr(reference.gc, "collect", lambda: actions.append("gc"))
    monkeypatch.setattr(reference.torch.cuda, "memory_allocated", lambda: 100)
    monkeypatch.setattr(reference.torch.cuda, "memory_reserved", lambda: 120)
    return events, actions


def test_cumulative_measurement_primes_events_balances_order_and_releases_each_candidate(monkeypatch):
    events, actions = fake_cuda_events(monkeypatch)
    calls, states = [], []

    class State:
        pass

    def sequence(layer, path, n, modules, checkpoint=None, observe=None):
        assert layer["max_append"] == 257 and n == 4 and observe is None
        assert all(state() is None for state in states)
        state = State()
        states.append(weakref.ref(state))
        calls.append(path)
        if checkpoint is not None:
            assert events and all(event.records >= 1 for event in events)
            checkpoint(0)
            for i in range(1, n + 1):
                checkpoint(i)
        return {"runtime": {"path": path, "state": state}, "output": None}

    monkeypatch.setattr(reference, "run_candidate_sequence", sequence)
    monkeypatch.setattr(reference, "candidate_accounting", lambda runtime: {"path": runtime["path"]})
    summary, groups, initialization = reference.measure_sequences(tiny_layer(), [1, 4], {}, 1, 10)
    assert calls[:5] == list(reference.PATHS)
    assert len(calls) == 5 + 10 * 5
    assert len(events) == 10 * 5 * 4
    assert len(groups) == 10
    assert actions.count("empty") == 10 * 5
    assert all(state() is None for state in states)
    for group in groups:
        assert [sample["path"] for sample in group["samples"]] == group["order"]
        for sample in group["samples"]:
            assert sample["initialization"]["decode_calls"] == 0
            assert [row["decode_calls"] for row in sample["prefixes"]] == [1, 4]
            for row in [sample["initialization"], *sample["prefixes"]]:
                assert row["cuda_interval_us"] == 250
                assert row["synchronized_wall_us"] == row["wall_elapsed_ns"] / 1000
    for path in reference.PATHS:
        assert initialization[path]["cuda_interval_us"]["trials"] == [250] * 10
        assert summary[path][-1]["average_wall_us_per_decode"]["median"] == summary[path][-1]["synchronized_wall_us"]["median"] / 4


def test_memory_window_records_live_cache_then_release_without_oracle(monkeypatch):
    _, actions = fake_cuda_events(monkeypatch)
    states, outputs = [], []

    class Allocation:
        pass

    def live_allocated():
        actions.append("allocated")
        return 100 + sum(state() is not None for state in states) * 50 + sum(output() is not None for output in outputs) * 10

    def run(layer, path, n, modules, checkpoint=None, observe=None):
        assert path == "paged" and n == 4 and layer["max_append"] == 257
        assert checkpoint is observe is None
        actions.append("run")
        state, output = Allocation(), Allocation()
        states.append(weakref.ref(state))
        outputs.append(weakref.ref(output))
        return {"runtime": {"path": path, "state": state}, "output": output}

    monkeypatch.setattr(reference.torch.cuda, "memory_allocated", live_allocated)
    monkeypatch.setattr(reference.torch.cuda, "memory_reserved", lambda: 180 if states else 120)
    monkeypatch.setattr(reference.torch.cuda, "reset_peak_memory_stats", lambda: actions.append("reset"))
    monkeypatch.setattr(reference.torch.cuda, "max_memory_allocated", lambda: (actions.append("peak") or 160))
    monkeypatch.setattr(reference.torch.cuda, "max_memory_reserved", lambda: 180)
    monkeypatch.setattr(reference, "run_candidate_sequence", run)
    monkeypatch.setattr(reference, "candidate_accounting", lambda runtime: {"path": runtime["path"]})
    result = reference.memory_sequence(tiny_layer(), "paged", 4, {})
    assert actions[:3] == ["gc", "sync", "empty"]
    assert actions.index("allocated") < actions.index("reset") < actions.index("run") < actions.index("peak")
    assert result["baseline_bytes"] == {"allocated": 100, "reserved": 120}
    assert result["peak_bytes"] == {"allocated": 160, "reserved": 180}
    assert result["peak_increment_bytes"] == {"allocated": 60, "reserved": 60}
    assert result["end_with_cache_and_last_output_bytes"]["allocated"] == 160
    assert result["released_bytes"] == {"allocated": 100, "reserved": 180}
    assert states[0]() is None and outputs[0]() is None


def test_batch_measurement_charges_custom_runner_and_balances_four_paths(monkeypatch):
    _, actions = fake_cuda_events(monkeypatch)
    calls = []

    def forbidden(*args, **kwargs):
        raise AssertionError("B must use its own executed sequence and accounting")

    def sequence(layer, path, n, modules, checkpoint=None, observe=None):
        assert path in reference.BATCH_PATHS and layer["max_append"] == 257 and n == 4
        assert observe is None
        calls.append(path)
        if checkpoint:
            checkpoint(0)
            for i in range(1, n + 1):
                checkpoint(i)
        return {"runtime": {"path": path, "paid": True}, "output": None}

    def account(runtime):
        assert runtime["paid"]
        return {"charged_path": runtime["path"]}

    monkeypatch.setattr(reference, "run_candidate_sequence", forbidden)
    monkeypatch.setattr(reference, "candidate_accounting", forbidden)
    _, groups, _ = reference.measure_sequences(
        tiny_layer(), [1, 4], {}, 1, 8, paths=reference.BATCH_PATHS,
        runner=sequence, accounting=account)
    assert len(calls) == 4 + 8 * 4
    for path in reference.BATCH_PATHS:
        assert [sum(group["order"][pos] == path for group in groups) for pos in range(4)] == [2] * 4
    assert all(sample["accounting"] == {"charged_path": sample["path"]}
               for group in groups for sample in group["samples"])
    monkeypatch.setattr(reference.torch.cuda, "reset_peak_memory_stats", lambda: None)
    monkeypatch.setattr(reference.torch.cuda, "max_memory_allocated", lambda: 160)
    monkeypatch.setattr(reference.torch.cuda, "max_memory_reserved", lambda: 180)
    result = reference.memory_sequence(tiny_layer(), "batch_paged", 4, {}, runner=sequence, accounting=account)
    assert result["accounting"] == {"charged_path": "batch_paged"}
    assert result["released_bytes"] == result["baseline_bytes"]
    assert actions.count("empty") == 8 * 4 + 1


@pytest.mark.parametrize("path", ["full", "boolean", "index", "tensor_concat", "paged"])
def test_real_candidate_hot_path_never_materializes_or_validates_oracle(monkeypatch, path):
    torch = reference.torch
    modules = reference.candidate_modules()

    def forbidden(*args, **kwargs):
        raise AssertionError("oracle/readback must stay outside the candidate hot path")

    monkeypatch.setattr(reference, "_check_positions", forbidden)
    monkeypatch.setattr(reference.DenseSource, "materialize", forbidden)
    monkeypatch.setattr(modules["paged"].PagedKV, "materialize", forbidden)
    monkeypatch.setattr(modules["attention"], "validate_attention", forbidden)
    monkeypatch.setattr(modules["attention"], "flash_dense_cache_attention", lambda *args, **kwargs: torch.ones(1))
    monkeypatch.setattr(modules["attention"], "flash_paged_attention", lambda *args, **kwargs: torch.ones(1))
    monkeypatch.setattr(modules["ops"], "flash_attention_prepared", lambda *args, **kwargs: torch.ones(1))
    keys = torch.arange(2 * 5 * 4, dtype=torch.float32).reshape(1, 2, 5, 4)
    values = keys + 100
    initial_selected = torch.ones(2, 3, dtype=torch.bool)
    initial_protected = torch.tensor([[False, True, True], [False, True, True]])
    first_selected = torch.ones(2, 4, dtype=torch.bool)
    first_post = first_selected.clone()
    first_post[0, 1] = False
    second_selected = torch.cat((first_post, torch.ones(2, 1, dtype=torch.bool)), dim=1)
    steps = []
    for position, selected in [(3, first_selected), (4, second_selected)]:
        protected = torch.zeros_like(selected)
        protected[:, position - 2:] = True
        steps.append({"call_index": position - 2, "query": None,
                      "new_keys": keys[:, :, position:position + 1].contiguous(),
                      "new_values": values[:, :, position:position + 1].contiguous(),
                      "new_positions": (position,), "selected_cpu": selected,
                      "protected_cpu": protected, "post_version": 2 * position - 3,
                      "post_selected_cpu": first_post if position == 3 else selected, "scale": 1.0})
    layer = {"max_append": 257, "consumer": "varlen", "steps": steps,
             "initial": {"keys": keys[:, :, :3].contiguous(), "values": values[:, :, :3].contiguous(),
                         "selected": initial_selected, "protected": initial_protected, "post_version": 1}}
    result = reference.run_candidate_sequence(layer, path, 2, modules)
    assert result["runtime"]["path"] == path
    assert result["runtime"]["post_version"] == 5
    assert result["runtime"]["post_selected_cpu"] is steps[-1]["post_selected_cpu"]
    assert torch.equal(result["output"], torch.ones(1))


@pytest.mark.parametrize("steps", [1, 2, 3, 4, 128, 129, 257])
def test_consumer_event_points_are_fixed_and_stay_inside_the_real_trajectory(steps):
    calls = reference.consumer_sample_calls(steps)
    assert calls == sorted(set(calls))
    assert calls[0] == 1 and calls[-1] == steps
    assert all(1 <= call <= steps for call in calls)
    if steps == 4:
        assert calls == [1, 2, 4]
    if steps == 257:
        assert calls == [1, 128, 129, 130, 140, 141, 142, 153, 248, 257]


def test_prepared_consumers_preserve_head_groups_lengths_and_readonly_layout(monkeypatch):
    import sys
    from types import SimpleNamespace

    torch = reference.torch
    captured = []

    def fake_fa(query, keys, values, **kwargs):
        captured.append((query, keys, values, kwargs))
        return torch.zeros_like(query)

    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(
        flash_attn_varlen_func=fake_fa, flash_attn_with_kvcache=fake_fa))
    query = torch.arange(24, dtype=torch.float32).reshape(1, 6, 1, 4)
    full = SimpleNamespace(keys=torch.randn(2, 300, 1, 4), values=torch.randn(2, 300, 1, 4),
                           lengths_cuda=torch.tensor([300, 300], dtype=torch.int32))
    lengths = (2, 257)
    mask = torch.arange(300).unsqueeze(0) < torch.tensor(lengths).unsqueeze(1)
    index = SimpleNamespace(mask=mask)
    table = torch.tensor([[4, 0, 5], [1, 3, 2]], dtype=torch.int32)
    paged = SimpleNamespace(heads=2, dim=4, page_size=256,
                            keys=torch.randn(6, 256, 1, 4), values=torch.randn(6, 256, 1, 4),
                            lengths_cpu=lengths, lengths_cuda=torch.tensor(lengths, dtype=torch.int32),
                            block_table=table)
    packed = (torch.randn(sum(lengths), 1, 4), torch.randn(sum(lengths), 1, 4))
    runtimes = {name: {"state": state} for name, state in
                (("full", full), ("index", index), ("paged", paged))}
    sources = [query, full.keys, full.values, full.lengths_cuda, mask,
               paged.keys, paged.values, paged.lengths_cuda, table, *packed]
    before = [tensor.clone() for tensor in sources]
    modules = {"attention": SimpleNamespace(), "ops": reference.candidate_modules()["ops"]}
    calls = reference.ready_consumer_calls({"query": query, "scale": 0.5}, runtimes, packed, modules)
    for name in ("full:prepared", "index:prepared", "paged:prepared"):
        assert calls[name]().shape == query.shape

    full_q, full_k, full_v, full_args = captured[0]
    assert full_q.shape == (2, 1, 3, 4)
    assert full_k is full.keys and full_v is full.values
    assert full_args["cache_seqlens"] is full.lengths_cuda
    assert all(full_args[key] is None for key in ("k", "v", "rotary_cos", "rotary_sin"))
    index_q, index_k, index_v, index_args = captured[1]
    assert index_q.shape == (2, 3, 4)
    assert index_k is packed[0] and index_v is packed[1]
    assert index_args["cu_seqlens_q"].tolist() == [0, 1, 2]
    assert index_args["cu_seqlens_k"].tolist() == [0, 2, 259]
    assert index_args["max_seqlen_q"] == 1 and index_args["max_seqlen_k"] == 257
    assert "block_table" not in index_args
    paged_q, paged_k, paged_v, paged_args = captured[2]
    assert paged_q.shape == (2, 3, 4)
    assert paged_k is paged.keys and paged_v is paged.values
    assert torch.equal(paged_args["cu_seqlens_k"], index_args["cu_seqlens_k"])
    assert paged_args["max_seqlen_k"] == 257
    assert torch.equal(paged_args["block_table"], table[:, :2])
    assert paged_args["block_table"].stride() == (3, 1)
    for _, _, _, kwargs in captured:
        assert kwargs["causal"] is True and kwargs["window_size"] == (-1, -1)
        assert kwargs["softmax_scale"] == 0.5
    assert all(torch.equal(a, b) for a, b in zip(sources, before))


def test_same_entry_consumers_preserve_paged_lengths_and_readonly_kvcache(monkeypatch):
    import sys
    from types import SimpleNamespace

    torch = reference.torch
    captured, wrapper_consumers = [], []

    def fake_fa(entry):
        def call(query, keys, values, **kwargs):
            captured.append((entry, query, keys, values, kwargs))
            return torch.zeros_like(query)
        return call

    def paged_wrapper(query, *args, consumer):
        wrapper_consumers.append(consumer)
        return torch.zeros_like(query)

    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(
        flash_attn_varlen_func=fake_fa("varlen"), flash_attn_with_kvcache=fake_fa("kvcache")))
    query = torch.arange(24, dtype=torch.float32).reshape(1, 6, 1, 4)
    full = SimpleNamespace(keys=torch.randn(2, 300, 1, 4), values=torch.randn(2, 300, 1, 4),
                           lengths_cuda=torch.tensor([300, 300], dtype=torch.int32))
    lengths = (129, 257)
    index = SimpleNamespace(mask=torch.arange(300).unsqueeze(0) < torch.tensor(lengths).unsqueeze(1))
    table = torch.tensor([[4, 0, 5], [1, 3, 2]], dtype=torch.int32)
    paged = SimpleNamespace(heads=2, dim=4, page_size=256,
                            keys=torch.randn(6, 256, 1, 4), values=torch.randn(6, 256, 1, 4),
                            lengths_cpu=lengths, lengths_cuda=torch.tensor(lengths, dtype=torch.int32),
                            block_table=table)
    packed = (torch.randn(sum(lengths), 1, 4), torch.randn(sum(lengths), 1, 4))
    runtimes = {name: {"state": state} for name, state in
                (("full", full), ("index", index), ("paged", paged))}
    sources = [query, full.keys, full.values, full.lengths_cuda, index.mask,
               paged.keys, paged.values, paged.lengths_cuda, table, *packed]
    before = [tensor.clone() for tensor in sources]
    modules = {"attention": SimpleNamespace(flash_paged_attention=paged_wrapper),
               "ops": reference.candidate_modules()["ops"]}
    calls = reference.ready_consumer_calls(
        {"query": query, "scale": 0.5}, runtimes, packed, modules, compare_kvcache=True)
    assert set(calls) == {f"{path}:{mode}" for path in ("full", "paged", "paged_kvcache")
                          for mode in ("wrapper", "prepared")}
    for name in ("full:prepared", "paged:prepared", "paged_kvcache:prepared", "paged_kvcache:wrapper"):
        assert calls[name]().shape == query.shape
    assert wrapper_consumers == ["kvcache"]
    assert [row[0] for row in captured] == ["kvcache", "varlen", "kvcache"]
    _, full_q, full_k, full_v, full_args = captured[0]
    _, sparse_q, sparse_k, sparse_v, sparse_args = captured[2]
    assert full_q.shape == sparse_q.shape == (2, 1, 3, 4)
    assert full_k is full.keys and full_v is full.values
    assert sparse_k is paged.keys and sparse_v is paged.values
    assert full_args["cache_seqlens"] is full.lengths_cuda
    assert sparse_args["cache_seqlens"] is paged.lengths_cuda
    assert sparse_args["cache_seqlens"].tolist() == [129, 257]
    assert "block_table" not in full_args
    assert torch.equal(sparse_args["block_table"], table[:, :2])
    assert sparse_args["block_table"].stride() == (3, 1)
    assert captured[1][4]["cu_seqlens_k"].tolist() == [0, 129, 386]
    for args in (full_args, sparse_args):
        assert all(args[key] is None for key in ("k", "v", "rotary_cos", "rotary_sin"))
        assert args["causal"] is True and args["window_size"] == (-1, -1)
        assert args["softmax_scale"] == 0.5
    assert all(torch.equal(a, b) for a, b in zip(sources, before))


@pytest.mark.parametrize("same_entry", [False, True])
def test_consumer_diagnosis_pairs_each_group_before_summarizing(monkeypatch, same_entry):
    events, actions = fake_cuda_events(monkeypatch)
    clock = {"ns": 0}
    counts = {}
    comparison_path = "paged_kvcache" if same_entry else "index"
    paths = ("full", "paged", "paged_kvcache") if same_entry else ("full", "index", "paged")
    names = tuple(f"{path}:{mode}" for mode in ("wrapper", "prepared") for path in paths)
    repeats, warmup = 2, 1

    def function(name):
        counts[name] = counts.get(name, 0) + 1
        trial = max(0, (counts[name] - warmup - 1) // repeats)
        # Median(full-index) is zero, while median(full)-median(index)
        # would be 100us. This exposes accidental unpaired aggregation.
        is_high_median = name.startswith("full:") or (same_entry and name.startswith("paged:"))
        durations = (10, 110, 110) if is_high_median else (10, 10, 110)
        clock["ns"] += durations[trial % 3] * 1000

    monkeypatch.setattr(reference.time, "perf_counter_ns", lambda: clock["ns"])
    result = reference.measure_ready_consumers(
        {name: lambda name=name: function(name) for name in names}, warmup, 12, repeats)
    assert len(events) == 12
    assert all(counts[name] == warmup + 12 * repeats for name in names)
    groups = result["trial_groups"]
    for name in names:
        assert [sum(group["order"][position] == name for group in groups)
                for position in range(6)] == [2] * 6
    for mode in ("wrapper", "prepared"):
        paired = result["paired_consumer_difference_us"][f"full_minus_{comparison_path}:{mode}"]
        expected = [g["samples"][f"full:{mode}"]["wall_us_per_call"] -
                    g["samples"][f"{comparison_path}:{mode}"]["wall_us_per_call"] for g in groups]
        assert paired["wall_us_per_call"]["trials"] == expected
        assert paired["wall_us_per_call"]["median"] == 0
        assert (result["timing"][f"full:{mode}"]["wall_us_per_call"]["median"] -
                result["timing"][f"{comparison_path}:{mode}"]["wall_us_per_call"]["median"]) == 100
        if same_entry:
            entry = result["paired_consumer_difference_us"][f"paged_varlen_minus_kvcache:{mode}"]
            expected = [g["samples"][f"paged:{mode}"]["wall_us_per_call"] -
                        g["samples"][f"paged_kvcache:{mode}"]["wall_us_per_call"] for g in groups]
            assert entry["wall_us_per_call"]["trials"] == expected
            assert entry["wall_us_per_call"]["median"] == 0
    assert "empty" not in actions  # Input-ready diagnosis keeps warm backings.


def batch_profile_driver():
    spec = importlib.util.spec_from_file_location(
        "kvzap_batch_profile_test", Path(__file__).parents[1] / "tools/profile_kvzap_batch_b.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_batch_host_recorder_adds_no_stage_device_events_or_fences(monkeypatch):
    driver = batch_profile_driver()
    events, actions = fake_cuda_events(monkeypatch)
    recorder = driver.host_recorder()
    assert recorder.gpu_stages == set()
    assert recorder.cpu_stages == driver.CPU_STAGES | driver.API_STAGES
    assert events == [] and actions == ["sync"]  # Preparation only, outside timing.
    recorder.step = 130
    marker = object()
    for label in ("cpu_task_compile", "tail_writeback", "attention"):
        assert recorder(label, lambda: marker) is marker
    rows = recorder.resolve()
    assert [row["decode_call"] for row in rows] == [130, 130, 130]
    assert all(row["cuda_interval_us"] is None for row in rows)
    assert events == [] and actions == ["sync"]


@pytest.mark.parametrize("path", ["full", "batch_paged"])
@pytest.mark.parametrize("instrumented", [False, True])
def test_batch_profile_trial_preserves_checkpoints_and_separates_sync_from_host_residual(
        monkeypatch, path, instrumented):
    driver = batch_profile_driver()
    events, _ = fake_cuda_events(monkeypatch)
    clock = {"ns": 0}
    original_event = driver.torch.cuda.Event

    def event(**kwargs):
        result = original_event(**kwargs)
        old_record, old_sync = result.record, result.synchronize

        def record():
            old_record()
            clock["ns"] += 1000

        def synchronize():
            old_sync()
            clock["ns"] += 2000

        result.record, result.synchronize = record, synchronize
        return result

    monkeypatch.setattr(driver.torch.cuda, "Event", event)
    monkeypatch.setattr(driver.time, "perf_counter_ns", lambda: clock["ns"])
    modules, frozen = object(), object()
    calls = []

    def work(us):
        clock["ns"] += us * 1000

    def hooked(layer, actual_path, n, loaded, measure, checkpoint=None):
        assert actual_path == path and loaded is modules and n == 4
        calls.append("instrumented")
        measure("initialization", lambda: work(10))
        checkpoint(0)
        for call in range(1, n + 1):
            measure.step = call
            measure("cpu_task_compile", lambda: work(3))
            measure("attention", lambda: work(7))
            checkpoint(call)
        return {"runtime": {"path": path}, "output": None}

    def plain(layer, actual_path, n, loaded, checkpoint=None):
        assert actual_path == path and loaded is frozen and n == 4
        calls.append("control")
        work(10)
        checkpoint(0)
        for call in range(1, n + 1):
            work(10)
            checkpoint(call)
        return {"runtime": {"path": path}, "output": None}

    monkeypatch.setattr(driver, "run_hooked", hooked)
    monkeypatch.setattr(driver.base, "run_batch_sequence", plain)
    monkeypatch.setattr(driver.base, "batch_accounting", lambda runtime: {"path": runtime["path"]})
    row = driver.trial({"steps": [{}, {}, {}, {}]}, path, instrumented, modules, frozen, [1, 4])
    assert calls == ["instrumented" if instrumented else "control"]
    assert [item["call"] for item in row["checkpoints"]] == [0, 1, 4]
    assert row["initialization_wall_us"] == 13
    assert row["whole_wall_us"] == 59
    assert row["whole_cuda_interval_us"] == 250
    assert row["checkpoint_sync_host_us"] == 6
    assert row["accounting"] == {"path": path}
    assert len(events) == 4  # Whole/checkpoint events only; no per-stage CUDA events.
    if instrumented:
        assert row["pure_cpu_host_us"] == 12
        assert row["stage_totals"]["initialization"]["host_wall_us"] == 10
        assert "initialization" not in row["steady_stage_totals"]
        assert row["steady_stage_totals"]["attention"]["host_wall_us"] == 28
        assert row["loop_recording_residual_host_us"] == 3
        assert row["whole_wall_us"] == (sum(item["host_wall_us"] for item in row["stage_rows"]) +
                                         row["checkpoint_sync_host_us"] + row["loop_recording_residual_host_us"])
    else:
        assert "stage_rows" not in row and "loop_recording_residual_host_us" not in row


def test_batch_profile_four_variants_are_balanced_and_perturbation_is_paired(monkeypatch, tmp_path):
    driver = batch_profile_driver()
    fake_cuda_events(monkeypatch)
    modules, frozen = object(), object()
    layer = {"layer": 17, "steps": [{}, {}, {}, {}]}
    prior = {"paths": {path: {"accounting": {"path": path}} for path in driver.PATHS}}
    warmup, counts = [], {}

    def sequence(layer, path, n, loaded, *args, **kwargs):
        warmup.append((path, loaded is modules))
        return {"runtime": {"path": path}, "output": None}

    def trial(layer, path, instrumented, loaded, reference, prefixes):
        assert loaded is modules and reference is frozen and prefixes == [4]
        key = (path, instrumented)
        index = counts.get(key, 0)
        counts[key] = index + 1
        # Paired median is zero although the two independent medians differ.
        values = (10, 10, 110) if instrumented else (10, 110, 110)
        return {"path": path, "mode": "instrumented" if instrumented else "control",
                "whole_wall_us": values[index % 3], "whole_cuda_interval_us": 8,
                "initialization_wall_us": 1, "checkpoint_sync_host_us": 2,
                "pure_cpu_host_us": 3, "steady_stage_totals": {"cpu_task_compile": {"host_wall_us": 3}},
                "accounting": {"path": path}}

    monkeypatch.setattr(driver, "validate_hooks", lambda *args: {"status": "PASS"})
    monkeypatch.setattr(driver, "run_hooked", sequence)
    monkeypatch.setattr(driver.base, "run_batch_sequence", sequence)
    monkeypatch.setattr(driver, "trial", trial)
    result = driver.profile_layer({}, layer, modules, frozen, prior, tmp_path, trials=8, trace=False)
    assert warmup == [(path, hooked) for path in driver.PATHS for hooked in (False, True)]
    variants = ("full/control", "full/instrumented", "batch_paged/control", "batch_paged/instrumented")
    assert set(result["summary"]) == set(variants)
    for variant in variants:
        assert [sum(group["order"][position] == variant for group in result["paired_trials"])
                for position in range(4)] == [2, 2, 2, 2]
    for path in driver.PATHS:
        paired = result["instrumented_minus_control_wall_us"][path]
        expected = [next(row["whole_wall_us"] for row in group["samples"]
                         if row["path"] == path and row["mode"] == "instrumented") -
                    next(row["whole_wall_us"] for row in group["samples"]
                         if row["path"] == path and row["mode"] == "control")
                    for group in result["paired_trials"]]
        assert paired["trials"] == expected and paired["median"] == 0
        assert (result["summary"][path + "/instrumented"]["whole_wall_us"]["median"] -
                result["summary"][path + "/control"]["whole_wall_us"]["median"]) == -100


def test_batch_device_trace_primes_events_and_keeps_full_lifecycle_checkpoints(monkeypatch, tmp_path):
    from contextlib import nullcontext
    import json

    driver = batch_profile_driver()
    events, actions = fake_cuda_events(monkeypatch)
    scopes = []
    modules = object()

    class Profiler:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def export_chrome_trace(self, path):
            Path(path).write_text(json.dumps({"traceEvents": []}))

    def sequence(layer, path, n, loaded, measure, checkpoint):
        assert n == 257 and loaded is modules and path == "batch_paged"
        assert len(events) == 5 and all(event.records == 1 for event in events)
        measure("initialization", lambda: None)
        checkpoint(0)
        for call in range(1, n + 1):
            measure.step = call
            checkpoint(call)
        return {"runtime": {"path": path}, "output": None}

    monkeypatch.setattr(driver.torch.profiler, "profile", lambda **kwargs: Profiler())
    monkeypatch.setattr(driver.torch.profiler, "record_function",
                        lambda label: nullcontext(scopes.append(label)))
    monkeypatch.setattr(driver, "run_hooked", sequence)
    monkeypatch.setattr(driver.base, "batch_accounting", lambda runtime: {"calls": 257})
    result = driver.device_trace({"steps": [{}] * 257}, "batch_paged", modules, tmp_path / "trace.json")
    assert result["decode_calls"] == 257 and result["accounting"] == {"calls": 257}
    assert result["checkpoints"] == [0, 4, 128, 130, 257]
    assert scopes == ["kvzap_batch::0::initialization"] + [
        f"kvzap_batch::{call}::checkpoint_sync" for call in result["checkpoints"]]
    assert len(events) == 5 and all(event.records == 2 for event in events)
    assert actions == ["sync", "gc", "sync", "empty"]  # No extra step/ending device fence.


def test_local_comparison_reuses_each_runner_and_balances_three_paths(monkeypatch):
    from tools import run_kvzap_local_comparison as local

    fake_cuda_events(monkeypatch)
    calls = []

    def sequence(layer, path, n, modules, checkpoint=None, observe=None):
        assert path in local.PATHS and layer["max_append"] == 257 and n == 4 and observe is None
        calls.append(path)
        if checkpoint:
            for call in range(n + 1):
                checkpoint(call)
        return {"runtime": {"path": path}, "output": None}

    def batch(*args, **kwargs):
        assert args[1] in {"full", "batch_paged"}
        return sequence(*args, **kwargs)

    def triton(*args, **kwargs):
        assert args[1] == "local_paged"
        return sequence(*args, **kwargs)

    monkeypatch.setattr(local.base, "run_batch_sequence", batch)
    monkeypatch.setattr(local.base, "run_local_sequence", triton)
    monkeypatch.setattr(local.base, "batch_accounting", lambda runtime: {"path": runtime["path"]})
    monkeypatch.setattr(local, "cache_entries", lambda: 3)
    for name, value in (("memory_allocated", 100), ("memory_reserved", 120),
                        ("max_memory_allocated", 200), ("max_memory_reserved", 240)):
        monkeypatch.setattr(local.torch.cuda, name, lambda v=value: v)
    monkeypatch.setattr(local.torch.cuda, "reset_peak_memory_stats", lambda: None)
    layer = {**tiny_layer(), "layer": 17}
    prior = {"paths": {p: {"accounting": {"path": p}} for p in local.PATHS}}
    result = local.measure_layer(layer, {}, prior, [4], 1, 12)
    assert len(calls) == 3 + 12 * 3 + 3  # Warmup, normal measurements, isolated peaks.
    for path in local.PATHS:
        assert [sum(g["order"][position] == path for g in result["trial_groups"])
                for position in range(3)] == [4, 4, 4]
        peak = result["memory"][path][0]
        assert peak["peak_increment_bytes"]["allocated"] == 100
        assert peak["released_bytes"] == peak["baseline_bytes"]
    assert result["compiled_entries_before_after"] == [3, 3]
    with pytest.raises(ValueError):
        local.run_sequence(layer, "index", 4, {})


def test_local_comparison_differences_use_paired_groups():
    from tools import run_kvzap_local_comparison as local

    groups = []
    for full, sparse in zip((10, 110, 110), (10, 10, 110)):
        groups.append({"samples": [{"path": p, "prefixes": [{"decode_calls": 4,
            "synchronized_wall_us": value, "cuda_interval_us": value / 2}]}
            for p, value in (("full", full), ("batch_paged", 200), ("local_paged", sparse))]})
    result = local.paired_differences(groups, [4])["local_paged_vs_full"][0]
    assert result["synchronized_wall_us"]["difference_us"]["trials"] == [0, -100, 0]
    assert result["synchronized_wall_us"]["difference_us"]["median"] == 0
    assert result["synchronized_wall_us"]["faster_pairs"] == 1
    assert result["cuda_interval_us"]["difference_us"]["trials"] == [0, -50, 0]


def test_local_diagnostics_balance_six_variants_and_use_plain_control(monkeypatch, tmp_path):
    from tools import run_kvzap_local_comparison as local

    fake_cuda_events(monkeypatch)
    prior = {"paths": {p: {"accounting": {"path": p}} for p in local.PATHS}}
    monkeypatch.setattr(local, "warm_paths", lambda *args: None)
    monkeypatch.setattr(local, "cache_entries", lambda: 3)
    monkeypatch.setattr(local.diagnostic, "run_hooked", lambda *args: {})

    def trial(layer, path, instrumented, modules, frozen, prefixes, *, runner):
        assert runner is local.run_sequence and modules is frozen and prefixes == [4]
        return {"path": path, "mode": "instrumented" if instrumented else "control",
                "whole_wall_us": 15 if instrumented else 10, "accounting": {"path": path},
                "stage_rows": [], "steady_stage_totals": {"attention": {"host_wall_us": 3}}}

    monkeypatch.setattr(local.diagnostic, "trial", trial)
    monkeypatch.setattr(local.diagnostic, "device_trace", lambda layer, path, modules, output:
                        {"accounting": {"path": path}, "decode_calls": 4})
    result = local.diagnose_layer({**tiny_layer(), "layer": 17}, {}, prior, [4], 12, tmp_path)
    variants = [f"{p}/{mode}" for p in local.PATHS for mode in ("control", "instrumented")]
    for variant in variants:
        assert [sum(g["order"][position] == variant for g in result["paired_trials"])
                for position in range(6)] == [2] * 6
    assert all(s["median"] == 5 for s in result["instrumented_minus_control_wall_us"].values())
    assert set(result["device_traces"]) == set(local.PATHS)


def test_local_measurement_rejects_other_protocol_proof():
    from tools import run_kvzap_local_comparison as local

    expected = {**batch_benchmark_metadata(), "paths": list(local.PATHS), "execution_mode": local.MODE}
    proof = {**expected, "status": "PASS", "action": "local-compare-validate"}
    local.base.validate_benchmark_proof(proof, expected, action="local-compare-validate", execution_mode=local.MODE)
    for key, value in (("action", "batch-validate"), ("paths", list(reference.BATCH_PATHS)),
                       ("declared_max_append", 4), ("consumer", "varlen")):
        with pytest.raises(ValueError):
            local.base.validate_benchmark_proof({**proof, key: value}, expected,
                                                action="local-compare-validate", execution_mode=local.MODE)
