"""Expansion must preserve independent shape, lifecycle and no-oracle gates."""
import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_kvzap_single_path import host_submit_sample
from tools.run_kvzap_expansion_validation import CASES, LAYER_SETS, request_args
from tools.run_kvzap_paired_measurement import _validate_sample


def sample_for(case, variant):
    context, layers, steps = CASES[case]
    sample, _ = host_submit_sample('post_aux_deferred')
    sample['contract'] = dict(path='full' if variant == 'full' else 'sparse',
        context_tokens=context, layers=list(layers), capacity=257, threshold=-4, window=128,
        selected_cache_ownership='backend_after_prefill')
    if variant == 'fixed':
        sample['contract']['selection_dispatch'] = 'fixed_single_fused_w128_v1'
    sample.update(steps=steps, selector_posts=0 if variant == 'full' else len(layers)*(steps+1))
    row, adapter, front = (copy.deepcopy(sample[field][0]) for field in ('results', 'adapters', 'frontends'))
    row['completed_calls'] = steps
    terminal = row['terminal'].pop('sparse')
    terminal.update(call=steps, post_version=2*steps+1)
    row['terminal'][sample['contract']['path']] = terminal
    adapter['backend_calls'] = steps
    front.update(post_call=steps, cursor=steps % 128, decode_posts=steps, fused_maturity_launches=steps)
    sample['results'] = [dict(copy.deepcopy(row), layer=layer) for layer in layers]
    sample['adapters'] = [dict(adapter, layer=layer) for layer in layers]
    sample['frontends'] = [] if variant == 'full' else [dict(front, layer=layer) for layer in layers]
    ref = {key: copy.deepcopy(sample[key]) for key in
           ('contract', 'token_ids', 'cache_state', 'cache_handoff', 'selector_posts')}
    return sample, ref


@pytest.mark.parametrize('case', CASES)
@pytest.mark.parametrize('variant', ['full', 'fixed'])
def test_expansion_contract_accepts_each_complete_shape(case, variant):
    sample, ref = sample_for(case, variant)
    _validate_sample(sample, variant, 'O', ref, action='bench', jit_entries=['compiled'],
                     execution_shape=CASES[case])


@pytest.mark.parametrize('fault', ['layer', 'frontend', 'call', 'cursor', 'oracle', 'future',
                                  'reset', 'tokens', 'jit', 'billing', 'candidate', 'capacity'])
def test_expansion_rejects_incomplete_or_changed_execution(fault):
    sample, ref = sample_for('l36_c16384', 'fixed')
    if fault == 'layer': sample['adapters'][-1]['layer'] = 0
    if fault == 'frontend': sample['frontends'][-1]['layer'] = 0
    if fault == 'call': sample['results'][-1]['terminal']['sparse']['call'] = 256
    if fault == 'cursor': sample['frontends'][-1]['cursor'] = 0
    if fault == 'oracle': sample['frontends'][-1]['validation_oracle'] = True
    if fault == 'future': sample['results'][-1]['terminal']['sparse']['accounting']['registered_future_input_views'] = 1
    if fault == 'reset': sample['resident_reset']['dead_objects'] -= 1
    if fault == 'tokens': sample['token_ids'] = [[2]]
    if fault == 'jit': sample['jit_entries_after'] = ['compiled', 'new']
    if fault == 'billing': sample['request_plus_reset_wall_us'] -= 1
    if fault == 'candidate': sample['contract']['score_execution'] = 'post_aux_deferred'
    if fault == 'capacity': sample['contract']['capacity'] = 130
    with pytest.raises(AssertionError):
        _validate_sample(sample, 'fixed', 'O', ref, action='bench', jit_entries=['compiled'],
                         execution_shape=CASES['l36_c16384'])


def test_expansion_requires_explicit_opt_in_and_independent_expected_shape():
    sample, ref = sample_for('l36_c16384', 'fixed')
    for shape in (None, CASES['l3_c4096']):
        with pytest.raises(AssertionError):
            _validate_sample(sample, 'fixed', 'O', ref, action='bench', jit_entries=['compiled'],
                             execution_shape=shape)


