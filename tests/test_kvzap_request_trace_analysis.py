"""CPU-only checks of evidence loss, association ambiguity and billing boundaries."""
import copy
import json

import pytest

from tools import analyze_kvzap_request_trace as analysis


def event(name, start, duration, category, *, pid=10, tid=10, **args):
    return dict(ph="X", name=name, ts=start, dur=duration, cat=category, pid=pid, tid=tid, args=args)


def span(identity, stage, start, end, *, parent=None, layer=None, call=None):
    return dict(id=identity, trace_label=f"scope:{identity}", stage=stage, layer=layer, call=call,
                parent_id=parent, pid=10, tid=10, start_perf_ns=start*1000,
                start_after_perf_ns=(start+1)*1000, end_before_perf_ns=(end-1)*1000, end_perf_ns=end*1000)


def inputs():
    spans = [span(1, "request", 0, 200), span(2, "decode", 10, 190, parent=1),
             span(3, "graph_replay", 20, 100, parent=2, layer=0, call=1)]
    trace = dict(trace_id="synthetic", traceEvents=[
        event(s["trace_label"], s["start_perf_ns"]/1000, (s["end_perf_ns"]-s["start_perf_ns"])/1000,
              "user_annotation") for s in spans])
    trace["traceEvents"].append(event("cudaGraphLaunch", 25, 40, "cuda_runtime", correlation=7))
    for index, name in enumerate(("_fill_current", "_write", "_publish", "flash_fwd", "flash_combine")):
        trace["traceEvents"].append(event(name, 35+index*5, 4, "kernel", pid=0, tid=7,
                                          correlation=7, context=1, device=0, stream=7))
    window = dict(start_perf_ns=0, end_perf_ns=200000)
    capture = dict(schema="kvzap-request-trace-1", mode="trace", status="CAPTURED_UNREVIEWED",
                   failed=False, spans=spans, scope_complete=True, request_window=window,
                   warnings=[], configuration={"record_shapes": False})
    summary = dict(status="PASS", action="bench", request_clock=copy.deepcopy(window),
        request_trace={"mode": "trace", "status": "CAPTURED_UNREVIEWED", "scope_complete": True},
        contract={"path": "sparse", "window": 128}, steps=1, token_ids=[[1]],
        device_identity={"uuid": "GPU-fixture", "name": "synthetic"},
        request_wall_us=200, timing={name: dict(wall_us=value) for name, value in
            (("setup", 2), ("prefill", 8), ("decode", 180), ("finish", 3))},
        jit_entries_before=8, jit_entries_after=8, generation_checks=[], results=[])
    ordinary = copy.deepcopy(summary)
    ordinary["request_trace"] = None
    ordinary["request_wall_us"] = 190
    ordinary["timing"]["decode"]["wall_us"] = 170
    return trace, capture, summary, ordinary


def test_graph_one_launch_to_many_activities_uses_launch_start_not_api_return():
    trace, capture, summary, ordinary = inputs()
    result = analysis.analyze(trace, capture, summary, ordinary)
    assert result["activity_counts"]["uniquely_correlated_gpu_records"] == 5
    links = [edge for edge in result["dag"]["edges"] if edge["basis"] == "unique same-trace CUPTI correlation"]
    assert len(links) == 5 and {edge["source"] for edge in links} == {"api:3"}
    assert all(edge["source_boundary"] == "start" for edge in links)
    assert result["clock"]["status"] == "Verified"
    assert result["clock"]["gpu_physical_clock_calibration"] == "Unknown"
    assert result["latency"]["ordinary"]["unassigned_phase_residual_us"] == 7
    assert result["dag"]["complete_critical_path_us"] is None


def test_graph_kernel_presence_does_not_hide_missing_fill_or_unbacked_launch():
    trace, capture, summary, ordinary = inputs()
    del trace["traceEvents"][4]  # source still requires current-supply fill
    trace["traceEvents"].append(event("cudaLaunchKernel", 110, 3, "cuda_runtime", correlation=99))
    result = analysis.analyze(trace, capture, summary, ordinary)
    assert result["coverage"]["missing_graph_families"] == [{"span_id": 3, "families": ["current_supply"]}]
    assert result["coverage"]["unbacked_launch_api_indexes"]
    graph = next(row for row in result["coverage"]["spans"] if row["span_id"] == 3)
    assert analysis.LOSS in graph["states"] and analysis.UNKNOWN in graph["states"]
    assert result["coverage"]["verdict"] != "PASS"


