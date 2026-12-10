#!/usr/bin/env python3
"""Bounded r28 Full reproducibility diagnosis, never a performance/acceptance run.

The worker retains the original runner and exact gate. Only a complete recorded
own-terminal rejection may be inspected as diagnostic evidence. The separate
audit command cannot turn that rejection into a model PASS.
"""
from __future__ import annotations

import argparse
import gc
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_kvzap_single_path as single
from tools.run_kvzap_minimal_control import read_json, write_json, require, tensor_differences
from tools.run_kvzap_fixed_localization import copy_to_host, tensor_key

SCHEMA = 'kvzap-full-repro-1'
LAYERS = [0, 4, 9, 13, 17, 22, 26, 31, 35]
WATCH = (26, 27, 28, 29, 30, 31, 35)
WINDOW = range(56, 65)
STEPS, CONTEXT, WATCH_POSITION = 130, 192, 251
SCOPE = ('Diagnostic only: pinned same-stream D2H changes submission and traffic; '
         'no new CUDA stream, GPU clone, per-step fence or retained GPU source. '
         'Window U56-64, layers 26-31/35; retained row 251 at layers 31/35 from U60. '
         'The earliest observed difference is a bound, not a first faulty operator. '
         'All original numerical gates and complete request accounting remain.')


def specs(call):
    out = {'input_ids': ((1, CONTEXT if call == 0 else 1), torch.int64)}
    if call == 0:
        return out
    for layer in WATCH:
        prefix = f'layer{layer}/'
        if call in WINDOW:
            for name in ('block_input', 'hidden'):
                out[prefix+name] = ((1, 1, 4096), torch.bfloat16)
            out[prefix+'query'] = ((1, 32, 1, 128), torch.bfloat16)
            for name in ('key', 'value'):
                length = 1 if layer in LAYERS else CONTEXT+call
                out[prefix+name] = ((1, 8, length, 128), torch.bfloat16)
            if layer in LAYERS:
                out[prefix+'attention'] = ((1, 32, 1, 128), torch.bfloat16)
                for name in ('keys', 'values'):
                    out[prefix+'valid_'+name] = ((8, CONTEXT+call, 1, 128), torch.bfloat16)
                if layer in (31, 35):
                    for name in ('keys', 'values'):
                        for h in range(8):
                            out[prefix+f'current_{name}/h{h}'] = ((128,), torch.bfloat16)
        if layer in (31, 35) and call >= 60:
            for name in ('keys', 'values'):
                for h in range(8):
                    out[prefix+f'row251_{name}/h{h}'] = ((128,), torch.bfloat16)
        if call in WINDOW:
            for name in ('o_proj_input', 'o_proj', 'mlp_input', 'mlp', 'block'):
                out[prefix+name] = ((1, 1, 4096), torch.bfloat16)
    return out


def direct_copy(source, destination):
    """Explicit strided views split into contiguous slices; no GPU materialization."""
    require(source.shape == destination.shape and source.dtype == destination.dtype, 'copy layout mismatch')
    if source.is_contiguous():
        copy_to_host(source, destination)
        return 1
    require(source.ndim > 0, 'cannot split scalar')
    return sum(direct_copy(a, b) for a, b in zip(source.unbind(0), destination.unbind(0)))


