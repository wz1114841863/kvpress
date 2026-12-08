"""r22 CPU-only artifact audit and independent Host/statistical recomputation."""
import ast
from collections import Counter
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET

import torch

base=Path(__file__).resolve().parent
root=base/'received'
repo=base.parents[2]
read=lambda p:json.loads(p.read_text())
rows=lambda p:[json.loads(x) for x in p.read_text().splitlines() if x]
inventory=read(base/'remote_completion.json')
assert {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}=={r['path'] for r in inventory['files']}
assert all((root/r['path']).stat().st_size==r['bytes'] for r in inventory['files'])
assert (root/'code.tar.gz').read_bytes()==(base/'code.tar.gz').read_bytes()
source_dir=tempfile.TemporaryDirectory(prefix='kvzap-r22-audit-')
source=Path(source_dir.name)/'code'
with tarfile.open(root/'code.tar.gz') as archive:
    members=archive.getmembers()
    for m in members:
        assert m.isfile() and m.name.startswith('code/') and '..' not in Path(m.name).parts
        p=Path(source_dir.name)/m.name;p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(archive.extractfile(m).read())
        assert p.read_bytes()==(repo/Path(m.name).relative_to('code')).read_bytes(),m.name
sys.path.insert(0,str(source))
from tools.run_kvzap_single_path import check_gate,compare_terminal,check_fixed_graph_report
from tools.run_kvzap_paired_measurement import _compact_references,_validate_sample
from tools.run_kvzap_launch_observation import HOST_VARIANTS,host_study_plan,request_schedule
from tools.analyze_kvzap_launch_trace import analyze_host,host_request_ledger
for n in ('run_observation.sh','review.py','resource_monitor.py','test_resource_monitor.py'):
    assert (root/n).read_bytes()==(base/n).read_bytes(),n
assert (root/'run/exit_code').read_text().strip()=='0' and inventory['tmux']=='%179 dead=1 status=0'
monitor=read(root/'run/resource_monitor_status.json')
assert monitor['status']=='STOPPED' and not (root/'run/resource_conflict').exists()
assert not (root/'run/resource_gaps.jsonl').read_bytes()
assert all(monitor[k]==0 for k in ('gap_count','query_failures','sample_attempt_failures','recovered_samples'))
samples=rows(root/'run/resource_samples.jsonl');queries=rows(root/'run/resource_query_attempts.jsonl')
assert len(samples)==monitor['samples']==829 and len(queries)==monitor['query_attempts']==1658
for i,s in enumerate(samples):
    assert s['sample']==i+1 and s['successful_attempt']==1 and not s['foreign_or_unresolved_pids']
    assert s['sample_start_perf_ns']<=s['sample_end_perf_ns']==s['perf_ns']
    assert s['sample_end_perf_ns']-s['sample_start_perf_ns']<=6_000_000_000
    assert set(s['active_gpu_pids'])<=set(map(int,s['owned_processes']))
    assert len(s['query_intervals'])==2 and all(q['status']=='PASS' for q in s['query_intervals'])
    if i:assert s['sample_end_perf_ns']-samples[i-1]['sample_end_perf_ns']<=6_000_000_000
assert all(q['status']=='PASS' and q['attempt']==1 for q in queries)
children=rows(root/'run/child_exits.jsonl');gates=rows(root/'run/resource_stage_gates.jsonl');history=rows(root/'run/resource_gate_history.jsonl')
assert len(children)==len(gates)==45 and len(history)==91
assert len({c['stage'] for c in children})==45
registrations=rows(root/'run/stage_roots.jsonl')
registered={r['pid']:r for r in registrations}
assert len(registrations)==46
short_brackets=[]
for c,g in zip(children,gates):
    assert c['exit_code']==0 and all(c[k]==g[k] for k in ('stage','start_perf_ns','end_perf_ns'))
    assert c['pid'] in registered and registered[c['pid']]['stage']==c['stage']
    o=g['observation']
    assert g['strict_gap_check'] and o['status']=='NO_SAMPLED_CONFLICT'
    assert o['since_perf_ns']==c['start_perf_ns'] and o['after_perf_ns']==c['end_perf_ns'] and o['last_sample_start_perf_ns']>=c['end_perf_ns']
    covering=[s for s in samples if s['sample_end_perf_ns']>=c['start_perf_ns'] and s['sample_start_perf_ns']<=c['end_perf_ns']]
    after=min((s for s in samples if s['sample_start_perf_ns']>=c['end_perf_ns']),key=lambda s:s['sample_start_perf_ns'])
    if not covering:
        before=max((s for s in samples if s['sample_end_perf_ns']<=c['start_perf_ns']),key=lambda s:s['sample_end_perf_ns'])
        assert after['sample_end_perf_ns']-before['sample_end_perf_ns']<=6_000_000_000
        short_brackets.append(c['stage'])