def test_duplicate_correlations_cannot_cross_processes_or_contexts():
    apis = [(0, event("cudaLaunchKernel", 0, 2, "cuda_runtime", pid=10, correlation=7, context=1)),
            (1, event("cudaLaunchKernel", 0, 2, "cuda_runtime", pid=20, correlation=7, context=1))]
    gpu = [(2, event("kernel", 4, 2, "kernel", pid=0, correlation=7, context=1, device=0, stream=7))]
    matches, missing = analysis.correlate_activities(apis, gpu)
    assert not matches and missing[0]["reason"] == "ambiguous_producer"
    gpu[0][1]["args"]["process_id"] = 20
    matches, missing = analysis.correlate_activities(apis, gpu)
    assert matches == {2: 1} and not missing
    gpu[0][1]["args"]["context"] = 2
    assert not analysis.correlate_activities(apis, gpu)[0]


def test_missing_or_inconsistent_host_clock_anchors_are_not_repaired_by_proximity():
    trace, capture, summary, ordinary = inputs()
    absent = copy.deepcopy(trace)
    absent["traceEvents"] = [e for e in absent["traceEvents"] if e["cat"] != "user_annotation"]
    result = analysis.analyze(absent, capture, summary, ordinary)
    assert result["clock"]["status"] == "Unknown"
    assert result["clock"]["offset_us_interval"] is None
    inconsistent = copy.deepcopy(trace)
    inconsistent["traceEvents"][1]["ts"] += 20
    result = analysis.analyze(inconsistent, capture, summary, ordinary)
    assert result["clock"]["status"] == "Unknown"
    assert result["clock"]["anchor_intersection_consistent"] is False


def test_sync_without_event_identity_does_not_invent_a_wait_target():
    trace, capture, summary, ordinary = inputs()
    trace["traceEvents"].append(event("cudaStreamWaitEvent", 110, 5, "cuda_runtime", correlation=80))
    result = analysis.analyze(trace, capture, summary, ordinary)
    waits = [row for row in result["dag"]["resource_relations"] if row["kind"] == "wait_or_sync"]
    assert len(waits) == 1 and waits[0]["event_identity"] is None
    assert waits[0]["target_status"].startswith("Unknown")
    assert not any(edge.get("basis") == "event wait target" for edge in result["dag"]["edges"])


def test_nested_api_spans_are_unioned_and_gpu_work_is_not_added_to_latency():
    trace, capture, summary, ordinary = inputs()
    trace["traceEvents"].append(event("cuLaunchKernelEx", 30, 10, "cuda_driver", correlation=20))
    result = analysis.analyze(trace, capture, summary, ordinary)
    decode = result["resources"]["phases"]["decode"]
    assert decode["api_span_union_us_by_cpu_thread"] == {"10:10": 40}
    assert decode["captured_kernel_duration_sum_us"] == 20
    assert decode["captured_gpu_activity_union_us_by_device"] == {"0": 20}
    assert result["latency"]["trace"]["request_wall_us"] == 200
    assert result["latency"]["confirmed_ordinary_causal_attribution_us"] is None
    competition = result["dag"]["resource_relations"][-1]
    assert competition["kind"] == "resource_contention" and competition["status"] == "Unknown"


@pytest.mark.parametrize("change", ["trace", "contract", "tokens", "residency", "jit", "oracle"])
def test_ordinary_comparison_requires_same_uninstrumented_numerical_contract(change):
    trace, capture, summary, ordinary = inputs()
    if change == "trace":
        ordinary["request_trace"] = {"mode": "trace"}
    elif change == "contract":
        ordinary["contract"]["path"] = "full"
    elif change == "tokens":
        ordinary["token_ids"] = [[2]]
    elif change == "residency":
        ordinary["resident_request"] = True
    elif change == "jit":
        ordinary["jit_entries_after"] += 1
    else:
        ordinary["generation_checks"] = [True]
    with pytest.raises(ValueError):
        analysis.analyze(trace, capture, summary, ordinary)


