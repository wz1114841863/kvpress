"""Measurement-contract checks, plus a small real-kernel reader-stub smoke.

No latency assertion is used. The GPU smoke exercises the measured runner,
not FlashAttention; real FA correctness is checked by the remote validator.
"""

import copy
import importlib.util
import json
import sys
from types import SimpleNamespace

import pytest
import torch

from tools import run_kvzap_streaming_comparison as comparison


def test_initialization_nested_accounting_and_no_decode_instrumentation():
    record = comparison.InitializationRecorder(gpu_events=False)
    assert record("state_create", lambda: record("init_gather", lambda: 42)) == 42
    record.step = 1
    assert record("graph_replay", lambda: 7) == 7
    rows = record.resolve()
    assert [(row["stage"], row["depth"], row["parent"]) for row in rows] == [
        ("state_create", 0, None), ("init_gather", 1, 0)]
    covered = rows[0]["host_inclusive_us"]
    result = comparison.initialization_breakdown(rows, {
        "synchronized_wall_us": covered + 12, "checkpoint_sync_wait_us": 5})
    assert sum(row["host_self_us"] for row in rows) == pytest.approx(covered)
    assert result["unscoped_host_us"] == pytest.approx(7)
    assert all(row["cuda_interval_us"] is None for row in rows)
    with pytest.raises(ValueError, match="propagated"):
        comparison.InitializationRecorder(gpu_events=False)("state_create", lambda: (
            (_ for _ in ()).throw(ValueError("propagated"))))


@pytest.mark.skipif(not torch.cuda.is_available() or importlib.util.find_spec("triton") is None,
                    reason="requires existing CUDA/Triton; no dependency installation")
@pytest.mark.parametrize("kind", ("full", "snapshot", "native"))
def test_initialization_diagnostic_preserves_registered_data_and_bills(monkeypatch, kind):
    from tests.test_sparse_kv_registered import make_context

    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        full = kind == "full"
        unused, _, layer = make_context(monkeypatch, full, 4)
        del unused
        path = comparison.REGISTERED_FULL if full else comparison.REGISTERED_SPARSE
        if kind == "native":
            path = comparison.NATIVE_KEEP_PATH
            monkeypatch.setattr(comparison, "PATHS", comparison.REGISTERED_EXECUTION_PATHS)
            attach_synthetic_native_posts(layer)
        plain = comparison.run_sequence(layer, path, 4, {})
        record = comparison.InitializationRecorder()
        hooked = comparison.run_sequence(layer, path, 4, {}, measure=record)
        torch.testing.assert_close(plain["output"], hooked["output"], rtol=0, atol=0)
        assert comparison.frozen.account(plain["runtime"]) == comparison.frozen.account(hooked["runtime"])
        assert plain["feeder"] == hooked["feeder"]
        for tensor in ("keys", "values"):
            left, right = plain["runtime"]["state"], hooked["runtime"]["state"]
            # Compare live records only: uninitialized reservation is not data.
            actual = getattr(left, tensor)
            expected = getattr(right, tensor)
            for head in range(8):
                count = left.tokens if full else left.lengths_cpu[head]
                a = actual[head, :count] if full else actual[
                    left.page_starts[head]:left.page_starts[head] + left.capacity_pages[head]].view(-1, 1, 128)[:count]
                b = expected[head, :count] if full else expected[
                    right.page_starts[head]:right.page_starts[head] + right.capacity_pages[head]].view(-1, 1, 128)[:count]
                assert torch.equal(a, b)
        rows = record.resolve()
        labels = [row["stage"] for row in rows]
        assert "graph_replay" not in labels and "first_input_graph_setup" not in labels
        assert labels.count("cpu_source_registration") == 1
        assert labels.count("init_source_copy") == int(full)
        assert labels.count("init_gather") == (0 if full else 8)
        assert labels.count("slot_position_upload") == (0 if full else 8)
        assert labels.count("cpu_keep_extract_rows") == int(kind == "snapshot")
        assert labels.count("cpu_keep_stack") == int(kind == "snapshot")
        assert labels.count("cpu_native_post_validate") == int(kind == "native")
        assert labels.count("cpu_native_drop_stack") == int(kind == "native")
        assert labels.count("cpu_native_drop_to_keep") == int(kind == "native")
        assert all(row["cuda_interval_us"] >= 0 for row in rows if row["cuda_interval_us"] is not None)
        covered = sum(row["host_inclusive_us"] for row in rows if row["parent"] is None)
        comparison.initialization_breakdown(rows, {"synchronized_wall_us": covered + 1,
                                                   "checkpoint_sync_wait_us": 1})