for pid in monitor['observed_gpu_pids']:
    assert pid in registered and monitor['owned_processes'][str(pid)]==registered[pid]['start_ticks']
for g in history:
    assert g['status']=='PASS' and 0<=g['sample_age_seconds']<=15 and g['last_sample_start_perf_ns']>=g['after_perf_ns']
    s=samples[g['samples']-1]
    assert s['sample_start_perf_ns']==g['last_sample_start_perf_ns'] and s['sample_end_perf_ns']==g['last_sample_end_perf_ns']
unit=list(ET.parse(root/'run/unit_checks.xml').getroot().iter('testcase'))
assert len(unit)==267 and not any(list(c) for c in unit)
assert 'Ran 24 tests' in (root/'run/monitor_unit.log').read_text() and '\nOK' in (root/'run/monitor_unit.log').read_text()
node=next(n for n in ast.parse((root/'review.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='no_oracle')
ns={};exec(compile(ast.Module(body=[node],type_ignores=[]),str(root/'review.py'),'exec'),dict(check_fixed_graph_report=check_fixed_graph_report),ns)
no_oracle=ns['no_oracle']
variants=('full','fixed',*HOST_VARIANTS)
refs,jit=_compact_references(root,variants)
r7=repo/'analysis/experiments/co_design_kvzap_deferred_causal_node01_20261203_r7/received'
r18=repo/'analysis/experiments/co_design_kvzap_cpu_candidates_validate_node01_20261207_r18/received'
frozen_dirs={'full':r18/'full_validate','short':r7/'short/fixed_validate','long':r7/'long/fixed_validate'}
frozen={k:(read(p/'summary.json'),torch.load(p/'terminal.pt',map_location='cpu',weights_only=True)) for k,p in frozen_dirs.items()}
def count_tensors(x):
    if isinstance(x,torch.Tensor):
        assert torch.isfinite(x).all()
        return 1
    if isinstance(x,dict):return sum(count_tensors(v) for v in x.values())
    if isinstance(x,(list,tuple)):return sum(count_tensors(v) for v in x)
    return 0
all_summaries=sorted(root.rglob('summary.json'))
assert len(all_summaries)==76
actions=Counter();tensor_count=0;terminal_count=0
for path in all_summaries:
    s=read(path);c=s['contract'];actions[s['action']]+=1
    assert s['status']=='PASS' and c['layers']==[0,17,35] and c['capacity']==257 and c['window']==128
    assert c['threshold']==-4 and c['dtype']=='bf16' and c['input_supply']=='real_current_only' and c['selected_cache_ownership']=='backend_after_prefill'
    assert s['device_identity']['uuid'].removeprefix('GPU-')==monitor['gpu_uuid'].removeprefix('GPU-')
    if s['action']=='validate':check_gate(s,c,s['steps'])
    if s['action']=='first_jit':
        assert s['steps']==1 and s['jit_entries_before']==0 and s['jit_entries_after']>0
        continue
    old,expected=frozen['full' if c['path']=='full' else 'short' if s['steps']==130 else 'long']
    normalized=dict(c);normalized.pop('score_execution',None)
    assert normalized==old['contract'] and s['token_ids']==old['token_ids']
    actual=torch.load(path.parent/'terminal.pt',map_location='cpu',weights_only=True)
    compare_terminal(actual,expected,'r22 frozen actual terminal '+str(path.parent))
    tensor_count+=count_tensors(actual);terminal_count+=1
    if s['action']=='validate':
        for a,b in zip(s['results'],old['results']):
            for k in ('layer','completed_calls','checks','initial_checks'):assert a[k]==b[k]
            if c['path']=='sparse':assert a['posts']==b['posts']
assert terminal_count==71
for v in variants:
    proof=read(root/f'{v}_validate/summary.json');check=read(root/f'{v}_check/summary.json')
    no_oracle(check,proof,257)
    assert proof['jit_entries_before']==proof['jit_entries_after']==check['jit_entries_before']==check['jit_entries_after']==jit[v]
    if v in HOST_VARIANTS:no_oracle(read(root/f'smoke/{v}_check/summary.json'),read(root/f'smoke/{v}_validate/summary.json'),130)
specs=[('reset_check',request_schedule(reset=True,host_study=True))]+[(p['label'],request_schedule(p['variant'],p['modes'])) for p in host_study_plan()]
roles=Counter();modes=Counter();phase_ledgers=[];host_count=0;span_count=0
by_stage={c['stage']:c for c in children}
for label,schedule in specs:
    seq=read(root/label/'sequence_summary.json')
    assert seq['status']=='PASS' and len(seq['rows'])==len(schedule)
    for i,(row,(role,v,m)) in enumerate(zip(seq['rows'],schedule)):
        assert (row['role'],row['variant'],row['mode'])==(role,v,m)
        roles[role]+=1
        if role=='measured':modes[m]+=1
        folder=root/label/f'{i:02d}_{role}_{v}_{m}';s=read(folder/'summary.json')
        assert s['resident_model_reused']==(i>0)
        _validate_sample(s,v,'O',refs[v],action='check',jit_entries=jit[v],host_submit=True,launch_observation=None if m=='none' else m)
        child=by_stage[label];clock=s['request_clock']
        assert child['start_perf_ns']<=clock['start_perf_ns']<=clock['end_perf_ns']<=child['end_perf_ns']
        for k,val in (('request_ms',s['request_wall_us']/1000),('decode_ms',s['timing']['decode']['wall_us']/1000)):
            assert row[k]==val
        phase_ledgers.append(dict(label=label,index=i,role=role,variant=v,mode=m,**host_request_ledger(s)))
        if m!='none':
            new=analyze_host(folder);old=read(folder/'host_analysis.json')
            assert new==old,folder
            host_count+=1;side=read(folder/'launch_observation.json');span_count+=len(side['spans'])
            assert side['configuration']['exact_source_ast_preserved'] and not side['configuration']['nvtx'] and not side['configuration']['profiler']
assert roles==Counter(check=10,warmup=10,measured=28) and modes==Counter(none=16,host_m0=6,host_m1=6)
assert host_count==12
aggregate=read(root/'host_study_analysis.json')
# This receipt was written before the final child gate and monitor shutdown.
assert aggregate['final_monitor_shutdown']=='Pending' and monitor['status']=='STOPPED'
assert aggregate['request_ledger']==[r for r in phase_ledgers if r['label']!='reset_check']
assert read(root/'run/validation_gate.json')['status']=='PASS'
assert not torch.cuda.is_initialized()
report=dict(status='PASS',artifact_files=len(inventory['files']),artifact_bytes=inventory['total_bytes'],source_files=len(members),unit_tests=len(unit),monitor_tests=24,
    summaries=len(all_summaries),actions=dict(actions),terminal_files=terminal_count,exact_finite_tensors=tensor_count,
    roles=dict(roles),measured_modes=dict(modes),host_captures=host_count,host_spans=span_count,host_cases=108,
    monitor=dict(status=monitor['status'],samples=len(samples),queries=len(queries),children=len(children),gates=len(history),registered_gpu_pids=len(monitor['observed_gpu_pids']),
        short_child_brackets=short_brackets,max_sample_end_gap_seconds=max(b['sample_end_perf_ns']-a['sample_end_perf_ns'] for a,b in zip(samples,samples[1:]))/1e9),
    phase_ledgers=phase_ledgers,scope='CPU artifact/terminal/Host recomputation only. No model, GPU run or new measurement. Historical GPU4 fault remains unresolved; observed Host spans do not establish ordinary causal latency.')
(base/'local_integrity_review.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({k:v for k,v in report.items() if k!='phase_ledgers'},indent=2))
source_dir.cleanup()