class Observation:
    def __init__(self):
        self.call, self.owner = -1, None
        self.buffers, self.records, self.handles, self.completed = {}, [], [], []
        self.schemas = {c:specs(c) for c in range(STEPS+1)}
        self.expected = [(c, n) for c in range(STEPS+1) for n in self.schemas[c]]

    def enqueue(self, name, value):
        require(len(self.records) < len(self.expected) and
                self.expected[len(self.records)] == (self.call, name), 'missing/duplicate/reordered observation')
        shape, dtype = self.schemas[self.call][name]
        require(tuple(value.shape) == shape and value.dtype == dtype, f'wrong observed layout: {name}')
        require(torch.cuda.current_stream(value.device) == self.owner, 'observation changed owner stream')
        key = tensor_key(self.call, name)
        copies = direct_copy(value, self.buffers[key])
        self.records.append(dict(call=self.call, endpoint=name, shape=list(value.shape),
            dtype=str(value.dtype), stride=list(value.stride()), data_ptr=value.data_ptr(),
            owner_stream=int(self.owner.cuda_stream), copies=copies, bytes=value.numel()*value.element_size()))

    def install(self, model):
        def begin(module, args, kwargs):
            self.call += 1
            if self.call == 0:
                self.owner = torch.cuda.current_stream(kwargs['input_ids'].device)
                for call, name in self.expected:
                    shape, dtype = self.schemas[call][name]
                    self.buffers[tensor_key(call, name)] = torch.empty(shape, dtype=dtype, pin_memory=True)
            self.enqueue('input_ids', kwargs['input_ids'])

        def end(module, args, output):
            expected = [(self.call, n) for n in self.schemas[self.call]]
            require([(r['call'], r['endpoint']) for r in self.records[-len(expected):]] == expected,
                    'model returned with missing observations')
            self.completed.append(self.call)

        self.handles.extend([model.register_forward_pre_hook(begin, with_kwargs=True),
                             model.register_forward_hook(end)])
        for layer in WATCH:
            block = model.model.layers[layer]
            for module, name, pre in ((block, 'block_input', True),
                    (block.self_attn, 'hidden', True), (block.self_attn.o_proj, 'o_proj_input', True),
                    (block.self_attn.o_proj, 'o_proj', False), (block.mlp, 'mlp_input', True),
                    (block.mlp, 'mlp', False), (block, 'block', False)):
                def before(module, args, kwargs, name=name, layer=layer):
                    if self.call in WINDOW:
                        self.enqueue(f'layer{layer}/{name}', args[0] if args else kwargs['hidden_states'])
                def after(module, args, output, name=name, layer=layer):
                    if self.call in WINDOW:
                        self.enqueue(f'layer{layer}/{name}', output if isinstance(output, torch.Tensor) else output[0])
                self.handles.append(module.register_forward_pre_hook(before, with_kwargs=True) if pre
                                    else module.register_forward_hook(after))

    def native_attention(self, original):
        def wrapped(module, query, key, value, *args, **kwargs):
            if self.call in WINDOW and module.layer_idx in WATCH and module.layer_idx not in LAYERS:
                for name, tensor in zip(('query', 'key', 'value'), (query, key, value)):
                    self.enqueue(f'layer{module.layer_idx}/{name}', tensor)
            return original(module, query, key, value, *args, **kwargs)
        return wrapped

    def backend(self, original, pair, query, key, value, *args, **kwargs):
        watching = pair.layer in WATCH and self.call in WINDOW
        if watching:
            require(pair.call+1 == self.call, 'observer/consumer call differs')
            for name, tensor in zip(('query', 'key', 'value'), (query, key, value)):
                self.enqueue(f'layer{pair.layer}/{name}', tensor)
        output = original(pair, query, key, value, *args, **kwargs)
        if watching:
            self.enqueue(f'layer{pair.layer}/attention', output)
            state = pair.contexts['full'].state
            for name in ('keys', 'values'):
                self.enqueue(f'layer{pair.layer}/valid_{name}', getattr(state,name)[:,:CONTEXT+self.call])
        if pair.layer in (31, 35) and (watching or self.call >= 60):
            state = pair.contexts['full'].state
            positions = ([('current', CONTEXT+self.call-1)] if watching else [])
            if self.call >= 60:
                positions.append(('row251', WATCH_POSITION))
            for label, position in positions:
                for name in ('keys', 'values'):
                    for head in range(8):
                        self.enqueue(f'layer{pair.layer}/{label}_{name}/h{head}', getattr(state, name)[head, position, 0])
        return output

    def close(self, folder):
        for handle in self.handles:
            handle.remove()
        self.handles.clear()
        require(self.owner is not None, 'observation never reached model')
        self.owner.synchronize()  # One tail fence, never read incomplete host transfers.
        complete = ([(r['call'], r['endpoint']) for r in self.records] == self.expected
                    and self.completed == list(range(STEPS+1)))
        metadata = dict(schema=SCHEMA, complete=complete, transfers_complete=True,
            completed_calls=self.completed, entries=len(self.records), expected_entries=len(self.expected),
            payload_bytes=sum(r['bytes'] for r in self.records), copies=sum(r['copies'] for r in self.records),
            source_gpu_objects_retained=False, scope=SCOPE)
        recorded = {tensor_key(r['call'], r['endpoint']): self.buffers[tensor_key(r['call'], r['endpoint'])]
                    for r in self.records}
        torch.save(dict(metadata=metadata, records=self.records, tensors=recorded), folder/'full_trace.pt')
        write_json(folder/'full_trace.json', metadata)
        require(complete, 'incomplete full observation')


