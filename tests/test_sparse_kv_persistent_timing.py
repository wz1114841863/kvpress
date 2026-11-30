"""CPU-only checks for real-prefix measurement bookkeeping; no GPU work."""

import importlib.util
from pathlib import Path

import pytest


_spec = importlib.util.spec_from_file_location(
    "persistent_baseline_timing", Path(__file__).parents[1] / "tools/run_kvzap_persistent_baseline.py"
)
baseline = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(baseline)


def test_three_path_orders_balance_every_position():
    orders = baseline.balanced_orders(baseline.PATHS, 6)
    assert len(set(orders)) == 6
    for path in baseline.PATHS:
        assert [sum(order[i] == path for order in orders) for i in range(3)] == [2, 2, 2]


def test_prefixes_are_real_sorted_unique_and_bounded():
    assert baseline.selected_prefixes([4, 1, 4, 2], 4) == [1, 2, 4]
    with pytest.raises(ValueError, match="real Decode"):
        baseline.selected_prefixes([8], 4)


def test_orders_require_three_distinct_paths():
    with pytest.raises(ValueError, match="three distinct"):
        baseline.balanced_orders(("boolean", "boolean", "index"), 6)


def mock_events(monkeypatch):
    created = []

    class Event:
        def __init__(self, enable_timing):
            assert enable_timing
            self.records = 0
            created.append(self)

        def record(self):
            self.records += 1

        def synchronize(self):
            assert self.records >= 2

        def elapsed_time(self, end):
            assert self.records == end.records == 2
            return 0.125

    monkeypatch.setattr(baseline.torch.cuda, "Event", Event)
    monkeypatch.setattr(baseline.torch.cuda, "synchronize", lambda: None)
    return created


def test_each_trial_restarts_sequence_and_records_cumulative_prefix_units(monkeypatch):
    events = mock_events(monkeypatch)
    calls = []

    def factory(name):
        def candidate(callback):
            calls.append(name)
            if callback:
                assert all(event.records >= 1 for event in events)
                callback(0)
                for n in range(1, 5):
                    callback(n)
            return {"copy_prefixes": [{"decode_calls": 4, "copy_bytes": {"gather": 20}}]}
        return candidate

    stats, groups = baseline.measure_sequences(
        {name: factory(name) for name in baseline.PATHS}, [1, 4], warmup=1, trials=6,
    )
    assert calls[:3] == list(baseline.PATHS)
    assert len(calls) == 3 + 6 * 3
    assert len(events) == 6 * 3 * 4
    for group in groups:
        assert group["utc_start_ns"] <= group["utc_end_ns"]
        assert [row["path"] for row in group["samples"]] == group["order"]
        for sample in group["samples"]:
            assert sample["initialization"][0]["decode_calls"] == 0
            assert [row["decode_calls"] for row in sample["prefixes"]] == [1, 4]
            for row in sample["prefixes"]:
                assert row["cuda_interval_us"] == 125
                assert row["synchronized_wall_us"] == row["wall_elapsed_ns"] / 1000
    for path, rows in stats.items():
        assert len(rows) == 2
        assert rows[1]["cuda_interval_us"]["trials"] == [125] * 6
        assert rows[1]["average_wall_us_per_decode"]["median"] == rows[1]["synchronized_wall_us"]["median"] / 4


def test_measurement_rejects_missing_real_prefix(monkeypatch):
    mock_events(monkeypatch)

    def missing(callback):
        callback(1)
        return {"copy_prefixes": []}

    with pytest.raises(AssertionError, match="every requested"):
        baseline.measure_sequences({name: missing for name in baseline.PATHS}, [1, 4], warmup=0, trials=1)


def test_position_comparison_pairs_fresh_sequences_in_alternating_order(monkeypatch):
    mock_events(monkeypatch)
    calls = []

    def candidate(name):
        def run(checkpoint):
            calls.append(name)
            checkpoint(0)
            checkpoint(1)
            checkpoint(4)
            return {"copy_prefixes": [{"decode_calls": 4, "copy_bytes": {"head_concat": 20}}]}
        return run

    orders = [("python", "tensor") if i % 2 == 0 else ("tensor", "python") for i in range(6)]
    summary, groups = baseline.measure_sequences(
        {name: candidate(name) for name in ("python", "tensor")}, [1, 4], warmup=0, trials=6, orders=orders,
    )
    assert calls == [name for order in orders for name in order]
    assert [tuple(group["order"]) for group in groups] == orders
    assert set(summary) == {"python", "tensor"}
    assert all(len(row["synchronized_wall_us"]["trials"]) == 6 for rows in summary.values() for row in rows)