def test_nested_layers_and_request_proofs_preserve_anchors(tmp_path):
    previous = set()
    for count, layers in LAYER_SETS.items():
        assert len(layers) == len(set(layers)) == count and previous <= set(layers)
        previous = set(layers)
    options = SimpleNamespace(root=tmp_path, model=Path('/model'), predictor=Path('/predictor'),
                              input_jsonl=Path('/input'), anchor_root=Path('/anchor'))
    for case in CASES:
        options.case = case
        for variant in ('full', 'fixed'):
            args = request_args(options, variant, 'validate', tmp_path / 'output')
            assert (args.context_tokens, tuple(args.layers), args.steps) == CASES[case]
            assert args.capacity == 257 and args.output_views == 'original' and args.score_execution == 'post'
            assert (args.proof is not None) == (case in {'short_3', 'l3_c4096'})
            checked = request_args(options, variant, 'check', tmp_path / 'output')
            assert checked.proof == tmp_path / case / f'{variant}_validate/summary.json'


def test_reviewed_exception_routes_only_to_36_layer_4k_full(tmp_path):
    options=SimpleNamespace(root=tmp_path,model=Path('/model'),predictor=Path('/predictor'),
        input_jsonl=Path('/input'),anchor_root=Path('/anchor'),reviewed_attention_exception=Path('/r27/capture'))
    for case in CASES:
        options.case=case
        for variant in ('full','fixed'):
            for action in ('validate','check'):
                args=request_args(options,variant,action,tmp_path/'out')
                assert (args.reviewed_attention_exception is not None) == (case=='l36_c4096' and variant=='full')
    sample,ref=sample_for('l36_c4096','full')
    sample['contract']['reviewed_attention_exception']='r27-full-l34-u251-exact-v1'
    with pytest.raises(AssertionError,match='not performance'):
        _validate_sample(sample,'full','O',ref,action='bench',jit_entries=['compiled'],
                         execution_shape=CASES['l36_c4096'])


def test_explicit_y_reference_only_changes_nine_layer_full_validate(tmp_path):
    options=SimpleNamespace(root=tmp_path,model=Path('/model'),predictor=Path('/predictor'),
        input_jsonl=Path('/input'),anchor_root=Path('/anchor'),
        short_nine_full_reference=Path('/r26/short_9/full_validate/summary.json'))
    for case in CASES:
        options.case=case
        for variant in ('full','fixed'):
            for action in ('validate','check'):
                args=request_args(options,variant,action,tmp_path/'out')
                if action=='check':
                    assert args.proof==tmp_path/case/f'{variant}_validate/summary.json'
                elif case=='short_9' and variant=='full':
                    assert args.proof==options.short_nine_full_reference
                elif case in {'short_3','l3_c4096'}:
                    size='short' if case=='short_3' else 'long'
                    assert args.proof==Path('/anchor')/size/f'{variant}_validate/summary.json'
                else:
                    assert args.proof is None
                assert args.output_views=='original' and args.score_execution=='post'


def test_y_reference_does_not_relax_exact_terminal_gate():
    import torch
    from tools.run_kvzap_single_path import compare_terminal
    reference={'logits':torch.zeros(1,dtype=torch.bfloat16)}
    compare_terminal({'logits':reference['logits'].clone()},reference,'Y')
    with pytest.raises(AssertionError,match='terminal logits differs'):
        compare_terminal({'logits':torch.ones(1,dtype=torch.bfloat16)},reference,'Y')


def recorded_sample():
    from tools.run_kvzap_single_path import first_token_difference
    sample, ref = sample_for('short_18', 'full')
    sample['action'] = 'check'
    sample['numerical_policy'] = 'record'
    sample['token_ids'] = [[2]]
    sample['numerical_differences'] = [dict(kind='own_trajectory',
        first_difference=first_token_difference(sample['token_ids'], ref['token_ids']),
        differing_tokens=1)]
    sample['status'] = 'COMPLETED_WITH_NUMERICAL_DIFFERENCES'
    sample['numerical_validation'] = dict(status=sample['status'], original_gate_pass=False, difference_count=1)
    return sample, ref