def validate_args(args):
    require(args.action in ('validate', 'check') and args.path == 'full' and args.layers == LAYERS
        and args.context_tokens == CONTEXT and args.steps == STEPS and args.capacity == 257
        and args.selected_cache == 'backend' and args.output_views == 'original'
        and args.score_execution == 'post' and args.selection_dispatch == 'generic'
        and args.threshold == -4 and args.seed == 42 and args.proof is not None
        and args.selection_reference is None and args.reviewed_attention_exception is None
        and not args.capture_attention_failure and args.launch_observation == 'none'
        and not any(getattr(args,n) for n in ('request_trace','outer_diagnostics','boundary_diagnostics','score_diagnostics')),
        'requires original nine-layer Full 192/130 functional contract')


def run_request(args, observed=False):
    validate_args(args)
    from transformers import AutoModelForCausalLM
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
    observation = Observation() if observed else None
    resident = {} if args.action == 'check' else None  # Same first reset request as r28.
    load, before = AutoModelForCausalLM.from_pretrained, single.SingleFull.before_attention
    registry = dict(ALL_ATTENTION_FUNCTIONS.items())
    def load_model(*a, **kw):
        model = load(*a, **kw)
        observation.install(model)
        return model
    def backend(pair, *a, **kw):
        return observation.backend(before, pair, *a, **kw)
    error = None
    try:
        if observed:
            for name, function in registry.items():
                ALL_ATTENTION_FUNCTIONS[name] = observation.native_attention(function)
            with patch.object(AutoModelForCausalLM, 'from_pretrained', side_effect=load_model), \
                    patch.object(single.SingleFull, 'before_attention', backend):
                summary = single.run(args, resident=resident)
        else:
            summary = single.run(args, resident=resident)
        if resident is not None:
            start = time.perf_counter_ns()
            gc.collect()
            torch.cuda.current_stream().synchronize()
            refs = resident.pop('_request_refs')
            require(refs and not any(ref() is not None for _,ref in refs), 'request state survived reset')
            elapsed = (time.perf_counter_ns()-start)/1000
            summary['resident_reset'].update(status='PASS',tracked_objects=len(refs),dead_objects=len(refs),
                                             cleanup_wall_us=elapsed)
            summary['request_plus_reset_wall_us'] = summary['request_wall_us']+summary['resident_reset_host_us']+elapsed
            from tools.run_kvzap_paired_measurement import _validate_sample
            from tools.run_kvzap_expansion_validation import CASES
            proof = read_json(args.proof)
            ref = {k:proof[k] for k in ('contract','token_ids','cache_state','cache_handoff','selector_posts')}
            _validate_sample(summary,'full','O',ref,action='check',jit_entries=proof['jit_entries_after'],
                             execution_shape=CASES['short_9'])
            write_json(args.output/'summary.json',summary)
            write_json(args.output/'reset_review.json', dict(status='PASS', tracked=len(refs), dead=len(refs)))
        return summary
    except BaseException as caught:
        error = caught
        raise
    finally:
        if observed:
            for name, function in registry.items():
                ALL_ATTENTION_FUNCTIONS[name] = function
            try:
                for name in ('summary.json','failure.json'):
                    path = args.output/name
                    if path.exists():
                        report = read_json(path)
                        report['full_localization'] = SCHEMA
                        write_json(path, report)
                observation.close(args.output)
            except BaseException as cleanup:
                if error is None:
                    raise
                error.add_note(f'Full observation incomplete: {cleanup}')


def terminal(folder):
    if (folder/'failure.json').exists():
        return torch.load(folder/'failure_terminal.pt',map_location='cpu',weights_only=True)['compared_actual']
    return torch.load(folder/'terminal.pt',map_location='cpu',weights_only=True)


def all_tensors(obj):
    for value in obj.values():
        if isinstance(value,dict): yield from all_tensors(value)
        elif isinstance(value,torch.Tensor): yield value


