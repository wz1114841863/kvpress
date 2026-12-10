"""Observer and rejection semantics; CPU tests are not real-model evidence."""
import copy
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

from tools import run_kvzap_full_repro as repro
from tools import run_kvzap_single_path as single
from tools.run_kvzap_paired_measurement import _validate_sample


def arguments():
    return single.build_parser().parse_args(['validate','--model','/model','--predictor','/predictor',
        '--input-jsonl','/input','--context-tokens','192','--steps','130','--capacity','257',
        '--layers',*map(str,repro.LAYERS),'--path','full','--selected-cache','backend',
        '--proof','/reference/summary.json','--output','/result'])


def test_contract_and_no_performance_or_exception():
    args=arguments(); repro.validate_args(args)
    for name,value in [('action','bench'),('steps',257),('layers',[0,17,35]),
        ('reviewed_attention_exception',Path('/r27')),('request_trace',True),('output_views','cached'),
        ('proof',None),('path','sparse')]:
        changed=copy.copy(args); setattr(changed,name,value)
        with pytest.raises(ValueError,match='original nine-layer'):
            repro.validate_args(changed)


def test_observed_proof_and_samples_rejected_by_ordinary_gates():
    sample={'full_localization':repro.SCHEMA}
    with pytest.raises(ValueError,match='diagnostic'):
        single.check_gate(sample,{},130)
    with pytest.raises(AssertionError,match='performance'):
        _validate_sample(sample,'full','O',{},action='bench',jit_entries=0)


def test_schema_orders_post_write_row_before_oproj_and_keeps_native_history():
    names=list(repro.specs(60))
    assert names.index('layer31/key') < names.index('layer31/attention')
    assert names.index('layer31/attention') < names.index('layer31/current_keys/h0')
    assert names.index('layer31/current_values/h7') < names.index('layer31/row251_keys/h0')
    assert names.index('layer31/row251_values/h7') < names.index('layer31/o_proj_input')
    assert repro.specs(60)['layer27/key'][0]==(1,8,252,128)
    assert repro.specs(60)['layer31/key'][0]==(1,8,1,128)
    assert 'layer31/row251_keys/h0' not in repro.specs(59)
    assert 'layer31/row251_keys/h0' in repro.specs(130)
    assert 'layer31/current_keys/h0' not in repro.specs(65)


def test_explicit_strided_copies_do_not_materialize_or_change_source(monkeypatch):
    calls=[]
    def copy_to_host(a,b):
        assert a.is_contiguous() and b.is_contiguous()
        calls.append(a.data_ptr()); b.copy_(a)
    monkeypatch.setattr(repro,'copy_to_host',copy_to_host)
    pool=torch.arange(2*9*4).reshape(2,9,4)
    source=pool[:,:5].unsqueeze(0); destination=torch.empty(source.shape,dtype=source.dtype)
    original=pool.clone()
    assert repro.direct_copy(source,destination)==2
    assert torch.equal(source,destination) and torch.equal(pool,original)
    assert calls==[pool[h].data_ptr() for h in range(2)]


def test_backend_observes_after_original_write_and_retained_row():
    obs=repro.Observation(); obs.call=60
    rows=[]; obs.enqueue=lambda name,t:rows.append((name,t.clone()))
    state=SimpleNamespace(keys=torch.zeros(8,449,1,128),values=torch.zeros(8,449,1,128))
    pair=SimpleNamespace(layer=31,call=59,contexts={'full':SimpleNamespace(state=state)})
    q,k,v=torch.zeros(1,32,1,128),torch.ones(1,8,1,128),torch.full((1,8,1,128),2.)
    def before(p,q,k,v):
        p.call+=1
        state.keys[:,251,0].copy_(k[0,:,0]);state.values[:,251,0].copy_(v[0,:,0])
        return q
    assert obs.backend(before,pair,q,k,v) is q
    assert rows[0][0]=='layer31/query'
    assert torch.equal(dict(rows)['layer31/row251_keys/h0'],k[0,0,0])
    assert torch.equal(dict(rows)['layer31/current_values/h7'],v[0,7,0])


def test_native_observer_ignores_selected_and_outside_window():
    obs=repro.Observation(); obs.call=60; rows=[]
    obs.enqueue=lambda name,t:rows.append(name)
    output=object(); original=lambda *a,**kw:output
    wrapper=obs.native_attention(original)
    q=k=v=torch.zeros(1)
    assert wrapper(SimpleNamespace(layer_idx=27),q,k,v,None) is output
    assert rows==['layer27/query','layer27/key','layer27/value']
    rows.clear();wrapper(SimpleNamespace(layer_idx=31),q,k,v,None)
    obs.call=55;wrapper(SimpleNamespace(layer_idx=27),q,k,v,None)
    assert not rows


def test_close_preserves_incomplete_capture_and_removes_hooks(tmp_path,monkeypatch):
    monkeypatch.setattr(repro,'STEPS',1)
    monkeypatch.setattr(repro,'specs',lambda c:{'input_ids':((1,1),torch.int64)})
    obs=repro.Observation(); calls=[]
    obs.owner=SimpleNamespace(synchronize=lambda:calls.append('drain'))
    obs.handles=[SimpleNamespace(remove=lambda:calls.append('remove'))]
    with pytest.raises(ValueError,match='incomplete'):
        obs.close(tmp_path)
    assert calls==['remove','drain'] and not obs.handles
    assert repro.read_json(tmp_path/'full_trace.json')['complete'] is False


