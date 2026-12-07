"""CPU-only independent r21 artifact audit; never starts a model or a monitor."""
import ast
from collections import Counter
import importlib.util
import json
from pathlib import Path
import sys
import tarfile
import xml.etree.ElementTree as ET

import torch

base=Path(__file__).resolve().parent
root=Path(sys.argv[1]) if len(sys.argv)>1 else base/'received'
source=Path((base/'audit_source_path.txt').read_text().strip())
sys.path.insert(0,str(source))
from tools.run_kvzap_single_path import check_gate,compare_terminal
from tools.run_kvzap_paired_measurement import _compact_references,_validate_sample
from tools.run_kvzap_launch_observation import VARIANTS,SPARSE,observation_schedule,request_schedule

remote=Path(json.loads((base/'remote_completion.json').read_text())['root'])
repo=base.parents[2]
r7=repo/'analysis/experiments/co_design_kvzap_deferred_causal_node01_20261203_r7/received'
r18=repo/'analysis/experiments/co_design_kvzap_cpu_candidates_validate_node01_20261207_r18/received'

def read(path):return json.loads(path.read_text())
def rows(path):return [json.loads(x) for x in path.read_text().splitlines() if x]
def summary(folder):return read(folder/'summary.json')
def tensor(folder):return torch.load(folder/'terminal.pt',map_location='cpu',weights_only=True)
def local(path):return root/Path(path).relative_to(remote)

inventory=read(base/'remote_completion.json')['files']
missing=[r['path'] for r in inventory if not (root/r['path']).is_file()]
wrong=[r['path'] for r in inventory if (root/r['path']).exists() and (root/r['path']).stat().st_size!=r['bytes']]
assert not missing and not wrong,(missing,wrong)
assert (root/'code.tar.gz').read_bytes()==(base/'code.tar.gz').read_bytes()
with tarfile.open(root/'code.tar.gz') as archive:
    files=[m for m in archive.getmembers() if m.isfile()]
    for member in files:
        assert (source.parent/member.name).read_bytes()==archive.extractfile(member).read()
for name in ('review.py','run_observation.sh','resource_monitor.py','test_resource_monitor.py'):
    assert (root/name).read_bytes()==(base/name).read_bytes(),name
assert (root/'run/exit_code').read_text().strip()=='0'
assert read(base/'remote_completion.json')['tmux']=='%178 dead=1 status=0'
monitor=read(root/'run/resource_monitor_status.json')
assert monitor['status']=='STOPPED' and not (root/'run/resource_conflict').exists()
assert not (root/'run/resource_gaps.jsonl').read_bytes()
assert all(monitor[k]==0 for k in ('gap_count','query_failures','sample_attempt_failures','recovered_samples'))
samples=rows(root/'run/resource_samples.jsonl'); queries=rows(root/'run/resource_query_attempts.jsonl')
assert len(samples)==monitor['samples']==1546 and len(queries)==monitor['query_attempts']==3092
for i,s in enumerate(samples):
    assert s['sample']==i+1 and not s['foreign_or_unresolved_pids'] and s['successful_attempt']==1
    assert s['sample_start_perf_ns']<=s['sample_end_perf_ns']==s['perf_ns']
    assert s['sample_end_perf_ns']-s['sample_start_perf_ns']<=6_000_000_000
    assert set(s['active_gpu_pids'])<=set(map(int,s['owned_processes']))
    assert len(s['query_intervals'])==2 and all(q['status']=='PASS' for q in s['query_intervals'])
    if i:assert s['sample_end_perf_ns']-samples[i-1]['sample_end_perf_ns']<=6_000_000_000
assert all(q['status']=='PASS' and q['attempt']==1 for q in queries)
children=rows(root/'run/child_exits.jsonl'); gates=rows(root/'run/resource_stage_gates.jsonl')
history=rows(root/'run/resource_gate_history.jsonl')
assert len(children)==len(gates)==103 and len(history)==207
assert len({c['stage'] for c in children})==103
short_sample_brackets=[]
for c,g in zip(children,gates):
    assert c['exit_code']==0 and all(c[k]==g[k] for k in ('stage','start_perf_ns','end_perf_ns'))
    o=g['observation'];assert g['strict_gap_check'] and o['status']=='NO_SAMPLED_CONFLICT'
    assert o['since_perf_ns']==c['start_perf_ns'] and o['after_perf_ns']==c['end_perf_ns']
    assert o['last_sample_start_perf_ns']>=c['end_perf_ns']
    covering=[s for s in samples if s['sample_end_perf_ns']>=c['start_perf_ns'] and s['sample_start_perf_ns']<=c['end_perf_ns']]
    after=min((s for s in samples if s['sample_start_perf_ns']>=c['end_perf_ns']),key=lambda s:s['sample_start_perf_ns'])
    if not covering:
        before=max((s for s in samples if s['sample_end_perf_ns']<=c['start_perf_ns']),key=lambda s:s['sample_end_perf_ns'])
        assert after['sample_end_perf_ns']-before['sample_end_perf_ns']<=6_000_000_000
        short_sample_brackets.append(c['stage'])  # A short CPU child can fall between two-second samples.
for g in history:
    assert g['status']=='PASS' and 0<=g['sample_age_seconds']<=15 and g['last_sample_start_perf_ns']>=g['after_perf_ns']
    s=samples[g['samples']-1]
    assert s['sample_start_perf_ns']==g['last_sample_start_perf_ns'] and s['sample_end_perf_ns']==g['last_sample_end_perf_ns']