def test_persistent_first_pack_is_charged_only_to_its_trajectory():
    # No CUDA or KV work: check the real runner's initialization and checkpoints.
    from types import SimpleNamespace

    calls = []
    packed = SimpleNamespace(keys="pk", values="pv", positions=((0,),),
                             copy_bytes={"initial_gather": 10})
    persistent = SimpleNamespace(pack_initial=lambda *args, **kwargs: (calls.append("initial") or packed))
    ops = SimpleNamespace(prepare_attention_metadata=lambda mask: (1, 2, 3),
                          flash_attention_prepared=lambda *args: "output")
    step = {"mask": None, "query": None, "scale": 1,
            "post_selected_cpu": SimpleNamespace(shape=(1, 2))}
    layer = {"initial": {"keys": None, "values": None, "selected": None}, "steps": [step]}
    original = baseline.pack_for_step
    try:
        baseline.pack_for_step = lambda path, previous, *args: (
            packed if path == "persistent" else ("k", "v"), {"update": 20})
        result = baseline.run_sequence(layer, "persistent", 1, ops, persistent)
        assert calls == ["initial"]
        assert result["copy_prefixes"][-1]["copy_bytes"] == {"initial_gather": 10, "update": 20}
        calls.clear()
        baseline.run_sequence(layer, "boolean", 1, ops, persistent)
        assert calls == []
    finally:
        baseline.pack_for_step = original


def test_stage_recorder_initializes_events_and_never_fences_each_stage(monkeypatch):
    events = mock_events(monkeypatch)
    syncs = []
    monkeypatch.setattr(baseline.torch.cuda, "synchronize", lambda: syncs.append("sync"))
    recorder = baseline.StageRecorder(2)
    recorder.step = 3

    def operation():
        assert all(event.records >= 1 for event in events)
        return "unchanged"

    assert recorder("cpu_selection", operation) == "unchanged"
    assert recorder("head_concat", operation) == "unchanged"
    assert syncs == ["sync"]  # initialization only; no stage synchronization
    rows = recorder.resolve()
    assert rows[0]["decode_call"] == rows[1]["decode_call"] == 3
    assert rows[0]["cuda_interval_us"] is None
    assert rows[1]["cuda_interval_us"] == 125
    assert all(row["host_wall_us"] >= 0 for row in rows)


def test_profile_stage_accounting_keeps_cpu_and_device_intervals_separate():
    rows = [{"stage": "cpu_selection", "host_wall_us": 200, "cuda_interval_us": None},
            {"stage": "head_concat", "host_wall_us": 30, "cuda_interval_us": 15},
            {"stage": "head_concat", "host_wall_us": 40, "cuda_interval_us": 18}]
    totals = baseline.profile_stage_totals(rows)
    assert totals["cpu_selection"] == {"calls": 1, "host_wall_us": 200, "cuda_interval_us": None}
    assert totals["head_concat"] == {"calls": 2, "host_wall_us": 70, "cuda_interval_us": 33}


@pytest.mark.parametrize("position_mode", ["python", "tensor"])
@pytest.mark.parametrize("write_mode", ["concat", "direct"])
def test_hooked_sequence_is_compared_to_actual_unhooked_updates_without_fa(position_mode, write_mode):
    from types import SimpleNamespace
    import torch

    persistent = baseline.load_research("sparse_kv_persistent")
    keys = torch.arange(2 * 5 * 2, dtype=torch.float32).reshape(1, 2, 5, 2)
    values = keys + 100
    initial = torch.tensor([[True, False, True], [True, True, True]])
    masks = [torch.tensor([[True, False, True, True], [True, True, True, True]]),
             torch.tensor([[True, False, False, True, True], [True, False, True, True, True]])]
    steps = []
    for position, selected in enumerate(masks, 3):
        steps.append({"keys": keys[:, :, :position + 1].contiguous(),
                      "values": values[:, :, :position + 1].contiguous(),
                      "new_keys": keys[:, :, position:position + 1].contiguous(),
                      "new_values": values[:, :, position:position + 1].contiguous(),
                      "new_positions": (position,), "selected_cpu": selected, "mask": selected,
                      "post_selected_cpu": selected, "query": None, "scale": 1})
    layer = {"initial": {"keys": keys[:, :, :3].contiguous(), "values": values[:, :, :3].contiguous(),
                         "selected": initial}, "steps": steps, "position_mode": position_mode, "write_mode": write_mode}
    ops = SimpleNamespace(prepare_attention_metadata=lambda mask: (None,),
                          flash_attention_prepared=lambda query, k, v, *args: torch.stack((k.sum(), v.sum())))
    labels = []

    def observe_stage(label, function):
        labels.append(label)
        return function()

    plain = baseline.run_sequence(layer, "persistent", 2, ops, persistent)
    hooked = baseline.run_profile_sequence(layer, 2, ops, persistent, observe_stage)
    assert plain["copy_prefixes"] == hooked["copy_prefixes"]
    assert torch.equal(plain["_live"][-1], hooked["_live"][-1])
    assert labels.count("initial_pack") == 1 and labels.count("cpu_selection") == 2
    assert labels.count("attention") == 2
    assert ("old_filter" if write_mode == "concat" else "direct_write") in labels
    assert baseline.validate_profile_path(layer, 2, ops, persistent, observe_stage) == [
        {"decode_call": i, "kv_exact": True, "positions_exact": True,
         "attention_exact": True, "copy_accounting_exact": True} for i in (1, 2)]