def check_recorded(sample, ref, **kwargs):
    _validate_sample(sample, 'full', 'O', ref, action='check', jit_entries=['compiled'],
                     execution_shape=CASES['short_18'], allow_numerical_differences=True, **kwargs)


def test_expansion_recorded_trajectory_can_finish_without_claiming_pass():
    sample, ref = recorded_sample()
    check_recorded(sample, ref)
    assert sample['status'] != 'PASS' and sample['numerical_validation']['original_gate_pass'] is False


@pytest.mark.parametrize('fault', ['status', 'count', 'record', 'first', 'extent', 'reset', 'future', 'oracle', 'billing'])
def test_numeric_continuation_keeps_structural_and_accounting_gates(fault):
    sample, ref = recorded_sample()
    if fault == 'status': sample['status'] = 'PASS'
    if fault == 'count': sample['numerical_validation']['difference_count'] = 2
    if fault == 'record': sample['numerical_differences'][0]['kind'] = 'own_terminal'
    if fault == 'first': sample['numerical_differences'][0]['first_difference']['token_1based'] += 1
    if fault == 'extent': sample['token_ids'][0].append(3)
    if fault == 'reset': sample['resident_reset']['dead_objects'] -= 1
    if fault == 'future': sample['results'][0]['terminal']['full']['accounting']['registered_future_input_views'] = 1
    if fault == 'oracle': sample['generation_checks'] = [True]
    if fault == 'billing': sample['request_plus_reset_wall_us'] -= 1
    with pytest.raises(AssertionError):
        check_recorded(sample, ref)


def test_numeric_continuation_cannot_leak_into_ordinary_performance_or_strict_checks():
    sample, ref = recorded_sample()
    with pytest.raises(AssertionError, match='explicit functional acceptance'):
        _validate_sample(sample, 'full', 'O', ref, action='check', jit_entries=['compiled'],
                         execution_shape=CASES['short_18'])
    with pytest.raises(AssertionError, match='functional expansion'):
        _validate_sample(sample, 'full', 'O', ref, action='bench', jit_entries=['compiled'],
                         execution_shape=CASES['short_18'], allow_numerical_differences=True)


def test_expansion_record_mode_preserves_execution_and_replaces_sample_exception(tmp_path):
    options = SimpleNamespace(root=tmp_path, model=Path('/model'), predictor=Path('/predictor'),
        input_jsonl=Path('/input'), anchor_root=Path('/anchor'), numerical_policy='record',
        reviewed_attention_exception=Path('/r27/capture'))
    for case in CASES:
        options.case = case
        for variant in ('full', 'fixed'):
            for action in ('validate', 'check'):
                args = request_args(options, variant, action, tmp_path/'out')
                assert args.numerical_policy == 'record'
                assert args.reviewed_attention_exception is None
                assert args.output_views == 'original' and args.score_execution == 'post'
                assert (args.context_tokens, tuple(args.layers), args.steps) == CASES[case]