def audit(folder, reference_path, observed, gpu, exit_code):
    reference = read_json(reference_path)
    single.check_gate(reference,reference['contract'],STEPS)
    receipt = read_json(folder.parent/'run'/f'{folder.name}_return.json')
    failed = (folder/'failure.json').exists()
    require(exit_code == int(failed), 'worker exit differs from retained evidence')
    report = read_json(folder/('failure.json' if failed else 'summary.json'))
    require(receipt['code_root']==str(ROOT) and report['contract']==reference['contract'], 'source/contract mismatch')
    require(report.get('full_localization')==(SCHEMA if observed else None), 'observer marker mismatch')
    require(report['action'] in ('validate','check'), 'not a functional request')
    require(report['device_identity']['uuid'].removeprefix('GPU-')==gpu.removeprefix('GPU-'), 'different GPU')
    require(all(report[k]==reference[k] for k in ('cache_state','cache_handoff')), 'cache contract changed')
    clock=report['request_clock']
    require(clock['end_perf_ns']>clock['start_perf_ns'] and
        abs(report['request_wall_us']-(clock['end_perf_ns']-clock['start_perf_ns'])/1000)<0.001,
        'incomplete request accounting')
    require(not report['frontends'], 'unexpected predictor')
    require([r['layer'] for r in report['results']]==LAYERS, 'missing layers')
    for r in report['results']:
        state=r['terminal']['full']
        require(r['completed_calls']==STEPS and state['phase']=='closed' and state['call']==STEPS
            and state['post_version']==2*STEPS+1, 'incomplete request')
        require(state['accounting']['registered_future_input_views']==0 and state['accounting']['decision_tape_bytes']==0,
                'unexpected future input')
        require((len(r['checks'])==STEPS and all(c['finite'] and c['copied_kv_exact'] and
            c['max_abs_error']<=c['allowed_max_abs_error'] for c in r['checks'])) if report['action']=='validate'
            else not r['checks'] and not r['initial_checks'], 'numerical/oracle gate differs')
    require([r['layer'] for r in report['adapters']]==LAYERS, 'missing adapters')
    for adapter in report['adapters']:
        require(adapter['backend_calls']==STEPS and adapter['native_decode']==0 and adapter['native_prefill']==1
            and adapter['readers']==1 and all(adapter[k]==(STEPS if report['action']=='validate' else 0)
                for k in ('qkv_exact','projection_exact')), 'adapter validation incomplete')
    require(report['generation_checks']==([True]*(STEPS+1) if report['action']=='validate' else []), 'generation checks differ')
    expected=torch.load(reference_path.parent/'terminal.pt',map_location='cpu',weights_only=True)
    actual=terminal(folder)
    require(all(bool(torch.isfinite(t).all()) for t in all_tensors(actual)), 'nonfinite terminal')
    differences=tensor_differences(actual,expected)
    if failed:
        require(receipt['status']=='RAISED' and receipt['error']==dict(report['error'],notes=[])
            and not report.get('snapshot_error') and report['kind']=='own_terminal'
            and report['error']['type']=='AssertionError' and bool(differences), 'not a complete own-terminal rejection')
        require(report['reference_token_ids']==report['actual_token_ids']==reference['token_ids']
            and report['first_difference'] is None and Path(report['reference_summary'])==reference_path,
            'failure trajectory/reference changed')
        require(not (folder/'summary.json').exists(), 'failure has success summary')
        saved=torch.load(folder/'failure_terminal.pt',map_location='cpu',weights_only=True)
        single.compare_terminal(saved['reference'],expected,'failure reference')
    else:
        require(receipt['status']=='RETURNED' and receipt['error'] is None and report['status']=='PASS'
            and report['token_ids']==reference['token_ids'] and not differences, 'success does not match reference')
        if report['action']=='validate':
            single.check_gate(report,reference['contract'],STEPS,full_localization=observed)
        else:
            require(report['resident_reset']['status']=='PASS'
                and read_json(folder/'reset_review.json')['status']=='PASS', 'reset incomplete')
    if observed:
        load_trace(folder,report)
    return dict(status='MODEL_FAILED_RECORDED' if failed else 'PASS', action=report['action'],
        differences=differences, request_clock=report['request_clock'], observed=observed)


