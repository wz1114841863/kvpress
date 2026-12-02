#!/usr/bin/env python3
"""Conservative offline analysis of one continuous request trace and its O control.

The Chrome trace remains the activity timeline. This tool adds coverage/clock
checks, a partial dependency graph and separate resource/phase bills. It never
turns a missing activity into zero work or a Profile duration into O latency.
Only the Python standard library is required; no project/GPU modules are loaded.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

SCHEMA = "kvzap-request-trace-analysis-1"
GPU_CATEGORIES = {"kernel", "gpu_memcpy", "gpu_memset"}
API_CATEGORIES = {"cuda_runtime", "cuda_driver"}
PHASES = ("setup", "prefill", "decode", "finish")
OBSERVED = "observed_activity"
WAIT = "confirmed_wait_or_sync"
UNOBSERVED = "unobserved_interval"
LOSS = "possible_activity_loss"
UNKNOWN = "indeterminate"


def interval_union(intervals):
    """Union in one clock domain; callers must not sum different device domains."""
    total, stop = 0.0, None
    for start, end in sorted(intervals):
        if stop is None or start > stop:
            total += end - start
            stop = end
        elif end > stop:
            total += end - stop
            stop = end
    return total


def _complete(events, categories):
    result = []
    for index, event in enumerate(events):
        if event.get("ph") != "X" or event.get("cat") not in categories:
            continue
        if any(not isinstance(event.get(key), (int, float)) or not math.isfinite(event[key])
               for key in ("ts", "dur")) or event["dur"] < 0:
            raise ValueError(f"invalid timestamp/duration at trace event {index}")
        result.append((index, event))
    return result


def _identity(event, key):
    args = event.get("args", {})
    aliases = {
        "context": ("context", "context id"),
        "device": ("device", "device id"),
        "process": ("process id", "process_id", "cpu_pid"),
        "event": ("event", "event id", "Event id", "event_id"),
    }
    return next((args[name] for name in aliases[key] if name in args), None)


def correlate_activities(apis, gpu):
    """Graph launch may have many activities; ambiguous producer IDs stay unknown.

    A Chrome GPU pid is often a synthetic device lane, not the OS process PID.
    It is only used as an OS PID when it actually matches a candidate API PID.
    """
    by_correlation = defaultdict(list)
    for index, event in apis:
        correlation = event.get("args", {}).get("correlation")
        if correlation is not None:
            by_correlation[correlation].append((index, event))
    matches, missing = {}, []
    for index, event in gpu:
        correlation = event.get("args", {}).get("correlation")
        candidates = list(by_correlation.get(correlation, ())) if correlation is not None else []
        for key in ("context", "device"):
            identity = _identity(event, key)
            if identity is not None:
                candidates = [(i, api) for i, api in candidates
                              if _identity(api, key) in (None, identity)]
        producer = _identity(event, "process")
        if producer is None and event.get("pid") in {api.get("pid") for _, api in candidates}:
            producer = event["pid"]
        if producer is not None:
            candidates = [(i, api) for i, api in candidates if api.get("pid") == producer]
        if len(candidates) == 1:
            matches[index] = candidates[0][0]
        else:
            missing.append(dict(event_index=index, correlation=correlation,
                                reason="ambiguous_producer" if candidates else "no_submission_api",
                                candidate_api_indexes=[i for i, _ in candidates]))
    return matches, missing


def clock_alignment(events, spans):
    """Bracket record_function enter/exit; validate an offset, not GPU calibration."""
    annotations = defaultdict(list)
    for index, event in _complete(events, {"user_annotation"}):
        annotations[event.get("name")].append((index, event))
    matched, bounds, failures = {}, [], []
    for span in spans:
        candidates = [(i, event) for i, event in annotations.get(span.get("trace_label"), ())
                      if (span.get("pid") is None or event.get("pid") == span["pid"])
                      and (span.get("tid") is None or event.get("tid") == span["tid"])]
        if len(candidates) != 1:
            failures.append(dict(span_id=span.get("id"), reason="missing_or_ambiguous_annotation"))
            continue
        index, event = candidates[0]
        matched[span["id"]] = (index, event)
        fields = [span.get(name) for name in
                  ("start_perf_ns", "start_after_perf_ns", "end_before_perf_ns", "end_perf_ns")]
        if any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in fields):
            failures.append(dict(span_id=span["id"], reason="missing_clock_bracket"))
            continue
        before, after, end_before, end_after = fields
        if not before <= after <= end_before <= end_after:
            failures.append(dict(span_id=span["id"], reason="invalid_clock_bracket"))
            continue
        start, end = event["ts"], event["ts"] + event["dur"]
        bounds.extend(((start - after / 1000, start - before / 1000),
                       (end - end_after / 1000, end - end_before / 1000)))
    lower = max((a for a, _ in bounds), default=None)
    upper = min((b for _, b in bounds), default=None)
    consistent = lower is not None and lower <= upper
    status = "Verified" if consistent and not failures else "Unknown"
    return dict(status=status, method="record_function endpoint bracket intersection",
                host_clock="perf_counter_ns", trace_clock="Kineto exported microseconds",
                offset_us_interval=[lower, upper] if consistent else None,
                anchor_intersection_consistent=consistent, matched_spans=len(matched),
                checked_endpoint_brackets=len(bounds), failures=failures,
                reason=None if status == "Verified" else
                    "missing anchors or inconsistent clock mapping; timestamp proximity is not calibration",
                gpu_physical_clock_calibration="Unknown",
                gpu_clock_scope="CUPTI activity/API correlation is checked separately; no calibration precision is inferred"), matched


def _api_scopes(apis, spans, matched):
    """Sweep per CPU thread and assign submission start to innermost labelled scope."""
    thread_scopes = defaultdict(list)
    for span in spans:
        if span["id"] in matched:
            _, event = matched[span["id"]]
            thread_scopes[event.get("pid"), event.get("tid")].append((event["ts"], event["ts"] + event["dur"], span["id"]))
    thread_apis = defaultdict(list)
    for index, event in apis:
        thread_apis[event.get("pid"), event.get("tid")].append((index, event))
    assignment = {}
    for thread, ordered in thread_apis.items():
        scopes = sorted(thread_scopes[thread])
        active, cursor = [], 0
        for index, event in sorted(ordered, key=lambda item: (item[1]["ts"], item[0])):
            timestamp = event["ts"]
            while cursor < len(scopes) and scopes[cursor][0] <= timestamp:
                start, end, scope = scopes[cursor]
                heapq.heappush(active, (-start, -scope, end, scope))
                cursor += 1
            while active and active[0][2] < timestamp:
                heapq.heappop(active)
            if active:
                assignment[index] = active[0][3]
    return assignment


def _phase(span_id, by_id):
    visited = set()
    while span_id in by_id and span_id not in visited:
        visited.add(span_id)
        span = by_id[span_id]
        if span.get("stage") in PHASES:
            return span["stage"]
        span_id = span.get("parent_id")
    return "unattributed"


def _has_oracle_work(summary):
    return (bool(summary.get("generation_checks"))
            or any(row.get("checks") or row.get("initial_checks") for row in summary.get("results", []))
            or any(row.get("qkv_exact") or row.get("projection_exact") for row in summary.get("adapters", []))
            or any(row.get("validation_oracle") or row.get("score_exact_checks") or row.get("window_exact_checks")
                   for row in summary.get("frontends", [])))


def ordinary_control(trace_summary, ordinary):
    """O and Trace use the same numerical contract; observation is separate."""
    if ordinary is None:
        return dict(status="Unknown", reason="no ordinary control supplied")
    if (ordinary.get("status") != "PASS" or ordinary.get("action") != "bench"
            or ordinary.get("request_trace") or ordinary.get("diagnostics")
            or ordinary.get("outer_diagnostics") or ordinary.get("score_diagnostics")
            or ordinary.get("memory") or _has_oracle_work(ordinary)):
        raise ValueError("ordinary control must be a successful uninstrumented, oracle-free bench request")
    for field in ("contract", "steps", "token_ids"):
        if ordinary.get(field) != trace_summary.get(field):
            raise ValueError(f"ordinary/Trace {field} differs")
    if bool(ordinary.get("resident_request")) != bool(trace_summary.get("resident_request")):
        raise ValueError("ordinary/Trace model residency differs")
    unknown = []
    if ordinary.get("resident_request"):
        reused = ordinary.get("resident_model_reused"), trace_summary.get("resident_model_reused")
        if any(value is None for value in reused):
            unknown.append("resident first/reused request identity not fully recorded")
        elif reused[0] != reused[1]:
            raise ValueError("ordinary/Trace first-versus-reused resident request differs")
    def uuid(summary):
        value = (summary.get("device_identity") or {}).get("uuid")
        return value if value and str(value).lower() != "unknown" else None
    devices = uuid(ordinary), uuid(trace_summary)
    if None in devices:
        unknown.append("physical GPU UUID not fully recorded")
    elif devices[0] != devices[1]:
        raise ValueError("ordinary/Trace physical GPU UUID differs")
    for summary in (ordinary, trace_summary):
        if summary.get("jit_entries_before") != summary.get("jit_entries_after"):
            raise ValueError("new compilation prevents a matched ordinary/Trace comparison")
    return dict(status="Unknown" if unknown else "Verified", matching_unknowns=unknown,
                physical_gpu_match="Verified" if None not in devices else "Unknown",
                scope="same path, workload, trajectory, numerical contract, and recorded device/residency checks",
                ordinary_request_wall_us=ordinary["request_wall_us"],
                trace_request_wall_us=trace_summary["request_wall_us"],
                trace_minus_ordinary_wall_us=trace_summary["request_wall_us"] - ordinary["request_wall_us"],
                difference_scope="single-run observation effect, not a stable optimization or causal decomposition")


def phase_bill(summary):
    phases = {}
    for phase in PHASES:
        value = summary.get("timing", {}).get(phase, {}).get("wall_us")
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"missing/invalid {phase} wall time")
        phases[phase] = value
    request = summary.get("request_wall_us")
    if not isinstance(request, (int, float)) or not math.isfinite(request) or request < 0:
        raise ValueError("missing/invalid request wall time")
    residual = request - sum(phases.values())
    if residual < -1.0:
        raise ValueError("phase times exceed the complete request bill")
    return dict(request_wall_us=request, phases_wall_us=phases,
                unassigned_phase_residual_us=residual,
                scope="disjoint request-phase accounting, not CPU/GPU causality")


def _launch(event):
    return bool(re.match(r"^(?:cuda|cu)(?:LaunchKernel|GraphLaunch|MemcpyAsync|MemsetAsync)", event.get("name", "")))


def _synchronization(event):
    return "Synchronize" in event.get("name", "") or "Wait" in event.get("name", "")


def _required_graph_families(path, names):
    patterns = {"current_supply": r"_fill_current", "attention": r"flash|fmha"}
    if path == "sparse":
        patterns.update(update_write=r"(?:^|\W)_write(?:\W|$)", update_publish=r"(?:^|\W)_publish(?:\W|$)")
    elif path == "full":
        patterns.update(full_append=r"_full_append", full_commit=r"_full_commit")
    return {family: any(re.search(pattern, name, re.IGNORECASE) for name in names)
            for family, pattern in patterns.items()}


def _resource_bill(apis, gpu, assignment, matches, spans):
    by_id = {span["id"]: span for span in spans}
    phases = defaultdict(lambda: dict(api_intervals=defaultdict(list), gpu_intervals=defaultdict(list),
                                     kernel_sum_us=0., kernel_count=0, memcpy_count=0, memcpy_bytes=0,
                                     unknown_memcpy_sizes=0))
    for index, event in apis:
        phase = _phase(assignment.get(index), by_id)
        phases[phase]["api_intervals"][f"{event.get('pid')}:{event.get('tid')}"].append((event["ts"], event["ts"]+event["dur"]))
    for index, event in gpu:
        phase = _phase(assignment.get(matches.get(index)), by_id)
        value = phases[phase]
        device = str(event.get("args", {}).get("device", "unknown"))
        value["gpu_intervals"][device].append((event["ts"], event["ts"]+event["dur"]))
        if event["cat"] == "kernel":
            value["kernel_count"] += 1
            value["kernel_sum_us"] += event["dur"]
        elif event["cat"] == "gpu_memcpy":
            value["memcpy_count"] += 1
            count = event.get("args", {}).get("bytes")
            if isinstance(count, (int, float)) and count >= 0:
                value["memcpy_bytes"] += count
            else:
                value["unknown_memcpy_sizes"] += 1
    result = {}
    for phase, value in phases.items():
        result[phase] = dict(captured_kernel_count=value["kernel_count"],
            captured_kernel_duration_sum_us=value["kernel_sum_us"],
            captured_memcpy_count=value["memcpy_count"], captured_memcpy_bytes=value["memcpy_bytes"],
            memcpy_records_without_byte_count=value["unknown_memcpy_sizes"],
            api_span_union_us_by_cpu_thread={thread: interval_union(times) for thread, times in value["api_intervals"].items()},
            captured_gpu_activity_union_us_by_device={device: interval_union(times) for device, times in value["gpu_intervals"].items()})
    return dict(phases=result, dram_bytes="Unknown", l2_transactions="Unknown",
                scope="captured work only; API spans are not pure CPU compute and GPU sums are not request latency")


def _cross_stream_overlap(stream_events):
    by_device = defaultdict(list)
    for stream, values in stream_events.items():
        for _, event in values:
            by_device[stream[1]].extend(((event["ts"], 1, stream), (event["ts"]+event["dur"], -1, stream)))
    result = {}
    for device, changes in by_device.items():
        active, prior, total = Counter(), None, 0.
        for timestamp, change, stream in sorted(changes, key=lambda row: (row[0], row[1], str(row[2]))):
            if prior is not None and len(active) > 1:
                total += timestamp-prior
            active[stream] += change
            if active[stream] == 0:
                del active[stream]
            prior = timestamp
        result[str(device)] = total
    return result


def _dependencies(apis, gpu, spans, assignment, matches, contract):
    """Partial observed graph plus untimed source-contract lifecycle nodes.

    Edges include endpoint semantics. In particular launch-start -> kernel-start
    does not assert that a kernel waited for the launch API to return.
    Container Host scopes are membership, not additive critical-path work.
    """
    nodes, edges, relations = [], [], []
    by_api = dict(apis)
    used_apis = set(matches.values()) | {i for i, event in apis if _launch(event) or _synchronization(event)}
    for index, event in apis:
        if index in used_apis:
            nodes.append(dict(id=f"api:{index}", kind="cuda_api", event_index=index,
                name=event["name"], start_us=event["ts"], end_us=event["ts"]+event["dur"],
                pid=event.get("pid"), tid=event.get("tid"), host_scope_id=assignment.get(index)))
    stream_events, thread_events = defaultdict(list), defaultdict(list)
    for index, event in apis:
        if index in used_apis:
            thread_events[event.get("pid"), event.get("tid")].append((index, event))
    for index, event in gpu:
        args = event.get("args", {})
        nodes.append(dict(id=f"gpu:{index}", kind=event["cat"], event_index=index,
            name=event["name"], start_us=event["ts"], end_us=event["ts"]+event["dur"],
            device=args.get("device"), context=args.get("context"), stream=args.get("stream")))
        if index in matches:
            api = matches[index]
            edges.append(dict(source=f"api:{api}", target=f"gpu:{index}",
                source_boundary="start", target_boundary="start", type="data_resource",
                basis="unique same-trace CUPTI correlation", status="Verified"))
            if all(key in args for key in ("device", "context", "stream")):
                stream_events[by_api[api].get("pid"), args["device"], args["context"], args["stream"]].append((index, event))
    for ordered in list(thread_events.values()) + list(stream_events.values()):
        is_gpu = bool(ordered and ordered[0][1].get("cat") in GPU_CATEGORIES)
        prefix = "gpu" if is_gpu else "api"
        prior, frontier = [], None
        for index, event in sorted(ordered, key=lambda row: (row[1]["ts"], row[0])):
            while prior and prior[0][0] <= event["ts"]:
                end, previous = heapq.heappop(prior)
                if frontier is None or end > frontier[0]:
                    frontier = end, previous
            if frontier is not None:
                edges.append(dict(source=f"{prefix}:{frontier[1]}", target=f"{prefix}:{index}",
                    source_boundary="end", target_boundary="start", type="execution_order",
                    basis="same stream" if is_gpu else "same CPU thread, non-overlapping API spans", status="Verified"))
            heapq.heappush(prior, (event["ts"]+event["dur"], index))

    semantic = {}
    for span in spans:
        layer, call, stage = span.get("layer"), span.get("call"), span.get("stage")
        if not isinstance(layer, int) or not isinstance(call, int) or call < 1:
            continue
        role = {"fixed_predictor_mlp": "score", "fixed_window_update": "drop", "graph_replay": "update"}.get(stage)
        if role is None:
            continue
        identity = f"{role}:{layer}:{call}"
        semantic[role, layer, call] = identity
        nodes.append(dict(id=identity, kind="semantic_result", role=role, layer=layer, call=call,
            host_scope_id=span["id"], device_ready_us=None,
            status="source contract known; device-ready timing Unknown"))
    window = contract.get("window", 128)
    if contract.get("path") == "sparse" and isinstance(window, int) and window > 0:
        for (role, layer, call), identity in semantic.items():
            targets = []
            if role == "score":
                targets.append((("drop", layer, call+window), "algorithm", "score to first mature decision"))
                targets.append((("drop", layer, call), "execution_order", "current fused window also consumes the new score"))
            elif role == "drop":
                targets.append((("update", layer, call+1), "algorithm", "post(t) consumed by U(t+1)"))
            elif role == "update":
                targets.extend(((("drop", layer, call), "data_resource", "predecessor DROP read before buffer overwrite"),
                                (("score", layer, call), "execution_order", "current fixed-post implementation")))
            for target, kind, basis in targets:
                if target in semantic:
                    edges.append(dict(source=identity, target=semantic[target], type=kind,
                        basis=basis, status="Verified (declared fixed-post contract)",
                        source_boundary="semantic_ready", target_boundary="semantic_consume", timing_verified=False))
    for index, event in apis:
        if _synchronization(event):
            relations.append(dict(kind="wait_or_sync", api_event=index, name=event["name"],
                event_identity=_identity(event, "event"),
                target_status="Unknown: API identity alone does not locate the device completion being waited on"))
    relations.append(dict(kind="resource_contention", status="Unknown",
        captured_cross_stream_activity_overlap_us_by_device=_cross_stream_overlap(stream_events),
        overlap_scope="uniquely matched captured activities on distinct recorded streams, not full activity coverage",
        reason="overlap alone does not establish SM/cache/bandwidth competition or speedup"))
    return dict(nodes=nodes, edges=edges, resource_relations=relations,
        host_scope_membership=[{key: span.get(key) for key in ("id", "parent_id", "stage", "layer", "call")} for span in spans],
        scope="partial observed API/stream graph and untimed source-contract lifecycle graph; containers are not additive costs",
        complete_critical_path_us=None)


def _slack_observations(gpu, spans, assignment, matches, contract):
    """Save actual candidate endpoints without calling their distance usable slack."""
    scopes = {(span.get("stage"), span.get("layer"), span.get("call")): span for span in spans}
    by_id = {span["id"]: span for span in spans}
    captured = defaultdict(list)
    for index, event in gpu:
        scope = assignment.get(matches.get(index))
        visited = set()
        while scope in by_id and scope not in visited:
            visited.add(scope)
            captured[scope].append((index, event))
            scope = by_id[scope].get("parent_id")
    window = contract.get("window", 128)
    rows = []
    for (stage, layer, call), score in scopes.items():
        if stage != "fixed_predictor_mlp" or not isinstance(call, int) or call < 1 or not isinstance(window, int):
            continue
        mature = scopes.get(("fixed_window_update", layer, call+window))
        consumer = scopes.get(("graph_replay", layer, call+window+1))
        score_gpu = captured[score["id"]]
        mature_gpu = captured[mature["id"]] if mature else []
        consumer_fill = [(i, e) for i, e in captured[consumer["id"]] if "_fill_current" in e["name"]] if consumer else []
        rows.append(dict(layer=layer, score_call=call, mature_call=call+window, consumer_call=call+window+1,
            score_host_scope_id=score["id"], mature_host_scope_id=mature["id"] if mature else None,
            consumer_host_scope_id=consumer["id"] if consumer else None,
            captured_score_last_activity_end_us=max((e["ts"]+e["dur"] for _, e in score_gpu), default=None),
            captured_mature_first_activity_start_us=min((e["ts"] for _, e in mature_gpu), default=None),
            captured_consumer_fill_start_us=min((e["ts"] for _, e in consumer_fill), default=None),
            gpu_hidden_ready_us=None, physical_overwrite_deadline_us=None, usable_slack_us=None,
            scope="captured candidate endpoints only; absent future consumer is not invented after request termination"))
    return dict(status="Unknown", layer_specific=True, per_score=rows,
        semantic_chain="s(l,t) -> D(l,t+window) -> U(l,t+window+1)",
        gpu_hidden_ready_time=None, latest_score_completion_time=None,
        state_reuse_deadline=None, usable_slack_us=None,
        reason="Host module entry is not GPU hidden production; captured endpoints alone do not determine resource-constrained slack")


def _loss_signals(messages):
    signals = []
    for line, message in enumerate(messages, 1):
        text = str(message.get("message", message)) if isinstance(message, dict) else str(message)
        remainder = re.sub(r"\bno\b[^.;\n]{0,35}(?:overflow|\bdropped\b|\blost\b)", "", text, flags=re.IGNORECASE)
        remainder = re.sub(r"\b(?:dropped|lost|overflow)(?:\s+(?:events?|records?|activities))?\s*[:=]?\s*0\b"
                           r"|\b0\s+(?:(?:events?|records?|activities)\s+)?(?:dropped|lost)\b", "", remainder, flags=re.IGNORECASE)
        if re.search(r"overflow|\bdropped\b|\blost\b", remainder, re.IGNORECASE):
            signals.append(dict(line=line, message=text))
    return signals


def analyze(trace, capture, summary, ordinary=None, *, native_log=None):
    if capture.get("schema") != "kvzap-request-trace-1":
        raise ValueError("requires the continuous request capture sidecar")
    if (capture.get("mode") != "trace" or capture.get("status") != "CAPTURED_UNREVIEWED"
            or capture.get("failed") is not False or capture.get("scope_complete") is not True):
        raise ValueError("capture must be a completed, successful continuous Trace capture")
    report = summary.get("request_trace")
    if (summary.get("status") != "PASS" or summary.get("action") not in {"check", "bench"}
            or not isinstance(report, dict) or report.get("mode") != "trace"
            or report.get("status") != capture["status"] or report.get("scope_complete") is not True):
        raise ValueError("summary is not a successful matching continuous Trace request")
    if _has_oracle_work(summary):
        raise ValueError("Trace request must be oracle-free for comparison with ordinary execution")
    window = capture.get("request_window")
    if not isinstance(window, dict) or window != summary.get("request_clock"):
        raise ValueError("capture request window differs from summary request clock")
    endpoints = [window.get(key) for key in ("start_perf_ns", "end_perf_ns")]
    if (any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in endpoints) or not 0 <= endpoints[0] < endpoints[1]):
        raise ValueError("invalid complete-request clock window")
    events, spans = trace.get("traceEvents"), capture.get("spans", [])
    if not isinstance(events, list) or not isinstance(spans, list):
        raise ValueError("invalid traceEvents/spans")
    if len({span.get("id") for span in spans}) != len(spans):
        raise ValueError("duplicate sidecar span IDs")
    apis = _complete(events, API_CATEGORIES)
    gpu = _complete(events, GPU_CATEGORIES)
    clock, matched = clock_alignment(events, spans)
    assignment = _api_scopes(apis, spans, matched)
    matches, unresolved = correlate_activities(apis, gpu)
    gpu_by_span, apis_by_span = defaultdict(list), defaultdict(list)
    for index, event in apis:
        apis_by_span[assignment.get(index)].append((index, event))
    for index, event in gpu:
        gpu_by_span[assignment.get(matches.get(index))].append((index, event))
    coverage, missing_families = [], []
    for span in spans:
        scoped = gpu_by_span[span["id"]]
        scoped_apis = apis_by_span[span["id"]]
        states = [OBSERVED] if span["id"] in matched else [UNOBSERVED]
        if any(_synchronization(event) for _, event in scoped_apis):
            states.append(WAIT)
        families = None
        if span.get("stage") == "graph_replay":
            families = _required_graph_families(summary.get("contract", {}).get("path"),
                                                [event["name"] for _, event in scoped if event["cat"] == "kernel"])
            if not all(families.values()):
                states.extend((LOSS, UNKNOWN))
                missing_families.append(dict(span_id=span["id"], families=[key for key, value in families.items() if not value]))
        if span["id"] in matched and not scoped:
            states.append(UNKNOWN)
        coverage.append(dict(span_id=span["id"], stage=span.get("stage"), layer=span.get("layer"),
            call=span.get("call"), states=list(dict.fromkeys(states)),
            directly_associated_gpu_events=[index for index, _ in scoped],
            graph_kernel_families=families,
            scope="Host annotation presence and directly assigned activities; presence is not completeness"))
    warnings = capture.get("warnings", [])
    python_loss = _loss_signals(warnings)
    native_loss = _loss_signals(native_log.splitlines()) if native_log is not None else []
    launch_indexes = {index for index, _ in gpu if index in matches}
    used_api = {matches[index] for index in launch_indexes}
    unbacked_launches = [index for index, event in apis if _launch(event) and index not in used_api]
    memory = [dict(event_index=i, ts_us=e.get("ts"), args=e.get("args", {}))
              for i, e in enumerate(events) if e.get("name") == "[memory]"]
    paired = ordinary_control(summary, ordinary)
    bill = dict(trace=phase_bill(summary), ordinary=phase_bill(ordinary) if ordinary is not None else None,
        confirmed_ordinary_causal_attribution_us=None, possible_attribution=[],
        unassigned_causal_difference_us=None,
        scope="phase accounting is separate from causal attribution; no CPU/event/kernel summation")
    collection_states = [UNKNOWN]
    if gpu or matched:
        collection_states.append(OBSERVED)
    if any(_synchronization(event) for _, event in apis):
        collection_states.append(WAIT)
    if not capture.get("scope_complete") or unresolved or clock["status"] != "Verified":
        collection_states.append(UNOBSERVED)
    if missing_families or unbacked_launches or python_loss or native_loss:
        collection_states.append(LOSS)
    if python_loss or native_loss:
        for row in coverage:
            row["states"] = list(dict.fromkeys(row["states"]+[LOSS, UNKNOWN]))
    return dict(schema=SCHEMA, status="ANALYZED", functional_status=summary.get("status"),
        device_identity=summary.get("device_identity"),
        trace_id=trace.get("trace_id"), clock=clock, ordinary_control=paired,
        coverage=dict(verdict="INCOMPLETE_OR_UNVERIFIED", scope_complete_reported=capture.get("scope_complete"),
            collection_states=collection_states, spans=coverage,
            unresolved_gpu_correlations=unresolved, missing_graph_families=missing_families,
            unbacked_launch_api_indexes=unbacked_launches, captured_warnings=warnings,
            python_warning_loss_signals=python_loss, native_log_loss_signals=native_loss,
            native_log_status="examined; absence of warnings is not proof of no loss" if native_log is not None else "not supplied",
            dropped_activity_or_buffer_overflow="Unknown unless explicitly reported by collector",
            reason="complete coverage cannot be established from activity presence or correlation rate alone"),
        activity_counts=dict(categories=dict(Counter(e.get("cat", "<none>") for e in events)),
            gpu_records=len(gpu), uniquely_correlated_gpu_records=len(matches)),
        resources=_resource_bill(apis, gpu, assignment, matches, spans), allocator_events=memory,
        latency=bill, dag=_dependencies(apis, gpu, spans, assignment, matches, summary.get("contract", {})),
        scheduling_slack=_slack_observations(gpu, spans, assignment, matches, summary.get("contract", {})),
        perturbation=dict(trace_minus_ordinary_wall_us=paired.get("trace_minus_ordinary_wall_us"),
            submission_order_changed="Unknown from O wall-only data", graph_replay_changed="Unknown",
            extra_profiler_synchronization="Unknown; inspect recorded API and collector configuration",
            configuration=capture.get("configuration"), tool_timing=capture.get("tool_timing")),
        limitations=["Trace activities explain the instrumented execution, not ordinary O critical-path microseconds",
                     "Captured memcpy bytes are not DRAM/L2 transactions",
                     "A source-contract edge can be verified while its physical ready/consume timestamps remain unknown"])


def write_dot(analysis, path):
    """Readable semantic overview; full API/activity graph stays in analysis.json."""
    nodes = {node["id"]: node for node in analysis["dag"]["nodes"] if node["kind"] == "semantic_result"}
    lines = ['digraph request_dependencies {', '  rankdir=LR;',
             '  label="Source-contract lifecycle DAG; device-ready timing Unknown";']
    for identity, node in nodes.items():
        lines.append(f'  {json.dumps(identity)} [label={json.dumps(identity)}];')
    colors = {"algorithm": "blue", "data_resource": "darkgreen", "execution_order": "gray"}
    for edge in analysis["dag"]["edges"]:
        if edge["source"] in nodes and edge["target"] in nodes:
            lines.append(f'  {json.dumps(edge["source"])} -> {json.dumps(edge["target"])} '
                         f'[label={json.dumps(edge["type"])},color={json.dumps(colors[edge["type"]])}];')
    lines.append('}')
    path.write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="directory with summary and continuous request trace/sidecar")
    parser.add_argument("--ordinary", type=Path, required=True, help="same-path, same-contract ordinary bench summary")
    parser.add_argument("--native-log", type=Path, help="combined native stdout/stderr; otherwise try RUN.parent/RUN.name.log")
    parser.add_argument("--output", type=Path, required=True, help="new analysis directory; existing outputs are never overwritten")
    args = parser.parse_args()
    def load(path):
        return json.loads(path.read_text())
    log_path = args.native_log if args.native_log is not None else args.run.parent/(args.run.name+".log")
    native_log = log_path.read_text(errors="replace") if args.native_log is not None or log_path.is_file() else None
    result = analyze(load(args.run / "request_trace.json"), load(args.run / "request_trace_capture.json"),
                     load(args.run / "summary.json"), load(args.ordinary), native_log=native_log)
    result["coverage"]["native_log_file"] = str(log_path.resolve()) if native_log is not None else None
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "analysis.json").write_text(json.dumps(result, indent=2) + "\n")
    write_dot(result, args.output / "dag.dot")
    print(json.dumps(dict(status=result["status"], coverage=result["coverage"]["verdict"],
                          output=str(args.output.resolve()))))


if __name__ == "__main__":
    main()
