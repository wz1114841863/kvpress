"""Evidence summaries of the frozen O/M/T run; no latency decomposition by kernel sum."""
from collections import Counter
import json
from pathlib import Path
import statistics as st
import sys

base=Path(__file__).resolve().parent;root=base/'received'
remote=Path(json.loads((base/'remote_completion.json').read_text())['root'])
source=Path((base/'audit_source_path.txt').read_text().strip());sys.path.insert(0,str(source))
from tools.analyze_kvzap_launch_trace import read_activity,host_alignment,assign_apis,correlate,_in
from tools.run_kvzap_launch_observation import SPARSE

def read(p):return json.loads(p.read_text())
def local(p):return root/Path(p).relative_to(remote)
def stats(x):return dict(n=len(x),mean=st.mean(x),median=st.median(x),min=min(x),max=max(x),values=x)
def phases(p):
 s=read(p)
 r={k:s['timing'][k]['wall_us']/1000 for k in ('setup','prefill','decode','finish')}
 r.update(request=s['request_wall_us']/1000,request_plus_reset=s['request_plus_reset_wall_us']/1000)
 r['decode_finish']=r['decode']+r['finish']
 r['unattributed_between_phases']=r['request']-sum(r[k] for k in ('setup','prefill','decode','finish'))
 return r

pairs=read(root/'observation_analysis.json')['pairs'];result={};coverage=[]
for v in SPARSE:
 ps=[p for p in pairs if p['variant']==v]
 cases=[];perturb=[];host={m:{k:[] for k in ('post','post_prepare','predictor','mature','before_consumer','complete_frontend')} for m in ('M','T')}
 ordinary=[]
 for p in ps:
  ordinary.append(phases(local(p['ordinary']['summary'])))
  tdir=local(p['trace']['summary']).parent;td=read(tdir/'launch_observation.json')
  mdir=local(p['marker']['summary']).parent;md=read(mdir/'launch_observation.json')
  a=read(tdir/'launch_analysis.json');cases.extend(a['cases'])
  windows=[]
  for mode,side in (('M',md),('T',td)):
   steps=[r for r in side['spans'] if r['stage']=='decode_step']
   windows.append((max(r['end_perf_ns'] for r in steps)-min(r['start_perf_ns'] for r in steps))/1e6)
   samples={}
   for r in side['spans']:
    if r['call'] in (128,129,130) and r['stage'] in host[mode] and r['layer'] is not None:
     value=(r['end_perf_ns']-r['start_perf_ns'])/1000
     host[mode][r['stage']].append(value)
     samples.setdefault((r['layer'],r['call']),{})[r['stage']]=value
   host[mode]['complete_frontend'] += [r['post']+r.get('post_prepare',0) for r in samples.values() if 'post' in r]
  tools={k:r['wall_us']/1000 for k,r in td['tool_timing'].items()}
  perturb.append(dict(group=p['group'],M_minus_O_ms=p['marker_minus_O_ms'],T_minus_O_ms=p['trace_minus_O_ms'],
    M_minus_O_percent=100*p['marker_minus_O_ms']/p['ordinary']['request_ms'],T_minus_O_percent=100*p['trace_minus_O_ms']/p['ordinary']['request_ms'],
    M_window_ms=windows[0],T_window_ms=windows[1],T_vs_M_window_percent=100*(windows[1]/windows[0]-1),
    tool_ms=tools,T_minus_O_minus_explicit_tool_spans_ms=p['trace_minus_O_ms']-sum(tools.values()),
    caveat='Residual is mixed tool effects, execution variation and unassigned work, not corrected ordinary latency.'))
  data=read_activity(tdir/'launch_trace.sqlite');_,spans=host_alignment(data['nvtx'],td['spans']);assign_apis(data['apis'],spans);assert not correlate(data['apis'],data['gpu'])
  graphcounts=Counter();memkinds=Counter();signatures=[]
  for api in data['apis']:
   if 'GraphLaunch' not in api['name']:continue
   role=spans.get(api.get('scope_id'),{}).get('stage')
   assert role in ('backend','predictor'),role
   nodes=[g for g in data['gpu'] if g.get('api_id')==api['id']]
   kernels=[g for g in nodes if g['kind']=='KERNEL']
   copies=[g for g in nodes if g['kind']=='MEMCPY']
   assert len(kernels)==(5 if role=='backend' else 4)
   if role=='predictor':
    assert sorted(g['bytes'] for g in copies)==[16,1024]
    assert all(g['copyKind']==8 for g in copies)
   graphcounts[role]+=1
  assert graphcounts['backend']==27
  assert graphcounts['predictor']==(27 if v in ('fixed_graph','post_aux_graph','post_aux_after_ffn_graph') else 0)
  coverage.append(dict(group=p['group'],variant=v,graph_replays=dict(graphcounts),backend_nodes=5,predictor_nodes='4 kernels plus 2 D2D copies when Graph enabled'))
  for c in a['cases']:
   assert c['branch']['count']==5
   signatures.append(tuple(k['name'] for k in c['branch']['kernels']))
  assert len(set(signatures))==1
 values={k:stats([r[k] for r in ordinary]) for k in ordinary[0]}
 waits=[c['next_consumer'] for c in cases if c['next_consumer']['dependency']=='event_join']
 result[v]=dict(ordinary=values,perturbation=perturb,
  host_us={m:{k:stats(x) for k,x in hs.items() if x} for m,hs in host.items()},
  trace=dict(cases=len(cases),host_order_matches=sum(c['host_order']['captured_order_matches'] for c in cases),
   overlap_ffn_cases=sum(c['relations']['captured_branch_overlap_ffn_kernel_us']>0 for c in cases),
   overlap_any_main_cases=sum(c['relations']['captured_branch_overlap_any_other_main_kernel_us']>0 for c in cases),
   overlap_ffn_us=stats([c['relations']['captured_branch_overlap_ffn_kernel_us'] for c in cases]),
   overlap_any_main_us=stats([c['relations']['captured_branch_overlap_any_other_main_kernel_us'] for c in cases]),
   branch_kernel_sum_us=stats([c['branch']['duration_sum_us'] for c in cases]),
   branch_kernel_span_us=stats([(c['branch']['last_end_ns']-c['branch']['first_start_ns'])/1000 for c in cases]),
   branch_end_before_post_exit=sum(c['relations']['branch_end_before_post_exit'] is True for c in cases),
   branch_end_before_following_main_submit=sum(c['relations']['branch_end_before_first_following_submission'] is True for c in cases),
   consumers=len(waits),branch_done_before_consumer_lower_bound=sum(w['branch_kernels_complete_before_arrival_lower_bound'] is True for w in waits),
   consumer_lead_ms=None if not waits else stats([(w['consumer_arrival_lower_bound_ns']-w['branch_last_kernel_end_ns'])/1e6 for w in waits]),
   consumer_arrival_to_backend_upper_us=None if not waits else stats([w['arrival_to_backend_upper_bound_us'] for w in waits]),
   actual_consumer_gpu_wait_us='Unknown; Host API and event span are not measured stall'))