def measurement_proof():
    path = comparison.REGISTERED_SPARSE
    return {"status": "PASS", "action": "stream-validate", "execution_mode": "test_mode",
        "contract": "saved_cpu_decisions_gpu_feeder_control", "input": "/saved/input.pt",
        "input_bytes": 123, "input_mtime_ns": 456, "profile": "kvzap_native_post_hook",
        "environment": {"torch": "unchanged"}, "consumer": "capacity_kvcache",
        "declared_max_append": 4096, "paths": [path], "page_size": 256,
        "steps": 4096, "layers": [17], "results": [{"layer": 17,
            "paths": {path: {"accounting": {"last_committed_post_version": 8193},
                              "per_step_checks": [{"values": [1, 2, 3]}]}},
            "feeder": {path: {"initial_full_decision_tape_bytes": 32768}},
            "large_reference_tree": [{"checks": [1, 2, 3]}]}]}


def test_compact_proof_preserves_contract_and_live_bills_without_mutating_artifact(tmp_path):
    source = measurement_proof()
    saved = copy.deepcopy(source)
    path = tmp_path / "proof.json"
    path.write_text(json.dumps(source))
    full, full_cost = comparison.load_measurement_proof(path, source)
    small, small_cost = comparison.load_measurement_proof(path, source, compact=True)
    assert full == saved == json.loads(path.read_text())
    assert full_cost["mode"] == "full" and small_cost["mode"] == "compact"
    assert full_cost["release_gc_wall_us"] == 0
    assert small_cost["total_wall_us"] >= sum(small_cost[key] for key in (
        "read_parse_wall_us", "contract_check_wall_us", "projection_release_wall_us"))
    comparison.base.validate_benchmark_proof(small, source, action="stream-validate", execution_mode="test_mode")
    prior = small["results"][0]
    route = source["paths"][0]
    assert set(prior) == {"layer", "paths", "feeder"}
    assert set(prior["paths"][route]) == {"accounting"}
    row = {"path": route, "accounting": dict(prior["paths"][route]["accounting"]),
           "feeder": dict(prior["feeder"][route])}
    comparison.check_sample(row, prior)
    row["accounting"]["last_committed_post_version"] -= 2
    with pytest.raises(AssertionError, match="accounting"):
        comparison.check_sample(row, prior)
    row["accounting"] = dict(prior["paths"][route]["accounting"])
    row["feeder"]["initial_full_decision_tape_bytes"] = 0
    with pytest.raises(AssertionError, match="feeder"):
        comparison.check_sample(row, prior)


@pytest.mark.parametrize("field,value", [("status", "FAIL"), ("environment", {"torch": "different"}),
    ("input_mtime_ns", 999), ("contract", "different"), ("steps", 257),
    ("execution_mode", "native_post_keep_comparison_v1"), ("paths", list(comparison.REGISTERED_EXECUTION_PATHS))])
def test_compact_proof_still_rejects_mismatching_original(tmp_path, field, value):
    expected = measurement_proof()
    changed = copy.deepcopy(expected)
    changed[field] = value
    path = tmp_path / "proof.json"
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError):
        comparison.load_measurement_proof(path, expected, compact=True)