def test_expansion_review_recomputes_saved_differences_and_rejects_missing_ledger(tmp_path, monkeypatch):
    import json
    import torch
    import tools.run_kvzap_expansion_validation as expansion
    from tools.run_kvzap_single_path import compare_terminal_numeric
    options = SimpleNamespace(root=tmp_path, case='short_18', numerical_policy='record')
    directory = tmp_path / options.case
    reference_tensor = {'logits': torch.zeros(1, dtype=torch.bfloat16)}
    references = {}
    for variant in ('full', 'fixed'):
        _, references[variant] = sample_for(options.case, variant)
        folder = directory / f'{variant}_validate'
        folder.mkdir(parents=True)
        torch.save(reference_tensor, folder/'terminal.pt')
        (folder/'summary.json').write_text(json.dumps(dict(status='PASS')))
    monkeypatch.setattr(expansion, 'reference', lambda options, variant: (references[variant], ['compiled']))
    reset_rows = []
    for index, variant in enumerate(expansion.RESET_ORDER):
        sample, _ = sample_for(options.case, variant)
        sample.update(action='check', numerical_policy='record', numerical_differences=[])
        actual = {'logits': reference_tensor['logits'].clone()}
        if index == 0:
            actual['logits'][0] = 1
            sample['numerical_differences'] = [dict(kind='own_terminal',
                differences=compare_terminal_numeric(actual, reference_tensor))]
        sample['status'] = 'COMPLETED_WITH_NUMERICAL_DIFFERENCES' if index == 0 else 'PASS'
        sample['numerical_validation'] = dict(status=sample['status'], original_gate_pass=index != 0,
            difference_count=len(sample['numerical_differences']))
        folder = directory / 'reset_check' / f'{index:02d}_{variant}'
        folder.mkdir(parents=True)
        torch.save(actual, folder/'terminal.pt')
        (folder/'summary.json').write_text(json.dumps(sample))
        reset_rows.append(dict(index=index, variant=variant, status=sample['status']))
    (directory/'reset_check/result.json').write_text(json.dumps(dict(
        status='COMPLETED_WITH_NUMERICAL_DIFFERENCES', rows=reset_rows)))
    expansion.review_case(options)
    result = json.loads((directory/'validation_review.json').read_text())
    assert result['status'] == 'COMPLETED_WITH_NUMERICAL_DIFFERENCES'
    assert result['finite_terminal_tensors'] == 4
    assert 'finite_exact_terminal_tensors' not in result
    summary_path = directory/'reset_check/00_full/summary.json'
    summary = json.loads(summary_path.read_text())
    summary['numerical_differences'][0]['differences'] = []
    summary_path.write_text(json.dumps(summary))
    with pytest.raises(AssertionError, match='terminal differences'):
        expansion.review_case(options)


def measurement_sample(case, variant, action='bench'):
    s,ref=sample_for(case,variant)
    s.update(action=action,numerical_policy='record',numerical_differences=[],
        numerical_validation=dict(status='PASS',original_gate_pass=True,difference_count=0),
        expansion_measurement=True,terminal_inspection='all_fields_after_request',post_request_validation_us=17.)
    s['request_plus_validation_and_reset_wall_us']=s['request_plus_reset_wall_us']+17.
    if action=='memory':
        point=dict(allocated_bytes=100,reserved_bytes=120,peak_allocated_bytes=200,peak_reserved_bytes=240)
        s['memory']={name:dict(point) for name in ('before_request','after_prefill','after_decode','after_finish')}
        s['memory'].update(request_peak_allocated_bytes=200,request_peak_reserved_bytes=240)
    return s,ref


def test_expansion_pair_schedule_is_balanced_and_limited():
    from tools.run_kvzap_paired_measurement import expansion_schedule
    from collections import Counter
    for b in range(6):
        schedule=expansion_schedule(b)
        formal=[v for r,v,m in schedule if r=='formal']
        assert Counter(formal)=={'full':2,'fixed':2}
        assert sum(i for i,v in enumerate(formal) if v=='full')==sum(i for i,v in enumerate(formal) if v=='fixed')
        assert len(schedule)==6 and all(m=='O' for _,_,m in schedule)
    assert expansion_schedule(0)[2][1]!=expansion_schedule(1)[2][1]
    with pytest.raises(ValueError):expansion_schedule(6)


@pytest.mark.parametrize('case',['l3_c4096','l36_c4096','l3_c16384','l36_c16384'])
@pytest.mark.parametrize('action',['bench','memory'])
def test_expansion_measurement_requires_optin_and_separates_memory(case,action):
    s,ref=measurement_sample(case,'fixed',action)
    kwargs=dict(action=action,jit_entries=['compiled'],execution_shape=CASES[case],allow_numerical_differences=True)
    _validate_sample(s,'fixed','O',ref,**kwargs,expansion_measurement=True)
    with pytest.raises(AssertionError):_validate_sample(s,'fixed','O',ref,**kwargs)
    if action=='bench':s['memory']={'unwanted':True}
    else:s['memory']['request_peak_allocated_bytes']=100
    with pytest.raises(AssertionError):_validate_sample(s,'fixed','O',ref,**kwargs,expansion_measurement=True)


