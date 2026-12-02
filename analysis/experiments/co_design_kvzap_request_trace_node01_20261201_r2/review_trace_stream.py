#!/usr/bin/env python3
"""Bounded-memory, read-only audit of the completed request's large JSON files.

Only activity records used for correlation are retained; cpu_op records are
counted and discarded. This is artifact analysis, not another model execution.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from tools import analyze_kvzap_request_trace as existing


class StreamJSON:
    """Small incremental decoder; skip unselected containers without materializing."""
    punctuation = re.compile(r'["{}\[\]]')

    def __init__(self, stream, chunk=1024*1024):
        self.stream, self.chunk = stream, chunk
        self.buffer, self.pos, self.eof = '', 0, False
        self.decoder = json.JSONDecoder()

    def fill(self):
        data = self.stream.read(self.chunk)
        self.buffer = self.buffer[self.pos:] + data
        self.pos = 0
        self.eof = not data

    def peek(self):
        while True:
            while self.pos < len(self.buffer) and self.buffer[self.pos].isspace():
                self.pos += 1
            if self.pos < len(self.buffer):
                return self.buffer[self.pos]
            if self.eof:
                return ''
            self.fill()

    def expect(self, char):
        found = self.peek()
        if found != char:
            raise ValueError(f'expected {char!r}, got {found!r}')
        self.pos += 1

    def value(self):
        self.peek()
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer, self.pos)
                # A number can be split between digits or inside its exponent.
                if not self.eof and (end == len(self.buffer) or
                        self.buffer[end] not in ' \t\r\n,]}:'):
                    self.fill()
                    continue
                self.pos = end
                return value
            except json.JSONDecodeError:
                if self.eof:
                    raise
                self.fill()

    def skip(self):
        char = self.peek()
        if char not in '{[':
            self.value()
            return
        stack = ['}' if char == '{' else ']']
        self.pos += 1
        while stack:
            match = self.punctuation.search(self.buffer, self.pos)
            if match is None:
                self.pos = len(self.buffer)
                if self.eof:
                    raise ValueError('truncated JSON container')
                self.fill()
                continue
            self.pos = match.start()
            char = match.group()
            if char == '"':
                self.value()
                continue
            self.pos += 1
            if char in '{[':
                stack.append('}' if char == '{' else ']')
            elif char != stack.pop():
                raise ValueError('mismatched JSON container')

    def items(self, target):
        if not target:
            self.expect('[')
            if self.peek() == ']':
                self.pos += 1
                return
            while True:
                yield self.value()
                if self.peek() == ']':
                    self.pos += 1
                    return
                self.expect(',')
        else:
            self.expect('{')
            found = False
            if self.peek() != '}':
                while True:
                    key = self.value()
                    self.expect(':')
                    if key == target[0]:
                        if found:
                            raise ValueError('duplicate selected JSON key')
                        found = True
                        yield from self.items(target[1:])
                    else:
                        self.skip()
                    if self.peek() == '}':
                        break
                    self.expect(',')
            self.expect('}')
            if not found:
                raise KeyError('.'.join(target))

    def select(self, targets, prefix=()):
        self.expect('{')
        result = {}
        if self.peek() != '}':
            while True:
                key = self.value()
                self.expect(':')
                here = prefix + (key,)
                if here in targets:
                    result['.'.join(here)] = self.value()
                elif any(path[:len(here)] == here for path in targets):
                    result.update(self.select(targets, here))
                else:
                    self.skip()
                if self.peek() == '}':
                    break
                self.expect(',')
        self.expect('}')
        return result


def iter_array(path, json_path, *, chunk=1024*1024):
    with Path(path).open(encoding='utf-8') as stream:
        reader = StreamJSON(stream, chunk)
        yield from reader.items(tuple(json_path))
        if reader.peek():
            raise ValueError('data after JSON root')


def read_selected(path, paths):
    targets = {tuple(path.split('.')) if isinstance(path, str) else tuple(path) for path in paths}
    with Path(path).open(encoding='utf-8') as stream:
        reader = StreamJSON(stream)
        result = reader.select(targets)
        if reader.peek():
            raise ValueError('data after JSON root')
        return result


def summarize_analysis(path):
    wanted = ('schema', 'status', 'functional_status', 'clock', 'ordinary_control',
        'activity_counts', 'resources', 'latency', 'perturbation', 'limitations',
        'coverage.verdict', 'coverage.scope_complete_reported', 'coverage.collection_states',
        'coverage.captured_warnings', 'coverage.python_warning_loss_signals',
        'coverage.native_log_loss_signals', 'coverage.native_log_status',
        'coverage.dropped_activity_or_buffer_overflow', 'coverage.reason',
        'dag.scope', 'dag.complete_critical_path_us', 'scheduling_slack.status',
        'scheduling_slack.reason', 'scheduling_slack.usable_slack_us')
    return read_selected(path, wanted)


def _compact(event):
    out = {key: event[key] for key in ('ph', 'cat', 'name', 'ts', 'dur', 'pid', 'tid') if key in event}
    for key in ('name', 'cat'):
        if key in out:
            out[key] = sys.intern(out[key])
    keys = ('correlation', 'context', 'context id', 'device', 'device id', 'stream',
            'process id', 'process_id', 'cpu_pid', 'bytes', 'event', 'event id', 'Event id', 'event_id')
    out['args'] = {key: value for key, value in event.get('args', {}).items() if key in keys}
    return out


def audit_raw(run):
    run = Path(run)
    capture = json.loads((run/'request_trace_capture.json').read_text())
    summary = json.loads((run/'summary.json').read_text())
    assert capture['request_window'] == summary['request_clock']
    assert capture['failed'] is False and capture['scope_complete'] is True
    spans = capture['spans']
    categories, phases = Counter(), Counter()
    apis, gpu, annotations = [], [], []
    invalid, invalid_count, memory_count, event_count = [], 0, 0, 0
    arg_keys = Counter()
    for index, event in enumerate(iter_array(run/'request_trace.json', ('traceEvents',))):
        event_count += 1
        cat = event.get('cat', '<none>')
        categories[cat] += 1
        phases[event.get('ph', '<none>')] += 1
        if event.get('name') == '[memory]':
            memory_count += 1
        if event.get('ph') != 'X':
            continue
        if cat in existing.API_CATEGORIES | existing.GPU_CATEGORIES | {'user_annotation'}:
            if any(not isinstance(event.get(key), (float, int)) or not math.isfinite(event[key])
                   for key in ('ts', 'dur')) or event['dur'] < 0:
                invalid_count += 1
                if len(invalid) < 10:
                    invalid.append(index)
                continue
            compact = _compact(event)
            if cat in existing.API_CATEGORIES:
                apis.append((index, compact))
            elif cat in existing.GPU_CATEGORIES:
                gpu.append((index, compact))
                arg_keys.update(event.get('args', {}).keys())
            else:
                annotations.append(compact)
    clock, matched = existing.clock_alignment(annotations, spans)
    assignment = existing._api_scopes(apis, spans, matched)
    matches, unresolved = existing.correlate_activities(apis, gpu)
    by_span = {row['id']: row for row in spans}
    multiplicity = Counter((row.get('stage'), row.get('layer'), row.get('call')) for row in spans)
    model_checks = {}
    for stage in ('decoder_layer', 'attention', 'o_proj', 'ffn'):
        missing = [(layer, call) for layer in range(36) for call in range(258)
                   if multiplicity[stage, layer, call] != 1]
        model_checks[stage] = dict(expected=36*258, observed=sum(count for (name, _, _), count in multiplicity.items() if name == stage),
                                   missing_or_duplicate=len(missing), examples=missing[:12])
    stage_counts = Counter(row['stage'] for row in spans)
    launches = {index: event for index, event in apis if 'GraphLaunch' in event['name']}
    graph_counts, graph_kernel_counts, graph_names = Counter(), Counter(), defaultdict(set)
    family_intervals, family_sums, family_counts = defaultdict(list), Counter(), Counter()
    attention_intervals, attention_sums, attention_counts = defaultdict(list), Counter(), Counter()
    top_kernels = defaultdict(lambda: [0, 0.])
    for index, event in gpu:
        api = matches.get(index)
        scope = assignment.get(api)
        row = by_span.get(scope, {})
        phase = existing._phase(scope, by_span)
        ancestry = []
        while row:
            ancestry.append(row)
            row = by_span.get(row.get('parent_id'), {})
        layer = next((row.get('layer') for row in ancestry if row.get('layer') is not None), None)
        stage = next((row['stage'] for row in ancestry if row['stage'] in
                      ('fixed_predictor_mlp', 'fixed_window_update', 'o_proj', 'attention', 'ffn')), None)
        name = event['name']
        if event['cat'] != 'kernel':
            family = event['cat']
        elif stage == 'fixed_predictor_mlp':
            family = 'predictor'
        elif stage == 'fixed_window_update':
            family = 'mature_window'
        elif '_fill_current' in name:
            family = 'current_supply'
        elif '_full_append' in name or '_full_commit' in name:
            family = 'full_update'
        elif re.search(r'(?:^|\W)_(?:write|publish)(?:\W|$)', name):
            family = 'sparse_update'
        elif re.search(r'flash|fmha', name, re.I):
            family = 'attention_kernel'
        elif stage == 'attention':
            family = 'attention_module_other'  # QKV/RoPE/etc. are not Attention-consumer savings.
        else:
            family = stage or 'other_model_or_setup'
        key = (phase, str(layer), family, str(event['args'].get('device', 'unknown')))
        family_intervals[key].append((event['ts'], event['ts']+event['dur']))
        family_sums[key] += event['dur']
        family_counts[key] += 1
        if family == 'attention_kernel':
            attention_key = (phase, str(layer), 'combine' if 'combine' in name.lower() else 'main', key[3])
            attention_intervals[attention_key].append((event['ts'], event['ts']+event['dur']))
            attention_sums[attention_key] += event['dur']
            attention_counts[attention_key] += 1
        if event['cat'] == 'kernel':
            top_kernels[name][0] += 1
            top_kernels[name][1] += event['dur']
        if api in launches:
            graph_counts[api] += 1
            if event['cat'] == 'kernel':
                graph_kernel_counts[api] += 1
                graph_names[api].add(name)
    family_rows = [dict(phase=key[0], layer=key[1], family=key[2], device=key[3],
                       count=family_counts[key], duration_sum_us=family_sums[key],
                       activity_union_us=existing.interval_union(intervals))
                   for key, intervals in sorted(family_intervals.items())]
    graph_rows = []
    for api, event in launches.items():
        span = by_span.get(assignment.get(api), {})
        graph_rows.append(dict(api_index=api, layer=span.get('layer'), call=span.get('call'),
            stage=span.get('stage'), activities=graph_counts[api], kernels=graph_kernel_counts[api],
            families=existing._required_graph_families(summary['contract']['path'], graph_names[api])))
    return dict(schema='kvzap-streamed-raw-audit-1', path=str(run), event_count=event_count,
        categories=dict(categories), event_phases=dict(phases), invalid_activity_count=invalid_count,
        invalid_activity_examples=invalid,
        memory_records=memory_count, retained_api_count=len(apis), retained_gpu_count=len(gpu),
        uniquely_correlated_gpu_count=len(matches), unresolved_gpu_count=len(unresolved),
        unresolved_examples=unresolved[:12], gpu_argument_key_counts=dict(arg_keys),
        host_clock=clock, span_count=len(spans), stage_counts=dict(stage_counts),
        all_model_scope_checks=model_checks,
        graph_launch_count=len(launches), graph_activity_multiplicity=dict(Counter(graph_counts.get(api, 0) for api in launches)),
        graph_kernel_multiplicity=dict(Counter(graph_kernel_counts.get(api, 0) for api in launches)),
        graph_launch_stages=dict(Counter(row['stage'] for row in graph_rows)),
        graph_launches_without_activity=[row for row in graph_rows if not row['activities']],
        graph_required_family_missing=[row for row in graph_rows if row['stage'] == 'graph_replay' and not all(row['families'].values())],
        family_activity=family_rows,
        attention_kernel_detail=[dict(phase=key[0], layer=key[1], part=key[2], device=key[3],
            count=attention_counts[key], duration_sum_us=attention_sums[key],
            activity_union_us=existing.interval_union(intervals))
            for key, intervals in sorted(attention_intervals.items())],
        top_kernels=[dict(name=name, count=count, duration_sum_us=duration)
                     for name, (count, duration) in sorted(top_kernels.items(), key=lambda item: item[1][1], reverse=True)[:30]],
        warning_scope='Captured work only; sums/unions do not establish ordinary critical-path costs or complete coverage')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('raw', 'analysis'))
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    result = audit_raw(args.input) if args.kind == 'raw' else summarize_analysis(args.input)
    with args.output.open('x') as output:
        json.dump(result, output, indent=2)
        output.write('\n')
    print(json.dumps(dict(status='OFFLINE_AUDIT_WRITTEN', output=str(args.output))))


if __name__ == '__main__':
    main()