def test_profile_trial_runs_fresh_control_and_uses_total_time_units(monkeypatch):
    mock_events(monkeypatch)
    calls = []

    def control(*args):
        calls.append("control")
        return {"copy_prefixes": [{"copy_bytes": {"copy": 7}}]}

    def instrumented(layer, n, ops, persistent, measure):
        calls.append("instrumented")
        measure("cpu_selection", lambda: None)
        measure("attention", lambda: None)
        return {"copy_prefixes": [{"copy_bytes": {"copy": 7}}]}

    monkeypatch.setattr(baseline, "run_sequence", control)
    monkeypatch.setattr(baseline, "run_profile_sequence", instrumented)
    layer = {"initial": {"post_protected_counts": [128, 128]}}
    a = baseline.profile_trial(layer, "control", 4, None, None)
    b = baseline.profile_trial(layer, "instrumented", 4, None, None)
    assert calls == ["control", "instrumented"]
    assert a["whole_cuda_interval_us"] == b["whole_cuda_interval_us"] == 125
    assert a["copy_bytes"] == b["copy_bytes"] == {"copy": 7}
    assert b["stage_totals"]["attention"]["cuda_interval_us"] == 125
    assert b["pure_cpu_host_us"] == b["stage_totals"]["cpu_selection"]["host_wall_us"]


def test_profiler_fields_use_supported_device_attribute_and_preserve_missing():
    from types import SimpleNamespace
    common = {"count": 2, "cpu_time_total": 30.0, "self_cpu_time_total": 10.0}
    rows = baseline.profiler_operation_rows([
        SimpleNamespace(key="kvzap::head_concat", device_time_total=7.0, **common),
        SimpleNamespace(key="legacy", cuda_time_total=8.0, **common),
        SimpleNamespace(key="unsupported", **common),
    ])
    assert [row["device_total_us"] for row in rows] == [7.0, 8.0, None]
    assert rows[0]["device_type"] == "Unknown"


def test_profiler_trace_counts_leaf_work_and_excludes_gpu_annotations():
    result = baseline.profiler_trace_device_activities({"traceEvents": [
        {"ph": "X", "cat": "kernel", "name": "copy_kernel", "dur": 20},
        {"ph": "X", "cat": "gpu_memcpy", "name": "Memcpy HtoD", "dur": 3},
        {"ph": "X", "cat": "gpu_user_annotation", "name": "kvzap::head_concat", "dur": 200},
        {"ph": "X", "cat": "cpu_op", "name": "aten::cat", "dur": 100},
    ]})
    assert result["device_leaf_activity_count"] == 2
    assert result["kernel_activity_count"] == 1 and result["kernel_duration_us"] == 20
    assert result["memcpy_activity_count"] == 1 and result["memcpy_duration_us"] == 3
    assert result["excluded_gpu_annotation_count"] == 1
    assert {row["name"] for row in result["device_leaf_activities"]} == {"copy_kernel", "Memcpy HtoD"}


def trace_event(category, name, timestamp, duration, *, external=None, correlation=None, **args):
    if external is not None:
        args["External id"] = external
    if correlation is not None:
        args["correlation"] = correlation
    return {"ph": "X", "cat": category, "name": name, "ts": timestamp, "dur": duration,
            "pid": 0 if category in {"kernel", "gpu_memcpy"} else 123,
            "tid": 7 if category in {"kernel", "gpu_memcpy"} else 123, "args": args}