@pytest.mark.parametrize("fail_body", (False, True))
def test_setup_diagnostic_forwards_framework_calls_and_restores_after_exception(monkeypatch, fail_body):
    events = []

    def collect(generation=2):
        events.append(("gc", generation))
        return 23

    class Graph:
        def capture_begin(self, **kwargs):
            events.append(("begin", kwargs))
        def capture_end(self):
            events.append("end")

    class Context:
        def __init__(self, graph):
            self.graph = graph
        def __enter__(self):
            torch.cuda.synchronize()
            assert comparison.gc.collect(2) == 23
            torch.cuda.empty_cache()
            self.graph.capture_begin(capture_error_mode="global")
            return self
        def __exit__(self, kind, value, traceback):
            self.graph.capture_end()
            return False

    monkeypatch.setattr(comparison.gc, "collect", collect)
    monkeypatch.setattr(torch.cuda, "graph", Context)
    monkeypatch.setattr(torch.cuda, "CUDAGraph", Graph)
    monkeypatch.setattr(torch.cuda, "synchronize", lambda: events.append("sync"))
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: events.append("empty_cache"))
    original_enter, original_begin = Context.__enter__, Graph.capture_begin
    captured = []
    try:
        with comparison.graph_setup_diagnostics() as captured:
            # The normal pre-sample cleanup is forwarded but not attributed to capture.
            assert comparison.gc.collect() == 23
            context = Context(Graph())
            with context as entered:
                assert entered is context
                events.append("body")
                if fail_body:
                    raise ValueError("body failed")
    except ValueError:
        assert fail_body
    assert events == [("gc", 2), "sync", ("gc", 2), "empty_cache",
                      ("begin", {"capture_error_mode": "global"}), "body", "end"]
    assert comparison.gc.collect is collect
    assert Context.__enter__ is original_enter and Graph.capture_begin is original_begin
    assert len(captured) == 1
    row = captured[0]
    assert set(row["calls"].values()) == {1}
    assert all(value >= 0 for value in row["phases_host_us"].values())
    assert sum(row["phases_host_us"].values()) == pytest.approx(row["context_host_wall_us"])
    assert (row["capture_api_and_body_host_us"] + row["framework_cleanup_and_context_host_us"]
            + row["phases_host_us"]["explicit_gc"]) == pytest.approx(row["context_host_wall_us"])


def sample_groups():
    groups = []
    for trial, (initial, first_step, steady) in enumerate(zip(
            (10, 110, 210), (100, 1, 2), (6, 30, 12))):
        samples = []
        for path in comparison.PATHS:
            factor = 2 if "_slot_" in path else 1

            def point(call, value):
                return {"decode_calls": call, "synchronized_wall_us": value * factor,
                        "cuda_interval_us": value * factor * 3}

            samples.append({"path": path, "initialization": point(0, initial),
                            "prefixes": [point(1, initial + first_step),
                                         point(4, initial + first_step + steady)]})
        # Trial/path identity must survive different execution orders.
        groups.append({"trial_index": trial, "samples": samples[trial:] + samples[:trial]})
    return groups


def test_phase_differences_precede_summary_and_steady_excludes_first_build():
    groups = sample_groups()
    saved = copy.deepcopy(groups)
    result = comparison.phase_results(groups, [1, 4])
    phases = result["timing"]["sparse_stream_graph"]
    assert phases["first_step"]["synchronized_wall_us"]["trials"] == [100, 1, 2]
    assert phases["first_step"]["synchronized_wall_us"]["median"] == 2
    steady = phases["steady_decode"]
    assert steady["synchronized_wall_us"]["trials"] == [6, 30, 12]
    assert steady["synchronized_wall_us"]["median"] == 12
    # Subtracting separately summarized timestamps would incorrectly give 30.
    assert (phases["complete"]["synchronized_wall_us"]["median"]
            - phases["first_output"]["synchronized_wall_us"]["median"]) == 30
    assert steady["decode_calls"] == 3
    assert steady["average_wall_us_per_decode"]["median"] == 4
    assert steady["average_cuda_interval_us_per_decode"]["median"] == 12
    pairs = result["paired_comparisons"]["steady_decode"][
        "sparse_stream_graph_vs_sparse_slot_graph"][0]
    assert pairs["synchronized_wall_us"]["difference_us"]["trials"] == [-6, -30, -12]
    assert pairs["synchronized_wall_us"]["ratio"]["trials"] == [0.5] * 3
    assert pairs["synchronized_wall_us"]["faster_pairs"] == 3
    assert groups == saved


