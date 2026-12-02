#!/usr/bin/env python3
"""Supplemental scope-identity and exact endpoint audit; no profiling or model run."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path

from review_trace_stream import StreamJSON

RUNS = ('00_check_full_T', '01_check_fixed_T', '04_bench_fixed_T', '05_bench_full_T')
MODEL_STAGES = ('decoder_layer', 'attention', 'o_proj', 'ffn')


def scope_identity(run):
    capture = json.loads((run/'request_trace_capture.json').read_text())
    spans = capture['spans']
    identity = Counter((row['stage'], row.get('path'), row.get('layer'), row.get('call')) for row in spans)
    by_stage = {}
    for stage in MODEL_STAGES:
        wrong = [(layer, call, identity[stage, 'model', layer, call])
                 for layer in range(36) for call in range(258)
                 if identity[stage, 'model', layer, call] != 1]
        wrappers = [dict(id=row['id'], parent_id=row.get('parent_id'), path=row.get('path'),
                         layer=row.get('layer'), call=row.get('call'))
                    for row in spans if row['stage'] == stage and row.get('path') != 'model']
        by_stage[stage] = dict(expected_model_scopes=36*258,
            actual_model_scopes=sum(count for (name, path, _, _), count in identity.items()
                                    if name == stage and path == 'model'),
            missing_or_duplicate_model_count=len(wrong), examples=wrong[:12],
            non_model_wrapper_count=len(wrappers), non_model_wrappers=wrappers)
    return dict(run=run.name, total_spans=len(spans),
        path_counts=dict(Counter(row.get('path') for row in spans)), model_stages=by_stage,
        stage_counts=dict(Counter(row['stage'] for row in spans)),
        scope='Model hooks require path=model. Other wrappers do not establish repeated model execution.'), capture


def add_bound(state, lower, upper, detail):
    state['count'] = state.get('count', 0)+1
    if 'lower' not in state or lower > state['lower']:
        state['lower'], state['lower_detail'] = lower, detail
    if 'upper' not in state or upper < state['upper']:
        state['upper'], state['upper_detail'] = upper, detail


def result(state, *, details=False):
    if not state:
        return dict(count=0, strict_intersection=False)
    lower, upper = state['lower'], state['upper']
    out = dict(count=state['count'], lower_us=str(lower), upper_us=str(upper),
        strict_intersection=lower <= upper, gap_us=float(max(0, lower-upper)),
        signed_interval_width_us=float(upper-lower))
    if details:
        out.update(lower_detail=state['lower_detail'], upper_detail=state['upper_detail'])
    return out


def audit_clock(run, capture):
    spans = capture['spans']
    by_id = {row['id']: row for row in spans}
    by_label = {row['trace_label']: row for row in spans}
    assert len(by_id) == len(spans) == len(by_label)
    observations, wrong_identity, total_events = defaultdict(list), [], 0
    with (run/'request_trace.json').open(encoding='utf-8') as source:
        reader = StreamJSON(source)
        reader.decoder = json.JSONDecoder(parse_float=Decimal)
        for event in reader.items(('traceEvents',)):
            total_events += 1
            if event.get('ph') != 'X' or event.get('cat') != 'user_annotation':
                continue
            span = by_label.get(event.get('name'))
            if span is None:
                continue
            if event.get('pid') != span.get('pid') or event.get('tid') != span.get('tid'):
                wrong_identity.append(span['id'])
                continue
            observations[span['id']].append((event['ts'], event['dur']))
        if reader.peek():
            raise ValueError('data after trace root')

    start = capture['request_window']['start_perf_ns']
    end = capture['request_window']['end_perf_ns']
    phase_cache = {}

    def phase(row):
        if row['id'] in phase_cache:
            return phase_cache[row['id']]
        value = row
        while value and value.get('stage') not in ('setup', 'prefill', 'decode', 'finish'):
            value = by_id.get(value.get('parent_id'))
        phase_cache[row['id']] = value['stage'] if value else 'outside_phase'
        return phase_cache[row['id']]

    global_float, global_decimal = {}, {}
    phase_float, phase_decimal = defaultdict(dict), defaultdict(dict)
    stage_decimal, time_decimal, call_decimal = defaultdict(dict), defaultdict(dict), defaultdict(dict)
    missing, duplicate, invalid = [], [], []
    internally_bad_float, internally_bad_decimal = [], []
    raw_duration_minus_inner = []
    for span in spans:
        candidates = observations.get(span['id'], [])
        if len(candidates) != 1:
            (missing if not candidates else duplicate).append(span['id'])
            continue
        ts, duration = candidates[0]
        binary_ts = ts if isinstance(ts, int) else float(ts)
        binary_duration = duration if isinstance(duration, int) else float(duration)
        ts, duration = Decimal(ts), Decimal(duration)
        before, after, end_before, end_after = [span.get(key) for key in
            ('start_perf_ns', 'start_after_perf_ns', 'end_before_perf_ns', 'end_perf_ns')]
        if any(not isinstance(x, int) for x in (before, after, end_before, end_after)) or not before <= after <= end_before <= end_after:
            invalid.append(span['id'])
            continue
        which_phase = phase(span)
        local_float, local_decimal = {}, {}
        common = {key: span.get(key) for key in ('id', 'trace_label', 'stage', 'path', 'layer', 'call', 'parent_id')}
        common.update(phase=which_phase, start_perf_ns=before, start_after_perf_ns=after,
            end_before_perf_ns=end_before, end_perf_ns=end_after, raw_start_us=str(ts),
            raw_duration_us=str(duration), host_outer_duration_us=(end_after-before)/1000,
            host_inner_duration_us=(end_before-after)/1000)
        raw_duration_minus_inner.append((duration-Decimal(end_before-after)/1000, span['id']))
        endpoints = (
            ('start', ts, before, after),
            ('end', ts+duration, end_before, end_after),
        )
        for boundary, raw, low_host, high_host in endpoints:
            lower = raw-Decimal(high_host)/1000
            upper = raw-Decimal(low_host)/1000
            # Reproduce the original operation order rather than converting the
            # exact decimal sum back to binary (which could hide float effects).
            raw_float = binary_ts if boundary == 'start' else binary_ts+binary_duration
            float_lower = raw_float-high_host/1000
            float_upper = raw_float-low_host/1000
            midpoint = (low_host+high_host)//2
            relative = (midpoint-start)/1000
            time_bin = max(0, min(9, int(10*(midpoint-start)/(end-start))))
            detail = dict(common, boundary=boundary, host_request_relative_us=relative,
                exact_lower_us=str(lower), exact_upper_us=str(upper),
                binary_lower_us=float_lower, binary_upper_us=float_upper)
            add_bound(global_float, float_lower, float_upper, detail)
            add_bound(global_decimal, lower, upper, detail)
            add_bound(local_float, float_lower, float_upper, detail)
            add_bound(local_decimal, lower, upper, detail)
            add_bound(phase_float[which_phase], float_lower, float_upper, detail)
            add_bound(phase_decimal[which_phase], lower, upper, detail)
            add_bound(stage_decimal[span['stage']], lower, upper, detail)
            add_bound(time_decimal[str(time_bin)], lower, upper, detail)
            add_bound(call_decimal[str(span.get('call'))], lower, upper, detail)
        if local_float['lower'] > local_float['upper']:
            internally_bad_float.append(dict(common, binary=result(local_float), exact=result(local_decimal)))
        if local_decimal['lower'] > local_decimal['upper']:
            internally_bad_decimal.append(dict(common, binary=result(local_float), exact=result(local_decimal)))
    return dict(run=run.name, raw_events_scanned=total_events, sidecar_spans=len(spans),
        matched_unique_spans=len(spans)-len(missing)-len(duplicate), missing_ids=missing,
        duplicate_ids=duplicate, wrong_identity_ids=wrong_identity, invalid_brackets=invalid,
        binary_float=result(global_float, details=True), exact_decimal=result(global_decimal, details=True),
        internal_inconsistency=dict(binary_count=len(internally_bad_float),
            exact_count=len(internally_bad_decimal), binary_examples=internally_bad_float[:20],
            exact_examples=internally_bad_decimal[:20]),
        smallest_raw_minus_inner_duration_us=[dict(delta_us=str(delta), span_id=identity)
            for delta, identity in sorted(raw_duration_minus_inner)[:20]],
        phases={name:dict(binary=result(phase_float[name]), exact=result(state))
                for name, state in phase_decimal.items()},
        exact_by_stage={name:result(state) for name,state in stage_decimal.items()},
        exact_by_request_time_decile={name:result(state) for name,state in time_decimal.items()},
        exact_by_call={name:result(state) for name,state in call_decimal.items()},
        method='No tolerance. Binary operations reproduce the original analyzer; Decimal preserves JSON numeric lexemes and exact ns/1000.',
        limitations=['This checks Host-to-exported-CPU-annotation offset only.',
            'No physical GPU clock precision or complete activity coverage is inferred.',
            'A failed constant-offset intersection is reported without manufacturing calibration.'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    scopes, captures = [], {}
    for name in RUNS:
        item,capture=scope_identity(args.root/'request_trace_comparison'/name)
        scopes.append(item)
        captures[name]=capture
    output=dict(schema='kvzap-clock-scope-supplement-1', scopes=scopes,
        full_check_clock=audit_clock(args.root/'request_trace_comparison'/RUNS[0],captures[RUNS[0]]))
    with args.output.open('x') as stream:
        json.dump(output,stream,indent=2)
        stream.write('\n')
    print(json.dumps(dict(status='SUPPLEMENT_WRITTEN',output=str(args.output),
        binary_gap_us=output['full_check_clock']['binary_float']['gap_us'],
        exact_gap_us=output['full_check_clock']['exact_decimal']['gap_us'])))


if __name__=='__main__':
    main()