def load_trace(folder, report=None):
    data=torch.load(folder/'full_trace.pt',map_location='cpu',weights_only=True)
    m=data['metadata']; require(m==read_json(folder/'full_trace.json') and m['schema']==SCHEMA
        and m['complete'] and m['transfers_complete'] and not m['source_gpu_objects_retained']
        and m['completed_calls']==list(range(STEPS+1)), 'incomplete observation')
    expected=[(c,n) for c in range(STEPS+1) for n in specs(c)]
    require([(r['call'],r['endpoint']) for r in data['records']]==expected
        and set(data['tensors'])=={tensor_key(c,n) for c,n in expected}
        and m['entries']==m['expected_entries']==len(expected), 'trace coverage differs')
    for c,n in expected:
        t=data['tensors'][tensor_key(c,n)]; shape,dtype=specs(c)[n]
        require(t.device.type=='cpu' and tuple(t.shape)==shape and t.dtype==dtype and bool(torch.isfinite(t).all()),
                'invalid trace tensor')
    require(len({r['owner_stream'] for r in data['records']})==1 and
        sum(t.numel()*t.element_size() for t in data['tensors'].values())==m['payload_bytes'], 'trace accounting differs')
    if report is not None:
        tokens=report.get('actual_token_ids',report.get('token_ids'))
        require(tokens==[[data['tensors'][tensor_key(c,'input_ids')].item() for c in range(1,STEPS+1)]]
            and data['tensors']['u0/input_ids'].tolist()==[report['contract']['prefill_token_ids']], 'trace input mismatch')
    return data


def compare_trace(left, right):
    a,b=load_trace(left),load_trace(right)
    first_input=next((c for c in range(STEPS+1) if not torch.equal(a['tensors'][tensor_key(c,'input_ids')],
        b['tensors'][tensor_key(c,'input_ids')])),None)
    rows=[]
    for r in a['records']:
        key=tensor_key(r['call'],r['endpoint']); x,y=a['tensors'][key],b['tensors'][key]
        if not torch.equal(x,y):
            rows.append(dict(call=r['call'],endpoint=r['endpoint'],different=int((x!=y).sum()),
                max_abs=float((x.float()-y.float()).abs().max()),
                before_input_feedback=first_input is None or r['call']<first_input))
    stability={}
    for label,data in (('reference',a),('actual',b)):
        changes=[]; writes=[]
        for layer in (31,35):
            for name,source in (('keys','key'),('values','value')):
                for h in range(8):
                    initial=data['tensors'][f'u60/layer{layer}/row251_{name}/h{h}']
                    written=data['tensors'][f'u60/layer{layer}/{source}'][0,h,0]
                    if not torch.equal(initial,written): writes.append(f'{layer}/{name}/{h}')
                    for c in range(61,STEPS+1):
                        if not torch.equal(initial,data['tensors'][f'u{c}/layer{layer}/row251_{name}/h{h}']):
                            changes.append(dict(layer=layer,field=name,head=h,call=c)); break
        stability[label]=dict(write_mismatches=writes,first_later_changes=changes)
    return dict(reference=str(left),actual=str(right),first_different_input_call=first_input,
        first_observed_difference=rows[0] if rows else None,differences=rows,row251_stability=stability,scope=SCOPE)


def main():
    mode=sys.argv.pop(1)
    if mode in ('plain','observe'):
        from tools.run_kvzap_minimal_control import request_main
        request_main(lambda args: run_request(args,observed=mode=='observe'))
        return
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--gpu',required=True)
    parser.add_argument('--stage')
    parser.add_argument('--exit-code',type=int)
    options=parser.parse_args()
    if mode=='audit':
        result=audit(options.root/options.stage,options.reference,options.stage.startswith('T'),options.gpu,options.exit_code)
        write_json(options.root/options.stage/'audit.json',result)
    elif mode=='review':
        stages=['A1','A2','B1','B2']; records={s:read_json(options.root/s/'audit.json') for s in stages}
        pairs={f'{a}:{b}':tensor_differences(terminal(options.root/a),terminal(options.root/b))
               for a,b in [('A1','A2'),('B1','B2'),('A1','B1'),('A2','B2')]}
        result=dict(status='FAILURE_RECORDED' if any(r['status']!='PASS' for r in records.values()) else 'NOT_REPRODUCED',
            model_validation_pass=all(r['status']=='PASS' for r in records.values()),records=records,pairs=pairs,
            scope='Bounded diagnostic classification, no new accepted proof and no performance.')
        if (options.root/'TB1/audit.json').exists():
            result['observed_records']={s:read_json(options.root/s/'audit.json') for s in ('TA1','TA2','TB1')}
            result['observed_pairs']=[compare_trace(options.root/a,options.root/b) for a,b in [('TA1','TA2'),('TA1','TB1')]]
        write_json(options.root/'study_result.json',result)
    else:
        raise ValueError('unknown diagnosis mode')
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