def test_moving_graph_build_to_first_step_does_not_create_total_or_steady_gain():
    samples = []
    for path in comparison.PATHS:
        initial = 200 if "_slot_" in path else 20

        def point(call, value):
            return {"decode_calls": call, "synchronized_wall_us": value,
                    "cuda_interval_us": value}

        samples.append({"path": path, "initialization": point(0, initial),
                        "prefixes": [point(1, 220), point(257, 520)]})
    phases = comparison.phase_results([{"trial_index": 0, "samples": samples}], [1, 257])
    for prefix in ("full", "sparse"):
        key = f"{prefix}_stream_graph_vs_{prefix}_slot_graph"
        for phase in ("first_output", "complete", "steady_decode"):
            pair = phases["paired_comparisons"][phase][key][0]
            assert pair["synchronized_wall_us"]["ratio"]["median"] == 1
            assert pair["synchronized_wall_us"]["faster_pairs"] == 0
        assert phases["timing"][f"{prefix}_stream_graph"]["steady_decode"]["decode_calls"] == 256


def test_terminal_and_first_step_checkpoints_and_one_step_zero_steady():
    assert comparison.comparison_prefixes(4) == [1, 4]
    assert comparison.comparison_prefixes(129) == [1, 4, 128, 129]
    assert comparison.comparison_prefixes(257) == [1, 4, 128, 130, 257]
    assert comparison.comparison_prefixes(4096) == [1, 4, 128, 130, 257, 512, 1024, 2048, 4096]
    groups = sample_groups()
    for group in groups:
        for sample in group["samples"]:
            sample["prefixes"] = sample["prefixes"][:1]
    phases = comparison.phase_results(groups, [1])
    assert "steady_decode" not in phases["paired_comparisons"]
    for path in comparison.PATHS:
        steady = phases["timing"][path]["steady_decode"]
        assert steady["synchronized_wall_us"]["trials"] == [0, 0, 0]
        assert "average_wall_us_per_decode" not in steady


def test_registered_long_intervals_preserve_pair_identity_and_startup_cost():
    full, sparse = comparison.REGISTERED_PATHS
    groups = sample_groups()
    for group in groups:
        for sample in group["samples"]:
            sample["path"] = {"full_stream_graph": full, "sparse_slot_graph": sparse}.get(sample["path"], "unused")
        group["samples"] = [sample for sample in group["samples"] if sample["path"] != "unused"]
    result = comparison.frozen.interval_results(groups, [1, 4], paths=(full, sparse), pairs=((sparse, full),))
    first, later = result["timing"][full]
    assert first["synchronized_wall_us"]["trials"] == [100, 1, 2]
    assert later["synchronized_wall_us"]["trials"] == [6, 30, 12]
    assert later["interval_decode_calls"] == 3
    assert later["average_wall_us_per_decode"]["median"] == 4
    pair = result["paired_comparisons"][f"{sparse}_vs_{full}"][1]
    assert pair["synchronized_wall_us"]["difference_us"]["trials"] == [6, 30, 12]
    assert pair["synchronized_wall_us"]["ratio"]["trials"] == [2.0] * 3
    assert pair["synchronized_wall_us"]["faster_pairs"] == 0


def test_measurement_cannot_drop_feeder_cost_while_retaining_same_cache_account():
    path = "sparse_stream_graph"
    row = {"path": path, "accounting": {"last_committed_post_version": 515},
           "feeder": {"current_keep_extractions": 256, "keep_h2d_payload_bytes": 2048,
                      "initial_full_decision_tape_bytes": 0}}
    prior = {"paths": {path: {"accounting": copy.deepcopy(row["accounting"])}},
             "feeder": {path: copy.deepcopy(row["feeder"])}}
    comparison.check_sample(row, prior)
    row["feeder"]["keep_h2d_payload_bytes"] = 0
    with pytest.raises(AssertionError, match="feeder"):
        comparison.check_sample(row, prior)


def test_gpu_replay_prepares_predecessor_rows_once_with_frozen_rules():
    # A small independent CPU oracle for the post -> next Attention mapping.
    heads, length, budget = 8, 128, 6
    previous = torch.ones(heads, length, dtype=torch.bool)
    frames, expected = [], [torch.ones(heads, dtype=torch.bool)]
    for call in range(1, budget + 1):
        current = torch.cat((previous, torch.ones(heads, 1, dtype=torch.bool)), dim=1)
        if call > 1:
            expected.append(previous[:, length + call - 130].clone())
        post = current.clone()
        post[:, length + call - 129] = (torch.arange(heads) + call) % 2 == 0
        frames.append({"selected_cpu": current, "post_selected_cpu": post})
        previous = post
    layer = {"initial": {"keys": torch.empty(1, heads, length, 1)},
             "steps": frames, "max_append": budget}
    stages = []

    def measure(label, function):
        stages.append(label)
        return function()

    rows = comparison.prepare_gpu_keep_rows(layer, "cpu", measure)
    assert torch.equal(torch.stack(rows), torch.stack(expected))
    assert stages == ["cpu_feeder_tape_prepare", "feeder_tape_h2d", "cpu_feeder_row_views"]
    assert len({row.untyped_storage().data_ptr() for row in rows}) == 1
    assert all(row.is_contiguous() and row.dtype == torch.bool for row in rows)
    with pytest.raises(ValueError, match="reservation"):
        comparison.prepare_gpu_keep_rows({**layer, "max_append": budget + 1}, "cpu")


