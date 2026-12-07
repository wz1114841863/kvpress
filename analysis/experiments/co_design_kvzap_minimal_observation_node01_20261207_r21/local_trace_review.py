"""Recompute captured activity and interval intersections, CPU only."""
import concurrent.futures
import json
from pathlib import Path
import statistics as st
import sys

base=Path(__file__).resolve().parent
root=Path(sys.argv[1])
source=Path((base/'audit_source_path.txt').read_text().strip())
sys.path.insert(0,str(source))
from tools.analyze_kvzap_launch_trace import analyze,read_activity,host_alignment,assign_apis,correlate,_in,overlap_ns


def work(path):
    path=Path(path)
    old=json.loads((path/'launch_analysis.json').read_text())
    new=analyze(path)
    comparable=dict(old);comparable.pop('tool_messages');comparable['run']=new['run']
    assert comparable==new,path
    assert new['status']=='REVIEWED_CAPTURE_NOT_ORDINARY_ATTRIBUTION'
    assert not old['tool_messages']['concerning_messages']
    data=read_activity(path/'launch_trace.sqlite')
    side=json.loads((path/'launch_observation.json').read_text())
    clock,spans=host_alignment(data['nvtx'],side['spans']);assign_apis(data['apis'],spans)
    assert not correlate(data['apis'],data['gpu'])
    raw={g['id']:g for g in data['gpu']}
    for c in new['cases']:
        ids={s['id'] for s in spans.values() if s.get('layer')==c['layer'] and s.get('call')==c['call'] and s['stage'] in ('predictor','mature')}
        branch=[g for g in data['gpu'] if g['kind']=='KERNEL' and _in(g,ids,spans)]
        main=[g for g in data['gpu'] if g['kind']=='KERNEL' and [g['deviceId'],g['contextId'],g['streamId']]==c['main_stream'] and g not in branch]
        actual=overlap_ns([(g['start'],g['end']) for g in branch],[(g['start'],g['end']) for g in main])/1000
        assert actual==c['relations']['captured_branch_overlap_any_other_main_kernel_us']
        assert c['host_order']['captured_order_matches'] and c['next_consumer']['status']=='captured_dependency'
        # Graph is four kernels plus two bias-sized memory activities here;
        # retain the actual copies instead of treating Replay as fused work.
        for graph in c['predictor_graph_replays']:
            assert graph['kernel_count']==4 and graph['memory_activity_count']==2
            assert sorted(m['bytes'] for m in graph['memory_activities'])==[16,1024]
    return dict(path=str(path.relative_to(root)),status=new['status'],cases=len(new['cases']),
        api_count=new['coverage']['api_count'],gpu_activity_count=new['coverage']['gpu_activity_count'],
        clock=clock,case_rows=new['cases'])


if __name__=='__main__':
    paths=sorted(root.glob('g*_trace/*measured*/launch_analysis.json'))
    assert len(paths)==12
    with concurrent.futures.ProcessPoolExecutor(max_workers=2) as pool:
        reports=list(pool.map(work,[str(p.parent) for p in paths]))
    count=sum(r['cases'] for r in reports)
    assert count==108
    result=dict(status='PASS',captures=12,focus_cases=count,
        backend_graph_replays=sum(len(c['graph_replays']) for r in reports for c in r['case_rows']),
        predictor_graph_replays=sum(len(c['predictor_graph_replays']) for r in reports for c in r['case_rows']),
        cases_with_next_consumer=sum(c['next_consumer']['status']=='captured_dependency' for r in reports for c in r['case_rows']),
        reports=[{k:v for k,v in r.items() if k!='case_rows'} for r in reports],
        scope='Recomputed from Nsight SQLite with executed source. Activity intervals do not establish ordinary overlap or zero loss; exact ready-event time and GPU stall remain Unknown.')
    (base/'local_trace_review.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='reports'},indent=2))
