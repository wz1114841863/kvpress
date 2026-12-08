"""Descriptive r22 O/M0/M1 analysis from raw summaries and Host sidecars, CPU only."""
from collections import defaultdict
import json
from pathlib import Path
import statistics as st

base=Path(__file__).resolve().parent
root=base/'received'
read=lambda p:json.loads(p.read_text())
def stats(values):
    return dict(n=len(values),mean=st.mean(values),median=st.median(values),min=min(values),max=max(values))
def union(intervals):
    end=None;total=0
    for a,b in sorted(intervals):
        if end is None or a>=end:total+=b-a;end=b
        elif b>end:total+=b-end;end=b
    return total

aggregate=read(root/'host_study_analysis.json')
ordinary=defaultdict(list);points=[];stage_values=defaultdict(list);checks=defaultdict(list);group_o={}
for seq in aggregate['sequences']:
    v,g=seq['variant'],seq['group']
    raw=read(root/seq['label']/'sequence_summary.json')
    group_o[g,v]=[]
    for i,request in enumerate(raw['rows']):
        if request['role']!='measured':continue
        mode=request['mode'];folder=root/seq['label']/f'{i:02d}_measured_{v}_{mode}'
        s=read(folder/'summary.json')
        phase={p:s['timing'][p]['wall_us']/1000 for p in ('setup','prefill','decode','finish')}
        ledger=dict(phase,request=s['request_wall_us']/1000,request_plus_reset=s['request_plus_reset_wall_us']/1000)
        if mode=='none':
            ordinary[v].append(ledger);group_o[g,v].append(ledger);continue
        side=read(folder/'launch_observation.json');rows=side['spans'];saved=read(folder/'host_analysis.json')
        for r in rows:stage_values[v,mode,r['stage']].append((r['end_perf_ns']-r['start_perf_ns'])/1000)
        lookup=defaultdict(list)
        for r in rows:lookup[r['layer'],r['call'],r['stage']].append(r)
        for c in saved['cases']:
            l,t=c['layer'],c['call'];origin=lookup[l,t,'o_proj'][0];successor=lookup[l,t,'successor_norm'][0]
            a,b=origin['end_perf_ns'],successor['start_perf_ns']
            inside=[r for r in rows if r['layer']==l and r['call']==t and a<=r['start_perf_ns']<=r['end_perf_ns']<=b]
            # Independently subtract direct children, rather than the analyzer's sweep.
            exclusive=defaultdict(int)
            for r in inside:
                child_intervals=[(q['start_perf_ns'],q['end_perf_ns']) for q in inside if q['parent_id']==r['id']]
                exclusive[r['stage']+'_exclusive']+=r['end_perf_ns']-r['start_perf_ns']-union(child_intervals)
            exclusive['unobserved_host_gap']=b-a-union([(r['start_perf_ns'],r['end_perf_ns']) for r in inside])
            assert dict(exclusive)==c['exclusive_host_ns'] and sum(exclusive.values())==b-a
            for n,r in enumerate(lookup[l,t,'check_decode']):checks[v,n+1].append((r['end_perf_ns']-r['start_perf_ns'])/1000)
            cpu=successor['start_thread_ns']-origin['end_thread_ns']
            envelope_max=successor['start_after_perf_ns']-origin['end_before_perf_ns']
            points.append(dict(group=g,variant=v,mode=mode,layer=l,call=t,host_us=(b-a)/1000,
                thread_cpu_us=cpu/1000,thread_clock_wall_envelope_max_us=envelope_max/1000,
                exclusive_us={k:v/1000 for k,v in exclusive.items()},
                next_consumer_us=None if c['next_consumer_host_ns'] is None else c['next_consumer_host_ns']/1000,
                consumer_to_backend_us=None if c['consumer_exit_to_backend_ns'] is None else c['consumer_exit_to_backend_ns']/1000))
assert len(points)==108
ordinary_stats={v:{k:stats([x[k] for x in rs]) for k in rs[0]} for v,rs in ordinary.items()}
local_stats=[]
for g in (0,1):
    for v in ('fixed_graph','post_aux_graph','post_aux_after_ffn_graph'):
        for mode in ('host_m0','host_m1'):
            rs=[p for p in points if (p['group'],p['variant'],p['mode'])==(g,v,mode)]
            local_stats.append(dict(group=g,variant=v,mode=mode,host_us=stats([p['host_us'] for p in rs]),
                exclusive_mean_us={k:st.mean(p['exclusive_us'].get(k,0) for p in rs) for k in {k for p in rs for k in p['exclusive_us']}}))