def native_keep_layer(budget):
    """Synthetic decision transitions, including native post output provenance."""
    heads, length = 8, 128
    previous = torch.ones(heads, length, dtype=torch.bool)
    frames = []
    for call in range(1, budget + 1):
        current = torch.cat((previous, torch.ones(heads, 1, dtype=torch.bool)), dim=1)
        drop = ((torch.arange(heads) + call) % 3 == 0).reshape(1, heads, 1)
        previous = current.clone()
        previous[:, length + call - 129] = ~drop[0, :, 0]
        frames.append({"call_index": call, "post_version": 2 * call + 1,
                       "selected_cpu": current, "post_selected_cpu": previous,
                       "native_post_hook": {"matured_start": length + call - 129,
                           "matured_drop_mask": drop, "score_buffer_length": 128}})
    return {"initial": {"keys": torch.empty(1, heads, length, 1)},
            "steps": frames, "max_append": budget}


def attach_synthetic_native_posts(layer):
    length = layer["initial"]["keys"].shape[2]
    for row in layer["steps"]:
        mature = length + row["call_index"] - 129
        row["native_post_hook"] = {"matured_start": mature, "score_buffer_length": 128,
            "matured_drop_mask": (~row["post_selected_cpu"][:, mature]).reshape(1, 8, 1)}


@pytest.mark.parametrize("budget", (1, 4, 130))
def test_native_keep_matches_snapshot_and_ignores_terminal_post(budget):
    layer = native_keep_layer(budget)
    expected = comparison.prepare_gpu_keep_rows(layer, "cpu", return_tape=True)
    # post(B) cannot affect U1..UB. No attempt to consume a future decision.
    layer["steps"][-1]["native_post_hook"] = None
    stages = []

    def measure(label, function):
        stages.append(label)
        return function()

    actual = comparison.prepare_native_keep_tape(layer, "cpu", measure)
    assert torch.equal(actual, expected)
    assert actual[0].all() and actual.dtype == torch.bool and actual.is_contiguous()
    if budget > 1:
        assert torch.equal(actual[1], ~layer["steps"][0]["native_post_hook"]["matured_drop_mask"][0, :, 0])
    assert stages == ["cpu_feeder_tape_prepare", "cpu_native_post_validate",
                      *(["cpu_native_drop_stack"] if budget > 1 else []),
                      "cpu_native_drop_to_keep", "feeder_tape_h2d"]


@pytest.mark.parametrize("fault", ("missing", "none", "dtype", "heads", "multiple",
                                    "position", "window", "call", "version", "reservation"))
def test_native_keep_rejects_incompatible_post_without_snapshot_fallback(fault):
    layer = native_keep_layer(4)
    frame = layer["steps"][0]
    event = frame["native_post_hook"]
    if fault == "missing":
        del frame["native_post_hook"]
    elif fault == "none":
        event["matured_drop_mask"] = None
    elif fault == "dtype":
        event["matured_drop_mask"] = event["matured_drop_mask"].float()
    elif fault in {"heads", "multiple"}:
        event["matured_drop_mask"] = torch.zeros((1, 7, 1) if fault == "heads" else (1, 8, 2), dtype=torch.bool)
    elif fault == "position":
        event["matured_start"] += 1
    elif fault == "window":
        event["score_buffer_length"] = 129
    elif fault == "call":
        frame["call_index"] = 2
    elif fault == "version":
        frame["post_version"] = 5
    else:
        layer["max_append"] += 1
    with pytest.raises(ValueError, match="native KEEP replay"):
        comparison.prepare_native_keep_tape(layer, "cpu")