def test_trace_stage_attribution_follows_cpu_external_id_not_later_gpu_timestamp():
    result = baseline.profiler_trace_stage_activities({"traceEvents": [
        trace_event("user_annotation", "kvzap_batch::0::initialization", 0, 5),
        trace_event("cpu_op", "aten::empty", 1, 2, external=1),
        trace_event("kernel", "initialize", 50, 4, external=1),
        trace_event("user_annotation", "kvzap_batch::130::tail_gather", 10, 10),
        trace_event("cpu_op", "aten::index_select", 12, 5, external=11),
        trace_event("cuda_runtime", "cudaLaunchKernel", 13, 2, external=11, correlation=99),
        trace_event("user_annotation", "kvzap_batch::130::attention", 1200, 200),
        trace_event("cpu_op", "flash_attn::_fwd", 1201, 40, external=22),
        trace_event("cuda_runtime", "cudaStreamSynchronize", 1205, 30, external=22),
        # The earlier Gather executes during the CPU Attention scope. Its
        # submitting operation, not this timestamp, determines ownership.
        trace_event("kernel", "indexSelect", 1250, 10, external=11),
        trace_event("kernel", "attention", 1300, 20, external=22),
        trace_event("gpu_user_annotation", "not_leaf_work", 0, 5000),
    ]})
    assert result["scope_count"] == 3 and result["external_id_conflicts"] == 0
    assert result["by_stage"]["tail_gather"]["device"]["kernel"] == {
        "calls": 1, "duration_us": 10, "known_bytes": 0,
        "activities_with_bytes": 0, "activities_without_bytes": 1}
    assert result["by_stage"]["attention"]["device"]["kernel"]["duration_us"] == 20
    assert result["by_phase"]["initialization"]["device"]["kernel"]["duration_us"] == 4
    assert result["by_phase"]["decode"]["device"]["kernel"]["duration_us"] == 30
    assert result["device_totals"]["kernel"]["calls"] == 3
    # Runtime synchronization duration is retained separately from device time.
    assert result["by_stage"]["attention"]["cuda_runtime"]["synchronization_api"] == {
        "calls": 1, "duration_us": 30}
    assert result["by_stage"]["attention"]["cpu_scope_wall_us"] == 200
    assert not result["unassigned_device_activities"]


def test_trace_stage_attribution_uses_runtime_correlation_and_preserves_unassigned_work():
    result = baseline.profiler_trace_stage_activities({"traceEvents": [
        trace_event("user_annotation", "kvzap_batch::257::keep_upload", 0, 10),
        trace_event("cuda_runtime", "cudaMemcpyAsync", 1, 2, external=3, correlation=4),
        # GPU external id is unavailable, but correlation identifies submission.
        trace_event("gpu_memcpy", "Memcpy HtoD", 1000, 3, correlation=4, bytes=8),
        trace_event("kernel", "unknown_kernel", 2000, 7, external=404),
        trace_event("cuda_runtime", "cudaEventSynchronize", 3000, 11, external=405),
    ]})
    copy = result["by_stage"]["keep_upload"]["device"]["gpu_memcpy"]
    assert copy["calls"] == 1 and copy["duration_us"] == 3 and copy["known_bytes"] == 8
    assert result["by_phase"]["unassigned"]["device"]["kernel"]["duration_us"] == 7
    assert result["unassigned_device_activities"]["kernel::unknown_kernel"]["calls"] == 1
    assert result["cuda_runtime_totals"]["synchronization_api"]["duration_us"] == 11
    assert {row["decode_call"] for row in result["by_call"]} == {None, 257}
    assert sum(row["device"].get("kernel", {}).get("calls", 0)
               for row in result["by_phase"].values()) == result["device_totals"]["kernel"]["calls"]


def test_trace_external_id_conflict_does_not_choose_a_stage_without_a_correlation():
    result = baseline.profiler_trace_stage_activities({"traceEvents": [
        trace_event("user_annotation", "kvzap_batch::1::tail_gather", 0, 10),
        trace_event("cpu_op", "aten::index_select", 1, 2, external=8),
        trace_event("user_annotation", "kvzap_batch::2::attention", 20, 10),
        trace_event("cpu_op", "flash_attn::_fwd", 21, 2, external=8),
        trace_event("kernel", "ambiguous_kernel", 100, 5, external=8),
    ]})
    assert result["external_id_conflicts"] == 1
    assert result["by_phase"]["unassigned"]["device"]["kernel"]["calls"] == 1
