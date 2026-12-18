#!/usr/bin/env python3
"""Independent native Full / matched Full / selected-layer Sparse model execution.

Only Sparse installs selected-layer DMS hooks. The other layers are native Full.
By default DynamicCache remains in both Graph paths. The explicit backend-owned
candidate releases only selected native histories after Prefill, symmetrically
for Full/Sparse. Other layers and the bounded A+C execution remain unchanged.
Ordinary timing has request-phase fences, not per-layer/per-token fences.
"""
from __future__ import annotations

import argparse
import json
from itertools import zip_longest
import math
import sys
import time
import weakref
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.run_kvzap_live_comparison import LivePair, jit_entries, memory_snapshot
from tools.run_kvzap_software_loop import capture_prefix, load_research, native_modules, select_capture_request
from tools.run_kvzap_incremental_reference import DenseSource
from tools.run_kvzap_streaming_comparison import inspect_reuse_state

SCHEMA = "kvzap-single-path-1"
REVIEWED_ATTENTION_EXCEPTION = 'r27-full-l34-u251-exact-v1'


def load_reviewed_attention_exception(directory, contract):
    """Explicitly authorized one-sample exception, never an increased tolerance."""
    record = json.loads((directory/'attention_failure.json').read_text())
    original = dict(record['contract'])
    assert original.pop('attention_failure_capture') == 'failure_only_v1'
    expected = dict(contract)
    assert expected.pop('reviewed_attention_exception') == REVIEWED_ATTENTION_EXCEPTION
    if (original != expected or record['status'] != 'CAPTURED_FAILURE'
            or (record['layer'], record['call'], record['initial_tokens']) != (34, 251, 4096)
            or record['requested_steps'] != 257 or not record['stats']['finite']
            or not record['stats']['copied_kv_exact']
            or record['stats']['max_abs_error'] != 0.25
            or record['stats']['allowed_max_abs_error'] != 0.109375):
        raise ValueError('not the authorized r27 Attention sample')
    tensors = torch.load(directory/'attention_failure.pt', map_location='cpu', weights_only=True)
    return dict(record=record, tensors=tensors, source=str(directory.resolve()))


def accept_reviewed_attention_exception(pair, error):
    reviewed = pair.reviewed_attention_exception
    if reviewed is None:
        return None
    record, saved = reviewed['record'], reviewed['tensors']
    if ((pair.layer, pair.call, pair.initial_tokens) != (34, 251, 4096)
            or error.stats != record['stats']):
        return None
    context = pair.contexts['full']
    if (context.scale != record['scale'] or context.phase != 'await_post'
            or context.call != 251 or context.state.tokens != 4347):
        return None
    actual = dict(error.tensors, query_slot=context.query_slot, key_slot=context.key_slot,
                  value_slot=context.value_slot, lengths_cuda=context.state.lengths_cuda,
                  position_cuda=context.position_cuda)
    def same_bits(value, wanted):
        return (value.shape == wanted.shape and value.dtype == wanted.dtype
                and torch.equal(value.detach().cpu().contiguous().reshape(-1).view(torch.uint8),
                                wanted.contiguous().reshape(-1).view(torch.uint8)))
    # Compare every failed operand/reference/output, plus live slots and valid pool.
    # These copies occur only after the original gate rejects, never in no-oracle check.
    for name, value in actual.items():
        wanted = saved[name]
        if not same_bits(value, wanted):
            return None
    for name, value in [('pool_keys',context.state.keys), ('pool_values',context.state.values)]:
        if not same_bits(value[:,:4347], saved[name][:,:4347]):
            return None
    return dict(id=REVIEWED_ATTENTION_EXCEPTION, original_gate_pass=False,
                exact_saved_sample=True, source=reviewed['source'])


def reviewed_attention_receipt(check, layer):
    marker = check.get('reviewed_exception', {})
    return (layer == 34 and check.get('call') == 251 and check.get('path') == 'full'
            and check.get('finite') is True and check.get('copied_kv_exact') is True
            and check.get('lengths') == [4347]*8
            and check.get('max_abs_error') == 0.25
            and check.get('pytorch_max_abs_error') == 0.0546875
            and check.get('allowed_max_abs_error') == 0.109375
            and marker.get('id') == REVIEWED_ATTENTION_EXCEPTION
            and marker.get('original_gate_pass') is False
            and marker.get('exact_saved_sample') is True and bool(marker.get('source')))


def close_adapters(adapters):
    """Consume successfully closed adapters so finally only drains those left."""
    for layer, adapter in list(adapters.items()):
        adapter.close()
        del adapters[layer]


def close_score_frontends(frontends):
    """Drain optional score branches once, including an exceptional request."""
    for layer, frontend in list(frontends.items()):
        frontend.close()
        del frontends[layer]


def compare_terminal(actual, expected, label):
    """Selection equivalence uses exact tensors, not the Attention tolerance."""
    if actual.keys() != expected.keys():
        raise AssertionError(f'{label} terminal fields differ')
    for name, value in actual.items():
        if isinstance(value, dict):
            if value.keys() != expected[name].keys() or any(
                    not torch.equal(t, expected[name][key]) for key, t in value.items()):
                raise AssertionError(f'{label} terminal state differs at {name}')
        elif not torch.equal(value, expected[name]):
            raise AssertionError(f'{label} terminal {name} differs')


def compare_terminal_numeric(actual, expected, *, floating_only=False):
    """Describe finite cross-run differences; never excuse malformed state.

    Different Sparse selections may change packed KV extents. Their validity
    must be checked against each request's actual positions before this call.
    """
    differences = []

    def compare(left, right, field='', selection_changed=False):
        if isinstance(left, dict) and isinstance(right, dict):
            if left.keys() != right.keys():
                raise AssertionError(f'terminal fields differ at {field}')
            if 'selected' in left:
                selection_changed = not torch.equal(left['selected'], right['selected'])
            for key in left:
                compare(left[key], right[key], f'{field}/{key}', selection_changed)
            return
        if not isinstance(left, torch.Tensor) or not isinstance(right, torch.Tensor) or left.dtype != right.dtype:
            raise AssertionError(f'terminal type differs at {field}')
        if not bool(torch.isfinite(left).all()) or not bool(torch.isfinite(right).all()):
            raise AssertionError(f'nonfinite terminal at {field}')
        if left.shape != right.shape:
            if not (selection_changed and field.rsplit('/', 1)[-1] in {'keys', 'values'}
                    and left.ndim == right.ndim == 3 and left.shape[1:] == right.shape[1:]):
                raise AssertionError(f'terminal shape differs at {field}')
            differences.append(dict(field=field, actual_shape=list(left.shape), reference_shape=list(right.shape),
                                    reason='different_selected_records'))
        elif not torch.equal(left, right):
            if floating_only and not left.is_floating_point():
                raise AssertionError(f'non-floating terminal state differs at {field}')
            differences.append(dict(field=field, differing_elements=int((left != right).sum()),
                                    elements=left.numel(), max_abs=float((left.double()-right.double()).abs().max())))

    compare(actual, expected)
    return differences


def record_attention_difference(pair, error, directory, differences, *, capture_context=None):
    """All error metrics, and the first actual failed operand set per layer."""
    if not error.stats['finite'] or not error.stats['copied_kv_exact']:
        raise error
    folder = directory / 'numerical_attention'
    folder.mkdir(exist_ok=True)
    artifact = folder / f'layer_{pair.layer}_first.pt'
    if not artifact.exists():
        tensors = dict(error.tensors)
        details = {}
        if capture_context is not None:
            context = pair.contexts['full']
            tensors.update(query_slot=context.query_slot, key_slot=context.key_slot,
                value_slot=context.value_slot, lengths_cuda=context.state.lengths_cuda,
                position_cuda=context.position_cuda)
            details = dict(context=capture_context, initial_tokens=pair.initial_tokens,
                scale=context.scale, backend=dict(phase=context.phase, call=context.call,
                    post_version=context.post_version, tokens=context.state.tokens,
                    capacity=context.state.capacity, producer_call=pair.producer.current_call),
                tensor_layouts={k: dict(shape=list(v.shape), stride=list(v.stride()),
                    dtype=str(v.dtype), storage_offset=v.storage_offset()) for k, v in tensors.items()})
        torch.save(dict(layer=pair.layer, call=pair.call, stats=error.stats, **details,
                        tensors={k: v.detach().to(device='cpu', copy=True) for k, v in tensors.items()}), artifact)
    row = dict(kind='attention', layer=pair.layer, call=pair.call, stats=error.stats,
               artifact=str(artifact.relative_to(directory)),
               artifact_scope='First failed operand set per layer; all occurrences retain metrics.')
    with (directory / 'numerical_differences.jsonl').open('a') as stream:
        stream.write(json.dumps(row)+'\n')
    differences.append(row)


def first_token_difference(actual, reference):
    """Locate a generated-token mismatch, including unequal sequence lengths."""
    if reference is None:
        return None
    for batch, (left, right) in enumerate(zip_longest(actual, reference, fillvalue=()), 1):
        for index, (got, wanted) in enumerate(zip_longest(left, right), 1):
            if got != wanted:
                return dict(batch_1based=batch, token_1based=index, actual=got, reference=wanted)
    return None


def save_attention_failure(pair, error):
    """Failure-only snapshot, before another call can overwrite Graph storage.

    Preserve the original exception even if capture fails. No replay, new
    reference computation or model continuation occurs here.
    """
    record = dict(schema='kvzap-attention-failure-1', status='CAPTURE_STARTED',
                  layer=pair.layer, call=pair.call, initial_tokens=pair.initial_tokens,
                  scale=pair.contexts['full'].scale, stats=error.stats)
    directory = None
    try:
        directory, details = pair.failure_context()
        directory = Path(directory)
        record.update(details)
        context = pair.contexts['full']
        record['backend'] = dict(phase=context.phase, call=context.call,
            post_version=context.post_version, tokens=context.state.tokens,
            capacity=context.state.capacity, producer_call=pair.producer.current_call)
        tensors = dict(error.tensors, query_slot=context.query_slot, key_slot=context.key_slot,
                       value_slot=context.value_slot, pool_keys=context.state.keys,
                       pool_values=context.state.values, lengths_cuda=context.state.lengths_cuda,
                       position_cuda=context.position_cuda)
        record['tensor_layouts'] = {name: dict(shape=list(t.shape), stride=list(t.stride()),
            dtype=str(t.dtype), storage_offset=t.storage_offset()) for name,t in tensors.items()}
        (directory/'attention_failure.json').write_text(json.dumps(record, indent=2)+'\n')
        # clone also makes CPU-test inputs independent of subsequent mutation.
        snapshot = {name: t.detach().cpu().clone() for name,t in tensors.items()}
        torch.save(snapshot, directory/'attention_failure.pt')
        record.update(status='CAPTURED_FAILURE', tensor_artifact='attention_failure.pt',
            scope='Original failed gate inputs and outputs, copied only after rejection. '
                  'No threshold change, fallback, or further model step.')
        (directory/'attention_failure.json').write_text(json.dumps(record, indent=2)+'\n')
    except Exception as capture_error:
        note = f'Attention failure capture also failed: {type(capture_error).__name__}: {capture_error}'
        if hasattr(error, 'add_note'):
            error.add_note(note)
        if directory is not None:
            record.update(status='CAPTURE_FAILED', capture_error=note)
            try:
                (directory/'attention_failure.json').write_text(json.dumps(record, indent=2)+'\n')
            except Exception:
                pass


