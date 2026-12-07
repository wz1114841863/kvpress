"""Small, fixed-only boundary observation for run_kvzap_minimal_control.

This is not a timing run, a new reference, or an operator-causality proof.
Pinned copies reuse the r13 observation method but retain only 13 Decode
boundaries. No source GPU objects are retained and no per-step fence is added.
The original runner, free generation, Graph, selection and exact gates remain.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_kvzap_minimal_control as control
from tools import run_kvzap_single_path as single

SCHEMA = 'kvzap-fixed-localization-1'
STEPS = 257
# This order is the actual callback order, not a complete causal DAG.
DECODE = {
    'input_ids': ((1, 1), torch.int64),
    'layer0/hidden': ((1, 1, 4096), torch.bfloat16),
    'layer0/query': ((1, 32, 1, 128), torch.bfloat16),
    'layer0/key': ((1, 8, 1, 128), torch.bfloat16),
    'layer0/value': ((1, 8, 1, 128), torch.bfloat16),
    'layer0/attention': ((1, 32, 1, 128), torch.bfloat16),
    'layer0/o_proj': ((1, 1, 4096), torch.bfloat16),
    'layer0/block': ((1, 1, 4096), torch.bfloat16),
    'layer17/hidden': ((1, 1, 4096), torch.bfloat16),
    'layer17/query': ((1, 32, 1, 128), torch.bfloat16),
    'layer17/key': ((1, 8, 1, 128), torch.bfloat16),
    'layer17/value': ((1, 8, 1, 128), torch.bfloat16),
    'layer17/attention': ((1, 32, 1, 128), torch.bfloat16),
}
PREFILL = {'input_ids': ((1, 4096), torch.int64),
           **{name: DECODE[name] for name in
              ('layer0/hidden', 'layer0/o_proj', 'layer0/block', 'layer17/hidden')}}
SCOPE = ('Diagnostic only. Prefill observations cover input IDs and four last-token boundaries, '
         'not complete Prefill hidden/cache state. Decode has 13 boundaries per step, not all '
         'operators or full Attention operands. Existing KV/selection checks remain unchanged. '
         'Same-owner pinned D2H adds traffic and Host submissions and may suppress or change '
         'a failure. No teacher forcing, GPU clones, new stream, per-step event/fence or GPU '
         'source retention. Results cannot replace ordinary validation or timing. An earliest '
         'observed difference is a localization bound, not a proven first faulty operator.')


def expected_entries(steps=STEPS):
    return [(0, name) for name in PREFILL] + [(call, name) for call in range(1, steps+1) for name in DECODE]


def tensor_key(call, name):
    return f'u{call}/{name}'


def copy_to_host(source, destination):
    # A noncontiguous source can introduce hidden GPU materialization. Reject it
    # rather than silently changing this bounded observer's copy contract.
    if (source.device.type != 'cuda' or destination.device.type != 'cpu' or not destination.is_pinned()
            or not source.is_contiguous() or not destination.is_contiguous()
            or source.dtype != destination.dtype or source.shape != destination.shape
            or source.is_conj() or source.is_neg() or destination.is_conj() or destination.is_neg()):
        raise ValueError('requires direct same-dtype contiguous CUDA to pinned CPU copy')
    destination.copy_(source, non_blocking=True)


class Observation:
    def __init__(self, steps=STEPS):
        self.steps, self.call = steps, -1
        self.records, self.buffers, self.handles = [], {}, []
        self.expected = expected_entries(steps)
        self.owner = None
        self.completed_calls = []

    def allocate(self, device):
        if self.buffers:
            raise ValueError('observer can only serve one request')
        self.owner = torch.cuda.current_stream(device)
        for prefix, specs, count in (('prefill', PREFILL, 1), ('decode', DECODE, self.steps)):
            for name, (shape, dtype) in specs.items():
                self.buffers[prefix+'/'+name] = torch.empty((count, *shape), dtype=dtype, pin_memory=True)

    def enqueue(self, name, source):
        specs = PREFILL if self.call == 0 else DECODE
        if not 0 <= self.call <= self.steps or name not in specs:
            raise ValueError('unexpected observed call/endpoint')
        shape, dtype = specs[name]
        if tuple(source.shape) != shape or source.dtype != dtype:
            raise ValueError(f'wrong endpoint shape/dtype: u{self.call}/{name}')
        if len(self.records) >= len(self.expected) or self.expected[len(self.records)] != (self.call, name):
            raise ValueError('missing, duplicated or reordered boundary')
        if torch.cuda.current_stream(source.device) != self.owner:
            raise ValueError('observation requires the original owner stream')
        prefix, index = ('prefill', 0) if self.call == 0 else ('decode', self.call-1)
        destination = self.buffers[prefix+'/'+name][index]
        copy_to_host(source, destination)
        # Save scalars only; never keep source, detach(), or a GPU storage object.
        self.records.append(dict(call=self.call, endpoint=name, shape=list(source.shape),
            dtype=str(source.dtype), stride=list(source.stride()), storage_offset=source.storage_offset(),
            data_ptr=source.data_ptr(), owner_stream=int(self.owner.cuda_stream),
            bytes=source.numel()*source.element_size()))

    def boundary(self, name, source):
        if self.call == 0:
            source = source[:, -1:]  # Prefill last-token boundary, explicitly partial.
        self.enqueue(name, source)

    def install(self, model):
        def begin(module, args, kwargs):
            self.call += 1
            ids = kwargs['input_ids']
            if self.call == 0:
                self.allocate(ids.device)
            self.enqueue('input_ids', ids)

        def end(module, args, output):
            specs = PREFILL if self.call == 0 else DECODE
            if [(r['call'], r['endpoint']) for r in self.records[-len(specs):]] != [
                    (self.call, name) for name in specs]:
                raise ValueError('model returned with missing boundaries')
            self.completed_calls.append(self.call)

        self.handles.append(model.register_forward_pre_hook(begin, with_kwargs=True))
        self.handles.append(model.register_forward_hook(end))
        for layer in (0, 17):
            attention = model.model.layers[layer].self_attn

            def hidden(module, args, kwargs, layer=layer):
                self.boundary(f'layer{layer}/hidden', kwargs['hidden_states'])

            self.handles.append(attention.register_forward_pre_hook(hidden, with_kwargs=True))
        for module, name in ((model.model.layers[0].self_attn.o_proj, 'layer0/o_proj'),
                             (model.model.layers[0], 'layer0/block')):
            def after(module, args, output, name=name):
                self.boundary(name, output if isinstance(output, torch.Tensor) else output[0])
                # Returning the CPU copy would replace the real model output.
            self.handles.append(module.register_forward_hook(after))

    def before_attention(self, original, pair, query, key, value, *args, **kwargs):
        observed = pair.layer in (0, 17) and pair.call >= 0
        if observed:
            if pair.call + 1 != self.call:
                raise ValueError('observer and real consumer generations differ')
            for name, tensor in zip(('query', 'key', 'value'), (query, key, value)):
                self.enqueue(f'layer{pair.layer}/{name}', tensor)
        output = original(pair, query, key, value, *args, **kwargs)
        if observed:
            self.enqueue(f'layer{pair.layer}/attention', output)
        return output

    def close(self, folder):
        for handle in self.handles:
            handle.remove()
        self.handles.clear()
        # Single diagnostic tail fence, after the original runner's cleanup.
        # No Host buffer may be read if this fails.
        if self.owner is None:
            raise ValueError('observer never reached model execution')
        self.owner.synchronize()
        expected = expected_entries(self.steps)
        complete = ([(r['call'], r['endpoint']) for r in self.records] == expected
                    and self.completed_calls == list(range(self.steps+1)))
        tensors = {}
        for row in self.records:
            call, name = row['call'], row['endpoint']
            prefix, index = ('prefill', 0) if call == 0 else ('decode', call-1)
            tensors[tensor_key(call, name)] = self.buffers[prefix+'/'+name][index].clone()  # CPU only.
        metadata = dict(schema=SCHEMA, complete=complete, steps=self.steps, diagnostic_only=True,
            transfers_complete=True, completed_model_calls=self.completed_calls,
            submitted_entries=len(self.records), expected_entries=len(expected),
            payload_bytes=sum(r['bytes'] for r in self.records),
            allocated_pinned_host_bytes=sum(t.numel()*t.element_size() for t in self.buffers.values()),
            source_gpu_objects_retained=False, scope=SCOPE)
        torch.save(dict(metadata=metadata, records=self.records, tensors=tensors), folder/'fixed_trace.pt')
        control.write_json(folder/'fixed_trace.json', metadata)
        if not complete:
            raise ValueError('incomplete fixed boundary observation')


def validate_args(args):
    control.require(args.action == 'validate' and args.path == 'sparse' and args.selection_dispatch == 'fixed'
        and args.score_execution == 'post' and args.selected_cache == 'backend'
        and args.context_tokens == 4096 and args.steps == args.capacity == STEPS
        and args.layers == [0, 17, 35] and args.threshold == -4 and args.seed == 42
        and args.proof is not None and args.selection_reference is None
        and args.launch_observation == 'none'
        and not any(getattr(args, name) for name in
            ('outer_diagnostics', 'boundary_diagnostics', 'score_diagnostics', 'request_trace')),
        'fixed localization requires the frozen 4K/257 fixed validate and no other observer')


def observed_request(args):
    validate_args(args)
    from transformers import AutoModelForCausalLM
    observation = Observation()
    load = AutoModelForCausalLM.from_pretrained
    before = single.SingleSparse.before_attention

    def load_model(*a, **kw):
        model = load(*a, **kw)
        observation.install(model)
        return model

    def attention(pair, *a, **kw):
        return observation.before_attention(before, pair, *a, **kw)

    request_error = None
    try:
        with patch.object(AutoModelForCausalLM, 'from_pretrained', side_effect=load_model), \
                patch.object(single.SingleSparse, 'before_attention', attention):
            single.run(args)
    except BaseException as error:
        request_error = error
        raise
    finally:
        cleanup_errors = []
        try:
            # Mark both success and failure as observed. check_gate rejects a
            # marked summary as an ordinary proof; the original numerical
            # assertions are still audited separately by the batch controller.
            for name in ('summary.json', 'failure.json'):
                path = args.output/name
                if path.exists():
                    report = control.read_json(path)
                    report['fixed_localization'] = SCHEMA
                    control.write_json(path, report)
        except BaseException as error:
            cleanup_errors.append(error)
        try:
            observation.close(args.output)
        except BaseException as error:
            cleanup_errors.append(error)
        if cleanup_errors:
            target = request_error if request_error is not None else cleanup_errors[0]
            for error in cleanup_errors:
                target.add_note(f'Fixed localization export/cleanup failed: {type(error).__name__}: {error}')
            if request_error is None:
                raise target


def request_main():
    # The original exit receipt encloses observation cleanup too. A broken
    # capture cannot be counted as a recorded numerical failure.
    control.request_main(observed_request)


def load_trace(folder):
    data = torch.load(folder/'fixed_trace.pt', map_location='cpu', weights_only=True)
    meta = control.read_json(folder/'fixed_trace.json')
    control.require(data['metadata'] == meta and meta['schema'] == SCHEMA
        and meta['complete'] and meta['transfers_complete'] and meta['diagnostic_only']
        and meta['steps'] == STEPS and not meta['source_gpu_objects_retained']
        and meta['completed_model_calls'] == list(range(STEPS+1)), 'incomplete/mismatched fixed trace')
    entries = expected_entries()
    control.require([(r['call'], r['endpoint']) for r in data['records']] == entries
        and len(entries) == meta['submitted_entries'] == meta['expected_entries']
        and set(data['tensors']) == {tensor_key(c, n) for c, n in entries}, 'missing/reordered trace values')
    total = 0
    owners = set()
    for row in data['records']:
        call, name = row['call'], row['endpoint']
        value = data['tensors'][tensor_key(call, name)]
        shape, dtype = (PREFILL if call == 0 else DECODE)[name]
        control.require(value.device.type == 'cpu' and tuple(value.shape) == shape and value.dtype == dtype
            and row['shape'] == list(shape) and row['dtype'] == str(dtype)
            and bool(torch.isfinite(value).all()) and row['bytes'] == value.numel()*value.element_size(),
            'invalid trace tensor/metadata')
        owners.add(row['owner_stream'])
        total += row['bytes']
    control.require(len(owners) == 1 and total == meta['payload_bytes'] == meta['allocated_pinned_host_bytes'],
                    'trace owner/copy accounting differs')
    return data


def audit_trace(folder, reference):
    data = load_trace(folder)
    report = control.read_json(folder/('failure.json' if (folder/'failure.json').exists() else 'summary.json'))
    control.require(report.get('fixed_localization') == SCHEMA and report['contract'] == reference['contract'],
                    'trace report is not the frozen fixed contract')
    tokens = report.get('actual_token_ids', report.get('token_ids'))
    actual_inputs = [data['tensors'][tensor_key(c, 'input_ids')].item() for c in range(1, STEPS+1)]
    control.require(tokens == [actual_inputs]
        and data['tensors']['u0/input_ids'].tolist() == [reference['contract']['prefill_token_ids']],
        'trace inputs differ from actual request tokens')
    return dict(complete=True, entries=len(data['records']), payload_bytes=data['metadata']['payload_bytes'],
                scope=SCOPE)


def compare_traces(reference_folder, actual_folder):
    left, right = load_trace(reference_folder), load_trace(actual_folder)
    first_input = next((c for c in range(1, STEPS+1) if not torch.equal(
        left['tensors'][tensor_key(c, 'input_ids')], right['tensors'][tensor_key(c, 'input_ids')])), None)
    first = first_before_feedback = None
    for call, name in expected_entries():
        key = tensor_key(call, name)
        a, b = left['tensors'][key], right['tensors'][key]
        if not torch.equal(a, b):
            row = dict(call=call, endpoint=name, unequal_elements=int((a != b).sum()),
                       max_abs=float((a.float()-b.float()).abs().max()),
                       before_input_feedback=first_input is None or call < first_input)
            if first is None:
                first = row
            if row['before_input_feedback'] and first_before_feedback is None:
                first_before_feedback = row
    return dict(reference=reference_folder.name, actual=actual_folder.name,
        first_different_input_call=first_input, first_observed_difference=first,
        first_observed_before_input_feedback=first_before_feedback,
        scope='Only captured boundaries; intermediate operators, full Prefill/cache operands and '
              'resource effects remain unknown. Equal preceding checkpoints do not prove equal operator inputs.')


def decision(records, root):
    control.require([r['stage'] for r in records] == ['F0', 'F1', 'F2'][:len(records)] and 0 < len(records) <= 3,
                    'fixed localization has at most three F requests')
    if any(r['audit']['status'] == 'SELECTION_DRIFT' for r in records):
        return 'SELECTION_DRIFT', []
    control.require(all(r.get('localization', {}).get('complete') and r['audit']['status'] in
        {'PASS', 'MODEL_FAILED_RECORDED'} for r in records), 'incomplete localization request')
    passed = [r for r in records if r['audit']['status'] == 'PASS']
    failed = [r for r in records if r['audit']['status'] == 'MODEL_FAILED_RECORDED']
    if passed and failed:
        comparison = compare_traces(root/passed[0]['stage'], root/failed[0]['stage'])
        comparison.update(reference_original_gate='PASS', actual_original_gate='MODEL_FAILED_RECORDED')
        return 'PAIRED_FIXED_FAILURE', [comparison]  # Still a failed model, never a repair/PASS.
    comparisons = []
    if len(records) > 1:
        for record in records[1:]:
            comparison = compare_traces(root/records[0]['stage'], root/record['stage'])
            comparison.update(reference_original_gate=records[0]['audit']['status'],
                              actual_original_gate=record['audit']['status'])
            comparisons.append(comparison)
    if len(records) == 3:
        return ('NO_PASSING_REFERENCE' if failed else 'NOT_REPRODUCED'), comparisons
    return 'CONTINUE', comparisons