@pytest.mark.skipif(not torch.cuda.is_available() or importlib.util.find_spec("triton") is None,
                    reason="requires existing CUDA/Triton; no dependency installation")
@pytest.mark.parametrize("budget,steps", ((1, 1), (6, 4), (130, 130)))
def test_native_keep_registered_execution_matches_snapshot_and_charges_capacity(monkeypatch, budget, steps):
    from tests.test_sparse_kv_registered import make_context

    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        unused, _, layer = make_context(monkeypatch, False, budget)
        del unused
        monkeypatch.setattr(comparison, "PATHS", comparison.REGISTERED_EXECUTION_PATHS)
        attach_synthetic_native_posts(layer)
        baseline = comparison.run_sequence(layer, comparison.REGISTERED_SPARSE, steps, {})
        events = []

        def measure(label, function):
            events.append((measure.step, label))
            return function()

        candidate = comparison.run_sequence(layer, comparison.NATIVE_KEEP_PATH, steps, {}, measure=measure)
        torch.testing.assert_close(candidate["output"], baseline["output"], rtol=0, atol=0)
        assert comparison.frozen.account(candidate["runtime"]) == comparison.frozen.account(baseline["runtime"])
        left, right = candidate["runtime"]["state"], baseline["runtime"]["state"]
        # Only live records are data; reserved padding can be uninitialized.
        for a, b in zip(left.materialize(), right.materialize()):
            assert torch.equal(a, b)
        for a, b in zip(left.positions, right.positions):
            assert torch.equal(a, b)
        context = candidate["runtime"]["resident"]
        assert context.phase == "closed" and context.post_version == 2 * steps + 1
        assert torch.equal(context.keep_tape, baseline["runtime"]["resident"].keep_tape)
        bill = candidate["feeder"]
        assert bill["initial_keep_rows_prepared"] == budget
        assert bill["initial_full_decision_tape_bytes"] == budget * 8
        assert bill["native_post_rows_prepared"] == budget - 1
        assert bill["current_keep_device_rows"] == steps - 1
        assert bill["current_keep_extractions"] == bill["keep_h2d_payload_bytes"] == 0
        assert [(step, label) for step, label in events if label in {
            "cpu_native_post_validate", "cpu_native_drop_to_keep", "feeder_tape_h2d"}] == [
            (0, "cpu_native_post_validate"), (0, "cpu_native_drop_to_keep"), (0, "feeder_tape_h2d")]


@pytest.mark.skipif(not torch.cuda.is_available() or importlib.util.find_spec("triton") is None,
                    reason="requires existing CUDA/Triton; no dependency installation")
def test_native_keep_wrong_value_is_rejected_by_independent_snapshot_validator(monkeypatch):
    from tests.test_sparse_kv_registered import make_context

    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        unused, source, layer = make_context(monkeypatch, False, 2)
        del unused
        attach_synthetic_native_posts(layer)
        monkeypatch.setattr(comparison, "PATHS", comparison.REGISTERED_EXECUTION_PATHS)
        layer["steps"][0]["native_post_hook"]["matured_drop_mask"][0, 0, 0].logical_not_()
        raw = [{}] + [{"call_index": call, "keys": source[0][:, :, :640 + call],
                      "values": source[1][:, :, :640 + call]} for call in (1, 2)]
        monkeypatch.setattr(comparison.base, "iter_native_frames", lambda *args: iter(raw))
        # This test checks the independent identity/boundary gate, not FA numerics.
        modules = {"attention": SimpleNamespace(validate_attention=lambda *args, **kwargs: {})}
        result = {name: {} for name in ("paths", "hooks", "feeder", "without_observer")}
        with pytest.raises(AssertionError):
            comparison.validate_reuse_layer({}, layer, 2, modules, result, comparison.NATIVE_KEEP_PATH)


def test_five_path_and_ten_variant_orders_are_balanced():
    for variants, trials in ((comparison.PATHS, 30),
            (tuple((path, hook) for path in comparison.PATHS for hook in (False, True)), 20)):
        orders = comparison.base.balanced_orders(variants, trials)
        for index in range(len(variants)):
            assert all(sum(order[index] == path for order in orders) == trials // len(variants)
                       for path in variants)