@pytest.mark.parametrize("owner,field,value", [
    ("capture", "mode", "ordinary"), ("capture", "status", "FAILED"),
    ("capture", "failed", True), ("capture", "failed", None),
    ("capture", "scope_complete", False), ("summary", "status", "FAILED"),
    ("summary", "action", "profile"), ("report", "mode", "ordinary"),
    ("report", "status", "FAILED"), ("report", "scope_complete", False),
])
def test_incomplete_failed_or_inconsistent_capture_is_rejected(owner, field, value):
    trace, capture, summary, ordinary = inputs()
    target = {"capture": capture, "summary": summary, "report": summary["request_trace"]}[owner]
    target[field] = value
    with pytest.raises(ValueError):
        analysis.analyze(trace, capture, summary, ordinary)


@pytest.mark.parametrize("start,end", [(None, 200000), (0, float("nan")), (0, float("inf")),
                                       (-1, 200000), (3, 3), (4, 3), (False, 200000)])
def test_invalid_complete_request_clock_is_rejected(start, end):
    trace, capture, summary, ordinary = inputs()
    window = dict(start_perf_ns=start, end_perf_ns=end)
    capture["request_window"] = summary["request_clock"] = window
    with pytest.raises(ValueError, match="clock window"):
        analysis.analyze(trace, capture, summary, ordinary)


def test_summary_and_sidecar_request_windows_must_match_without_requiring_root_annotation_containment():
    trace, capture, summary, ordinary = inputs()
    # The root annotation intentionally brackets the timed request slightly more widely.
    capture["request_window"] = summary["request_clock"] = dict(start_perf_ns=1000, end_perf_ns=199000)
    analysis.analyze(trace, capture, summary, ordinary)
    summary["request_clock"] = dict(start_perf_ns=2000, end_perf_ns=199000)
    with pytest.raises(ValueError, match="differs"):
        analysis.analyze(trace, capture, summary, ordinary)


@pytest.mark.parametrize("owner", ["ordinary", "summary"])
@pytest.mark.parametrize("section,field", [("adapters", "qkv_exact"), ("adapters", "projection_exact"),
    ("frontends", "validation_oracle"), ("frontends", "score_exact_checks"),
    ("frontends", "window_exact_checks"), ("results", "initial_checks")])
def test_frontend_and_adapter_oracles_are_rejected_on_both_paths(owner, section, field):
    trace, capture, summary, ordinary = inputs()
    target = ordinary if owner == "ordinary" else summary
    target[section] = [{field: 1}]
    with pytest.raises(ValueError, match="oracle"):
        analysis.analyze(trace, capture, summary, ordinary)


def test_no_gpu_activity_preserves_unknown_and_source_slack_does_not_become_numeric():
    trace, capture, summary, ordinary = inputs()
    trace["traceEvents"] = [e for e in trace["traceEvents"] if e["cat"] != "kernel"]
    result = analysis.analyze(trace, capture, summary, ordinary)
    assert result["activity_counts"]["gpu_records"] == 0
    assert result["coverage"]["missing_graph_families"]
    assert result["scheduling_slack"]["usable_slack_us"] is None
    assert result["resources"]["dram_bytes"] == "Unknown"


def test_semantic_lifecycle_edges_preserve_first_maturity_and_physical_reuse():
    trace, capture, summary, ordinary = inputs()
    summary["steps"] = ordinary["steps"] = 130
    for identity, stage, call in ((4, "fixed_predictor_mlp", 1), (5, "fixed_window_update", 129),
                                  (6, "graph_replay", 130), (7, "fixed_window_update", 130),
                                  (8, "fixed_window_update", 1)):
        item = span(identity, stage, 110, 120, parent=2, layer=0, call=call)
        capture["spans"].append(item)
        trace["traceEvents"].append(event(item["trace_label"], 110, 10, "user_annotation"))
    result = analysis.analyze(trace, capture, summary, ordinary)
    edges = {(edge["source"], edge["target"], edge["type"]) for edge in result["dag"]["edges"]}
    assert ("score:0:1", "drop:0:129", "algorithm") in edges
    assert ("drop:0:129", "update:0:130", "algorithm") in edges
    assert ("update:0:130", "drop:0:130", "data_resource") in edges
    assert ("score:0:1", "drop:0:1", "algorithm") not in edges
    assert ("score:0:1", "drop:0:1", "execution_order") in edges
    assert result["scheduling_slack"]["gpu_hidden_ready_time"] is None
    row = result["scheduling_slack"]["per_score"][0]
    assert row["mature_call"] == 129 and row["consumer_call"] == 130
    assert row["mature_host_scope_id"] == 5 and row["consumer_host_scope_id"] == 6
    assert row["usable_slack_us"] is None