def capture_failure_terminal(*, path, layers, pairs, frontends, output, final_logits):
    """Untimed actual state, independent of a reference's selected-record mask."""
    terminal = {'logits': final_logits.detach().cpu()}
    for layer in layers:
        if path == 'native':
            cache = output.past_key_values.layers[layer]
            terminal[str(layer)] = dict(keys=cache.keys.detach().cpu(), values=cache.values.detach().cpu(),
                                       positions=torch.arange(cache.keys.shape[2]))
            continue
        pair = pairs[layer]
        context = pair.contexts[path]
        state = context.state
        keys, values = (value.detach().cpu() for value in state.materialize())
        row = dict(keys=keys, values=values, attention=context.graph_output.detach().cpu())
        if path == 'sparse':
            positions = tuple(pos.detach().cpu() for pos in state.positions)
            lengths = tuple(len(pos) for pos in positions)
            selected = torch.zeros((state.heads, state.total_tokens), dtype=torch.bool)
            canonical = [[], []]
            offset = 0
            for head, (pos, length) in enumerate(zip(positions, lengths)):
                selected[head, pos] = True
                permutation = torch.argsort(pos)
                for rows, physical in zip(canonical, (keys, values)):
                    rows.append(physical[offset:offset+length].index_select(0, permutation))
                offset += length
            row.update(keys=torch.cat(canonical[0]), values=torch.cat(canonical[1]),
                       selected=selected, physical_positions=positions,
                       lengths=torch.tensor(lengths, dtype=torch.int64))
        else:
            row['positions'] = tuple(torch.arange(state.tokens) for _ in range(state.heads))
        if layer in frontends:
            frontend = frontends[layer]
            row.update(score_ring=frontend.window.detach().cpu(),
                       mature_score=frontend.mature_score.detach().cpu())
            if hasattr(frontend, 'drop'):
                row['pending_drop'] = frontend.drop.detach().cpu()
        terminal[str(layer)] = row
    return terminal


def record_validation_failure(directory, *, kind, error, token_ids, reference_tokens,
                              reference_path, context, terminal_factory, reference_terminal=None, compared_terminal=None):
    """Save diagnostics only on a failed exact gate; never turn it into PASS.

    The caller re-raises the original assertion. An artifact error is attached
    to that exception as a note, so capture cannot hide the original failure.
    """
    directory = Path(directory)
    reference_path = Path(reference_path) if reference_path is not None else None
    first = first_token_difference(token_ids, reference_tokens)
    record = dict(schema='kvzap-single-path-failure-1', status='FAIL', kind=kind,
        error=dict(type=type(error).__name__, message=str(error)),
        actual_token_ids=token_ids, reference_token_ids=reference_tokens,
        first_difference=first,
        first_differing_token_1based=None if first is None else first['token_1based'],
        reference_summary=None if reference_path is None else str(reference_path),
        reference_terminal=None if reference_path is None else str(reference_path.parent/'terminal.pt'),
        **context,
        scope='Failure diagnostics after the request and terminal drain. No failed request is accepted. '
              'KV is sorted by actual positions; physical positions are preserved separately. '
              'The final post is recorded without inventing another Attention consumer.')
    try:
        # Write the tokens/reports before taking potentially more expensive state copies.
        (directory/'failure.json').write_text(json.dumps(record, indent=2)+'\n')
        actual = terminal_factory()
        if reference_terminal is None and reference_path is not None:
            reference_terminal = torch.load(reference_path.parent/'terminal.pt',
                                            map_location='cpu', weights_only=True)
        torch.save(dict(actual=actual, reference=reference_terminal, compared_actual=compared_terminal),
                   directory/'failure_terminal.pt')
        record['terminal_artifact'] = 'failure_terminal.pt'
        mismatches = []

        def compare(left, right, prefix=''):
            if isinstance(left, dict) and isinstance(right, dict):
                for key in sorted(left.keys() & right.keys()):
                    compare(left[key], right[key], prefix+'/'+str(key))
            elif isinstance(left, torch.Tensor) and isinstance(right, torch.Tensor):
                if left.dtype != right.dtype or left.shape != right.shape or not torch.equal(left, right):
                    mismatches.append(dict(field=prefix, actual_shape=list(left.shape),
                        reference_shape=list(right.shape), actual_dtype=str(left.dtype),
                        reference_dtype=str(right.dtype)))
        if reference_terminal is not None:
            compare(actual if compared_terminal is None else compared_terminal, reference_terminal)
        record['common_tensor_mismatches'] = mismatches
        (directory/'failure.json').write_text(json.dumps(record, indent=2)+'\n')
    except Exception as capture_error:
        note = f'Failure artifact capture also failed: {type(capture_error).__name__}: {capture_error}'
        if hasattr(error, 'add_note'):
            error.add_note(note)
        record['snapshot_error'] = note
        try:
            (directory/'failure.json').write_text(json.dumps(record, indent=2)+'\n')
        except Exception:
            pass  # The original exception retains the artifact failure note.


class AsyncDiagnostics:
    """Selected-call nested spans, resolved only after the request drains."""
    details = True

    def __init__(self, calls):
        self.calls, self.stack, self.rows = set(calls), [], []

    def ready(self, *args):
        pass  # No diagnostic fence; model/producer ownership still checks ordering.

    def begin(self, layer, call, path, stage):
        if call not in self.calls:
            self.stack.append(None)
            return
        events = [torch.cuda.Event(enable_timing=True) for _ in range(2)]
        events[0].record()
        self.stack.append(dict(layer=layer, call=call, path=path, stage=stage,
                               depth=len(self.stack), events=events, start=time.perf_counter_ns()))

    def end(self):
        row = self.stack.pop()
        if row is not None:
            row['host_us'] = (time.perf_counter_ns() - row.pop('start')) / 1000
            row['events'][1].record()
            self.rows.append(row)

    def call(self, layer, call, path, stage, function):
        self.begin(layer, call, path, stage)
        try:
            return function()
        finally:
            self.end()

    def detail(self, label, function):
        row = self.stack[-1] if self.stack else None
        return (function() if row is None else
                self.call(row['layer'], row['call'], row['path'], label, function))

    def finish(self):
        if self.stack:
            raise AssertionError('unclosed diagnostic span')
        for row in self.rows:
            a, b = row.pop('events')
            row['event_us'] = a.elapsed_time(b) * 1000
        return self.rows


class OuterDiagnostics:
    """Symmetric Host-only selection spans and one continuous Decode interval.

    Boundary events are materialized before the request and reuse the existing
    request/phase drain. There are no CUDA events inside the selection hook.
    """

    def __init__(self, layers, steps, owner, *, host=True):
        self.steps, self.owner = steps, owner
        self.host = host
        self.frontend_host_ns = {str(layer): [None] * (steps + 1) for layer in layers} if host else {}
        self.events = [torch.cuda.Event(enable_timing=True) for _ in range(2)]
        for event in self.events:
            event.record(owner)  # Materialize lazily-created events before timing.
        self.started = self.ended = False

    def wrap_frontend(self, layer, pair, hook):
        if not self.host:
            return hook
        samples = self.frontend_host_ns[str(layer)]

        def measured(module, inputs, kwargs, output):
            call = pair.call
            start = time.perf_counter_ns()
            result = hook(module, inputs, kwargs, output)
            elapsed = time.perf_counter_ns() - start
            samples[call] = elapsed
            return result

        return measured

    def begin_decode_span(self):
        self.events[0].record(self.owner)
        self.started = True

    def end_decode_span(self):
        self.events[1].record(self.owner)
        self.ended = True

    def finish(self):
        if not self.started or not self.ended or any(
                value is None for values in self.frontend_host_ns.values() for value in values):
            raise AssertionError('incomplete outer diagnostic observation')
        return dict(mode=('outer_host_and_continuous_decode_v1' if self.host else 'decode_boundary_only_v1'),
            frontend_host_us={layer: [value / 1000 for value in values]
                              for layer, values in self.frontend_host_ns.items()},
            decode_span=dict(first_call=2, last_call=self.steps, forwards=self.steps - 1,
                             event_us=self.events[0].elapsed_time(self.events[1]) * 1000),
            frontend_cuda_events=0, frontend_clock_reads_per_call=2 if self.host else 0,
            decode_boundary_event_objects=2, decode_boundary_records=2,
            event_materialization_records_before_request=2, added_gpu_synchronizations=0,
            scope='Host spans cover the original whole selection hook, not pure GPU work. '
                  'The continuous Decode event span includes GPU work and supply gaps; it is not '
                  'uninstrumented steady wall latency. Ordinary request totals remain authoritative.')


def instrument_fixed_frontend(frontend, recorder):
    """Profile the same fixed hook without inserting callbacks into bench.

    The fixed frontend is first constructed with the ordinary, uninstrumented
    binding. Only profile attaches wrappers afterwards; the original hook still
    performs every check, score, update and publication in its original order.
    Publication is inline in that hook. The tail span starts after the fused
    window call and includes cursor advancement and Host publication, plus the
    wrapper return; it must not be described as pure commit or GPU compute.
    """
    pair = frontend.pair
    if pair.recorder is not None:
        raise ValueError('fixed diagnostic wrappers must be installed once')
    pair.recorder = recorder

    def wrap(stage, function):
        def measured(*args, **kwargs):
            return recorder.call(pair.layer, pair.call, 'selector', stage,
                                 lambda: function(*args, **kwargs))
        return measured

    frontend.predictor = wrap('fixed_predictor_mlp', frontend.predictor)
    frontend._check_decode = wrap('fixed_state_check', frontend._check_decode)
    update_window, forward_hook = frontend.update_window, frontend.forward_hook
    publish_open = False

    def measured_window(*args, **kwargs):
        nonlocal publish_open
        result = recorder.call(pair.layer, pair.call, 'selector', 'fixed_window_update',
                               lambda: update_window(*args, **kwargs))
        recorder.begin(pair.layer, pair.call, 'selector', 'fixed_publish_tail')
        publish_open = True
        return result

    def measured_hook(*args, **kwargs):
        nonlocal publish_open
        recorder.begin(pair.layer, pair.call, 'selector', 'fixed_frontend_total')
        try:
            return forward_hook(*args, **kwargs)
        finally:
            if publish_open:
                recorder.end()
                publish_open = False
            recorder.end()

    frontend.update_window = measured_window
    return measured_hook