def test_native_keep_three_path_and_hooked_orders_are_balanced():
    for variants, trials in ((comparison.REGISTERED_EXECUTION_PATHS, 30),
            (tuple((path, hook) for path in comparison.REGISTERED_EXECUTION_PATHS for hook in (False, True)), 24)):
        orders = comparison.base.balanced_orders(variants, trials)
        for index in range(len(variants)):
            assert all(sum(order[index] == path for order in orders) == trials // len(variants)
                       for path in variants)


@pytest.mark.skipif(not torch.cuda.is_available() or importlib.util.find_spec("triton") is None,
                    reason="requires existing CUDA/Triton; no dependency installation")
@pytest.mark.parametrize("full", (True, False))
def test_setup_diagnostic_keeps_registered_graph_output_and_bills(monkeypatch, full):
    from tests.test_sparse_kv_registered import make_context

    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        unused, _, layer = make_context(monkeypatch, full, 4)
        del unused
        path = comparison.REGISTERED_FULL if full else comparison.REGISTERED_SPARSE
        plain = comparison.run_sequence(layer, path, 4, {})
        with comparison.graph_setup_diagnostics() as setup:
            hooked = comparison.run_sequence(layer, path, 4, {})
        assert len(setup) == 1
        assert setup[0]["calls"]["capture_begin"] == setup[0]["calls"]["capture_end"] == 1
        torch.testing.assert_close(plain["output"], hooked["output"], rtol=0, atol=0)
        assert comparison.frozen.account(plain["runtime"]) == comparison.frozen.account(hooked["runtime"])
        assert plain["feeder"] == hooked["feeder"]
        assert hooked["runtime"]["resident"].phase == "closed"


@pytest.mark.skipif(not torch.cuda.is_available() or importlib.util.find_spec("triton") is None,
                    reason="requires existing CUDA/Triton; no dependency installation")
@pytest.mark.parametrize("instrumented", (False, True))
def test_measured_runner_preserves_prefix_feeder_and_final_drain(instrumented, monkeypatch):
    from tests.test_sparse_kv_graph import context_inputs, live_reader
    from tests.test_sparse_kv_paged_triton import paged

    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    owner = torch.cuda.Stream()
    with torch.cuda.stream(owner), torch.inference_mode():
        unused, source, layer = context_inputs("sparse_slot_graph", 6)
        del unused
        records = {}
        for path in comparison.PATHS:
            events = []

            def measure(label, function):
                result = function()
                events.append(("stage", measure.step, label))
                return result

            measure.step = 0
            result = comparison.run_sequence(layer, path, 4, {"paged": paged},
                checkpoint=lambda call: events.append(("checkpoint", call)),
                measure=measure if instrumented else None)
            context, state = result["runtime"]["resident"], result["runtime"]["state"]
            assert (context.capacity, context.call, context.post_version) == (6, 4, 9)
            assert context.phase == ("closed" if "_stream_" in path else "ready")
            assert [event[1] for event in events if event[0] == "checkpoint"] == [0, 1, 2, 3, 4]
            if instrumented:
                assert events[-2:] == [("stage", 4, "final_drain"), ("checkpoint", 4)]
                labels = [event[2] for event in events if event[0] == "stage"]
                assert labels.count("cpu_post_commit") == 4
                assert labels.count("graph_replay") == 4
                assert labels.count("input_qkv_staging") == 4
                assert labels.count("first_input_graph_setup") == int("_stream_" in path)
                count = 3 if path == "sparse_stream_graph" else 0
                assert labels.count("cpu_feeder_keep_extract") == labels.count("feeder_keep_h2d") == count
                gpu = path == comparison.GPU_KEEP_PATH
                for stage in ("cpu_feeder_tape_prepare", "feeder_tape_h2d", "cpu_feeder_row_views"):
                    assert labels.count(stage) == int(gpu)
                    if gpu:
                        assert events.index(("stage", 0, stage)) < events.index(("checkpoint", 0))
                assert labels.count("feeder_device_row") == (3 if gpu else 0)
            if path == "sparse_stream_graph":
                assert result["feeder"] == {"current_keep_extractions": 3, "keep_h2d_payload_bytes": 24,
                                             "initial_full_decision_tape_bytes": 0}
            elif path == "sparse_slot_graph":
                # Frozen registration retains the entire B=6 tape even at N=4.
                assert result["feeder"]["initial_full_decision_tape_bytes"] == 48
            elif path == comparison.GPU_KEEP_PATH:
                assert result["feeder"] == {"current_keep_extractions": 0, "keep_h2d_payload_bytes": 0,
                    "initial_full_decision_tape_bytes": 48, "initial_keep_rows_prepared": 6,
                    "initial_keep_row_views": 6, "current_keep_device_rows": 3}
                assert len(result["feeder_storage"]) == 6
                for call, row in enumerate(result["feeder_storage"], 1):
                    expected = (torch.ones(8, dtype=torch.bool) if call == 1 else
                        layer["steps"][call - 2]["post_selected_cpu"][:, 640 + call - 130])
                    assert torch.equal(row.cpu(), expected)
                assert not hasattr(context, "decision_rows") and not hasattr(context, "frames")
            comparison.frozen.account(result["runtime"])
            canonical = comparison.base.batch_accounting(result["runtime"])
            selected = layer["steps"][3]["selected_cpu"]
            if path.startswith("full_"):
                selected = torch.ones_like(selected)
            materialized = [tensor.cpu() for tensor in state.materialize()]
            for actual, raw in zip(materialized, source):
                expected = torch.cat([raw[0, head, :selected.shape[1]][selected[head]]
                                      for head in range(8)]).unsqueeze(1)
                assert torch.equal(actual, expected)
            records[path] = (result["output"].cpu().clone(), materialized, canonical)
            del result, context, state
        for prefix in ("full", "sparse"):
            old, new = (records[f"{prefix}_{kind}_graph"] for kind in ("slot", "stream"))
            assert torch.equal(old[0], new[0])
            assert all(torch.equal(left, right) for left, right in zip(old[1], new[1]))
            assert old[2] == new[2]
        old, new = records["sparse_stream_graph"], records[comparison.GPU_KEEP_PATH]
        assert torch.equal(old[0], new[0])
        assert all(torch.equal(left, right) for left, right in zip(old[1], new[1]))
        assert old[2] == new[2]