full=[]
for g in (0,1):
 row=read(root/f'full_anchor_{g}/sequence_summary.json')['rows'][-1]
 full.append(phases(local(row['summary'])))
contrasts={}
for a,b in [('fixed_graph','fixed'),('post_aux_graph','post_aux_deferred'),('post_aux_after_ffn','post_aux_deferred'),('post_aux_after_ffn_graph','post_aux_graph'),('post_aux_graph','fixed_graph')]:
 contrasts[a+' minus '+b]={k:stats([x-y for x,y in zip(result[a]['ordinary'][k]['values'],result[b]['ordinary'][k]['values'])]) for k in result[a]['ordinary']}
report=dict(schema='kvzap-r21-mechanism-review-1',variants=result,full_anchors={k:stats([r[k] for r in full]) for k in full[0]},
 contrasts=contrasts,capture_graph_coverage=coverage,
 scope='Two O requests per path; two Full anchors at the run ends, not six paired blocks. No CI or stable benefit claim. M and T are separate diagnostic regimes; do not add their spans or subtract them to infer ordinary component cost.')
(base/'mechanism_analysis.json').write_text(json.dumps(report,indent=2)+'\n')
print('VARIANT: O decode/request, M predictor median, M complete frontend mean, T overlap FFN/any cases')
for v,r in result.items():print(v,*[round(r['ordinary'][k]['mean'],3) for k in ('decode','request')],round(r['host_us']['M']['predictor']['median'],3),round(r['host_us']['M']['complete_frontend']['mean'],3),r['trace']['overlap_ffn_cases'],r['trace']['overlap_any_main_cases'])
for k,c in contrasts.items():print(k,{m:round(c[m]['mean'],3) for m in ('setup','prefill','decode','finish','request','unattributed_between_phases')})
allp=[p for r in result.values() for p in r['perturbation']]
for k in ('M_minus_O_ms','T_minus_O_ms','T_minus_O_percent','T_vs_M_window_percent','T_minus_O_minus_explicit_tool_spans_ms'):
 print(k,stats([p[k] for p in allp]))