class SingleSparse(LivePair):
    def __init__(self, layer, tokens, capacity, validate, recorder):
        super().__init__(layer=layer, initial_tokens=tokens, capacity=capacity, round_index=0,
                         validate=validate, fused_supply=True, execution_paths=('sparse',),
                         sparse_takeover=validate)
        self.recorder = recorder
        self.visible_selected = None

    def before_attention(self, *args, **kwargs):
        output = super().before_attention(*args, **kwargs)
        if self.validate:
            self.visible_selected = self.adapter.current.selected.clone()
        return output

    def post(self, event, masked_indices=None):
        function = lambda: super(SingleSparse, self).post(event, masked_indices)
        if self.recorder is None:
            function()
        else:
            self.recorder.call(self.layer, self.call, 'sparse', 'post_and_commit', function)

    def final_tensors(self, expected=None):
        selected = self.visible_selected if self.validate else expected['selected']
        if not self.validate and getattr(self, 'on_numerical_error', None) is not None:
            state = self.contexts['sparse'].state
            selected = torch.zeros((state.heads, state.total_tokens), dtype=torch.bool)
            for head, positions in enumerate(state.positions):
                selected[head, positions.cpu()] = True
        kv, _, _ = inspect_reuse_state(self.contexts['sparse'].state, selected)
        return dict(selected=selected.cpu(), keys=kv[0].cpu(), values=kv[1].cpu(),
                    attention=self.contexts['sparse'].graph_output.cpu())


class SingleFull:
    def __init__(self, layer, tokens, capacity, validate, recorder, *, native=False):
        self.layer, self.initial_tokens, self.capacity = layer, tokens, capacity
        self.validate, self.recorder, self.native = validate, recorder, native
        self.paths = () if native else ('full',)
        self.call, self.producer, self.initial, self.raw = -1, None, None, None
        self.contexts, self.checks, self.initial_checks = {}, [], []
        self.attention = load_research('sparse_kv_attention') if validate else None
        self.failure_context = None
        self.reviewed_attention_exception = None

    def service(self, stage, function):
        return (function() if self.recorder is None else
                self.recorder.call(self.layer, self.call, 'full', stage, function))

    def before_attention(self, query, key, value, scale, *, cache_positions=None):
        self.call += 1
        logical_tokens = self.initial_tokens + self.call
        current_only = self.call > 0 and getattr(self, 'current_only', False)
        if key.shape[2] != (1 if current_only else logical_tokens):
            raise ValueError('Full source extent differs from current position')
        if self.validate:
            expected = list(range(self.initial_tokens)) if self.call == 0 else [logical_tokens - 1]
            if cache_positions.reshape(-1).cpu().tolist() != expected:
                raise AssertionError('Full original positions changed')
            self.raw = ((key.clone(), value.clone()) if self.call == 0 else
                        tuple(torch.cat((old, new[:, :, -1:]), dim=2)
                              for old, new in zip(self.raw, (key, value))))
            if not current_only and not all(torch.equal(a, b) for a, b in zip(self.raw, (key, value))):
                raise AssertionError('native Full backing was mutated')
        if self.call == 0:
            self.initial = key, value, query.shape[1], scale
            return None
        if self.native:
            return None
        output = self.service('step', lambda: self.contexts['full'].execute_fixed(
            self.call, measure=None if self.recorder is None else self.recorder.detail))
        if self.validate:
            self.validate_output(query, scale, output)
            c = self.contexts['full']
            if not all(torch.equal(a, b) for a, b in zip(
                    (c.query_slot, c.key_slot, c.value_slot), (query, key[:, :, -1:], value[:, :, -1:]))):
                raise AssertionError('Full current slots changed data')
        return output

    def validate_output(self, query, scale, output):
        selected = torch.ones(self.raw[0].shape[1:3], dtype=torch.bool)
        kv = (tuple(x[0].reshape(-1, x.shape[-1]).unsqueeze(1) for x in self.raw) if self.native
              else self.contexts['full'].state.materialize())
        try:
            stats = self.attention.validate_attention(query, *self.raw, selected, *kv,
                        (self.initial_tokens + self.call,) * 8, scale, actual_output=output,
                        **({'on_numerical_error': self.on_numerical_error}
                           if getattr(self, 'on_numerical_error', None) is not None else {}))
        except self.attention.AttentionValidationError as error:
            if self.failure_context is not None:
                save_attention_failure(self, error)
            receipt = accept_reviewed_attention_exception(self, error)
            if receipt is None or getattr(error, '__notes__', None):
                raise
            stats = dict(error.stats, reviewed_exception=receipt)
        self.checks.append(dict(call=self.call, path='full', **stats))

    def post(self):
        if self.native:
            self.initial = None
            return
        if self.call == 0:
            def initialize():
                key, value, heads, scale = self.initial
                detail = None if self.recorder is None else self.recorder.detail
                state = DenseSource(key, value, self.capacity, measure=detail)
                context = load_research('sparse_kv_live').LiveFullKVExecution(
                    state, mode='full_stream_graph', q_heads=heads, scale=scale,
                    capacity_budget=self.capacity, fused_supply=True)
                context.bind_producer(self.producer)
                return context
            self.contexts['full'] = self.service('initialize', initialize)
            if self.validate:
                for actual, raw in zip(self.contexts['full'].state.materialize(), self.raw):
                    if not torch.equal(actual, raw[0].reshape(-1, raw.shape[-1]).unsqueeze(1)):
                        raise AssertionError('initial Full copy changed records')
                self.initial_checks.append(dict(exact_kv=True))
            self.initial = None
        else:
            def commit():
                self.contexts['full'].publish_post(self.call)
                self.producer.commit_post(self.call)
            self.service('post_and_commit', commit)

    def finish(self):
        if self.native:
            return dict(layer=self.layer, completed_calls=self.call, checks=self.checks)
        c = self.contexts['full']
        self.service('finish', c.finish)
        return dict(layer=self.layer, completed_calls=self.call, checks=self.checks,
                    initial_checks=self.initial_checks, terminal={'full': dict(
                        phase=c.phase, call=c.call, post_version=c.post_version,
                        accounting=c.refresh_accounting(), state=c.state.accounting(),
                        graph_setup_host_us=c.build_timing_us)})

    def final_tensors(self, expected=None):
        kv = self.contexts['full'].state.materialize()
        return dict(keys=kv[0].cpu(), values=kv[1].cpu(), attention=self.contexts['full'].graph_output.cpu())


def check_fixed_graph_report(report, steps):
    """The serial Graph control must not silently become an auxiliary branch."""
    expected = dict(score_execution='post_graph', decode_posts=steps, fused_maturity_launches=steps,
        hidden_input_bytes=8192, hidden_input_copies=steps, frontend_graph_replays=steps,
        frontend_graph_builds=1, frontend_graph_warmups=3, frontend_graph_setup_in_request=True,
        runtime_same_stream=True, functional_event_records=0, functional_stream_waits=0)
    setup = report.get('frontend_graph_setup_wall_us')
    if (any(report.get(key) != value for key, value in expected.items())
            or any(key in report for key in ('score_joins', 'consumer_joins', 'shared_score_stream'))
            or not isinstance(setup, (int, float)) or not math.isfinite(setup) or setup < 0):
        raise ValueError('incomplete same-stream MLP Graph execution or setup accounting')


