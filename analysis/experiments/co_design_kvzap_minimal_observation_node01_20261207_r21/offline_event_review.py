"""Export r21 event evidence on CPU; never import a model or modify received/.

Reuse the executed analyzer after checking its bytes against code.tar.gz.
The resulting DAG is a partial dependency graph, not an ordinary critical path.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import tarfile

BASE = Path(__file__).resolve().parent
REPO = BASE.parents[2]
sys.path.insert(0, str(REPO))
from tools import analyze_kvzap_launch_trace as a


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    with path.open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write('\n')


def csv_rows(path, rows, *, replace=False):
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w' if replace else 'x', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list, tuple))
                    else v for k, v in row.items()} for row in rows)


def stats(values):
    values = [v for v in values if v is not None]
    return dict(n=len(values), mean=statistics.mean(values), median=statistics.median(values),
                min=min(values), max=max(values)) if values else dict(n=0)


def source_evidence():
    names = ['tools/analyze_kvzap_launch_trace.py', 'tools/analyze_kvzap_request_trace.py',
             'kvpress/research/sparse_kv_producer.py', 'kvpress/research/sparse_kv_producer_triton.py',
             'kvpress/research/sparse_kv_slot_reuse.py', 'kvpress/research/sparse_kv_slot_reuse_triton.py',
             'kvpress/research/sparse_kv_live_triton.py', 'kvpress/research/sparse_kv_timeline.py',
             'tools/run_kvzap_single_path.py']
    rows = []
    with tarfile.open(BASE/'received/code.tar.gz') as archive:
        for name in names:
            matches = [m for m in archive.getmembers() if m.isfile() and m.name.endswith('/'+name)]
            assert len(matches) == 1, name
            raw = archive.extractfile(matches[0]).read()
            assert raw == (REPO/name).read_bytes(), name
            tree = ast.parse(raw.decode())
            definitions = {node.name: [node.lineno, node.end_lineno] for node in ast.walk(tree)
                           if isinstance(node, (ast.ClassDef, ast.FunctionDef))}
            rows.append(dict(path=name, archive_member=matches[0].name,
                             matches_executed=True, definitions=definitions))
    return rows


def attach_locators(data, database):
    """Recover real SQLite rowids; do not assume enumeration index equals rowid."""
    with sqlite3.connect(database.resolve().as_uri()+'?mode=ro', uri=True) as c:
        c.row_factory = sqlite3.Row
        groups = defaultdict(list)
        for event in data['apis']:
            groups[event['table']].append(event)
        for event in data['gpu']:
            groups['CUPTI_ACTIVITY_KIND_'+event['kind']].append(event)
        for table, events in groups.items():
            raw = list(c.execute('SELECT rowid AS __rowid__, * FROM "'+table+'"'))
            assert len(raw) == len(events)
            for row, event in zip(raw, events):
                assert all(event[k] == row[k] for k in row.keys() if k != '__rowid__')
                event['sqlite_table'], event['sqlite_rowid'] = table, row['__rowid__']
        for table, key in [('CUPTI_ACTIVITY_KIND_CUDA_EVENT', 'cuda_events'),
                           ('CUPTI_ACTIVITY_KIND_SYNCHRONIZATION', 'synchronization'),
                           ('CUDA_GRAPH_NODE_EVENTS', 'graph_nodes')]:
            if table not in data['schema']:
                continue
            for row, event in zip(c.execute('SELECT rowid AS __rowid__, * FROM "'+table+'"'), data[key]):
                assert all(event[k] == row[k] for k in row.keys() if k != '__rowid__')
                event['sqlite_table'], event['sqlite_rowid'] = table, row['__rowid__']
        enum = dict(c.execute('SELECT id,label FROM ENUM_CUDA_MEMCPY_OPER'))
    return enum


def role(event, spans):
    stage = spans.get(event.get('scope_id'), {}).get('stage')
    name = event.get('name', '')
    if stage == 'backend' and event.get('kind') == 'KERNEL':
        if name == '_fill_current': return 'backend_supply_and_previous_DROP_read'
        if name == '_write': return 'KV_write'
        if name == '_publish': return 'KV_metadata_publish_device'
        if 'flash_fwd_splitkv_combine_kernel' in name: return 'attention_combine'
        if 'flash_fwd_splitkv_kernel' in name: return 'attention_main'
    if stage == 'attention': return 'attention_pre_backend_unresolved_operator'
    return stage or 'unlabelled_model_or_runtime'


def endpoint(events):
    return dict(first_start_ns=min((e['start'] for e in events), default=None),
                last_end_ns=max((e['end'] for e in events), default=None),
                ids=[e['id'] for e in sorted(events, key=lambda x: (x['start'], x['end']))])


def inspect_capture(folder, output):
    cap = folder.parent.name
    variant = cap[3:-6]  # g0_<variant>_trace
    group = int(cap[1])
    database = folder/'launch_trace.sqlite'
    side = read(folder/'launch_observation.json')
    old = read(folder/'launch_analysis.json')
    data = a.read_activity(database)
    copy_enum = attach_locators(data, database)
    clock, spans = a.host_alignment(data['nvtx'], side['spans'])
    assert clock['status'] == 'Verified'
    a.assign_apis(data['apis'], spans)
    assert not a.correlate(data['apis'], data['gpu'])
    assert old['host_clock'] == clock
    apis = {e['id']: e for e in data['apis']}
    gpu = {e['id']: e for e in data['gpu']}
    links = a.event_links(data, spans)
    selected_ids, selected_spans, event_members = set(), set(), defaultdict(list)
    cases, edges, semantic_nodes, overlaps, stage_rows = [], [], [], [], []
    relation_rows = []
    event_metadata = []
    for kind in ('cuda_events', 'synchronization', 'graph_nodes'):
        for e in data[kind]:
            event_metadata.append(dict(capture=cap, record_kind=kind, **e,
                interpretation=('record identity, no device completion timestamp' if kind == 'cuda_events'
                    else 'tool synchronization span, not measured GPU stall' if kind == 'synchronization'
                    else 'Graph node metadata, not replay activity or a complete edge list')))

    for old_case in old['cases']:
        layer, call = old_case['layer'], old_case['call']
        cid = f'{cap}/L{layer}/post{call}'
        current = {k for k, s in spans.items() if s.get('layer') == layer and s.get('call') == call
                   and a._execution_call(k, spans) == call}
        following = {k for k, s in spans.items() if s.get('layer') == layer
                     and a._execution_call(k, spans) == call+1}
        selected_spans.update(current | following)
        relevant_apis = [e for e in data['apis'] if a._in(e, current | following, spans)]
        relevant_gpu = [e for e in data['gpu'] if a._in(e, current | following, spans)]
        for e in relevant_apis + relevant_gpu:
            selected_ids.add(e['id']); event_members[e['id']].append(cid)
        owner = tuple(old_case['main_stream'])
        current_gpu = [e for e in relevant_gpu if a._in(e, current, spans)]
        current_k = [e for e in current_gpu if e['kind'] == 'KERNEL']
        scoped = lambda st: [e for e in current_k if spans[e['scope_id']]['stage'] == st]
        predictor, mature, ffn, projection = map(scoped, ('predictor', 'mature', 'ffn', 'o_proj'))
        branch = predictor + mature
        assert len(predictor) == 4 and len(mature) == 1 and len(ffn) == 5 and len(projection) == 1
        post = next(s for k, s in spans.items() if k in current and s['stage'] == 'post')
        ffn_host = next(s for k, s in spans.items() if k in current and s['stage'] == 'ffn')
        post_apis = [e for e in relevant_apis if a._in(e, {post['id']}, spans)]
        before = [e for e in data['gpu'] if a._stream(e) == owner and e.get('api_id')
                  and apis[e['api_id']]['start'] < post['trace_end_ns']]
        after = [e for e in data['gpu'] if a._stream(e) == owner and e.get('api_id')
                 and apis[e['api_id']]['start'] >= post['trace_end_ns']]
        next_main = min(after, key=lambda e: (apis[e['api_id']]['start'], e['start']))
        prior_owner = max((e for e in before if e['end'] <= next_main['start']), key=lambda e: e['end'])
        for e in (next_main, prior_owner, apis[next_main['api_id']], apis[prior_owner['api_id']]):
            selected_ids.add(e['id']);event_members[e['id']].append(cid)
        next_k = [e for e in relevant_gpu if e['kind'] == 'KERNEL' and a._in(e, following, spans)]
        next_backend = sorted([e for e in next_k if spans[e['scope_id']]['stage'] == 'backend'], key=lambda e:e['start'])
        current_backend = sorted(scoped('backend'), key=lambda e:e['start'])
        assert len(next_backend) == len(current_backend) == 5
        assert [role(e, spans) for e in next_backend] == ['backend_supply_and_previous_DROP_read',
            'KV_write', 'KV_metadata_publish_device', 'attention_main', 'attention_combine']
        consumer = a.consumer_link(layer, call, owner, branch, data, spans, links,
                                   read(folder/'summary.json')['contract'].get('score_execution', 'post'))
        assert consumer == old_case['next_consumer']
        branch_start, branch_end = min(e['start'] for e in branch), max(e['end'] for e in branch)
        interval = [(e['start'], e['end']) for e in branch]
        overlap = a.overlap_ns(interval, [(e['start'], e['end']) for e in ffn])/1000
        assert overlap == old_case['relations']['captured_branch_overlap_ffn_kernel_us']
        for left in branch:
            for right in data['gpu']:
                if right['kind'] != 'KERNEL' or a._stream(right) != owner or right['id'] in {e['id'] for e in branch}:
                    continue
                start, end = max(left['start'], right['start']), min(left['end'], right['end'])
                if start < end:
                    overlaps.append(dict(case_id=cid, branch_id=left['id'], model_id=right['id'],
                        model_role=role(right, spans), start_ns=start, end_ns=end, overlap_us=(end-start)/1000,
                        contention='Unknown', ordinary_latency_saved_us=None))
                    selected_ids.add(right['id']);event_members[right['id']].append(cid)
                    selected_ids.add(right['api_id']);event_members[right['api_id']].append(cid)

        # Host scalar publication is bracketed, never assigned a fabricated timestamp.
        ready_records = [e for e in links if e['kind']=='event_record' and e.get('layer')==layer
                         and e.get('execution_call')==call and e.get('scope')=='post']
        publication_lower = (max(apis[e['api_id']]['end'] for e in ready_records) if ready_records
                             else max(e['end'] for e in post_apis))
        assert publication_lower <= post['trace_end_ns']
        bounds = dict(lower_ns=publication_lower, upper_ns=post['trace_end_ns'], exact_ns=None,
            status='Verified bracket from executed source and captured APIs; individual stores unobserved')
        node = lambda name: cid+'/'+name
        def edge(src, dst, kind, basis, status='Verified', **extra):
            edges.append(dict(case_id=cid, source=src, target=dst, edge_type=kind,
                              evidence=basis, status=status, **extra))
        def g(e): return cap+'/GPU/'+e['id']
        def h(s): return cap+'/HOST_SCOPE/'+str(s['id'])
        for name in ('original_hidden', 'historical_score', 'ready_device_event', 'unexpanded_model_chain'):
            semantic_nodes.append(dict(id=node(name), case_id=cid, kind=name, start_ns=None, end_ns=None,
                                       observed_timestamp=False))
        for chain in (current_backend, next_backend):
            for x,y in zip(chain, chain[1:]):
                edge(g(x),g(y),'execution_order','captured owner-stream Graph activity order; node dependency list absent')
        edge(g(current_backend[-1]),g(projection[0]),'algorithm_data','Attention output is input to o_proj')
        edge(g(projection[0]),g(ffn[0]),'model_data','transitive model residual/norm/FFN relation; intervening operators not fully labelled')
        edge(node('original_hidden'),g(predictor[0]),'algorithm_data','original layer hidden consumed by original Predictor')
        edge(node('historical_score'),g(mature[0]),'algorithm_data','s(t-128) read by _mature; producer outside capture')
        edge(g(predictor[-1]),g(mature[0]),'implementation_data','current fused Mature launch requires new Scores to write ring; DROP calculation uses old Scores')
        edge(g(current_backend[0]),g(mature[0]),'reader_writer','previous DROP must be read before shared DROP is overwritten; owner order or input_ready fork')
        edge(g(mature[0]),g(next_backend[0]),'algorithm_data','post(t) DROP is consumed by U(t+1) supply/update, not U(t)')
        edge(g(mature[0]),g(next_backend[0]),'reader_writer','shared DROP lifetime through next supply read; capture consumer relation verified')
        if consumer['dependency']=='event_join':
            edge(g(mature[0]),node('ready_device_event'),'event_sync','score_ready recorded after Mature on auxiliary stream; device point timestamp missing')
            edge(node('ready_device_event'),g(next_backend[0]),'event_sync','next same-layer wait binds latest captured record generation',
                 event_id=consumer['waits'][0]['event_id'])
        if 'after_ffn' in variant:
            edge(h(ffn_host),h(post),'execution_order','same Host thread: decoder hook after FFN submission')
        else:
            edge(h(post),h(ffn_host),'execution_order','same Host thread: post returns before FFN submission')
        edge(g(ffn[-1]),node('unexpanded_model_chain'),'model_data','remaining layers/output/next-token computation')
        edge(node('unexpanded_model_chain'),g(next_backend[0]),'model_data','next same-layer QKV depends on autoregressive model chain; not fully expanded')
        copies = [e for e in current_gpu if e['kind']=='MEMCPY' and e.get('bytes')==8192
                  and spans[e['scope_id']]['stage'] in ('post','post_prepare')]
        for copy in copies:
            edge(node('original_hidden'),g(copy),'reader_writer','original hidden must live through copy')
            edge(g(copy),g(predictor[0]),'reader_writer','fixed hidden input copy precedes Predictor via owner order or input_ready')

        for which, ids in [('current',current),('next_consumer',following)]:
            for k in sorted(ids):
                s=spans[k]; activities=[e for e in relevant_gpu if a._in(e,{k},spans)]
                aa=[e for e in relevant_apis if a._in(e,{k},spans)]
                stage_rows.append(dict(case_id=cid,phase=which,scope_id=k,stage=s['stage'],
                    scope_call=s['call'],execution_call=a._execution_call(k,spans),
                    host_start_ns=s['trace_start_ns'],host_end_ns=s['trace_end_ns'],
                    api_first_start_ns=min((e['start'] for e in aa),default=None),
                    api_last_return_ns=max((e['end'] for e in aa),default=None),
                    gpu_first_start_ns=min((e['start'] for e in activities),default=None),
                    gpu_last_end_ns=max((e['end'] for e in activities),default=None),
                    nested_scope=True,additive_latency=False))
        cases.append(dict(case_id=cid,capture=cap,variant=variant,group=group,layer=layer,post_call=call,
            owner_stream=list(owner),host_post_start_ns=post['trace_start_ns'],host_post_end_ns=post['trace_end_ns'],
            host_ffn_start_ns=ffn_host['trace_start_ns'],host_ffn_end_ns=ffn_host['trace_end_ns'],
            predictor=endpoint(predictor),mature=endpoint(mature),ffn=endpoint(ffn),o_proj=endpoint(projection),
            current_backend=endpoint(current_backend),next_backend=endpoint(next_backend),
            next_attention_main=endpoint([next_backend[3]]),post_publication=bounds,
            event_ready_device_time_ns=None,actual_consumer_stall_us=None,consumer=consumer,
            branch_ffn_overlap_us=overlap,
            branch_start_minus_ffn_end_us=(branch_start-max(e['end'] for e in ffn))/1000,
            branch_end_minus_ffn_end_us=(branch_end-max(e['end'] for e in ffn))/1000,
            post_return_minus_branch_end_us=(post['trace_end_ns']-branch_end)/1000,
            post_tail_after_last_api_us=(post['trace_end_ns']-max(e['end'] for e in post_apis))/1000,
            next_owner_activity_id=next_main['id'],previous_owner_activity_id=prior_owner['id'],
            next_owner_api_after_previous_gpu_end_us=(apis[next_main['api_id']]['start']-prior_owner['end'])/1000,
            owner_gap_before_next_activity_us=(next_main['start']-prior_owner['end'])/1000,
            branch_end_before_next_owner_api=branch_end<=apis[next_main['api_id']]['start'],
            lifetime_bounds=dict(fixed_hidden_copy=endpoint(copies),predictor_read_contained_in=endpoint(predictor),
                DROP_write_contained_in=endpoint(mature),next_DROP_read_contained_in=endpoint([next_backend[0]]),
                next_same_ring_slot_overwrite_call=call+128,next_ring_overwrite_observed=False,
                earliest_hidden_ready_ns=None,latest_finish_without_delaying_model_ns=None),
            limitations='All timestamps from T; Host publish is a bracket. Next-consumer time is observed, not a counterfactual deadline. No ordinary critical-path claim.'))

    events=[]
    for e in data['apis']+data['gpu']:
        if e['id'] not in selected_ids: continue
        api=e if 'table' in e else apis.get(e.get('api_id'))
        scope=spans.get(e.get('scope_id'),{})
        events.append(dict(capture=cap,event_id=e['id'],kind=e.get('kind','HOST_API'),
            name=e['name'],role=role(e,spans),start_ns=e['start'],end_ns=e['end'],
            duration_us=(e['end']-e['start'])/1000,sqlite_path=str(database.relative_to(BASE)),
            sqlite_table=e['sqlite_table'],sqlite_rowid=e['sqlite_rowid'],
            scope_id=e.get('scope_id'),scope_call=scope.get('call'),scope_layer=scope.get('layer'),
            execution_call=a._execution_call(e.get('scope_id'),spans),
            context_id=e.get('contextId'),device_id=e.get('deviceId'),stream_id=e.get('streamId'),
            global_pid=e.get('globalPid',a._pid(e.get('globalTid'))),global_tid=api.get('globalTid') if api else None,
            correlation_id=e.get('correlationId'),api_id=e.get('api_id'),
            api_start_ns=api['start'] if api else None,api_end_ns=api['end'] if api else None,
            graph_node_id=e.get('graphNodeId'),bytes=e.get('bytes'),
            copy_kind=copy_enum.get(e.get('copyKind')),cases=sorted(set(event_members[e['id']])),
            resource_fields={k:e[k] for k in ('gridX','gridY','gridZ','blockX','blockY','blockZ',
                'registersPerThread','dynamicSharedMemory','srcKind','dstKind','virtualAddress') if k in e}))
        if e.get('api_id'):
            relation_rows.append(dict(capture=cap,source=e['api_id'],target=e['id'],
                relation='API_activity_correlation',causal_completion_edge=False,
                basis='correlationId and process; API return may follow GPU start'))
    host=[]
    for k in sorted(selected_spans):
        s=spans[k]
        host.append(dict(capture=cap,scope_id=k,stage=s['stage'],layer=s.get('layer'),scope_call=s['call'],
            execution_call=a._execution_call(k,spans),global_tid=s['global_tid'],pid=s['pid'],tid=s['tid'],
            parent_id=s['parent_id'],start_ns=s['trace_start_ns'],end_ns=s['trace_end_ns'],
            start_perf_ns=s['start_perf_ns'],end_perf_ns=s['end_perf_ns'],
            sidecar=str((folder/'launch_observation.json').relative_to(BASE)),
            source_locator=f'spans[id={k}] / NVTX label={s["trace_label"]}'))
    inventory=dict(capture=cap,variant=variant,group=group,sqlite=str(database.relative_to(BASE)),
        sqlite_bytes=database.stat().st_size,clock=clock,raw_api_count=len(data['apis']),
        raw_gpu_activity_count=len(data['gpu']),schema=data['schema'],cases=len(cases),
        absent_driver_table='CUPTI_ACTIVITY_KIND_DRIVER' not in data['schema'],
        raw_cuda_event_has_device_timestamps='start' in data['schema'].get('CUPTI_ACTIVITY_KIND_CUDA_EVENT',[]),
        complete_capture='Unknown; no reported losses and consistent correlations do not prove zero loss',
        prior_review_status=old['status'])
    return dict(inventory=inventory,events=events,host=host,cases=cases,edges=edges,
                semantic_nodes=semantic_nodes,overlaps=overlaps,stages=stage_rows,relations=relation_rows,
                metadata=event_metadata)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    sources=source_evidence()
    manifest=read(BASE/'remote_completion.json')['files']
    for item in manifest:
        assert (BASE/'received'/item['path']).stat().st_size==item['bytes'],item['path']
    assert {p.relative_to(BASE/'received').as_posix() for p in (BASE/'received').rglob('*') if p.is_file()}=={i['path'] for i in manifest}
    paths=sorted((BASE/'received').glob('g*_trace/*measured*/launch_trace.sqlite'))
    assert len(paths)==12
    args.output.mkdir(exist_ok=False)
    all_rows=defaultdict(list)
    for p in paths:
        result=inspect_capture(p.parent,args.output)
        for key,rows in result.items():
            all_rows[key].extend(rows if isinstance(rows,list) else [rows])
        print(p.parent.parent.name,'cases',len(result['cases']),flush=True)
    assert len(all_rows['cases'])==108
    for key in ('events','host','stages','overlaps','edges','relations','metadata'):
        csv_rows(args.output/(key+'.csv'),all_rows[key])
    for key in ('events','host','metadata'):
        with (args.output/(key+'.jsonl')).open('x') as f:
            for row in all_rows[key]:f.write(json.dumps(row,ensure_ascii=False)+'\n')
    write(args.output/'cases.json',all_rows['cases'])
    write(args.output/'dag.json',dict(edges=all_rows['edges'],semantic_nodes=all_rows['semantic_nodes'],
        measured_nodes='events.jsonl and host.jsonl',scope='Partial dependency DAG; missing times are null. No longest-path latency computed.',
        resource_contention=dict(status='Unknown',constraints=[],reason='No occupancy/bandwidth/cache counters or isolation control. Overlap is not contention.')))
    write(args.output/'inventory.json',dict(captures=all_rows['inventory'],sources=sources,
        received_files=len(manifest),received_bytes=sum(i['bytes'] for i in manifest),manifest_paths_and_sizes_match=True,
        capability_sqlite_excluded=True,prior_terminal_review=read(BASE/'local_integrity_review.json'),
        original_artifacts_unchanged=True,old_temporary_source_path_required=False))
    metrics=['branch_ffn_overlap_us','branch_start_minus_ffn_end_us','branch_end_minus_ffn_end_us',
             'post_return_minus_branch_end_us','post_tail_after_last_api_us',
             'next_owner_api_after_previous_gpu_end_us','owner_gap_before_next_activity_us']
    variants={}
    for v in sorted({c['variant'] for c in all_rows['cases']}):
        cases=[c for c in all_rows['cases'] if c['variant']==v]
        variants[v]=dict(cases=len(cases),metrics={k:stats([c[k] for c in cases]) for k in metrics},
            by_layer={str(l):{k:stats([c[k] for c in cases if c['layer']==l]) for k in metrics} for l in (0,17,35)},
            overlap_cases=sum(c['branch_ffn_overlap_us']>0 for c in cases),
            branch_done_before_next_owner_submission=sum(c['branch_end_before_next_owner_api'] for c in cases))
    write(args.output/'summary.json',dict(status='EXPORTED_TRACE_EVIDENCE_NOT_ORDINARY_CAUSAL_COST',
        counts={k:len(v) for k,v in all_rows.items()},variants=variants,
        scope='Resource sums and Host/API/GPU intervals overlap. T-only offsets cannot be added to O/M or assigned as savings.'))
    print('OUTPUT',args.output,flush=True)
    return args.output


def complete_accounting(output):
    """Separate O/M/T request bills from selected T resources and local spans."""
    cases=read(output/'cases.json')
    events=[json.loads(line) for line in (output/'events.jsonl').read_text().splitlines()]
    host=[json.loads(line) for line in (output/'host.jsonl').read_text().splitlines()]
    bills=[]
    for path in sorted((BASE/'received').glob('*/*measured*/summary.json')):
        s=read(path)
        mode=path.parent.name.rsplit('_',1)[-1]
        assert mode in ('none','nvtx','nsys')
        variant='full' if s['contract']['path']=='full' else s['contract'].get('score_execution','post')
        variant={'post':'fixed','post_graph':'fixed_graph'}.get(variant,variant)
        row=dict(path=str(path.relative_to(BASE)),mode={'none':'O','nvtx':'M','nsys':'T'}[mode],
            variant=variant,group=int(path.parent.parent.name[-1] if variant=='full' else path.parent.parent.name[1]),
            request_ms=s['request_wall_us']/1000,request_plus_reset_ms=s['request_plus_reset_wall_us']/1000,
            model_loading_ms=s['model_tokenizer_setup_us']/1000)
        for phase in ('setup','prefill','decode','finish'):
            row[phase+'_ms']=s['timing'][phase]['wall_us']/1000
        row['between_phase_residual_ms']=row['request_ms']-sum(row[p+'_ms'] for p in ('setup','prefill','decode','finish'))
        assert abs(row['between_phase_residual_ms'])<1
        if mode!='none':
            side=read(path.parent/'launch_observation.json')
            steps=[x for x in side['spans'] if x['stage']=='decode_step']
            row['observed_window_ms']=(max(x['end_perf_ns'] for x in steps)-min(x['start_perf_ns'] for x in steps))/1e6
            for name,record in side['tool_timing'].items():row['tool_'+name+'_ms']=record['wall_us']/1000
        bills.append(row)
    assert Counter(x['mode'] for x in bills)=={'O':14,'M':12,'T':12}
    csv_rows(output/'request_ledger.csv',bills)
    write(output/'request_ledger.json',dict(rows=bills,
        scope='Non-overlapping request phase wall only. Model loading, warmup and cleanup remain separate. T tool spans are already inside Decode, not additional costs.',
        pure_CPU_or_GPU_causal_decomposition=None))
    # Exclusive innermost roles prevent double-counting nested NVTX scopes.
    resources=[]
    for c in cases:
        es=[e for e in events if c['case_id'] in e['cases'] and e['execution_call']==c['post_call']
            and e['scope_layer']==c['layer']]
        for r in sorted({e['role'] for e in es}):
            group=[e for e in es if e['role']==r]
            kernels=[e for e in group if e['kind']=='KERNEL']
            copies=[e for e in group if e['kind']=='MEMCPY']
            sets=[e for e in group if e['kind']=='MEMSET']
            apis=[e for e in group if e['kind']=='HOST_API']
            resources.append(dict(case_id=c['case_id'],mode='T',role=r,
                kernel_count=len(kernels),kernel_duration_sum_us=sum(e['duration_us'] for e in kernels),
                kernel_union_us=a.interval_union((e['start_ns'],e['end_ns']) for e in kernels)/1000,
                API_union_us=a.interval_union((e['start_ns'],e['end_ns']) for e in apis)/1000,
                memcpy_bytes=sum(e['bytes'] for e in copies),memcpy_count=len(copies),
                memset_bytes=sum(e['bytes'] for e in sets),memset_count=len(sets),
                memcpy_kind_counts=dict(Counter(e['copy_kind'] for e in copies)),
                actual_HBM_read_write_bytes=None,ordinary_exposed_latency_us=None,
                scope='Selected labelled scopes only; duration sum is work observation, not latency attribution. Memcpy bytes are not measured HBM traffic.'))
    csv_rows(output/'resource_ledger.csv',resources)
    local=[]
    for c in cases:
        hs=[x for x in host if x['capture']==c['capture'] and x['layer']==c['layer']
            and x['execution_call']==c['post_call']]
        post=next(x for x in hs if x['stage']=='post')
        ffn=next(x for x in hs if x['stage']=='ffn')
        op=next(x for x in hs if x['stage']=='o_proj')
        end=max(c['mature']['last_end_ns'],c['ffn']['last_end_ns'])
        row=dict(case_id=c['case_id'],variant=c['variant'],group=c['group'],layer=c['layer'],post_call=c['post_call'],
            gpu_o_proj_end_ns=c['o_proj']['last_end_ns'],gpu_frontend_and_ffn_done_ns=end,
            gpu_o_proj_end_to_both_done_us=(end-c['o_proj']['last_end_ns'])/1000,
            host_o_proj_return_to_post_and_ffn_return_us=(max(post['end_ns'],ffn['end_ns'])-op['end_ns'])/1000,
            branch_first_kernel_after_ffn_end=c['branch_start_minus_ffn_end_us']>=0,
            branch_mature_finished_after_ffn=c['branch_end_minus_ffn_end_us']>0,
            scope='T local readiness endpoints, not complete decoder/request time or ordinary saving; same workload point across separate captures.')
        local.append(row)
    comparisons=[]
    for x,y in [('fixed_graph','fixed'),('post_aux_graph','post_aux_deferred'),
                ('post_aux_after_ffn','post_aux_deferred'),('post_aux_after_ffn_graph','post_aux_graph')]:
        for left in [r for r in local if r['variant']==x]:
            right=next(r for r in local if r['variant']==y and all(r[k]==left[k] for k in ('group','layer','post_call')))
            comparisons.append(dict(candidate=x,reference=y,group=left['group'],layer=left['layer'],post_call=left['post_call'],
                gpu_local_span_difference_us=left['gpu_o_proj_end_to_both_done_us']-right['gpu_o_proj_end_to_both_done_us'],
                host_local_span_difference_us=left['host_o_proj_return_to_post_and_ffn_return_us']-right['host_o_proj_return_to_post_and_ffn_return_us'],
                inference='Descriptive T comparison only; not an ordinary latency estimate or independent statistical replicate.'))
    csv_rows(output/'local_windows.csv',local)
    csv_rows(output/'local_window_comparisons.csv',comparisons)
    write(output/'local_window_summary.json',dict(
        variants={v:dict(gpu=stats([r['gpu_o_proj_end_to_both_done_us'] for r in local if r['variant']==v]),
                         host=stats([r['host_o_proj_return_to_post_and_ffn_return_us'] for r in local if r['variant']==v]),
                         first_branch_after_ffn=sum(r['branch_first_kernel_after_ffn_end'] for r in local if r['variant']==v),
                         mature_after_ffn=sum(r['branch_mature_finished_after_ffn'] for r in local if r['variant']==v))
                  for v in sorted({r['variant'] for r in local})},
        comparisons={v+' minus '+b:dict(gpu=stats([r['gpu_local_span_difference_us'] for r in comparisons if r['candidate']==v and r['reference']==b]),
                host=stats([r['host_local_span_difference_us'] for r in comparisons if r['candidate']==v and r['reference']==b]),
                smaller_gpu_span_cases=sum(r['gpu_local_span_difference_us']<0 for r in comparisons if r['candidate']==v and r['reference']==b))
                     for v,b in sorted({(r['candidate'],r['reference']) for r in comparisons})}))


def refine_dependencies(output):
    """Bound Event completion with a later activity on the same stream.

    An Event enqueued before a later same-stream kernel must have completed
    before that kernel starts. This is an order bound, not a measured timestamp
    or a measurement of the wait instruction's own cost.
    """
    cases=read(output/'cases.json')
    bounds=[];links_all=[];markers=[]
    for folder in sorted((BASE/'received').glob('g*_trace/*measured*')):
        database=folder/'launch_trace.sqlite'
        if not database.is_file():continue
        cap=folder.parent.name
        d=a.read_activity(database)
        clock,spans=a.host_alignment(d['nvtx'],read(folder/'launch_observation.json')['spans'])
        assert clock['status']=='Verified'
        a.assign_apis(d['apis'],spans);assert not a.correlate(d['apis'],d['gpu'])
        apis={e['id']:e for e in d['apis']}
        links=a.event_links(d,spans)
        links_all.extend(dict(capture=cap,**e) for e in links)
        for case in [c for c in cases if c['capture']==cap and c['consumer']['dependency']=='event_join']:
            wait=case['consumer']['waits'][0]
            source=wait['latest_captured_record']
            record_api=apis[source['api_id']]
            ordered=[g for g in d['gpu'] if g.get('api_id') in apis
                     and list(a._stream(g))==source['stream']
                     and apis[g['api_id']]['globalTid']==record_api['globalTid']
                     and apis[g['api_id']]['start']>=record_api['end']]
            later=min(ordered,key=lambda g:g['start']) if ordered else None
            lower=case['mature']['last_end_ns']
            upper=None if later is None else later['start']
            assert upper is None or lower<=upper
            arrival=case['consumer']['consumer_arrival_lower_bound_ns']
            bounds.append(dict(case_id=case['case_id'],event_id=wait['event_id'],
                record_api_id=record_api['id'],wait_api_id=wait['api_id'],
                source_stream=source['stream'],ready_lower_ns=lower,ready_upper_ns=upper,
                upper_witness_activity_id=None if later is None else later['id'],
                upper_witness_api_id=None if later is None else later['api_id'],
                upper_witness_scope=None if later is None else spans.get(later.get('scope_id')),
                consumer_arrival_lower_ns=arrival,
                ready_before_arrival_proven=None if upper is None or arrival is None else upper<=arrival,
                guaranteed_ready_lead_ms=None if upper is None or arrival is None else (arrival-upper)/1e6,
                exact_ready_time_ns=None,measured_GPU_wait_us=None,
                scope='T-only stream-order completion bound. Excludes waiting for unfinished producer if upper <= arrival; does not measure wait instruction cost, submission cost, or ordinary O.'))
        variant=cap[3:-6]
        marker=next((BASE/'received'/f'{cap[:3]}{variant}_controls').glob('*measured*nvtx/launch_observation.json'))
        ss=read(marker)['spans']
        for c in [c for c in cases if c['capture']==cap]:
            selected=[s for s in ss if s['layer']==c['layer'] and s['call']==c['post_call']]
            get=lambda stage:next(s for s in selected if s['stage']==stage)
            op,post,ffn=map(get,('o_proj','post','ffn'))
            markers.append(dict(case_id=c['case_id'],variant=variant,group=c['group'],layer=c['layer'],post_call=c['post_call'],
                mode='M',host_o_proj_return_to_post_and_ffn_return_us=(max(post['end_perf_ns'],ffn['end_perf_ns'])-op['end_perf_ns'])/1000,
                source=str(marker.relative_to(BASE)),gpu_times=None))
    assert len(bounds)==72 and len(markers)==108
    csv_rows(output/'consumer_ready_bounds.csv',bounds)
    write(output/'consumer_ready_bounds.json',dict(rows=bounds,proven_ready_count=sum(x['ready_before_arrival_proven'] is True for x in bounds),
        guaranteed_ready_lead_ms=stats([x['guaranteed_ready_lead_ms'] for x in bounds])))
    write(output/'event_dependencies.json',links_all)
    csv_rows(output/'marker_local_windows.csv',markers)
    cs={}
    for x,y in [('post_aux_after_ffn','post_aux_deferred'),('post_aux_after_ffn_graph','post_aux_graph'),('post_aux_graph','post_aux_deferred'),('fixed_graph','fixed')]:
        differences=[]
        for l in [m for m in markers if m['variant']==x]:
            r=next(m for m in markers if m['variant']==y and all(m[k]==l[k] for k in ('group','layer','post_call')))
            differences.append(l['host_o_proj_return_to_post_and_ffn_return_us']-r['host_o_proj_return_to_post_and_ffn_return_us'])
        cs[x+' minus '+y]=dict(statistics=stats(differences),positive=sum(v>0 for v in differences),values=differences,
            scope='M Host elapsed span, not pure CPU work or O latency; matched workload locations are not independent requests.')
    write(output/'marker_local_comparisons.json',cs)
    dag=read(output/'dag.json')
    for node in dag['semantic_nodes']:
        if node['kind']!='ready_device_event':continue
        matched=[b for b in bounds if b['case_id']==node['case_id']]
        if matched:
            b=matched[0]
            node.update(time_bounds_ns=[b['ready_lower_ns'],b['ready_upper_ns']],
                bound_witness_activity=b['upper_witness_activity_id'],
                bound_basis='later GPU activity on same stream, submitted after record API returned',
                ready_before_consumer_arrival=b['ready_before_arrival_proven'])
    (output/'dag.json').write_text(json.dumps(dag,ensure_ascii=False,indent=2)+'\n')


def verify_exports(output):
    """Independently read back CSV/JSON and check SQLite event endpoints and DAG."""
    import math
    events=[json.loads(line) for line in (output/'events.jsonl').read_text().splitlines()]
    host=[json.loads(line) for line in (output/'host.jsonl').read_text().splitlines()]
    with (output/'events.csv').open() as f: rows=list(csv.DictReader(f))
    assert len(rows)==len(events)
    for row,event in zip(rows,events):
        for key in ('start_ns','end_ns','sqlite_rowid'):
            assert int(row[key])==event[key]
    for capture in sorted({e['capture'] for e in events}):
        group=[e for e in events if e['capture']==capture]
        with sqlite3.connect((BASE/group[0]['sqlite_path']).resolve().as_uri()+'?mode=ro',uri=True) as c:
            c.row_factory=sqlite3.Row
            for e in group:
                raw=c.execute('SELECT * FROM "'+e['sqlite_table']+'" WHERE rowid=?',(e['sqlite_rowid'],)).fetchone()
                assert raw['start']==e['start_ns'] and raw['end']==e['end_ns']
                assert raw['correlationId']==e['correlation_id']
    event_by_id={(e['capture'],e['event_id']):e for e in events}
    cases=read(output/'cases.json');assert len(cases)==108
    assert len({(c['group'],c['variant'],c['layer'],c['post_call']) for c in cases})==108
    for c in cases:
        def actual(ids):return [event_by_id[c['capture'],key] for key in ids]
        branch=actual(c['predictor']['ids']+c['mature']['ids']);ffn=actual(c['ffn']['ids'])
        intersections=[(max(x['start_ns'],y['start_ns']),min(x['end_ns'],y['end_ns'])) for x in branch for y in ffn
                       if max(x['start_ns'],y['start_ns'])<min(x['end_ns'],y['end_ns'])]
        value=a.interval_union(intersections)/1000
        assert math.isclose(value,c['branch_ffn_overlap_us'],rel_tol=0,abs_tol=1e-9)
    bounds=read(output/'consumer_ready_bounds.json')['rows']
    for b in bounds:
        cap=b['case_id'].split('/')[0]
        record=event_by_id[cap,b['record_api_id']]
        witness=event_by_id[cap,b['upper_witness_activity_id']]
        assert witness['api_start_ns']>=record['end_ns']
        assert [witness[k] for k in ('device_id','context_id','stream_id')]==b['source_stream']
        assert witness['start_ns']==b['ready_upper_ns']
        assert b['ready_lower_ns']<=b['ready_upper_ns']<=b['consumer_arrival_lower_ns']
    dag=read(output/'dag.json')
    nodes={e['capture']+'/GPU/'+e['event_id'] for e in events if e['kind']!='HOST_API'}
    nodes.update(e['capture']+'/HOST_API/'+e['event_id'] for e in events if e['kind']=='HOST_API')
    nodes.update(e['capture']+'/HOST_SCOPE/'+str(e['scope_id']) for e in host)
    nodes.update(e['id'] for e in dag['semantic_nodes'])
    indegree={k:0 for k in nodes};children=defaultdict(set)
    for edge in dag['edges']:
        x,y=edge['source'],edge['target'];assert x in nodes and y in nodes,(x,y)
        if y not in children[x]:children[x].add(y);indegree[y]+=1
    ready=[k for k,n in indegree.items() if not n];visited=0
    while ready:
        k=ready.pop();visited+=1
        for y in children[k]:
            indegree[y]-=1
            if indegree[y]==0:ready.append(y)
    assert visited==len(nodes),'dependency graph contains a cycle'
    bills=read(output/'request_ledger.json')['rows']
    assert len(bills)==38
    for row in bills:
        assert math.isclose(row['request_ms'],sum(row[k+'_ms'] for k in ('setup','prefill','decode','finish'))+row['between_phase_residual_ms'],abs_tol=1e-9)
    write(output/'validation.json',dict(status='PASS',event_rows=len(events),SQLite_endpoint_checks=len(events),
        clock_checks=12,focus_cases=len(cases),consumer_event_bounds=len(bounds),DAG_nodes=len(nodes),
        DAG_edges=len(dag['edges']),DAG_acyclic=True,request_phase_bills=len(bills),
        scope='Offline export integrity and stated inference bounds. Does not validate ordinary latency causality or repair historic numerical failures.'))


def finish_dag(output):
    dag=read(output/'dag.json')
    assert not dag.get('host_API_edges_added')
    events=[json.loads(line) for line in (output/'events.jsonl').read_text().splitlines()]
    by_thread=defaultdict(list)
    for e in events:
        if e['kind']=='HOST_API':by_thread[e['capture'],e['global_tid']].append(e)
        else:
            assert e['api_start_ns']<=e['start_ns']
            dag['edges'].append(dict(case_id=None,source=e['capture']+'/HOST_API/'+e['api_id'],
                target=e['capture']+'/GPU/'+e['event_id'],edge_type='execution_order',
                source_endpoint='API_entry',target_endpoint='activity_start',status='Verified',
                evidence='launch/copy correlation; API entry precedes activity, API RETURN is not a predecessor requirement'))
    for (cap,_),es in by_thread.items():
        es.sort(key=lambda e:e['start_ns'])
        for x,y in zip(es,es[1:]):
            if x['end_ns']<=y['start_ns']:
                dag['edges'].append(dict(case_id=None,source=cap+'/HOST_API/'+x['event_id'],
                    target=cap+'/HOST_API/'+y['event_id'],edge_type='execution_order',
                    source_endpoint='API_return',target_endpoint='API_entry',status='Verified',
                    evidence='same-thread retained API order; intervening unretained activity is not declared absent'))
    dag['host_API_edges_added']=True
    dag['endpoint_scope']='Edges distinguish API entry from return; operation durations must not be used as unsplit longest-path weights.'
    (output/'dag.json').write_text(json.dumps(dag,ensure_ascii=False,indent=2)+'\n')
    csv_rows(output/'edges.csv',dag['edges'],replace=True)


if __name__=='__main__':
    output=main()
    complete_accounting(output)
    refine_dependencies(output)
    finish_dag(output)
    verify_exports(output)