def test_comparison_separates_bad_write_from_later_overwrite(monkeypatch):
    monkeypatch.setattr(repro,'STEPS',61)
    tensors={f'u{c}/input_ids':torch.tensor([[1]]) for c in range(62)}
    for layer in (31,35):
        for field,source in (('keys','key'),('values','value')):
            tensors[f'u60/layer{layer}/{source}']=torch.zeros(1,8,1,128)
            for head in range(8):
                for call in (60,61):
                    tensors[f'u{call}/layer{layer}/row251_{field}/h{head}']=torch.zeros(128)
    left=dict(tensors=tensors,records=[dict(call=60,endpoint='layer31/row251_keys/h0'),
                                      dict(call=61,endpoint='layer35/row251_values/h1')])
    right=copy.deepcopy(left)
    right['tensors']['u60/layer31/row251_keys/h0'][0]=1
    right['tensors']['u61/layer31/row251_keys/h0'][0]=1
    right['tensors']['u61/layer35/row251_values/h1'][0]=2
    monkeypatch.setattr(repro,'load_trace',lambda folder:left if folder=='a' else right)
    result=repro.compare_trace('a','b')
    assert result['first_observed_difference']['call']==60
    assert result['first_observed_difference']['before_input_feedback']
    assert result['row251_stability']['actual']['write_mismatches']==['31/keys/0']
    assert result['row251_stability']['actual']['first_later_changes']==[
        dict(layer=35,field='values',head=1,call=61)]


def make_trace(folder):
    tensors={}; records=[]
    for c in range(repro.STEPS+1):
        for n,(shape,dtype) in repro.specs(c).items():
            t=torch.ones(shape,dtype=dtype); tensors[repro.tensor_key(c,n)]=t
            records.append(dict(call=c,endpoint=n,owner_stream=1,bytes=t.numel()*t.element_size(),copies=1))
    meta=dict(schema=repro.SCHEMA,complete=True,transfers_complete=True,source_gpu_objects_retained=False,
        completed_calls=list(range(repro.STEPS+1)),entries=len(records),expected_entries=len(records),
        payload_bytes=sum(r['bytes'] for r in records))
    torch.save(dict(metadata=meta,records=records,tensors=tensors),folder/'full_trace.pt')
    repro.write_json(folder/'full_trace.json',meta)


@pytest.mark.parametrize('defect',['nan','missing','order','unfinished','token'])
def test_trace_rejects_missing_invalid_or_incomplete_evidence(tmp_path,monkeypatch,defect):
    monkeypatch.setattr(repro,'STEPS',2)
    monkeypatch.setattr(repro,'specs',lambda c:{'input_ids':((1,1),torch.int64),'x':((1,),torch.float32)})
    make_trace(tmp_path); data=torch.load(tmp_path/'full_trace.pt',weights_only=True)
    report=dict(token_ids=[[1,1]],contract=dict(prefill_token_ids=[1]))
    repro.load_trace(tmp_path,report)
    if defect=='nan':data['tensors']['u1/x'][0]=float('nan')
    if defect=='missing':del data['tensors']['u1/x']
    if defect=='order':data['records'][1:3]=reversed(data['records'][1:3])
    if defect=='unfinished':data['metadata']['transfers_complete']=False
    if defect=='token':data['tensors']['u1/input_ids'][0,0]=2
    torch.save(data,tmp_path/'full_trace.pt');repro.write_json(tmp_path/'full_trace.json',data['metadata'])
    with pytest.raises(ValueError):repro.load_trace(tmp_path,report)


@pytest.mark.skipif(not torch.cuda.is_available(),reason='real CUDA replay/pinned-copy test')
def test_real_replay_pinned_copy_tracks_new_values_without_overwriting_prior_snapshots():
    source=torch.zeros(8,300,1,128,device='cuda',dtype=torch.bfloat16)
    stream=torch.cuda.Stream();stream.wait_stream(torch.cuda.current_stream())
    with torch.cuda.stream(stream):
        for _ in range(3):source.add_(1)
    torch.cuda.current_stream().wait_stream(stream)
    graph=torch.cuda.CUDAGraph()
    with torch.cuda.graph(graph):source.add_(1)
    torch.cuda.synchronize()
    initial=source.cpu()
    snapshots=[]
    for _ in range(3):
        graph.replay()
        host=torch.empty((1,8,252,128),dtype=torch.bfloat16,pin_memory=True)
        repro.direct_copy(source[:,:252,0].unsqueeze(0),host)
        snapshots.append(host)
    torch.cuda.current_stream().synchronize()
    for i,host in enumerate(snapshots,1):
        assert torch.equal(host,(initial[:,:252,0]+i).unsqueeze(0))


def test_observer_cleanup_preserves_original_error_and_restores_dispatch(tmp_path,monkeypatch):
    from transformers import AutoModelForCausalLM
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
    args=arguments();args.output=tmp_path
    before=single.SingleFull.before_attention
    original_loader=AutoModelForCausalLM.from_pretrained
    registry=dict(ALL_ATTENTION_FUNCTIONS.items())
    caught=AssertionError('original model rejection')
    def fail(*a,**kw):raise caught
    monkeypatch.setattr(single,'run',fail)
    with pytest.raises(AssertionError,match='original model') as error:
        repro.run_request(args,observed=True)
    assert error.value is caught and any('observation incomplete' in n for n in caught.__notes__)
    assert dict(ALL_ATTENTION_FUNCTIONS.items())==registry
    assert single.SingleFull.before_attention is before
    assert AutoModelForCausalLM.from_pretrained==original_loader