def test_captured_cross_stream_overlap_is_observation_not_competition_proof():
    trace, capture, summary, ordinary = inputs()
    trace["traceEvents"].extend((event("cudaLaunchKernel", 30, 2, "cuda_runtime", correlation=99),
                                 event("side_stream", 37, 10, "kernel", pid=0, correlation=99,
                                       context=1, device=0, stream=9)))
    result = analysis.analyze(trace, capture, summary, ordinary)
    relation = result["dag"]["resource_relations"][-1]
    assert relation["captured_cross_stream_activity_overlap_us_by_device"] == {"0": 8}
    assert relation["status"] == "Unknown"


def test_output_dot_is_semantic_overview_not_a_timed_gpu_dag(tmp_path):
    trace, capture, summary, ordinary = inputs()
    result = analysis.analyze(trace, capture, summary, ordinary)
    analysis.write_dot(result, tmp_path/"dag.dot")
    text = (tmp_path/"dag.dot").read_text()
    assert "device-ready timing Unknown" in text and "update:0:1" in text
    assert '"api:3"' not in text
    # Result serialization must retain explicit unknowns rather than NaN.
    json.dumps(result, allow_nan=False)


def test_native_log_loss_does_not_hide_behind_an_empty_python_warning_list():
    trace, capture, summary, ordinary = inputs()
    log = "CUPTI buffer overflow; dropped 32 activity records\nDropped 0 events\n"
    result = analysis.analyze(trace, capture, summary, ordinary, native_log=log)
    coverage = result["coverage"]
    assert coverage["python_warning_loss_signals"] == []
    assert coverage["native_log_loss_signals"] == [{"line": 1, "message": log.splitlines()[0]}]
    assert analysis.LOSS in coverage["collection_states"]
    assert all(analysis.LOSS in row["states"] for row in coverage["spans"])
    assert coverage["verdict"] != "PASS"
    mixed = analysis.analyze(trace, capture, summary, ordinary,
                             native_log="buffer overflow; dropped 0 records\nno overflow; lost 12 events")
    assert len(mixed["coverage"]["native_log_loss_signals"]) == 2


def test_absent_native_log_or_zero_drop_notice_never_claims_complete_capture():
    trace, capture, summary, ordinary = inputs()
    result = analysis.analyze(trace, capture, summary, ordinary)
    assert result["coverage"]["native_log_status"] == "not supplied"
    result = analysis.analyze(trace, capture, summary, ordinary, native_log="Dropped 0 events\nno buffer overflow\n")
    assert result["coverage"]["native_log_loss_signals"] == []
    assert "not proof" in result["coverage"]["native_log_status"]
    assert result["coverage"]["verdict"] == "INCOMPLETE_OR_UNVERIFIED"


def test_device_model_name_cannot_replace_matching_physical_gpu_uuid():
    trace, capture, summary, ordinary = inputs()
    ordinary["device_identity"]["uuid"] = "GPU-other"
    with pytest.raises(ValueError, match="UUID differs"):
        analysis.analyze(trace, capture, summary, ordinary)
    ordinary["device_identity"].pop("uuid")
    result = analysis.analyze(trace, capture, summary, ordinary)
    assert result["ordinary_control"]["status"] == "Unknown"
    assert result["ordinary_control"]["physical_gpu_match"] == "Unknown"


def test_resident_first_request_and_reused_request_are_distinct_conditions():
    trace, capture, summary, ordinary = inputs()
    summary["resident_request"] = ordinary["resident_request"] = True
    summary["resident_model_reused"], ordinary["resident_model_reused"] = False, True
    with pytest.raises(ValueError, match="first-versus-reused"):
        analysis.analyze(trace, capture, summary, ordinary)
    ordinary.pop("resident_model_reused")
    result = analysis.analyze(trace, capture, summary, ordinary)
    assert result["ordinary_control"]["status"] == "Unknown"
    assert "resident" in result["ordinary_control"]["matching_unknowns"][0]