@pytest.mark.skipif(not torch.cuda.is_available() or importlib.util.find_spec("triton") is None,
                    reason="requires existing CUDA/Triton")
def test_gpu_feeder_has_no_hot_cpu_upload_and_releases_driver_tape(monkeypatch):
    import gc
    import weakref
    from tests.test_sparse_kv_graph import context_inputs, live_reader
    from tests.test_sparse_kv_paged_triton import paged

    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=live_reader))
    owner = torch.cuda.Stream()
    with torch.cuda.stream(owner), torch.inference_mode():
        unused, source, layer = context_inputs("sparse_slot_graph", 130)
        del unused
        hot = [False]

        def checkpoint(call):
            hot[0] = call < 130

        original_to, original_cpu, original_item = torch.Tensor.to, torch.Tensor.cpu, torch.Tensor.item

        def guarded_to(tensor, *args, **kwargs):
            if hot[0] and tensor.device.type == "cpu":
                raise AssertionError("CPU tensor upload in GPU KEEP hot path")
            return original_to(tensor, *args, **kwargs)

        def guarded_read(original):
            def read(tensor, *args, **kwargs):
                if hot[0] and tensor.is_cuda:
                    raise AssertionError("GPU content readback in GPU KEEP hot path")
                return original(tensor, *args, **kwargs)
            return read

        with monkeypatch.context() as guard:
            guard.setattr(torch.Tensor, "to", guarded_to)
            guard.setattr(torch.Tensor, "cpu", guarded_read(original_cpu))
            guard.setattr(torch.Tensor, "item", guarded_read(original_item))
            result = comparison.run_sequence(layer, comparison.GPU_KEEP_PATH, 130, {"paged": paged},
                                             checkpoint=checkpoint)
        assert result["feeder"]["current_keep_device_rows"] == 129
        assert result["runtime"]["resident"].post_version == 261
        selected = layer["steps"][-1]["selected_cpu"]
        for actual, raw in zip(result["runtime"]["state"].materialize(), source):
            expected = torch.cat([raw[0, h, selected[h]] for h in range(8)]).unsqueeze(1)
            assert torch.equal(actual.cpu(), expected)
        reference = weakref.ref(result["feeder_storage"][0])
        del result
        gc.collect()
        owner.synchronize()
        assert reference() is None