@pytest.mark.parametrize('fault',['context','layers','steps','inspection','bill','nan','resource_state','oracle'])
def test_expansion_measurement_rejects_changed_scope_or_accounting(fault):
    s,ref=measurement_sample('l36_c16384','full')
    shape=list(CASES['l36_c16384'])
    if fault=='context':shape[0]=32768
    if fault=='layers':shape[1]=LAYER_SETS[18]
    if fault=='steps':shape[2]=4096
    if fault=='inspection':s['terminal_inspection']='none'
    if fault=='bill':s['request_plus_validation_and_reset_wall_us']-=1
    if fault=='nan':s['post_request_validation_us']=float('nan')
    if fault=='resource_state':s['resident_reset']['dead_objects']=0
    if fault=='oracle':s['generation_checks']=[True]
    with pytest.raises(AssertionError):
        _validate_sample(s,'full','O',ref,action='bench',jit_entries=['compiled'],execution_shape=shape,
                         allow_numerical_differences=True,expansion_measurement=True)


def test_expansion_measurement_retains_numeric_failures_without_dropping_samples():
    from tools.run_kvzap_single_path import first_token_difference
    s,ref=measurement_sample('l36_c4096','fixed')
    s['token_ids']=[[99]]
    s['numerical_differences']=[dict(kind='own_trajectory',first_difference=first_token_difference(s['token_ids'],ref['token_ids']),differing_tokens=1)]
    s['status']='COMPLETED_WITH_NUMERICAL_DIFFERENCES'
    s['numerical_validation']=dict(status=s['status'],original_gate_pass=False,difference_count=1)
    _validate_sample(s,'fixed','O',ref,action='bench',jit_entries=['compiled'],execution_shape=CASES['l36_c4096'],
                     allow_numerical_differences=True,expansion_measurement=True)


def test_expansion_analysis_uses_six_block_means_and_separate_memory(tmp_path):
    import json
    import tools.run_kvzap_expansion_validation as exp
    from tools.run_kvzap_paired_measurement import expansion_schedule
    options=SimpleNamespace(root=tmp_path/'new',evidence_root=tmp_path/'evidence',case='l3_c4096')
    folder=options.root/options.case;folder.mkdir(parents=True)
    ep=options.evidence_root/options.case;ep.mkdir(parents=True)
    (ep/'validation_review.json').write_text(json.dumps(dict(status='PASS')))
    refs={v:measurement_sample(options.case,v)[1] for v in ('full','fixed')}
    for v in refs:
        p=folder/f'{v}_first_jit';p.mkdir()
        (p/'summary.json').write_text(json.dumps(dict(contract=refs[v]['contract'],status='PASS',action='first_jit',steps=1,jit_entries_before=0,jit_entries_after=['compiled'])))
    schedules={'reset_check':expansion_schedule()}
    schedules.update({f'block_{b}':expansion_schedule(b) for b in range(6)})
    schedules.update({f'memory_{v}_{r}':[('warmup',v,'O'),('memory',v,'O')] for v in refs for r in (0,1)})
    for name,schedule in schedules.items():
        p=folder/name;p.mkdir();rows=[]
        for index,(role,v,mode) in enumerate(schedule):
            action='check' if role=='check' else 'memory' if role=='memory' else 'bench'
            s,_=measurement_sample(options.case,v,action)
            if v=='fixed':
                s['timing']['decode']['wall_us']-=.25
                s['request_wall_us']-=.25
                s['request_plus_reset_wall_us']-=.25
                s['request_plus_validation_and_reset_wall_us']-=.25
            s.update(resident_model_reused=index>0,model_tokenizer_setup_us=0 if index>0 else 5)
            for layer in s['results']:
                layer['terminal'][s['contract']['path']]['state']=dict(kv_pool_bytes=1024,live_kv_payload_bytes=512)
            dest=p/f'{index:02d}_{role}_{v}_{mode}';dest.mkdir()
            (dest/'summary.json').write_text(json.dumps(s))
            rows.append(dict(index=index,role=role,variant=v,mode=mode,summary=str(dest/'summary.json')))
        (p/'sequence_summary.json').write_text(json.dumps(dict(status='PASS',rows=rows,
            schedule=[dict(role=a,variant=b,mode=c) for a,b,c in schedule],formal_requests=sum(a=='formal' for a,_,_ in schedule),
            warmup_requests=sum(a=='warmup' for a,_,_ in schedule),sequence_wall_us=1000,model_setup_us=5)))
    result=exp.analyze_measurement(options,refs)
    assert result['formal_requests']==24 and len(result['memory'])==4
    assert result['metrics']['decode']['fixed_minus_full']['mean_ms']==pytest.approx(-.00025)
    assert result['metrics']['decode']['fixed_minus_full']['faster_blocks']==6
    p=folder/'block_5/sequence_summary.json';broken=json.loads(p.read_text());broken['rows'].pop();p.write_text(json.dumps(broken))
    with pytest.raises(AssertionError,match='incomplete'):
        exp.analyze_measurement(options,refs)