unit=list(ET.parse(root/'run/unit_checks.xml').getroot().iter('testcase'))
assert len(unit)==239 and not any(list(c) for c in unit)
assert 'Ran 24 tests' in (root/'run/monitor_unit.log').read_text() and '\nOK' in (root/'run/monitor_unit.log').read_text()
# Reuse the archived no-oracle validator without executing its stage main or
# rewriting its RUNNING-only historical monitor receipt after shutdown.
node=next(n for n in ast.parse((root/'review.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='no_oracle')
ns={};exec(compile(ast.Module(body=[node],type_ignores=[]),str(root/'review.py'),'exec'),dict(check_fixed_graph_report=__import__('tools.run_kvzap_single_path',fromlist=['check_fixed_graph_report']).check_fixed_graph_report),ns)
no_oracle=ns['no_oracle']
refs,jit=_compact_references(root,VARIANTS)
all_summaries=list(root.rglob('summary.json'))
assert len(all_summaries)==120
exact_count=0;terminal_files=set(); actions=Counter(); receipts=[]
for path in all_summaries:
    s=read(path);c=s['contract'];actions[s['action']]+=1
    assert s['status']=='PASS' and c['layers']==[0,17,35] and c['capacity']==257 and c['window']==128
    assert c['threshold']==-4 and c['dtype']=='bf16' and c['input_supply']=='real_current_only'
    assert c['selected_cache_ownership']=='backend_after_prefill'
    assert s['device_identity']['uuid'].removeprefix('GPU-')==monitor['gpu_uuid'].removeprefix('GPU-')
    if s['action']=='validate':check_gate(s,c,s['steps'])
    if s['action']=='first_jit':
        assert s['steps']==1 and s['jit_entries_before']==0 and s['jit_entries_after']>0
        continue
    folder=path.parent;actual=tensor(folder)
    steps=s['steps'];baseline=(r18/'full_validate' if c['path']=='full' else r7/('short' if steps==130 else 'long')/'fixed_validate')
    frozen=summary(baseline)
    normalized=dict(c);normalized.pop('score_execution',None)
    assert normalized==frozen['contract'] and s['token_ids']==frozen['token_ids']
    compare_terminal(actual,tensor(baseline),'independent frozen terminal '+str(folder))
    exact_count+=sum(len(v) if isinstance(v,dict) else 1 for v in actual.values())
    terminal_files.add(str(folder.relative_to(root)))
    if s['action']=='validate':
        for a,b in zip(s['results'],frozen['results']):
            for k in ('layer','completed_calls','checks','initial_checks'):
                assert a[k]==b[k],(folder,k)
            if c['path']=='sparse':assert a['posts']==b['posts']
    receipts.append(str(folder.relative_to(root)))
for v in VARIANTS:
    proof=summary(root/f'{v}_validate');checked=summary(root/f'{v}_check')
    no_oracle(checked,proof,257)
    assert proof['jit_entries_before']==proof['jit_entries_after']==checked['jit_entries_before']==checked['jit_entries_after']==jit[v]
    if v in SPARSE[1:]:no_oracle(summary(root/f'smoke/{v}_check'),summary(root/f'smoke/{v}_validate'),130)
sequences=[('reset_check',request_schedule(reset=True))]
for g in (0,1):
    sequences.append((f'full_anchor_{g}',request_schedule('full',('none',))))
    sequences += [(f'g{g}_{v}_{kind}',request_schedule(v,modes)) for v,kind,modes in observation_schedule(g)]
roles=Counter()
for label,schedule in sequences:
    seq=read(root/label/'sequence_summary.json');assert seq['status']=='PASS' and len(seq['rows'])==len(schedule)
    for i,(row,expected) in enumerate(zip(seq['rows'],schedule)):
        assert (row['role'],row['variant'],row['mode'])==expected
        role,v,m=expected;roles[role]+=1
        folder=local(row['summary']).parent;s=summary(folder)
        assert s['resident_model_reused']==(i>0)
        _validate_sample(s,v,'O',refs[v],action='check',jit_entries=jit[v],host_submit=True,
                         launch_observation=None if m=='none' else m)
        for key,value in (('request_ms',s['request_wall_us']/1000),('decode_ms',s['timing']['decode']['wall_us']/1000)):
            assert row[key]==value
        if m!='none':
            side=read(folder/'launch_observation.json')
            assert side['added_cuda_events']==side['added_cuda_waits']==0 and not any(x['failed'] for x in side['spans'])
            assert side['layers']==[0,17,35]
assert roles==Counter(check=14,warmup=26,measured=38)
assert len(terminal_files)==113
assert read(root/'run/validation_gate.json')['status']=='PASS'
assert read(root/'observation_analysis.json')['measured_requests']==38
assert not torch.cuda.is_initialized()
report=dict(status='PASS',artifact_files=len(inventory),artifact_bytes=sum(r['bytes'] for r in inventory),
 source_files=len(files),child_stages=103,resource_gates=207,samples=1546,queries=3092,
 unit_tests=239,monitor_tests=24,request_summaries=120,actions=actions,
 short_children_between_samples=short_sample_brackets,
 actual_terminal_files=113,exact_terminal_tensors=exact_count,resident_requests=sum(roles.values()),roles=roles,
 scope='Independent CPU review using executed gate/source, frozen r7/r18 references and actual tensors; no new GPU execution. Trace mechanisms reviewed separately.')
(base/'local_integrity_review.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