def check_gate(summary, contract, steps, *, fixed_localization=False, allow_reviewed_exception=False,
               full_localization=False, allow_numerical_differences=False):
    recorded = summary.get('numerical_policy') == 'record'
    if recorded and not allow_numerical_differences:
        raise ValueError('recorded numerical differences require explicit functional-only acceptance')
    differences = summary.get('numerical_differences', [])
    if differences and not recorded:
        raise ValueError('numerical differences without explicit policy')
    if recorded and summary.get('numerical_validation') != dict(
            status='COMPLETED_WITH_NUMERICAL_DIFFERENCES' if differences else 'PASS',
            original_gate_pass=not bool(differences), difference_count=len(differences)):
        raise ValueError('missing numerical difference accounting')
    if summary.get('full_localization') != ('kvzap-full-repro-1' if full_localization else None):
        raise ValueError('Full localization is diagnostic evidence, not an ordinary validation proof')
    reviewed = contract.get('reviewed_attention_exception')
    if reviewed and (not allow_reviewed_exception or reviewed != REVIEWED_ATTENTION_EXCEPTION
            or contract['path'] != 'full' or contract['layers'] != list(range(36))
            or contract['context_tokens'] != 4096 or steps != 257):
        raise ValueError('reviewed numerical exception requires explicit functional-only acceptance')
    exceptions = [(result['layer'], row) for result in summary['results'] for row in result['checks']
                  if 'reviewed_exception' in row]
    if exceptions and (not reviewed or len(exceptions) != 1
                       or not reviewed_attention_receipt(exceptions[0][1], exceptions[0][0])):
        raise ValueError('unknown or duplicate numerical exception')
    wanted_status = 'PASS_WITH_REVIEWED_EXCEPTION' if exceptions else 'PASS'
    if recorded and differences:
        wanted_status = 'COMPLETED_WITH_NUMERICAL_DIFFERENCES'
    if exceptions and summary.get('numerical_validation') != dict(
            status=wanted_status, original_gate_pass=False, reviewed_exception_count=1):
        raise ValueError('missing original failed-gate accounting')
    if summary.get('fixed_localization') != ('kvzap-fixed-localization-1' if fixed_localization else None):
        raise ValueError('fixed localization is diagnostic evidence, not an ordinary validation proof')
    if (summary['schema'] != SCHEMA or summary['contract'] != contract or summary['status'] != wanted_status
            or summary['action'] != 'validate' or summary['steps'] != steps):
        raise ValueError('requires the matching single-path validation, not an old shadow proof')
    if contract.get('output_views') == 'cached_alias_v1' and summary.get('selection_reference', {}).get('status') != 'PASS':
        raise ValueError('cached output views require exact original-path reference validation')
    if len(summary['results']) != len(contract['layers']):
        raise ValueError('missing selected-layer validation')
    if len(summary['generation_checks']) != steps+1 or not all(summary['generation_checks']):
        raise ValueError('missing finite generation checks')
    for result in summary['results']:
        if (result['completed_calls'] != steps or len(result['checks']) != steps
                or any(not r['finite'] or not r['copied_kv_exact'] or
                       (r['max_abs_error'] > r['allowed_max_abs_error'] and not (
                           reviewed and reviewed_attention_receipt(r, result['layer'])) and not (
                           recorded and r.get('numerical_warning') is True and any(
                               d.get('kind') == 'attention' and d.get('layer') == result['layer']
                               and d.get('call') == r['call'] and d.get('stats') == {
                                   k: v for k, v in r.items() if k not in {'path', 'call', 'numerical_warning'}}
                               for d in differences))) for r in result['checks'])):
            raise ValueError('incomplete single-path numerical gate')
    if contract['path'] != 'native':
        if len(summary['adapters']) != len(contract['layers']):
            raise ValueError('missing single-path adapters')
        for adapter in summary['adapters']:
            if contract.get('output_views') == 'cached_alias_v1' and (
                    adapter.get('cached_output_views') is not True or adapter.get('output_view_bindings') != 1
                    or not isinstance(adapter.get('view_binding_host_us'), (int, float))
                    or not math.isfinite(adapter['view_binding_host_us']) or adapter['view_binding_host_us'] < 0):
                raise ValueError('missing cached output view binding or setup accounting')
            if any(adapter[k] != steps for k in ('qkv_exact', 'projection_exact', 'backend_calls')) or (
                    adapter['native_decode'] != 0 or adapter['native_prefill'] != 1 or adapter['readers'] != 1):
                raise ValueError('single-path output/production/reader gate failed')
        for result in summary['results']:
            terminal = result['terminal'][contract['path']]
            if (terminal['phase'] != 'closed' or terminal['call'] != steps or terminal['post_version'] != 2*steps+1
                    or terminal['accounting']['registered_future_input_views'] != 0
                    or terminal['accounting']['decision_tape_bytes'] != (
                        contract['capacity'] * 8 if contract.get('predictor_diagnostic', {}).get('variant') == 'P4_graph' else 0)):
                raise ValueError('single-path lifecycle gate failed')
    if contract['path'] == 'sparse':
        diagnostic = contract.get('predictor_diagnostic', {})
        # P2 deliberately has no Decode MLP. Its real Prefill score still gets
        # the original exact check; injected Decode scores/states have a
        # separate strict, complete tape gate below, not a fabricated MLP count.
        expected_score_checks = 1 if diagnostic.get('variant') in {'P2', 'P3', 'P4', 'P4_graph'} else steps+1
        skip_mature = diagnostic.get('variant') in {'P4', 'P4_graph'}
        expected_window_checks = 1 if skip_mature else steps+1
        if len(summary['frontends']) != len(contract['layers']) or any(
                r['score_exact_checks'] != expected_score_checks or r['window_exact_checks'] != expected_window_checks
                for r in summary['frontends']):
            raise ValueError('same-hidden original score/window gate failed')
        if contract.get('selection_dispatch') == 'fixed_single_fused_w128_v1' and any(
                r.get('selection_dispatch') != contract['selection_dispatch']
                or r.get('decode_posts') != steps or r.get('fused_maturity_launches') != (0 if skip_mature else steps)
                for r in summary['frontends']):
            raise ValueError('incomplete fixed selection execution')
        if contract.get('score_execution') == 'post_graph':
            if summary.get('selection_reference', {}).get('status') != 'PASS':
                raise ValueError('same-stream Graph lacks exact frozen selection validation')
            for report in summary['frontends']:
                check_fixed_graph_report(report, steps)
        elif 'score_execution' in contract:
            if (contract['score_execution'] not in {'pre_serial', 'pre_aux', 'post_aux_join', 'post_aux_deferred', 'post_aux_after_ffn', 'post_aux_graph', 'post_aux_after_ffn_graph'} or any(
                    r.get('score_execution') != contract['score_execution']
                    or r.get('score_launches') != steps or r.get('score_joins') != steps
                    or r.get('pending_score') is not False for r in summary['frontends'])
                    or summary.get('selection_reference', {}).get('status') != 'PASS'):
                raise ValueError('score branch lacks exact frozen selection or complete handoff validation')
            if contract['score_execution'].startswith('post_aux_'):
                deferred = contract['score_execution'] != 'post_aux_join'
                if any(r.get('hidden_input_copies') != steps or r.get('hidden_input_bytes') != 8192
                       or r.get('score_branch_closed') is not True
                       or r.get('score_branch_drained') is not True
                       or r.get('shared_score_stream') is not True
                       or r.get('post_joins') != (0 if deferred else steps)
                       or r.get('consumer_joins') != (steps - 1 if deferred else 0)
                       or r.get('terminal_joins') != (1 if deferred else 0)
                       or r.get('last_consumer_call') != steps or r.get('joined_call') != steps
                       or r.get('functional_event_records') != 2 * steps
                       or r.get('functional_stream_waits') != 2 * steps
                       or r.get('validation_ready_waits') != steps
                       for r in summary['frontends']):
                    raise ValueError('post auxiliary branch lacks bounded input or complete consumer/terminal joins')
                mode = contract['score_execution']
                if mode in {'post_aux_after_ffn', 'post_aux_graph', 'post_aux_after_ffn_graph'}:
                    after_ffn, graph = 'after_ffn' in mode, mode.endswith('_graph')
                    if any(r.get('prepared_call') is not None or r.get('post_prepare_calls') != steps
                           or r.get('decoder_submit_calls') != (steps if after_ffn else 0)
                           or r.get('deferred_submit_calls') != (steps if after_ffn else 0)
                           or r.get('frontend_graph_replays') != (steps if graph else 0)
                           or r.get('frontend_graph_builds') != int(graph)
                           or r.get('frontend_graph_warmups') != (3 if graph else 0)
                           or r.get('frontend_graph_setup_in_request') is not True
                           or not math.isfinite(r.get('frontend_graph_setup_wall_us', float('nan')))
                           or r['frontend_graph_setup_wall_us'] < 0
                           or (not graph and r['frontend_graph_setup_wall_us'] != 0)
                           for r in summary['frontends']):
                        raise ValueError('incomplete Host submission candidate execution or Graph preparation')
    elif summary['frontends'] or summary['selector_posts']:
        raise ValueError('Full must not run a sparse selection frontend')
    if 'predictor_diagnostic' in contract:
        load_research('sparse_kv_predictor_ablation').validate_report(summary, contract, steps)


def validate_launch_observation_args(args):
    """Keep launch observation separate from ordinary and existing profilers."""
    mode = getattr(args, 'launch_observation', 'none')
    window = tuple(getattr(args, 'launch_window', (124, 132)))
    if mode not in {'none', 'nvtx', 'nsys', 'ready_query', 'event_order', 'host_m0', 'host_m1'}:
        raise ValueError('unknown launch observation mode')
    if mode != 'none':
        if (len(window) != 2 or not all(isinstance(x, int) for x in window)
                or not 0 < window[0] <= window[1] <= args.steps):
            raise ValueError('launch window must fit the Decode steps')
        if (args.action not in {'check', 'bench'} or args.path not in {'full', 'sparse'}
                or args.selected_cache != 'backend'
                or (args.path == 'sparse' and args.selection_dispatch != 'fixed')
                or getattr(args, 'score_execution', 'post') not in {'post', 'post_graph', 'post_aux_join', 'post_aux_deferred', 'post_aux_after_ffn', 'post_aux_graph', 'post_aux_after_ffn_graph'}
                or any(getattr(args, name, False) for name in
                       ('request_trace', 'outer_diagnostics', 'boundary_diagnostics', 'score_diagnostics'))):
            raise ValueError('launch observation requires separate check/bench Full or fixed Sparse/backend')
        if mode in {'ready_query', 'event_order'} and (
                args.path != 'sparse' or getattr(args, 'score_execution', 'post') not in
                {'post_aux_join', 'post_aux_deferred'}):
            raise ValueError('completion probe requires a post auxiliary Sparse branch')
        if mode in {'host_m0', 'host_m1'} and (window != (128, 131) or args.path != 'sparse'
                or args.score_execution not in {'post_graph', 'post_aux_graph', 'post_aux_after_ffn_graph'}):
            raise ValueError('Host study requires three Graph paths and window 128-131')
    return mode, window


def model_bindings(model):
    """Request-external identities only; never retain a request Tensor or hook."""
    return {name: dict(
        instance_forward=id(module.__dict__['forward']) if 'forward' in module.__dict__ else None,
        hooks={key: tuple((k, id(v)) for k, v in getattr(module, key, {}).items())
               for key in ('_forward_hooks', '_forward_pre_hooks', '_forward_hooks_with_kwargs',
                           '_forward_pre_hooks_with_kwargs', '_forward_hooks_always_called')},
        mask=id(module.masked_key_indices) if getattr(module, 'masked_key_indices', None) is not None else None)
        for name, module in model.named_modules()}


def request_weakrefs(pairs, frontends, press, cache):
    """The resident driver checks these after run returns and collects cycles."""
    refs = []
    def track(name, value):
        if value is not None:
            refs.append((name, weakref.ref(value)))
    track('cache', cache)
    track('press', press)
    if press is not None:
        track('predictor', press.press.kvzap_model)
    for layer, pair in pairs.items():
        track(f'{layer}/pair', pair)
        track(f'{layer}/producer', pair.producer)
        for path, context in pair.contexts.items():
            for name, value in (('context', context), ('state', context.state), ('graph', context.graph),
                                ('keys', context.state.keys), ('values', context.state.values)):
                track(f'{layer}/{path}/{name}', value)
    for layer, frontend in frontends.items():
        track(f'{layer}/frontend', frontend)
        track(f'{layer}/window', frontend.window)
        for name in ('hidden_input', 'predictor_graph', 'graph_scores'):
            track(f'{layer}/{name}', getattr(frontend, name, None))
    return refs