perturb=[]
for p in aggregate['comparisons']:
    g,v=p['group'],p['variant'];o=group_o[g,v]
    assert p['ordinary_mean']['request_ms']==st.mean(x['request'] for x in o)
    deltas=p['m1_minus_m0']
    for d in deltas:
        a=next(x for x in points if (x['group'],x['variant'],x['mode'],x['layer'],x['call'])==(g,v,'host_m0',d['layer'],d['call']))
        b=next(x for x in points if (x['group'],x['variant'],x['mode'],x['layer'],x['call'])==(g,v,'host_m1',d['layer'],d['call']))
        assert abs((b['host_us']-a['host_us'])*1000-d['successor_entry_span_ns'])<1e-6
    perturb.append(dict(group=g,variant=v,ordinary_request_drift_ms=o[1]['request']-o[0]['request'],
        request_percent={m:p['perturbation_ms'][m]['request_ms']/p['ordinary_mean']['request_ms']*100 for m in ('host_m0','host_m1')},
        local_m1_minus_m0_us=stats([d['successor_entry_span_ns']/1000 for d in deltas]),
        m1_setup_vs_o_ms=p['perturbation_ms']['host_m1']['setup_ms']))
contrasts=[]
for g in (0,1):
    for candidate,control in (('post_aux_graph','fixed_graph'),('post_aux_after_ffn_graph','post_aux_graph')):
        contrasts.append(dict(group=g,candidate=candidate,control=control,
            ordinary_decode_ms=st.mean(x['decode'] for x in group_o[g,candidate])-st.mean(x['decode'] for x in group_o[g,control]),
            ordinary_request_ms=st.mean(x['request'] for x in group_o[g,candidate])-st.mean(x['request'] for x in group_o[g,control]),
            local_us={m:st.mean(p['host_us'] for p in points if (p['group'],p['variant'],p['mode'])==(g,candidate,m))-
                st.mean(p['host_us'] for p in points if (p['group'],p['variant'],p['mode'])==(g,control,m)) for m in ('host_m0','host_m1')}))
# Preserve the long consumer span and locate its unlabelled prefix without blaming wait_event.
path=next((root/'g0_post_aux_graph_host').glob('*host_m1/launch_observation.json'))
rs=read(path)['spans'];outer=max((r for r in rs if r['stage']=='before_consumer'),key=lambda r:r['end_perf_ns']-r['start_perf_ns'])
children=[r for r in rs if outer['start_perf_ns']<=r['start_perf_ns'] and r['end_perf_ns']<=outer['end_perf_ns']]
owner=next(r for r in children if r['stage']=='consumer_owner_check');wait=next(r for r in children if r['stage']=='consumer_wait')
outlier=dict(group=0,variant='post_aux_graph',mode='host_m1',layer=outer['layer'],call=outer['call'],
    span_us=(outer['end_perf_ns']-outer['start_perf_ns'])/1000,
    prefix_before_owner_check_us=(owner['start_perf_ns']-outer['start_perf_ns'])/1000,
    wait_event_host_us=(wait['end_perf_ns']-wait['start_perf_ns'])/1000,
    thread_cpu_us=(outer['end_thread_ns']-outer['start_thread_ns'])/1000,
    attribution='Unlabelled prefix includes observer/wrapper/runtime work before the first original owner check; GC/scheduling cause Unknown. Not GPU wait duration.')
report=dict(status='OFFLINE_RECOMPUTED_DESCRIPTIVE_ONLY',ordinary=ordinary_stats,local=local_stats,
    perturbation=perturb,contrasts=contrasts,checks=[dict(variant=k[0],ordinal=k[1],us=stats(v)) for k,v in checks.items()],
    stage_stats=[dict(variant=k[0],mode=k[1],stage=k[2],us=stats(v)) for k,v in stage_values.items()],
    consumer_outlier=outlier,points=points,
    scope='All samples retained. Two request groups, not 18 independent replicates. Ordinary anchors are not paired Full speedup evidence. Host scopes include observer perturbation; no per-step or critical-path extrapolation.')
(base/'local_host_review.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({k:report[k] for k in ('status','contrasts','checks','consumer_outlier')},indent=2))