def test_expansion_sequence_routes_O_memory_and_restores_every_request(tmp_path,monkeypatch):
    import json,weakref,torch
    from tools import run_kvzap_single_path as single
    from tools.run_kvzap_paired_measurement import run_sequence
    folder=tmp_path/'task';folder.mkdir();evidence=tmp_path/'proof';evidence.mkdir()
    refs={}
    for variant in ('full','fixed'):
        _,refs[variant]=measurement_sample('l3_c4096',variant)
        p=evidence/f'{variant}_validate';p.mkdir();(p/'summary.json').write_text(json.dumps(refs[variant]))
        p=folder/f'{variant}_first_jit';p.mkdir();(p/'summary.json').write_text(json.dumps(dict(status='PASS',contract=refs[variant]['contract'],jit_entries_after=['compiled'])))
        (folder/f'triton_{variant}').mkdir()
    base=single.build_parser().parse_args(['check','--path','full','--output',str(tmp_path/'unused'),'--model','/model','--predictor','/predictor','--input-jsonl','/input'])
    base.context_tokens,base.layers,base.steps=4096,[0,17,35],257
    base.numerical_policy='record'
    observed=[]
    class Request:pass
    def fake_run(args,resident):
        v='full' if args.path=='full' else 'fixed'
        s,_=measurement_sample('l3_c4096',v,args.action)
        s.update(resident_model_reused=bool(resident.get('model')),model_tokenizer_setup_us=0 if resident.get('model') else 5)
        s['resident_reset']['status']='BINDINGS_RESTORED'
        resident['model']=True
        obj=Request();resident['_request_refs']=[('request',weakref.ref(obj))]
        args.output.mkdir(parents=True)
        observed.append((args.action,v,args.expansion_measurement))
        return s
    monkeypatch.setattr(single,'run',fake_run)
    monkeypatch.setattr(torch.cuda,'current_stream',lambda:SimpleNamespace(synchronize=lambda:None))
    report=run_sequence(base,task_root=folder,evidence_root=evidence,block=0,expansion=True)
    assert report['formal_requests']==4 and report['warmup_requests']==2 and len(observed)==6
    assert all(action=='bench' and flag for action,_,flag in observed)
    observed.clear()
    run_sequence(base,task_root=folder,evidence_root=evidence,expansion=True,memory_variant='fixed',memory_repeat=0)
    assert observed==[('bench','fixed',True),('memory','fixed',True)]
    observed.clear()
    run_sequence(base,task_root=folder,evidence_root=evidence,expansion=True)
    assert observed==[('check',v,False) for v in ('full','fixed','full','fixed')]