def run(args, *, resident=None, predictor_diagnostic=None):
    # Explicit research-only controller. Legacy callers retain the original
    # free-generation contract and never load a future score/token source.
    if predictor_diagnostic is not None:
        predictor_diagnostic.validate_args(args)
    from transformers import AutoModelForCausalLM, AutoTokenizer, __version__ as tf_version
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
    import flash_attn
    import triton

    if not (0 < args.steps <= args.capacity and args.context_tokens > 128):
        raise ValueError('require context>128 and 0<steps<=capacity')
    if args.selected_cache == 'backend' and args.path == 'native':
        raise ValueError('native Attention requires its native historical cache')
    fixed_selection = args.selection_dispatch == 'fixed'
    if fixed_selection and (args.path != 'sparse' or args.selected_cache != 'backend'
                            or args.threshold != -4):
        raise ValueError('fixed selection requires Sparse/backend/-4')
    score_execution = getattr(args, 'score_execution', 'post')
    changed_score = score_execution != 'post'
    serial_graph = score_execution == 'post_graph'
    branched_score = changed_score and not serial_graph
    post_aux_score = score_execution in {'post_aux_join', 'post_aux_deferred', 'post_aux_after_ffn', 'post_aux_graph', 'post_aux_after_ffn_graph'}
    score_diagnostics = getattr(args, 'score_diagnostics', False)
    trace_enabled = getattr(args, 'request_trace', False)
    launch_mode, launch_window = validate_launch_observation_args(args)
    launch_enabled = launch_mode != 'none'
    selection_reference = getattr(args, 'selection_reference', None)
    cache_output_views = getattr(args, 'output_views', 'original') == 'cached'
    capture_attention = getattr(args, 'capture_attention_failure', False)
    reviewed_directory = getattr(args, 'reviewed_attention_exception', None)
    record_numerics = getattr(args, 'numerical_policy', 'strict') == 'record'
    predictor_full_record = (predictor_diagnostic is not None
                             and predictor_diagnostic.variant == 'full' and record_numerics)
    expansion_measurement = getattr(args, 'expansion_measurement', False)
    if expansion_measurement and (not record_numerics or args.action not in {'bench', 'memory'}
            or args.context_tokens not in {4096, 16384} or args.steps != 257 or args.capacity != 257
            or args.layers not in ([0, 17, 35], list(range(36)))):
        raise ValueError('expansion measurement requires the four authorized shapes and record policy')
    numerical_differences = []
    if record_numerics and (args.action not in {'validate', 'check'} and not expansion_measurement
            and not (predictor_full_record and args.action == 'bench')
            or args.path not in {'full', 'sparse'} or args.selected_cache != 'backend'
            or (args.path == 'sparse' and not fixed_selection) or changed_score or cache_output_views
            or capture_attention or reviewed_directory is not None or selection_reference is not None
            or trace_enabled or launch_enabled or score_diagnostics
            or getattr(args, 'outer_diagnostics', False) or getattr(args, 'boundary_diagnostics', False)):
        raise ValueError('record numerical policy requires original Full/fixed and explicit measurement authorization')
    if reviewed_directory is not None and (
            args.action not in {'validate', 'check'} or args.path != 'full'
            or args.layers != list(range(36)) or args.context_tokens != 4096 or args.steps != 257
            or args.selected_cache != 'backend' or cache_output_views or changed_score
            or capture_attention or trace_enabled or launch_enabled or score_diagnostics
            or getattr(args, 'outer_diagnostics', False) or getattr(args, 'boundary_diagnostics', False)):
        raise ValueError('reviewed r27 exception is only for original Full 36-layer 4K/257 functional validation/check')
    if capture_attention and (args.action != 'validate' or args.path != 'full'
            or args.selected_cache != 'backend' or cache_output_views or score_execution != 'post'):
        raise ValueError('Attention failure capture requires original Full/backend validation')
    if cache_output_views and (args.path not in {'full', 'sparse'} or args.selected_cache != 'backend'
            or changed_score or (args.path == 'sparse' and not fixed_selection)):
        raise ValueError('cached output views require Full or fixed post Sparse/backend')
    if score_execution not in {'post', 'post_graph', 'pre_serial', 'pre_aux', 'post_aux_join', 'post_aux_deferred', 'post_aux_after_ffn', 'post_aux_graph', 'post_aux_after_ffn_graph'}:
        raise ValueError('unknown score execution mode')
    if changed_score and not fixed_selection:
        raise ValueError('score branch execution requires the fixed Sparse frontend')
    if changed_score and args.action == 'profile':
        raise ValueError('score branch uses separate --score-diagnostics, not nested profile')
    if ((changed_score and args.action == 'validate') or
            (cache_output_views and args.action in {'validate', 'check'})) and selection_reference is None:
        raise ValueError('candidate validation requires --selection-reference from original-path validation')
    if selection_reference is not None and (not (changed_score or cache_output_views) or args.action not in {'validate', 'check'}):
        raise ValueError('selection reference is only for candidate validate/check')
    outer_enabled = getattr(args, 'outer_diagnostics', False)
    boundary_enabled = getattr(args, 'boundary_diagnostics', False)
    if trace_enabled and (args.action not in {'check', 'bench'} or args.path not in {'full', 'sparse'}
            or args.selected_cache != 'backend' or score_execution != 'post'
            or (args.path == 'sparse' and not fixed_selection)
            or outer_enabled or boundary_enabled or score_diagnostics):
        raise ValueError('request trace requires separate check/bench Full or fixed post Sparse/backend')
    if outer_enabled and boundary_enabled:
        raise ValueError('choose Host outer or boundary-only observation, not both')
    if (outer_enabled or boundary_enabled) and (args.action not in {'check', 'bench'} or args.steps < 2):
        raise ValueError('outer diagnostics require check or bench with at least two Decode forwards')
    if score_diagnostics and (not branched_score or args.action not in {'check', 'bench'}
                              or outer_enabled or boundary_enabled):
        raise ValueError('score diagnostics require a separate score-branch check/bench without other observers')
    validate = args.action == 'validate'
    if args.action == 'first_jit' and args.steps != 1:
        raise ValueError('first JIT uses one actual Decode forward')
    if args.action in {'check', 'bench', 'profile', 'memory'} and args.proof is None:
        raise ValueError('this action requires its own single-path --proof')
    torch.cuda.set_device(args.device)
    owner = torch.cuda.current_stream()
    original_attention = dict(ALL_ATTENTION_FUNCTIONS.items())
    # Import original classes only for Sparse. Restore the registry: no native
    # fake-key wrapper is needed anywhere in this three-layer-only experiment.
    if args.path == 'sparse':
        DMSPress, KVzapPress = native_modules()
        for name, function in original_attention.items():
            ALL_ATTENTION_FUNCTIONS[name] = function
    resident_reused = resident is not None and 'model' in resident
    signature = (str(args.model.resolve()), str(args.input_jsonl.resolve()), args.request_id,
                 args.context_tokens, args.device, args.seed)
    if resident_reused:
        if resident['signature'] != signature or resident.get('_request_refs'):
            raise ValueError('resident model/input changed or previous request was not released')
        request, ids, source_tokens = resident['request'], resident['ids'], resident['source_tokens']
        tokenizer_setup_us = 0.
    else:
        start = time.perf_counter_ns()
        request = select_capture_request(args.input_jsonl, args.request_id)
        tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
        ids, source_tokens = capture_prefix(tokenizer, request, args.context_tokens)
        tokenizer_setup_us = (time.perf_counter_ns()-start)/1000
    contract = dict(path=args.path, model=str(args.model.resolve()), predictor=str(args.predictor.resolve()),
        request=str(args.input_jsonl.resolve()), request_id=request['request_id'], prefill_token_ids=ids[0].tolist(),
        layers=args.layers, background='native_full_all_other_layers', context_tokens=args.context_tokens,
        capacity=args.capacity, threshold=args.threshold, window=128, seed=args.seed,
        torch=str(torch.__version__), transformers=tf_version, flash_attn=flash_attn.__version__,
        triton=triton.__version__, gpu=torch.cuda.get_device_name(),
        dtype='bf16', consumer='sdpa' if args.path == 'native' else 'flash_attn_with_kvcache',
        layout='native_dynamic' if args.path == 'native' else 'full_capacity_and_c_slot_reuse',
        input_supply='real_current_only', native_cache_retained=True)
    properties = torch.cuda.get_device_properties(args.device)
    device_identity = dict(name=properties.name,
                           uuid=str(getattr(properties, 'uuid', 'Unknown')),
                           logical_device=str(args.device))
    if args.selected_cache == 'backend':
        contract.update(native_cache_retained=False, selected_cache_ownership='backend_after_prefill')
    if fixed_selection:
        contract['selection_dispatch'] = 'fixed_single_fused_w128_v1'
    if changed_score:
        contract['score_execution'] = score_execution
    if cache_output_views:
        contract['output_views'] = 'cached_alias_v1'
    if capture_attention:
        contract['attention_failure_capture'] = 'failure_only_v1'
    if predictor_diagnostic is not None:
        contract['predictor_diagnostic'] = predictor_diagnostic.configure(contract, device_identity, args)
    reviewed_sample = None
    if reviewed_directory is not None:
        contract['reviewed_attention_exception'] = REVIEWED_ATTENTION_EXCEPTION
        if validate:
            reviewed_sample = load_reviewed_attention_exception(reviewed_directory, contract)
    proof_tokens = reference_tokens = None
    gate_start = time.perf_counter_ns()
    if args.proof is not None:
        proof = json.loads(args.proof.read_text())
        check_gate(proof, contract, args.steps, allow_reviewed_exception=reviewed_directory is not None,
                   allow_numerical_differences=record_numerics)
        proof_tokens = proof['token_ids']
        del proof  # Do not retain full numerical proof objects in timed processes.
    if selection_reference is not None:
        reference = json.loads(selection_reference.read_text())
        reference_contract = dict(contract)
        if changed_score:
            del reference_contract['score_execution']
        if cache_output_views:
            del reference_contract['output_views']
        check_gate(reference, reference_contract, args.steps)
        reference_tokens = reference['token_ids']
        del reference
    initial_jit = jit_entries()
    if args.action == 'first_jit' and initial_jit:
        raise ValueError('first_jit needs an empty path-specific Triton cache')
    if args.action in {'bench', 'profile', 'memory'} or trace_enabled or launch_enabled:
        if args.jit_proof is None:
            raise ValueError('measurement needs separate --jit-proof')
        jit = json.loads(args.jit_proof.read_text())
        if jit['contract'] != contract or jit['action'] != 'first_jit' or jit['status'] != 'PASS':
            raise ValueError('first-JIT contract differs')
        if args.path != 'native' and not initial_jit:
            raise ValueError('measurement requires the warmed task cache')
    gate_host_us = (time.perf_counter_ns()-gate_start)/1000
    args.output.mkdir(parents=True, exist_ok=False)
    start = time.perf_counter_ns()
    torch.manual_seed(args.seed)
    if resident_reused:
        model = resident['model']
    else:
        model = AutoModelForCausalLM.from_pretrained(args.model, torch_dtype=torch.bfloat16,
            attn_implementation='sdpa', local_files_only=True, low_cpu_mem_usage=True).to(args.device).eval()
    owner.synchronize()
    model_setup_us = 0. if resident_reused else tokenizer_setup_us+(time.perf_counter_ns()-start)/1000
    if model.config.num_key_value_heads != 8 or model.config.head_dim != 128 or not args.layers or (
            len(set(args.layers)) != len(args.layers) or any(x < 0 or x >= model.config.num_hidden_layers for x in args.layers)):
        raise ValueError('requires distinct Qwen3 Hkv8/D128 layer indices')
    if resident is not None:
        if not resident_reused:
            resident.update(model=model, signature=signature, request=request, ids=ids,
                            source_tokens=source_tokens, bindings=model_bindings(model),
                            attention=dict(original_attention))
        if (model_bindings(model) != resident['bindings'] or
                dict(ALL_ATTENTION_FUNCTIONS.items()) != resident['attention']):
            raise AssertionError('resident model bindings were not reset before request')
    modules = {i: model.model.layers[i].self_attn for i in args.layers}
    diagnostics = AsyncDiagnostics(args.profile_calls) if args.action == 'profile' else None
    timeline = (load_research('sparse_kv_timeline').RequestTrace(args.output)
                if trace_enabled else None)
    launch = None
    if launch_enabled and launch_mode not in {'host_m0', 'host_m1'}:
        observation_module = load_research('sparse_kv_timeline')
        observation_cls = (observation_module.BranchCompletionProbe if launch_mode in
                           {'ready_query', 'event_order'} else observation_module.LaunchTrace)
        launch = observation_cls(args.output, mode=launch_mode, window=launch_window,
                                 layers=args.layers, device=args.device)
    recorder = timeline if timeline is not None else diagnostics
    pairs, adapters, frontends, handles, positions = {}, {}, {}, [], {}
    score_frontends_to_close = {}
    shared_score_stream = None
    press, selector_posts = None, 0
    timing, events = {}, [torch.cuda.Event(enable_timing=True)
                          for _ in range(3 if predictor_diagnostic is not None else 2)]
    outer = (OuterDiagnostics(args.layers if args.path == 'sparse' else (), args.steps, owner,
                              host=outer_enabled) if outer_enabled or boundary_enabled else None)
    for event in events:
        event.record(owner)
    owner.synchronize()
    generated, results = [], []
    adapter_reports, frontend_reports, generation_checks = [], [], []
    memory = {'before_request': memory_snapshot()} if args.action == 'memory' else None
    cache_handoff, cache_state = None, None
    if memory is not None:
        torch.cuda.reset_peak_memory_stats()

    def phase(name, function):
        t = time.perf_counter_ns()
        events[0].record(owner)
        result = (function() if timeline is None else
                  timeline.call(None, None, 'request', name, function))
        events[1].record(owner)
        events[1].synchronize()
        end = time.perf_counter_ns()
        timing[name] = dict(wall_us=(end-t)/1000,
                            event_us=events[0].elapsed_time(events[1])*1000,
                            start_perf_ns=t, end_perf_ns=end)
        return result

    def selected_post(module, inputs, kwargs, output):
        if getattr(module, 'masked_key_indices', None) is not None:
            raise AssertionError('single-path experiment must not create native masks')
        pairs[module.layer_idx].post()

    def setup():
        nonlocal press, shared_score_stream, launch
        if predictor_diagnostic is not None:
            predictor_diagnostic.prepare(args.device)
        if launch_mode in {'host_m0', 'host_m1'}:
            # Include buffer allocation, observer import and diagnostic-copy
            # construction in request Setup. Ordinary bindings stay original.
            launch = load_research('sparse_kv_timeline').HostSubmissionTrace(
                args.output, mode=launch_mode, window=launch_window, layers=args.layers, device=args.device)
        if args.path == 'native' and not validate and diagnostics is None:
            return
        producer_module = load_research('sparse_kv_producer')
        if args.path == 'sparse':
            press = DMSPress(press=KVzapPress(model_type='mlp', predictor_repo_id_override=str(args.predictor)),
                             threshold=args.threshold, sliding_window_size=128, decoding=True,
                             native_mask_disabled_layers=set(args.layers))
            t = time.perf_counter_ns()
            press.post_init_from_model(model)
            timing['predictor_load_host_us'] = (time.perf_counter_ns()-t)/1000
            if post_aux_score:
                shared_score_stream = torch.cuda.Stream(device=args.device)
        if args.path != 'native' or validate or diagnostics:
            for layer in args.layers:
                # Construct fixed selection with the same ordinary binding;
                # profile-only wrappers are attached after its static checks.
                pair = (SingleSparse(layer, args.context_tokens, args.capacity, validate,
                                     None if fixed_selection else recorder)
                        if args.path == 'sparse' else SingleFull(layer, args.context_tokens, args.capacity,
                                                               validate, recorder, native=args.path == 'native'))
                pairs[layer] = pair
                if record_numerics:
                    def record_numeric(error, pair=pair):
                        context = (dict(contract=contract, device_identity=device_identity,
                            input_token_ids=torch.cat(generated, dim=1).cpu().tolist() if generated else [])
                            if predictor_full_record else None)
                        record_attention_difference(pair, error, args.output, numerical_differences,
                                                    capture_context=context)
                    pair.on_numerical_error = record_numeric
                if reviewed_sample is not None and layer == 34:
                    pair.reviewed_attention_exception = reviewed_sample
                if capture_attention or reviewed_sample is not None:
                    def failure_context(pair=pair):
                        directory = (args.output if capture_attention else
                                     args.output/'attention_failures'/f'l{pair.layer}_u{pair.call}')
                        directory.mkdir(parents=True, exist_ok=True)
                        return directory, dict(contract=contract, requested_steps=args.steps,
                            device_identity=device_identity,
                            input_token_ids=torch.cat(generated, dim=1).cpu().tolist() if generated else [])
                    pair.failure_context = failure_context
                if args.path != 'native' or diagnostics:
                    adapters[layer] = producer_module.Qwen3ProducerAdapter(modules[layer], pair,
                        fixed=args.path != 'native', validate=validate,
                        backend_takeover=None if args.path == 'native' else args.path,
                        cache_output_views=cache_output_views)
                if validate:
                    def before(module, inputs, kwargs):
                        positions[module.layer_idx] = kwargs['cache_position']
                    handles.append(modules[layer].register_forward_pre_hook(before, with_kwargs=True))
                if args.path == 'sparse':
                    weight = modules[layer].q_proj.weight
                    frontend_cls = (producer_module.FixedGraphKVzapFrontend if serial_graph else
                                    producer_module.PostAuxKVzapFrontend if post_aux_score else
                                    producer_module.BranchedScoreKVzapFrontend if branched_score else
                                    producer_module.FixedSingleKVzapFrontend if fixed_selection else
                                    producer_module.SameStreamKVzapFrontend)
                    frontend_options = (dict(mode=score_execution,
                        observe_calls=args.profile_calls if score_diagnostics else ()) if branched_score else {})
                    if post_aux_score:
                        frontend_options['score_stream'] = shared_score_stream
                    frontends[layer] = frontend_cls(
                        pair, press, device=weight.device, dtype=weight.dtype, validate=validate, **frontend_options)
                    if predictor_diagnostic is not None:
                        frontends[layer].predictor_diagnostic = predictor_diagnostic
                    if launch is not None:
                        launch.attach_pair(pair, frontends[layer])
                    if branched_score:
                        score_frontends_to_close[layer] = frontends[layer]
                    if branched_score and not post_aux_score:
                        handles.append(modules[layer].register_forward_pre_hook(
                            frontends[layer].forward_pre_hook, with_kwargs=True))
                    hook = frontends[layer].forward_hook if fixed_selection else press.forward_hook
                    if fixed_selection and recorder is not None:
                        hook = instrument_fixed_frontend(frontends[layer], recorder)
                    elif recorder is not None:
                        def measured_generic_hook(module, inputs, kwargs, output, *, pair=pair, original_hook=hook):
                            return recorder.call(pair.layer, pair.call, 'selector', 'generic_frontend_total',
                                                    lambda: original_hook(module, inputs, kwargs, output))
                        hook = measured_generic_hook
                    if outer is not None:
                        hook = outer.wrap_frontend(layer, pair, hook)
                    handles.append(modules[layer].register_forward_hook(hook, with_kwargs=True))
                    if post_aux_score and frontends[layer].after_ffn:
                        handles.append(model.model.layers[layer].register_forward_hook(
                            frontends[layer].after_decoder_hook))
                else:
                    if launch is not None:
                        launch.attach_pair(pair)
                    handles.append(modules[layer].register_forward_hook(selected_post, with_kwargs=True))
                if timeline is not None:
                    timeline.register_pair(layer, pair, frontends.get(layer))
        if press is not None:
            press.selection_frontends.update(frontends)
            def callback(**event):
                nonlocal selector_posts
                selector_posts += 1
                layer = event['layer_idx']
                pairs[layer].post(event, getattr(modules[layer], 'masked_key_indices', None))
                if layer in press.compression_ratios:
                    raise AssertionError('mask-free Sparse must not compute native ratio')
            press.device_callback = callback
            if recorder:
                def stage(layer, name, edge):
                    if edge == 'begin':
                        recorder.begin(layer, pairs[layer].call, 'selector', name)
                    else:
                        recorder.end()
                press.stage_callback = stage
        if pairs:
            def observer(original):
                def observed(module, query, key, value, mask, dropout=0.0, **kwargs):
                    layer = module.layer_idx
                    if layer not in pairs:
                        return original(module, query, key, value, mask, dropout, **kwargs)
                    pair = pairs[layer]
                    if post_aux_score and pair.call >= 0:
                        frontends[layer].before_consumer(pair.call + 1)
                    output = pair.before_attention(query, key, value, float(kwargs.get('scaling', module.scaling)),
                                                   cache_positions=positions.get(layer))
                    if pair.call and args.path != 'native':
                        return adapters[layer].backend_attention(output)
                    invoke = lambda: original(module, query, key, value, mask, dropout, **kwargs)
                    result = adapters[layer].native_attention(invoke) if layer in adapters else invoke()
                    if validate and pair.call and args.path == 'native':
                        pair.validate_output(query, float(kwargs.get('scaling', module.scaling)), result[0].transpose(1, 2))
                    return result
                return observed
            for name, function in original_attention.items():
                ALL_ATTENTION_FUNCTIONS[name] = observer(function)
        if launch is not None:
            launch.install_model(model)

    trace_report = launch_report = None
    try:
        if timeline is not None:
            timeline.start(model)
            timeline.begin(None, None, 'request', 'request')
        request_start = time.perf_counter_ns()
        with torch.inference_mode():
            phase('setup', setup)
            def prefill():
                nonlocal cache_handoff
                if timeline is None:
                    result = model(input_ids=ids.to(args.device), use_cache=True, logits_to_keep=1)
                else:
                    timeline.call_index = 0
                    result = timeline.call(None, 0, 'model', 'model_forward',
                        lambda: model(input_ids=ids.to(args.device), use_cache=True, logits_to_keep=1))
                if args.selected_cache == 'backend':
                    t = time.perf_counter_ns()
                    cache_handoff = sys.modules['sparse_kv_producer'].handoff_selected_cache(
                        result.past_key_values, adapters)
                    timing['cache_handoff_host_us'] = (time.perf_counter_ns()-t)/1000
                return result
            output = phase('prefill', prefill)
            if memory is not None:
                memory['after_prefill'] = memory_snapshot()
                torch.cuda.reset_peak_memory_stats()
            if validate:
                generation_checks.append(bool(torch.isfinite(output.logits).all()))
            def decode():
                nonlocal output
                for call in range(1, args.steps+1):
                    if launch is not None:
                        launch.before_step(call)
                    if call == 2 and outer is not None:
                        outer.begin_decode_span()
                    if timeline is None:
                        token = output.logits[:, -1].argmax(-1, keepdim=True)
                        if predictor_diagnostic is not None:
                            token = predictor_diagnostic.token(call, token)
                        generated.append(token)
                        output = model(input_ids=token, past_key_values=output.past_key_values,
                                       use_cache=True, logits_to_keep=1)
                    else:
                        timeline.call_index = call
                        with timeline.scope('model_forward', call=call):
                            with timeline.scope('token_argmax', call=call):
                                token = output.logits[:, -1].argmax(-1, keepdim=True)
                            generated.append(token)
                            output = model(input_ids=token, past_key_values=output.past_key_values,
                                           use_cache=True, logits_to_keep=1)
                    if predictor_diagnostic is not None and call == 1:
                        # One common boundary marker; no extra synchronization
                        # and no per-layer/per-step profiler or clock reads.
                        events[2].record(owner)
                    if validate:
                        generation_checks.append(bool(torch.isfinite(output.logits).all()))
                    if launch is not None:
                        launch.after_step(call)
                if outer is not None:
                    outer.end_decode_span()
            phase('decode', decode)
            if predictor_diagnostic is not None:
                partition_start = time.perf_counter_ns()
                timing['decode_partition'] = dict(
                    first_forward_event_us=events[0].elapsed_time(events[2])*1000,
                    remaining_forwards_event_us=events[2].elapsed_time(events[1])*1000,
                    extra_event_records=1,
                    scope='U1 and remaining Decode event spans, not wall-time components. '
                          'One symmetric U1 boundary event; reuse the existing end-of-Decode fence. '
                          'Complete Decode wall remains the primary metric.')
                timing['decode_partition']['readout_host_us'] = (time.perf_counter_ns()-partition_start)/1000
            if memory is not None:
                memory['after_decode'] = memory_snapshot()
            def finish():
                if post_aux_score:
                    # No U(N+1) exists to consume the last post. Complete its
                    # auxiliary work here, before terminal inspection/release;
                    # this drain is part of the measured Finish phase.
                    for frontend in score_frontends_to_close.values():
                        frontend.drain()
                for layer, pair in pairs.items():
                    results.append(pair.finish())
                for layer, adapter in adapters.items():
                    adapter_reports.append(dict(layer=layer, qkv_exact=adapter.qkv_exact_checks,
                        projection_exact=adapter.projection_input_exact_checks,
                        backend_calls=adapter.backend_attention_calls, native_prefill=adapter.native_prefill_calls,
                        native_decode=adapter.native_decode_calls,
                        readers=0 if adapter.slots is None else len(adapter.slots.readers),
                        setup_wall_us=adapter.setup_wall_us,
                        view_binding_host_us=adapter.view_binding_host_us,
                        cached_output_views=adapter.cache_output_views,
                        output_view_bindings=int(adapter.bound_output is not None)))
                for frontend in score_frontends_to_close.values():
                    if (frontend.score_launches != args.steps or frontend.score_joins != args.steps
                            or frontend.pending_call is not None):
                        raise AssertionError('score branch did not consume every launch before finish')
                close_score_frontends(score_frontends_to_close)
                close_adapters(adapters)
                for frontend in frontends.values():
                    frontend_reports.append(frontend.report())
            phase('finish', finish)
            request_end = time.perf_counter_ns()
            request_wall_us = (request_end-request_start)/1000
            if memory is not None and expansion_measurement:
                memory['after_finish'] = memory_snapshot()
                memory['request_peak_allocated_bytes'] = max(
                    memory[name]['peak_allocated_bytes'] for name in ('after_prefill', 'after_decode', 'after_finish'))
                memory['request_peak_reserved_bytes'] = max(
                    memory[name]['peak_reserved_bytes'] for name in ('after_prefill', 'after_decode', 'after_finish'))
                memory['scope'] = 'Separate memory request; peaks exclude subsequent terminal inspection and reset.'
            if timeline is not None:
                timeline.end()  # Request scope; phase fences/drain already completed.
                timeline.stop()
            # All verification below is outside the measured/drained request.
            if fixed_selection:
                selector_posts += sum(f.decode_posts for f in frontends.values())
            cache_state = []
            for layer, state in enumerate(output.past_key_values.layers):
                expected_length = args.context_tokens + args.steps
                current_only = args.selected_cache == 'backend' and layer in args.layers
                if state.get_seq_length() != expected_length or state.keys.shape[2] != (1 if current_only else expected_length):
                    raise AssertionError('logical cache position or physical backing extent changed')
                cache_state.append(dict(layer=layer, type=type(state).__name__, logical_tokens=state.get_seq_length(),
                    backing_rows=state.keys.shape[2], backing_storage_bytes=sum(
                        t.untyped_storage().nbytes() for t in (state.keys, state.values))))
            token_ids = torch.cat(generated, dim=1).cpu().tolist()
            final_logits = output.logits.cpu()
            if validate and (len(generation_checks) != args.steps+1 or not all(generation_checks)):
                raise AssertionError('nonfinite generated logits')
            if args.path != 'native' and any(r['backend_calls'] != args.steps or r['native_decode'] or
                    r['native_prefill'] != 1 or r['readers'] != 1 for r in adapter_reports):
                raise AssertionError('not an actual single-backend takeover')
            if selector_posts != (len(args.layers)*(args.steps+1) if args.path == 'sparse' else 0):
                raise AssertionError('incorrect sparse-only selector count')
            if any(getattr(block.self_attn, 'masked_key_indices', None) is not None for block in model.model.layers):
                raise AssertionError('native mask appeared in a single-path model')
            try:
                if record_numerics and predictor_diagnostic is None and proof_tokens is not None and token_ids != proof_tokens:
                    numerical_differences.append(dict(kind='own_trajectory',
                        first_difference=first_token_difference(token_ids, proof_tokens),
                        differing_tokens=sum(a != b for left, right in zip(token_ids, proof_tokens)
                                             for a, b in zip(left, right))))
                if (not record_numerics or predictor_diagnostic is not None) and proof_tokens is not None and token_ids != proof_tokens:
                    raise AssertionError('execution without oracles changed its own validated trajectory')
                if reference_tokens is not None and token_ids != reference_tokens:
                    raise AssertionError('score scheduling changed the frozen fixed selection trajectory')
            except AssertionError as error:
                own = proof_tokens is not None and token_ids != proof_tokens
                record_validation_failure(args.output,
                    kind='own_trajectory' if own else 'selection_trajectory', error=error,
                    token_ids=token_ids, reference_tokens=proof_tokens if own else reference_tokens,
                    reference_path=args.proof if own else selection_reference,
                    context=dict(action=args.action, contract=contract, timing=timing,
                        request_clock=dict(start_perf_ns=request_start, end_perf_ns=request_end),
                        request_wall_us=request_wall_us, results=results, frontends=frontend_reports,
                        adapters=adapter_reports, cache_state=cache_state, cache_handoff=cache_handoff,
                        generation_checks=generation_checks, device_identity=device_identity),
                    terminal_factory=lambda: capture_failure_terminal(path=args.path, layers=args.layers,
                        pairs=pairs, frontends=frontends, output=output, final_logits=final_logits))
                raise
            terminal, artifact = None, None
            if (args.action in {'validate', 'check'} or expansion_measurement
                    or (predictor_diagnostic is not None and args.action == 'bench')):
                expected = (torch.load(args.proof.parent/'terminal.pt', map_location='cpu', weights_only=True)
                            if args.proof is not None else None)
                terminal = {'logits': final_logits}
                for layer in args.layers:
                    if args.path == 'native':
                        cache_layer = output.past_key_values.layers[layer]
                        terminal[str(layer)] = dict(keys=cache_layer.keys.cpu(), values=cache_layer.values.cpu())
                    else:
                        terminal[str(layer)] = pairs[layer].final_tensors(None if expected is None else expected[str(layer)])
                    if layer in frontends:
                        terminal[str(layer)]['score_ring'] = frontends[layer].window.cpu()
                if expected is not None:
                    try:
                        if record_numerics:
                            differences = compare_terminal_numeric(terminal, expected, floating_only=predictor_full_record)
                            if differences:
                                numerical_differences.append(dict(kind='own_terminal', differences=differences))
                        else:
                            compare_terminal(terminal, expected, 'no-oracle')
                    except AssertionError as error:
                        record_validation_failure(args.output, kind='own_terminal', error=error,
                            token_ids=token_ids, reference_tokens=proof_tokens, reference_path=args.proof,
                            context=dict(action=args.action, contract=contract, timing=timing,
                                request_clock=dict(start_perf_ns=request_start, end_perf_ns=request_end),
                                request_wall_us=request_wall_us, results=results, frontends=frontend_reports,
                                adapters=adapter_reports, cache_state=cache_state, cache_handoff=cache_handoff,
                                generation_checks=generation_checks, device_identity=device_identity),
                            terminal_factory=lambda: capture_failure_terminal(path=args.path, layers=args.layers,
                                pairs=pairs, frontends=frontends, output=output, final_logits=final_logits),
                            reference_terminal=expected, compared_terminal=terminal)
                        raise
                if selection_reference is not None:
                    reference_terminal = torch.load(selection_reference.parent/'terminal.pt',
                                                    map_location='cpu', weights_only=True)
                    try:
                        compare_terminal(terminal, reference_terminal, 'frozen selection')
                    except AssertionError as error:
                        record_validation_failure(args.output, kind='selection_terminal', error=error,
                            token_ids=token_ids, reference_tokens=reference_tokens,
                            reference_path=selection_reference,
                            context=dict(action=args.action, contract=contract, timing=timing,
                                request_clock=dict(start_perf_ns=request_start, end_perf_ns=request_end),
                                request_wall_us=request_wall_us, results=results, frontends=frontend_reports,
                                adapters=adapter_reports, cache_state=cache_state, cache_handoff=cache_handoff,
                                generation_checks=generation_checks, device_identity=device_identity),
                            terminal_factory=lambda: capture_failure_terminal(path=args.path, layers=args.layers,
                                pairs=pairs, frontends=frontends, output=output, final_logits=final_logits),
                            reference_terminal=reference_terminal, compared_terminal=terminal)
                        raise
                    del reference_terminal
                # Ordinary requests keep the complete numerical ledger, but do
                # not write multi-GB KV dumps for every timed repetition.
                compact_terminal = expansion_measurement or (
                    predictor_diagnostic is not None and args.action == 'bench')
                artifact = 'measurement_logits.pt' if compact_terminal else 'terminal.pt'
                torch.save({'logits': final_logits} if compact_terminal else terminal, args.output/artifact)
                if record_numerics:
                    # Also check first validation runs with no previous reference.
                    compare_terminal_numeric(terminal, terminal)
                    (args.output/'numerical_differences.json').write_text(json.dumps(dict(
                        policy='record', differences=numerical_differences,
                        actual_token_ids=token_ids, reference_token_ids=proof_tokens,
                        reference_summary=None if args.proof is None else str(args.proof),
                        terminal_artifact=artifact, root_cause='Unknown',
                        tensor_scope='All terminal fields compared; measurement persists logits and difference metrics.'
                            if compact_terminal else 'Complete terminal tensors saved.'), indent=2)+'\n')
            if timeline is not None:
                trace_report = timeline.export(request_start=request_start, request_end=request_end)
            if launch is not None:
                observation_export_start = time.perf_counter_ns()
                launch_report = launch.export(request_start=request_start, request_end=request_end)
                if launch_mode in {'host_m0', 'host_m1'}:
                    timing['host_observation_export_us'] = (time.perf_counter_ns()-observation_export_start)/1000
            post_request_validation_us = (time.perf_counter_ns()-request_end)/1000
    finally:
        request_error = sys.exc_info()[1]
        reset_start = time.perf_counter_ns()
        cleanup_errors = []
        if launch is not None:
            try:
                launch.close(request_error)
            except BaseException as error:
                cleanup_errors.append(error)
        for handle in handles:
            try:
                handle.remove()
            except BaseException as error:
                cleanup_errors.append(error)
        for closer, objects in ((close_score_frontends, score_frontends_to_close),
                                (close_adapters, adapters)):
            try:
                closer(objects)
            except BaseException as error:
                cleanup_errors.append(error)
        for name, function in original_attention.items():
            ALL_ATTENTION_FUNCTIONS[name] = function
        if timeline is not None:
            try:
                timeline.close(request_error or (cleanup_errors[0] if cleanup_errors else None))
            except BaseException as error:
                cleanup_errors.append(error)
        if predictor_diagnostic is not None:
            try:
                predictor_diagnostic.close()
            except BaseException as error:
                cleanup_errors.append(error)
        reset_host_us = (time.perf_counter_ns()-reset_start)/1000
        if cleanup_errors:
            if request_error is None:
                raise cleanup_errors[0]
            if hasattr(request_error, 'add_note'):
                for error in cleanup_errors:
                    request_error.add_note(f'Request cleanup also failed: {error}')
    if resident is not None:
        if (model_bindings(model) != resident['bindings'] or
                dict(ALL_ATTENTION_FUNCTIONS.items()) != resident['attention']):
            raise AssertionError('resident hooks/forward/Attention registry not restored')
        resident['_request_refs'] = request_weakrefs(pairs, frontends, press, output.past_key_values)
        if predictor_diagnostic is not None:
            resident['_request_refs'].extend(predictor_diagnostic.supply_weakrefs)
    final_jit = jit_entries()
    if (args.action in {'bench', 'profile', 'memory'} or trace_enabled or launch_enabled) and final_jit != initial_jit:
        raise AssertionError('new compilation during measurement')
    summary = dict(schema=SCHEMA, status='PASS', action=args.action, contract=contract, steps=args.steps,
        token_ids=token_ids, results=results, adapters=adapter_reports, frontends=frontend_reports,
        selector_posts=selector_posts, timing=timing, request_wall_us=request_wall_us,
        generation_checks=generation_checks, validation_gate_host_us=gate_host_us,
        model_tokenizer_setup_us=model_setup_us, process_model_plus_request_us=model_setup_us+request_wall_us,
        jit_entries_before=initial_jit, jit_entries_after=final_jit, memory=memory,
        cache_handoff=cache_handoff, cache_state=cache_state,
        device_identity=device_identity,
        request_clock=dict(start_perf_ns=request_start, end_perf_ns=request_end),
        request_trace=trace_report,
        launch_observation=launch_report,
        outer_diagnostics=None if outer is None else outer.finish(),
        score_diagnostics=({str(layer): frontend.finish_diagnostics() for layer, frontend in frontends.items()}
                           if score_diagnostics else None),
        diagnostics=[] if diagnostics is None else diagnostics.finish(), source_total_tokens=source_tokens,
        diagnostic_notes=[] if diagnostics is None else [
            'Nested event/Host windows are diagnostic observations, not additive ordinary latency.',
            'generic_frontend_total/fixed_frontend_total wrap the complete respective selection hook.',
            'Generic predictor includes score extent checks and transpose; fixed_predictor_mlp wraps only MLP invocation.',
            'fixed_publish_tail starts after the fused window call and includes cursor advance, inline Host publication '
            'and wrapper return; it is not pure commit or GPU compute.',
            'Prefill spans include initial selection/packing and must be separated from Decode.'],
        scope=f'{len(args.layers)} selected layers, all other layers native Full. '
              'Actual free generation; no quality equivalence claim.',
        charging='Request wall includes setup, Prefill/initial packing, all Decode forwards/terminal post and drain. '
                 'First Graph is inside U1; child timings and event/wall are not added. '
                 'Selected native history ownership is explicit in contract; handoff is charged in Prefill. '
                 'Terminal tensors and correctness checks are outside timing. Validate/profile are not ordinary latency.',
        step_definition='N Decode forwards; first recorded generated token comes from Prefill, final Decode logits are not sampled.')
    if selection_reference is not None:
        summary['selection_reference'] = dict(status='PASS', proof=str(selection_reference.resolve()),
            scope='Same normalized execution contract, generated token trajectory and exact final '
                  'K/V, selected records, score ring, Attention output and logits as frozen fixed selection.')
    if record_numerics:
        summary.update(numerical_policy='record', numerical_differences=numerical_differences,
                       post_request_validation_us=post_request_validation_us)
        summary['status'] = 'COMPLETED_WITH_NUMERICAL_DIFFERENCES' if numerical_differences else 'PASS'
        summary['numerical_validation'] = dict(status=summary['status'],
            original_gate_pass=not bool(numerical_differences), difference_count=len(numerical_differences))
    if expansion_measurement:
        summary.update(expansion_measurement=True, post_request_validation_us=post_request_validation_us,
                       terminal_inspection='all_fields_after_request', terminal_artifact='measurement_logits.pt')
    if predictor_diagnostic is not None:
        summary.update(
            scope='Fixed-token Predictor counterfactual diagnostic; not free-generation performance.'
                  if not predictor_diagnostic.record else 'Observed natural Sparse score/token source; not timing evidence.',
            post_request_validation_us=post_request_validation_us,
            terminal_equivalence=dict(status='PASS' if args.proof is not None else 'REFERENCE',
                scope='All terminal fields against own validation after the measured request; '
                      'fixed tokens alone do not establish numerical equivalence.'),
            terminal_artifact=artifact)
        if predictor_full_record and any(row['kind'] == 'own_terminal' for row in numerical_differences):
            summary['terminal_equivalence']['status'] = 'RECORDED_NUMERICAL_DIFFERENCES'
        if args.action == 'first_jit':
            summary['terminal_equivalence']['status'] = 'NOT_APPLICABLE_FIRST_JIT'
        finalize_start = time.perf_counter_ns()
        predictor_diagnostic.finalize(summary)
        summary['predictor_diagnostic'] = predictor_diagnostic.report()
        summary['diagnostic_finalize_host_us'] = (time.perf_counter_ns()-finalize_start)/1000
    if validate:
        exceptions = sum('reviewed_exception' in row for result in results for row in result['checks'])
        if exceptions:
            summary['status'] = 'PASS_WITH_REVIEWED_EXCEPTION'
            summary['numerical_validation'] = dict(status=summary['status'], original_gate_pass=False,
                                                   reviewed_exception_count=exceptions)
        check_gate(summary, contract, args.steps, allow_reviewed_exception=reviewed_directory is not None,
                   allow_numerical_differences=record_numerics)
    if resident is not None:
        summary.update(resident_request=True, resident_model_reused=resident_reused,
                       resident_reset_host_us=reset_host_us,
                       resident_reset=dict(status='BINDINGS_RESTORED', binding_cleanup_host_us=reset_host_us,
                                           tracked_objects=len(resident['_request_refs'])),
                       resident_scope='Only model weights and CPU input IDs persist. Every request recreates '
                       'predictor, KV, producer, score window and Graph; driver must verify collection before reuse.')
    (args.output/'summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps(dict(status=summary['status'], path=args.path, action=args.action, output=str(args.output))), flush=True)
    return summary


def build_parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('validate', 'check', 'first_jit', 'bench', 'profile', 'memory'))
    p.add_argument('--path', choices=('native', 'full', 'sparse'), required=True)
    p.add_argument('--numerical-policy', choices=('strict', 'record'), default='strict',
                   help='Record finite numerical differences; bench/memory also require --expansion-measurement')
    p.add_argument('--expansion-measurement', action='store_true',
                   help='Explicit four-shape ordinary/memory pilot with recorded numerical differences')
    p.add_argument('--selected-cache', choices=('retained', 'backend'), default='retained')
    p.add_argument('--output-views', choices=('original', 'cached'), default='original',
                   help='Candidate A: request-local Graph output aliases; matching proof/JIT required')
    p.add_argument('--capture-attention-failure', action='store_true',
                   help='Full validation only: save actual failed Attention inputs/outputs and re-raise')
    p.add_argument('--reviewed-attention-exception', type=Path,
                   help='Explicit r27 exact-sample exception directory; functional validate/check only')
    p.add_argument('--selection-dispatch', choices=('generic', 'fixed'), default='generic',
                   help='Opt-in fused W128 and fixed single-reader post; measurements require matching proof/JIT')
    p.add_argument('--score-execution', choices=('post', 'post_graph', 'pre_serial', 'pre_aux',
                                               'post_aux_join', 'post_aux_deferred', 'post_aux_after_ffn',
                                               'post_aux_graph', 'post_aux_after_ffn_graph'), default='post',
                   help='Fixed Sparse only: post/early scoring, or shared auxiliary post with immediate/next-consumer join')
    p.add_argument('--score-diagnostics', action='store_true',
                   help='Separate branch check/bench only: observe score/main overlap at selected calls')
    p.add_argument('--selection-reference', type=Path,
                   help='Score/view candidate validate/check: require exact final equivalence to original-path validation')
    p.add_argument('--outer-diagnostics', action='store_true',
                   help='check/bench only: symmetric Host-only selection timing and continuous Decode 2..N event span')
    p.add_argument('--boundary-diagnostics', action='store_true',
                   help='check/bench only: continuous Decode events without frontend Host observation')
    p.add_argument('--request-trace', action='store_true',
                   help='Full/fixed post backend check/bench only: one continuous request trace; separate from O')
    p.add_argument('--launch-observation', choices=('none', 'nvtx', 'nsys', 'ready_query', 'event_order', 'host_m0', 'host_m1'), default='none',
                   help='Separate check/bench: NVTX/Nsight window or minimal post-branch completion probe')
    p.add_argument('--launch-window', type=int, nargs=2, metavar=('FIRST', 'LAST'), default=[124, 132],
                   help='Inclusive Decode capture window; nsys adds one device drain after LAST')
    for name in ('model', 'predictor', 'input-jsonl', 'output'):
        p.add_argument('--'+name, type=Path, required=True)
    p.add_argument('--request-id')
    p.add_argument('--layers', type=int, nargs='+', default=[0, 17, 35])
    p.add_argument('--context-tokens', type=int, default=4096)
    p.add_argument('--capacity', type=int, default=257)
    p.add_argument('--steps', type=int, default=257)
    p.add_argument('--threshold', type=float, default=-4)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--device', default='cuda:0')
    p.add_argument('--proof', type=Path)
    p.add_argument('--jit-proof', type=Path)
    p.add_argument('--profile-calls', type=int, nargs='+', default=[0, 1, 2, 128, 130, 256, 257])
    return p


def main():
    run(build_parser().parse_args())


if __name__ == '__main__':
    main()
