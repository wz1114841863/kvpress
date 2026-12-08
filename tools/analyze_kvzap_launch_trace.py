#!/usr/bin/env python3
"""Read selected Nsight CUDA/NVTX activity without loading Torch or a model.

The output describes captured submissions and activities. It does not turn an
NVTX span, a synchronization record, or a capture gap into ordinary latency.
Nsight SQLite timestamps are nanoseconds; perf_counter brackets validate only
the sidecar-to-NVTX Host clock relation. GPU physical precision stays unknown.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import heapq
import json
from pathlib import Path
import sqlite3

try:
    from tools.analyze_kvzap_request_trace import interval_union
except ModuleNotFoundError:  # Direct ``python tools/analyze_...py`` invocation.
    from analyze_kvzap_request_trace import interval_union

SCHEMA = "kvzap-launch-analysis-1"
FRONT_STAGES = {"predictor", "mature"}
POST_STAGES = {"post", "frontend_post"}


def _rows(connection, table):
    return [dict(row) for row in connection.execute('SELECT * FROM "' + table + '"')]


def _pid(global_thread):
    # Nsight's exported global process identity is the high part of globalTid.
    return None if global_thread is None else int(global_thread) & ~((1 << 24) - 1)


def read_activity(database):
    """Return raw normalized activity; useful for the small capability gate too."""
    connection = sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"StringIds", "NVTX_EVENTS", "CUPTI_ACTIVITY_KIND_RUNTIME", "CUPTI_ACTIVITY_KIND_KERNEL"}
        missing = required - tables
        if missing:
            raise ValueError("missing Nsight tables: " + ", ".join(sorted(missing)))
        strings = {row["id"]: row["value"] for row in _rows(connection, "StringIds")}
        selected = sorted(table for table in tables if table.startswith("CUPTI_ACTIVITY_KIND_")
                          or table in {"NVTX_EVENTS", "CUDA_GRAPH_NODE_EVENTS", "META_DATA_EXPORT"})
        schema = {table: [row[1] for row in connection.execute('PRAGMA table_info("' + table + '")')]
                  for table in selected}
        apis = []
        for table in ("CUPTI_ACTIVITY_KIND_RUNTIME", "CUPTI_ACTIVITY_KIND_DRIVER"):
            if table not in tables:
                continue
            for index, row in enumerate(_rows(connection, table)):
                row.update(id=table.rsplit("_", 1)[-1] + "/" + str(index), table=table,
                           name=strings.get(row.get("nameId"), "<unresolved API name>"))
                apis.append(row)
        gpu = []
        for kind in ("KERNEL", "MEMCPY", "MEMSET"):
            table = "CUPTI_ACTIVITY_KIND_" + kind
            if table not in tables:
                continue
            for index, row in enumerate(_rows(connection, table)):
                name_id = next((row[k] for k in ("demangledName", "shortName", "nameId")
                                if row.get(k) is not None), None)
                row.update(id=kind + "/" + str(index), kind=kind,
                           name=strings.get(name_id, kind.lower()))
                gpu.append(row)
        nvtx = _rows(connection, "NVTX_EVENTS")
        for row in nvtx:
            row["label"] = row.get("text") or strings.get(row.get("textId"))
        events = (_rows(connection, "CUPTI_ACTIVITY_KIND_CUDA_EVENT")
                  if "CUPTI_ACTIVITY_KIND_CUDA_EVENT" in tables else [])
        sync = (_rows(connection, "CUPTI_ACTIVITY_KIND_SYNCHRONIZATION")
                if "CUPTI_ACTIVITY_KIND_SYNCHRONIZATION" in tables else [])
        enum = {row["id"]: row.get("label") or row.get("name") for row in
                (_rows(connection, "ENUM_CUPTI_SYNC_TYPE") if "ENUM_CUPTI_SYNC_TYPE" in tables else [])}
        for row in sync:
            row["sync_label"] = enum.get(row.get("syncType"), str(row.get("syncType")))
        graph_nodes = (_rows(connection, "CUDA_GRAPH_NODE_EVENTS")
                       if "CUDA_GRAPH_NODE_EVENTS" in tables else [])
        metadata = {row["name"]: row["value"] for row in
                    (_rows(connection, "META_DATA_EXPORT") if "META_DATA_EXPORT" in tables else [])}
        return dict(schema=schema, metadata=metadata, apis=apis, gpu=gpu, nvtx=nvtx,
                    cuda_events=events, synchronization=sync, graph_nodes=graph_nodes)
    finally:
        connection.close()


def host_alignment(nvtx, spans):
    """Intersect exact integer-nanosecond NVTX enter/exit endpoint brackets."""
    labels = defaultdict(list)
    for event in nvtx:
        if event.get("label") and event.get("end") is not None:
            labels[event["label"]].append(event)
    bounds, failures, matched = [], [], {}
    for span in spans:
        candidates = labels.get(span.get("trace_label"), [])
        if len(candidates) != 1:
            failures.append(dict(span_id=span.get("id"), reason="missing_or_ambiguous_nvtx"))
            continue
        event = candidates[0]
        fields = [span.get(key) for key in
                  ("start_perf_ns", "start_after_perf_ns", "end_before_perf_ns", "end_perf_ns")]
        if any(not isinstance(value, int) for value in fields):
            failures.append(dict(span_id=span.get("id"), reason="missing_integer_brackets"))
            continue
        before, after, end_before, end_after = fields
        if not before <= after <= end_before <= end_after or event["end"] < event["start"]:
            failures.append(dict(span_id=span["id"], reason="invalid_brackets"))
            continue
        # Exported globalTid includes Nsight identity bits above its 24-bit PID
        # and 24-bit TID fields (the real capability trace has such high bits).
        if not isinstance(span.get("pid"), int) or not isinstance(span.get("tid"), int):
            failures.append(dict(span_id=span["id"], reason="missing_host_thread_identity"))
            continue
        expected = (span["pid"] << 24) | span["tid"]
        actual = event.get("globalTid")
        if (span.get("pid") is not None and span.get("tid") is not None
                and (actual is None or actual & ((1 << 48) - 1) != expected)):
            failures.append(dict(span_id=span["id"], reason="nvtx_thread_identity_mismatch",
                                 expected_pid_tid_bits=expected, actual_global_tid=actual))
            continue
        matched[span["id"]] = dict(span, trace_start_ns=event["start"], trace_end_ns=event["end"],
                                   global_tid=event.get("globalTid"))
        bounds.extend(((event["start"] - after, event["start"] - before),
                       (event["end"] - end_after, event["end"] - end_before)))
    low = max((a for a, _ in bounds), default=None)
    high = min((b for _, b in bounds), default=None)
    consistent = low is not None and low <= high
    return dict(status="Verified" if consistent and not failures else "Unknown",
                method="Nsight NVTX endpoint bracket intersection; integer nanoseconds",
                offset_ns_interval=[low, high] if consistent else None,
                matched_spans=len(matched), checked_brackets=len(bounds), failures=failures,
                sqlite_host_gpu_axis="Nsight-provided CUDA API/activity association",
                gpu_physical_calibration_precision="Unknown"), matched


def assign_apis(apis, spans):
    """Assign API submission starts to innermost NVTX scopes on their thread."""
    by_thread, calls = defaultdict(list), defaultdict(list)
    for span in spans.values():
        by_thread[span["global_tid"]].append(span)
    for api in apis:
        calls[api.get("globalTid")].append(api)
    for thread, values in calls.items():
        ordered = sorted(by_thread[thread], key=lambda s: (s["trace_start_ns"], s["trace_end_ns"]))
        active, cursor = [], 0
        for api in sorted(values, key=lambda a: (a["start"], a["end"])):
            while cursor < len(ordered) and ordered[cursor]["trace_start_ns"] <= api["start"]:
                span = ordered[cursor]
                heapq.heappush(active, (-span["trace_start_ns"], span["trace_end_ns"], span["id"]))
                cursor += 1
            while active and active[0][1] <= api["start"]:
                heapq.heappop(active)
            api["scope_id"] = active[0][2] if active else None


def correlate(apis, gpu):
    by_id = defaultdict(list)
    for api in apis:
        if api.get("correlationId") is not None:
            by_id[api["correlationId"]].append(api)
    unresolved = []
    for event in gpu:
        candidates = list(by_id[event.get("correlationId")])
        if event.get("globalPid") is not None:
            candidates = [a for a in candidates if _pid(a.get("globalTid")) == event["globalPid"]]
        if len(candidates) > 1:
            # A nested Runtime/Driver pair may represent the same submission.
            # Collapse only with one CPU lane and the same labelled caller.
            same_caller = len({(a.get("globalTid"), a.get("scope_id")) for a in candidates}) == 1
            outer = min(candidates, key=lambda a: a["start"])
            nested = all(outer["start"] <= a["start"] and a["end"] <= outer["end"] for a in candidates)
            if same_caller and nested and len({a["table"] for a in candidates}) > 1:
                event["api_candidates"] = [a["id"] for a in candidates]
                candidates = [outer]
        if len(candidates) == 1:
            event["api_id"] = candidates[0]["id"]
            event["scope_id"] = candidates[0].get("scope_id")
        else:
            event["api_id"] = event["scope_id"] = None
            unresolved.append(dict(activity_id=event["id"], correlation_id=event.get("correlationId"),
                                   candidate_api_ids=[a["id"] for a in candidates],
                                   reason="ambiguous_submission" if candidates else "missing_submission"))
    return unresolved


def _ancestors(scope_id, spans):
    seen = set()
    while scope_id in spans and scope_id not in seen:
        seen.add(scope_id)
        span = spans[scope_id]
        yield span
        scope_id = span.get("parent_id")


def _in(event, ids, spans):
    return any(span["id"] in ids for span in _ancestors(event.get("scope_id"), spans))


def _execution_call(scope_id, spans):
    return next((s.get("call") for s in _ancestors(scope_id, spans) if s.get("stage") == "decode_step"), None)


def event_links(data, spans):
    """Resolve recorded Event IDs and latest captured record before each wait.

    CUDA wait snapshots the latest record at submission. A missing record or a
    capture boundary leaves that target unknown; a sync span is not GPU stall.
    """
    by_correlation = defaultdict(list)
    for api in data["apis"]:
        by_correlation[api.get("correlationId"), _pid(api.get("globalTid"))].append(api)

    def resolve(event):
        values = by_correlation[event.get("correlationId"), event.get("globalPid")]
        return values[0] if len(values) == 1 else None

    records = [(event, resolve(event)) for event in data["cuda_events"]]
    result = []
    for kind, values in (("event_record", data["cuda_events"]), ("synchronization", data["synchronization"])):
        for event in values:
            api = resolve(event)
            if api is None:
                continue
            span = spans.get(api.get("scope_id"), {})
            link = dict(kind=kind, api_id=api["id"], name=api["name"], event_id=event.get("eventId"),
                stream=list(_stream(event)), sync_label=event.get("sync_label"),
                start_ns=event.get("start"), end_ns=event.get("end"), scope=span.get("stage"),
                layer=span.get("layer"), scope_call=span.get("call"),
                execution_call=_execution_call(api.get("scope_id"), spans))
            if kind == "synchronization" and "WaitEvent" in api["name"]:
                prior = [(record, producer) for record, producer in records if producer is not None
                         and producer["start"] < api["start"]
                         and all(record.get(key) == event.get(key)
                                 for key in ("eventId", "globalPid", "deviceId", "contextId"))]
                if prior:
                    record, producer = max(prior, key=lambda pair: pair[1]["start"])
                    source = spans.get(producer.get("scope_id"), {})
                    link["latest_captured_record"] = dict(api_id=producer["id"], stream=list(_stream(record)),
                        layer=source.get("layer"), scope=source.get("stage"), scope_call=source.get("call"),
                        execution_call=_execution_call(producer.get("scope_id"), spans))
                else:
                    link["latest_captured_record"] = None
                link["target_scope"] = "Latest observed record before wait; Event-record completeness and capture boundaries must be checked"
            result.append(link)
    return result


def _stream(event):
    return (event.get("deviceId"), event.get("contextId"), event.get("streamId"))


def consumer_link(layer, call, owner, branch, data, spans, dependencies, mode):
    """Link post(t) to U(t+1), not to the backend under post's scope.call.

    Nsight synchronization spans are deliberately not treated as GPU wait time.
    Bounds below use captured kernels and API submission, with unknown gaps.
    """
    next_call = call + 1
    backend_ids = {s['id'] for s in spans.values() if s.get('layer') == layer
                   and s.get('call') == next_call and s.get('stage') == 'backend'}
    kernels = [g for g in data['gpu'] if g['kind'] == 'KERNEL' and _in(g, backend_ids, spans)]
    first = min((g['start'] for g in kernels), default=None)
    deferred = mode in {'post_aux_deferred', 'post_aux_after_ffn', 'post_aux_graph',
                        'post_aux_after_ffn_graph'}
    waits = [d for d in dependencies if d['kind'] == 'synchronization' and 'WaitEvent' in d['name']
             and d.get('layer') == layer and d['scope'] == 'join_consumer'
             and d['scope_call'] == call and d['execution_call'] == next_call]
    issues = []
    if not backend_ids or not kernels:
        issues.append('next_same_layer_consumer_activity_unobserved')
    if deferred:
        if len(waits) != 1:
            issues.append('next_consumer_wait_missing_or_ambiguous')
        else:
            source = waits[0].get('latest_captured_record')
            if (source is None or source.get('layer') != layer or source.get('scope_call') != call
                    or source.get('execution_call') != call or source.get('scope') != 'post'):
                issues.append('consumer_event_record_generation_unresolved')
    elif waits:
        issues.append('unexpected_consumer_join_in_same_stream_control')
    api_by_id = {a['id']: a for a in data['apis']}
    wait = api_by_id.get(waits[0]['api_id']) if len(waits) == 1 else None
    preceding = [g for g in data['gpu'] if wait is not None and g['kind'] == 'KERNEL'
                 and owner is not None and _stream(g) == owner and g.get('api_id') in api_by_id
                 and api_by_id[g['api_id']]['start'] < wait['start']]
    lower = max([wait['start'], *[g['end'] for g in preceding]]) if wait else None
    branch_end = max((g['end'] for g in branch), default=None)
    if deferred and branch_end is not None and first is not None and branch_end > first:
        issues.append('consumer_started_before_captured_branch_completed')
    if lower is not None and first is not None and lower > first:
        issues.append('consumer_arrival_bounds_inconsistent')
    return dict(layer=layer, post_call=call, consumer_call=next_call,
        dependency='event_join' if deferred else 'owner_stream_order',
        status='captured_dependency' if not issues else 'requires_review', issues=issues,
        waits=waits, consumer_backend_kernel_count=len(kernels),
        consumer_backend_first_start_ns=first, branch_last_kernel_end_ns=branch_end,
        consumer_arrival_lower_bound_ns=lower,
        branch_kernels_complete_before_arrival_lower_bound=(None if lower is None or branch_end is None
                                                            else branch_end <= lower),
        arrival_to_backend_upper_bound_us=(None if lower is None or first is None or lower > first
                                           else (first - lower) / 1000),
        actual_gpu_wait_us=None, actual_gpu_wait_status='Unknown' if deferred else 'no_auxiliary_wait',
        limitation='Arrival bounds include submission, queueing and other gaps. Kernel completion is not '
                   'an exact ready-event timestamp; the upper bound is not measured stall or critical-path cost.')


def _merged(intervals):
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1]:
            result[-1][1] = max(end, result[-1][1])
        else:
            result.append([start, end])
    return result


def overlap_ns(left, right):
    left, right = _merged(left), _merged(right)
    i = j = total = 0
    while i < len(left) and j < len(right):
        total += max(0, min(left[i][1], right[j][1]) - max(left[i][0], right[j][0]))
        if left[i][1] < right[j][1]:
            i += 1
        else:
            j += 1
    return total


def _activity_summary(events):
    return dict(count=len(events), duration_sum_us=sum(e["end"] - e["start"] for e in events) / 1000,
                activity_union_us_by_stream={str(stream): interval_union(
                    (e["start"], e["end"]) for e in events if _stream(e) == stream) / 1000
                    for stream in sorted({_stream(e) for e in events}, key=str)},
                first_start_ns=min((e["start"] for e in events), default=None),
                last_end_ns=max((e["end"] for e in events), default=None))


def _detail(event, apis):
    api = apis.get(event.get("api_id"))
    return dict(id=event["id"], kind=event["kind"], name=event["name"],
                start_ns=event["start"], end_ns=event["end"], duration_us=(event["end"] - event["start"]) / 1000,
                stream=list(_stream(event)), correlation_id=event.get("correlationId"),
                nested_api_candidate_ids=event.get("api_candidates"),
                graph_node_id=event.get("graphNodeId"), bytes=event.get("bytes"),
                api=None if api is None else dict(id=api["id"], name=api["name"],
                    start_ns=api["start"], end_ns=api["end"], host_span_us=(api["end"] - api["start"]) / 1000,
                    gpu_start_minus_api_start_us=(event["start"] - api["start"]) / 1000,
                    gpu_start_minus_api_return_us=(event["start"] - api["end"]) / 1000))


def _api_summary(apis):
    by_thread = defaultdict(list)
    for api in apis:
        by_thread[api.get("globalTid")].append((api["start"], api["end"]))
    return dict(count=len(apis), names=dict(Counter(a["name"] for a in apis)),
                host_api_union_us_by_thread={str(t): interval_union(values) / 1000 for t, values in by_thread.items()},
                longest_host_api_spans=[dict(id=a["id"], name=a["name"], start_ns=a["start"], end_ns=a["end"],
                    host_span_us=(a["end"] - a["start"]) / 1000) for a in
                    sorted(apis, key=lambda a: a["end"] - a["start"], reverse=True)[:8]])


def analyze(run, *, calls=(128, 129, 130), layers=(0, 17, 35), ordinary=None):
    run = Path(run)
    sidecar = json.loads((run / "launch_observation.json").read_text())
    summary = json.loads((run / "summary.json").read_text())
    data = read_activity(run / "launch_trace.sqlite")
    clock, spans = host_alignment(data["nvtx"], sidecar.get("spans", []))
    assign_apis(data["apis"], spans)
    unresolved = correlate(data["apis"], data["gpu"])
    api_by_id = {a["id"]: a for a in data["apis"]}
    dependencies_all = event_links(data, spans)
    by_case = defaultdict(list)
    for span in spans.values():
        if span.get("call") in calls and span.get("layer") in layers:
            by_case[span["layer"], span["call"]].append(span)
    cases, missing_cases = [], []
    path = summary.get("contract", {}).get("path")
    for layer in layers:
        for call in calls:
            labelled = by_case[layer, call]
            if not labelled:
                missing_cases.append(dict(layer=layer, call=call, reason="no_matched_host_scopes"))
                continue
            stage_ids = defaultdict(set)
            for span in labelled:
                stage_ids[span["stage"]].add(span["id"])
            ids = set().union(*stage_ids.values())
            local_gpu = [g for g in data["gpu"] if _in(g, ids, spans)]
            branch_ids = set().union(*(stage_ids[s] for s in FRONT_STAGES))
            branch = [g for g in local_gpu if g["kind"] == "KERNEL" and _in(g, branch_ids, spans)]
            projection = [g for g in local_gpu if g["kind"] == "KERNEL" and _in(g, stage_ids["o_proj"], spans)]
            ffn = [g for g in local_gpu if g["kind"] == "KERNEL" and _in(g, stage_ids["ffn"], spans)]
            owners = {_stream(g) for g in projection}
            owner = next(iter(owners)) if len(owners) == 1 else None
            post_scopes = [s for s in labelled if s["stage"] in POST_STAGES]
            post = post_scopes[0] if len(post_scopes) == 1 else None
            attention_scopes = [s for s in labelled if s["stage"] == "attention"]
            prepare_scopes = [s for s in labelled if s["stage"] == "post_prepare"]
            # after_ffn submits the branch after the current FFN's Host scope.
            # Keep the early attention-exit anchor so its queued FFN remains in
            # the overlap analysis; the actual ``post`` still measures submit.
            anchor = prepare_scopes[0] if len(prepare_scopes) == 1 else post if post is not None else (
                attention_scopes[0] if path == "full" and len(attention_scopes) == 1 else None)
            ffn_scopes = [s for s in labelled if s["stage"] == "ffn"]
            following = []
            if anchor is not None and owner is not None and len(ffn_scopes) == 1:
                limit = ffn_scopes[0]["trace_end_ns"]
                following = [g for g in data["gpu"] if g["kind"] == "KERNEL" and _stream(g) == owner
                             and g.get("api_id") in api_by_id
                             and anchor["trace_end_ns"] <= api_by_id[g["api_id"]]["start"] < limit]
            first = min(following, key=lambda g: (api_by_id[g["api_id"]]["start"], g["start"]), default=None)
            branch_end = max((g["end"] for g in branch), default=None)
            local_apis = [a for a in data["apis"] if _in(a, ids, spans)]
            post_ids = set().union(*(stage_ids[s] for s in POST_STAGES))
            post_apis = [a for a in local_apis if _in(a, post_ids, spans)]
            graph, predictor_graph, unknown_graph = [], [], []
            for api in local_apis:
                if "GraphLaunch" not in api["name"]:
                    continue
                nodes = [g for g in local_gpu if g.get("api_id") == api["id"] and g["kind"] == "KERNEL"]
                memory = [g for g in local_gpu if g.get("api_id") == api["id"] and g["kind"] != "KERNEL"]
                if _in(api, stage_ids["backend"], spans):
                    target, expected = graph, 6 if path == "full" else 5 if path == "sparse" else None
                elif _in(api, stage_ids["predictor"], spans):
                    target, expected = predictor_graph, 4
                else:
                    target, expected = unknown_graph, None
                target.append(dict(api_id=api["id"], kernel_count=len(nodes),
                    expected_kernel_count=expected,
                    graph_node_ids=[g.get("graphNodeId") for g in nodes],
                    kernels=[_detail(g, api_by_id) for g in sorted(nodes, key=lambda g: g["start"])],
                    memory_activity_count=len(memory),
                    memory_activities=[_detail(g, api_by_id) for g in sorted(memory, key=lambda g: g["start"])]))
            local_api_ids = {a["id"] for a in local_apis}
            dependencies = [event for event in dependencies_all if event["api_id"] in local_api_ids]
            intervals = [(g["start"], g["end"]) for g in branch]
            same_device_following = [g for g in following if not branch or g.get("deviceId") == branch[0].get("deviceId")]
            branch_activity_ids = {g["id"] for g in branch}
            overlapping_main = [g for g in data["gpu"] if g["kind"] == "KERNEL" and owner is not None
                                and _stream(g) == owner and g["id"] not in branch_activity_ids
                                and overlap_ns(intervals, [(g["start"], g["end"])]) > 0]
            issues = []
            if owner is None:
                issues.append("main_stream_not_uniquely_identified_from_o_proj")
            if path == "sparse" and not branch:
                issues.append("predictor_mature_activity_unobserved")
            if post is None and path == "sparse":
                issues.append("post_scope_missing_or_ambiguous")
            if len(prepare_scopes) > 1:
                issues.append("post_prepare_scope_ambiguous")
            if not ffn:
                issues.append("ffn_kernel_activity_unobserved")
            if stage_ids["backend"] and len(graph) != 1:
                issues.append("backend_graph_replay_count_unexpected")
            for replay in graph:
                if replay["expected_kernel_count"] is not None and replay["kernel_count"] != replay["expected_kernel_count"]:
                    issues.append("backend_graph_kernel_count_mismatch")
            expected_predictor_replays = int(summary.get("contract", {}).get("score_execution") in {
                "post_graph", "post_aux_graph", "post_aux_after_ffn_graph"})
            if len(predictor_graph) != expected_predictor_replays:
                issues.append("predictor_graph_replay_count_unexpected")
            if any(replay["kernel_count"] != 4 for replay in predictor_graph):
                issues.append("predictor_graph_kernel_count_mismatch")
            if unknown_graph:
                issues.append("graph_launch_nvtx_role_unresolved")
            execution = summary.get('contract', {}).get('score_execution', 'post')
            if execution == 'post_graph' and owner is not None and any(_stream(g) != owner for g in branch):
                issues.append('same_stream_graph_activity_on_other_stream')
            after_ffn = execution in {'post_aux_after_ffn', 'post_aux_after_ffn_graph'}
            host_order = (None if post is None or len(ffn_scopes) != 1 else
                          (ffn_scopes[0]['trace_end_ns'] <= post['trace_start_ns'] if after_ffn else
                           post['trace_end_ns'] <= ffn_scopes[0]['trace_start_ns']))
            if path == 'sparse' and host_order is not True:
                issues.append('post_ffn_host_submission_order_unconfirmed')
            consumer = consumer_link(layer, call, owner, branch, data, spans, dependencies_all,
                                     execution)
            issues.extend(consumer['issues'])
            cases.append(dict(layer=layer, call=call, status="observed_activity" if not issues else "requires_review",
                issues=issues, main_stream=None if owner is None else list(owner),
                next_consumer=consumer,
                host_order=dict(expected='ffn_then_post' if after_ffn else 'post_then_ffn',
                                captured_order_matches=host_order),
                following_kernel_anchor=None if anchor is None else dict(stage=anchor["stage"], end_ns=anchor["trace_end_ns"]),
                host_scopes=[dict(id=s["id"], stage=s["stage"], start_ns=s["trace_start_ns"],
                                 end_ns=s["trace_end_ns"], host_span_us=(s["trace_end_ns"] - s["trace_start_ns"]) / 1000,
                                 scope_call=s.get("call"), execution_call=_execution_call(s["id"], spans))
                             for s in sorted(labelled, key=lambda s: s["trace_start_ns"])],
                branch=dict(**_activity_summary(branch), kernels=[_detail(g, api_by_id) for g in sorted(branch, key=lambda g: g["start"])],
                    api_submission=_api_summary([a for a in local_apis if _in(a, branch_ids, spans)])),
                post_api_submission=_api_summary(post_apis),
                first_following_main_kernel=None if first is None else _detail(first, api_by_id),
                following_main_kernels_through_ffn=[_detail(g, api_by_id) for g in sorted(following, key=lambda g: g["start"])],
                overlapping_other_main_kernels=[_detail(g, api_by_id) for g in sorted(overlapping_main, key=lambda g: g["start"])],
                ffn=dict(**_activity_summary(ffn), kernels=[_detail(g, api_by_id) for g in sorted(ffn, key=lambda g: g["start"])]),
                relations=dict(
                    branch_end_before_post_exit=None if branch_end is None or post is None else branch_end <= post["trace_end_ns"],
                    branch_end_before_first_following_submission=None if branch_end is None or first is None else branch_end <= api_by_id[first["api_id"]]["start"],
                    first_following_api_start_minus_branch_end_us=None if branch_end is None or first is None else (api_by_id[first["api_id"]]["start"] - branch_end) / 1000,
                    first_following_gpu_start_minus_branch_end_us=None if branch_end is None or first is None else (first["start"] - branch_end) / 1000,
                    captured_branch_overlap_following_model_kernel_us=overlap_ns(intervals, [(g["start"], g["end"]) for g in same_device_following]) / 1000 if branch and following else None,
                    captured_branch_overlap_ffn_kernel_us=overlap_ns(intervals, [(g["start"], g["end"]) for g in ffn]) / 1000 if branch and ffn else None,
                    captured_branch_overlap_any_other_main_kernel_us=overlap_ns(intervals, [(g["start"], g["end"]) for g in overlapping_main]) / 1000 if branch and owner is not None else None),
                graph_replays=graph, predictor_graph_replays=predictor_graph,
                unclassified_graph_replays=unknown_graph, event_dependencies=dependencies,
                memory_activities=[_detail(g, api_by_id) for g in local_gpu if g["kind"] != "KERNEL"]))
    perturbation = None
    if ordinary is not None:
        control = json.loads(Path(ordinary).read_text())
        same_contract = summary.get("contract") == control.get("contract")
        same_tokens = summary.get("token_ids") == control.get("token_ids")
        perturbation = dict(same_contract=same_contract, same_generated_tokens=same_tokens,
            ordinary_request_ms=control.get("request_wall_us", 0) / 1000,
            observed_request_ms=summary.get("request_wall_us", 0) / 1000,
            observed_minus_ordinary_ms=(summary.get("request_wall_us", 0) - control.get("request_wall_us", 0)) / 1000,
            scope="One observation/control pair; tool and hook perturbations are not subtractable pure timer costs")
    invalid = [g["id"] for g in data["gpu"] if g.get("end", 0) < g.get("start", 0)]
    issues = []
    if clock["status"] != "Verified":
        issues.append("sidecar_host_clock_alignment_unknown")
    if unresolved:
        issues.append("unresolved_gpu_submissions")
    if invalid:
        issues.append("invalid_gpu_intervals")
    if missing_cases or any(case["issues"] for case in cases):
        issues.append("focus_activity_or_graph_coverage_requires_review")
    if summary.get("status") != "PASS" or sidecar.get("failed"):
        issues.append("observed_request_not_successfully_completed")
    return dict(schema=SCHEMA, status="REVIEW_REQUIRED" if issues else "REVIEWED_CAPTURE_NOT_ORDINARY_ATTRIBUTION",
        issues=issues, run=str(run),
        mode=sidecar.get("mode"), window=sidecar.get("window"), focus_calls=list(calls), layers=list(layers),
        export_metadata=data["metadata"], sqlite_schema=data["schema"], host_clock=clock,
        coverage=dict(api_count=len(data["apis"]), gpu_activity_count=len(data["gpu"]),
            uniquely_correlated_gpu_count=sum(g.get("api_id") is not None for g in data["gpu"]),
            unresolved_gpu=unresolved, invalid_gpu_intervals=invalid, missing_focus_cases=missing_cases,
            complete_activity_capture="Unknown; activity presence/correlation rate does not prove zero loss"),
        trace_configuration=sidecar.get("configuration"), trace_tool_timing=sidecar.get("tool_timing"),
        ordinary_comparison=perturbation, cases=cases,
        limitations=["Host spans, API spans and GPU activities overlap; do not add them into module latency costs.",
            "Uncaptured intervals are unknown, not confirmed GPU idle. Capture boundaries may omit activity.",
            "Synchronization records identify API/stream/event relations; their spans are not assumed GPU stall durations.",
            "API-to-kernel signed offsets include Host return, queueing and tool effects; they are not pure launch costs.",
            "Captured overlap does not establish effective concurrency, resource contention or ordinary speedup.",
            "A join_consumer scope.call is its predecessor result generation; execution_call identifies the current model step.",
            "Fixed inputs and unchanged Kernel names do not by themselves prove identical library execution or clock conditions."])


def host_request_ledger(summary):
    """Exclusive request phases; do not add event time or nested setup items."""
    clock = summary['request_clock']
    start, end = clock['start_perf_ns'], clock['end_perf_ns']
    if abs((end-start)/1000-summary['request_wall_us']) > 1e-6:
        raise ValueError('request clock differs from wall time')
    ledger, previous = {}, start
    for phase in ('setup', 'prefill', 'decode', 'finish'):
        row = summary['timing'][phase]
        a, b = row['start_perf_ns'], row['end_perf_ns']
        if not previous <= a <= b <= end or abs((b-a)/1000-row['wall_us']) > 1e-6:
            raise ValueError('request phases overlap or have inconsistent clocks')
        ledger[phase+'_ms'] = (b-a)/1e6
        previous = b
    ledger['phase_residual_ms'] = summary['request_wall_us']/1000-sum(ledger.values())
    ledger.update(request_ms=summary['request_wall_us']/1000,
                  decode_finish_ms=ledger['decode_ms']+ledger['finish_ms'],
                  request_plus_reset_ms=summary['request_plus_reset_wall_us']/1000,
                  model_load_ms=summary.get('model_tokenizer_setup_us', 0)/1000,
                  reset_host_ms=summary.get('resident_reset_host_us', 0)/1000,
                  cleanup_ms=summary.get('resident_reset', {}).get('cleanup_wall_us', 0)/1000,
                  observation_export_ms=summary['timing'].get('host_observation_export_us', 0)/1000)
    return ledger


def analyze_host(run):
    """Validate M0/M1 coverage and partition Host spans without GPU inference."""
    side = json.loads((run/'launch_observation.json').read_text())
    summary = json.loads((run/'summary.json').read_text())
    if (side.get('schema') != 'kvzap-host-observation-1' or side.get('mode') not in {'host_m0', 'host_m1'}
            or side['window'] != [128, 131] or side['centers'] != [128, 129, 130]
            or side['layers'] != [0, 17, 35] or side.get('failed') is not False
            or side['request_window'] != summary['request_clock']
            or any(side.get(k) != 0 for k in ('added_cuda_events', 'added_cuda_waits', 'added_cuda_queries'))
            or any(side['counts'].get(k) != 0 for k in ('nvtx_push', 'nvtx_pop', 'cuda_profiler_start',
                                                       'cuda_profiler_stop', 'device_synchronize'))):
        raise ValueError('invalid Host-only capture contract')
    rows = side['spans']
    if (not rows or side['counts']['host_begin'] != len(rows) or side['counts']['host_end'] != len(rows)
            or side['counts']['decode_steps'] != 4 or len({(r['pid'], r['tid']) for r in rows}) != 1):
        raise ValueError('missing records or mixed Host threads')
    by_id, lookup = {}, defaultdict(list)
    for row in rows:
        a, b = row['start_perf_ns'], row['end_perf_ns']
        if (row['id'] in by_id or row['failed'] or not side['request_window']['start_perf_ns'] <= a
                <= row['start_after_perf_ns'] <= row['end_before_perf_ns'] <= b
                <= side['request_window']['end_perf_ns']):
            raise ValueError('invalid Host interval')
        parent = row['parent_id']
        if parent is not None and (parent not in by_id or not by_id[parent]['start_perf_ns'] <= a <= b <= by_id[parent]['end_perf_ns']):
            raise ValueError('invalid Host nesting')
        by_id[row['id']] = row
        lookup[row['layer'], row['call'], row['stage']].append(row)
        cpu_a, cpu_b = row['start_thread_ns'], row['end_thread_ns']
        if (cpu_a is None) != (cpu_b is None) or cpu_a is not None and not 0 <= cpu_a <= cpu_b:
            raise ValueError('invalid Host thread CPU clock')
    siblings = defaultdict(list)
    for row in rows:
        siblings[row['parent_id']].append((row['start_perf_ns'], row['end_perf_ns']))
    if any(sum(b-a for a,b in intervals) != interval_union(intervals) for intervals in siblings.values()):
        raise ValueError('overlapping sibling Host scopes on one thread')

    def one(layer, call, stage):
        found = lookup[layer, call, stage]
        if len(found) != 1:
            raise ValueError(f'missing/duplicate Host boundary: {layer}/{call}/{stage}')
        return found[0]

    cases = []
    execution = summary['contract']['score_execution']
    aux = execution.startswith('post_aux_')
    late = execution == 'post_aux_after_ffn_graph'
    for call in (128, 129, 130):
        for layer in (0, 17, 35):
            origin, successor = one(layer, call, 'o_proj'), one(layer, call, 'successor_norm')
            post, ffn = one(layer, call, 'post'), one(layer, call, 'ffn')
            a, b = origin['end_perf_ns'], successor['start_perf_ns']
            if not a <= post['start_perf_ns'] <= post['end_perf_ns'] <= b or not a <= ffn['start_perf_ns'] <= ffn['end_perf_ns'] <= b:
                raise ValueError('post/FFN escaped common successor interval')
            if late:
                prepare = one(layer, call, 'post_prepare')
                if not a <= prepare['end_perf_ns'] <= ffn['start_perf_ns'] <= ffn['end_perf_ns'] <= post['start_perf_ns']:
                    raise ValueError('late submission order changed')
            elif post['end_perf_ns'] > ffn['start_perf_ns']:
                raise ValueError('early submission order changed')
            if side['mode'] == 'host_m1':
                for stage in ('input_copy', 'predictor', 'mature', 'publish_state'):
                    one(layer, call, stage)
                if len(lookup[layer, call, 'check_decode']) != (2 if late else 1):
                    raise ValueError('Decode check coverage changed')
                if aux:
                    for stage in ('input_generation_check', 'input_ready', 'submit_check', 'branch_wait',
                                  'stream_context', 'stream_body', 'ready_record', 'submit_counters'):
                        one(layer, call, stage)
                    for stage in ('consumer_owner_check', 'consumer_generation_check', 'consumer_state',
                                  'join_generation_check', 'consumer_wait', 'join_state'):
                        one(layer, call+1, stage)
            backend = one(layer, call+1, 'backend')
            consumer = one(layer, call+1, 'before_consumer') if aux else None
            if consumer and consumer['end_perf_ns'] > backend['start_perf_ns']:
                raise ValueError('consumer handoff did not precede backend')
            # Partition the common interval by the innermost observed scope.
            # Parent residuals include unlabelled Python/observer work; gaps
            # remain explicit. Do not sum inclusive parent/child durations.
            selected = [r for r in rows if r['layer'] == layer and r['call'] == call
                        and r['stage'] not in {'o_proj', 'successor_norm'}
                        and r['start_perf_ns'] < b and r['end_perf_ns'] > a]
            bounds = sorted({a, b, *[max(a, r['start_perf_ns']) for r in selected],
                             *[min(b, r['end_perf_ns']) for r in selected]})
            ledger = defaultdict(int)
            for left, right in zip(bounds, bounds[1:]):
                covering = [r for r in selected if r['start_perf_ns'] <= left and right <= r['end_perf_ns']]
                inner = min(covering, key=lambda r: r['end_perf_ns']-r['start_perf_ns']) if covering else None
                ledger[inner['stage']+'_exclusive' if inner else 'unobserved_host_gap'] += right-left
            if sum(ledger.values()) != b-a:
                raise AssertionError('exclusive Host accounting does not close')
            cases.append(dict(layer=layer, call=call, endpoint='next_layer_input_norm' if layer != 35 else 'final_norm',
                successor_entry_span_ns=b-a, successor_return_span_ns=successor['end_perf_ns']-a,
                successor_thread_cpu_ns=successor['start_thread_ns']-origin['end_thread_ns'],
                post_exit_to_successor_entry_ns=b-post['end_perf_ns'], exclusive_host_ns=dict(ledger),
                decode_checks=[dict(id=r['id'], ordinal=i+1, start_perf_ns=r['start_perf_ns'],
                    end_perf_ns=r['end_perf_ns'], wall_ns=r['end_perf_ns']-r['start_perf_ns'])
                    for i,r in enumerate(lookup[layer, call, 'check_decode'])],
                next_consumer_host_ns=None if consumer is None else consumer['end_perf_ns']-consumer['start_perf_ns'],
                consumer_exit_to_backend_ns=None if consumer is None else backend['start_perf_ns']-consumer['end_perf_ns'],
                gpu_ready_time=None, gpu_wait_time=None, ordinary_critical_path_cost=None))
    return dict(schema='kvzap-host-analysis-1', status='HOST_COVERAGE_REVIEWED_NOT_CAUSAL_ATTRIBUTION',
                mode=side['mode'], cases=cases, request_ledger=host_request_ledger(summary),
                scope='Exclusive measured Host wall intervals include instrumentation. Thread CPU clocks bracket '
                      'nearby endpoints. Neither CPU time nor M1-minus-M0 may be subtracted to synthesize O. '
                      'Operator entry/return is not a CUDA API timestamp; GPU order/overlap/wait remain unobserved.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--ordinary", type=Path)
    parser.add_argument("--calls", type=int, nargs="+", default=[128, 129, 130])
    parser.add_argument("--layers", type=int, nargs="+", default=[0, 17, 35])
    args = parser.parse_args()
    mode = json.loads((args.run/'launch_observation.json').read_text()).get('mode')
    result = (analyze_host(args.run) if mode in {'host_m0', 'host_m1'} else
              analyze(args.run, calls=args.calls, layers=args.layers, ordinary=args.ordinary))
    output = args.output or args.run / "analysis.json"
    with output.open("x") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(json.dumps(dict(status=result["status"], output=str(output), cases=len(result["cases"]),
                          host_clock=result.get('host_clock', {}).get('status', 'HOST_ONLY'))))


if __name__ == "__main__":
    main()
