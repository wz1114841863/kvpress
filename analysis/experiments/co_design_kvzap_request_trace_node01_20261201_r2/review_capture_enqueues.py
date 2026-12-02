"""Read existing traces to distinguish capture definition from lost activity.

No model, CUDA API or profiler is executed. Retain small API/kernel records;
skip the much larger CPU-op/memory event stream with the existing JSON reader.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

from review_trace_stream import iter_array
from tools.analyze_kvzap_request_trace import _launch

HERE = Path(__file__).resolve().parent
ROOT = HERE/'received/request_trace_comparison'


def identity(args, names):
    return next((args[key] for key in names if key in args), None)


def record(index, event):
    return dict(index=index, name=event['name'], start_us=event['ts'],
        end_us=event['ts']+event['dur'], pid=event.get('pid'), tid=event.get('tid'),
        args=event.get('args', {}))


def family(name):
    if '_fill_current' in name:
        return 'current_supply'
    if '_full_append' in name:
        return 'full_append'
    if '_full_commit' in name:
        return 'full_commit'
    if re.search(r'(?:^|\W)_write(?:\W|$)', name):
        return 'sparse_write'
    if re.search(r'(?:^|\W)_publish(?:\W|$)', name):
        return 'sparse_publish'
    if re.search(r'flash|fmha', name, re.I):
        return 'attention_combine' if re.search(r'combine', name, re.I) else 'attention_main_or_other_flash'
    return 'other'


def audit(run):
    path = ROOT/run
    capture = json.loads((path/'request_trace_capture.json').read_text())
    scope_labels = {row['trace_label']:row for row in capture['spans']
                    if row['stage'] in {'first_input_graph_setup','graph_replay'}}
    captures, launches, kernels, annotations = [], [], [], []
    gpu_correlations, api_correlations = Counter(), Counter()
    gpu_identity = {}
    identity_conflicts = set()
    category_counts = Counter()
    for index, event in enumerate(iter_array(path/'request_trace.json', ('traceEvents',))):
        cat = event.get('cat')
        category_counts[cat] += 1
        if index and index%1000000 == 0:
            print(json.dumps(dict(run=run, scanned_events=index)), flush=True)
        if event.get('ph') != 'X':
            continue
        args = event.get('args', {})
        correlation = args.get('correlation')
        if cat in {'cuda_runtime','cuda_driver'}:
            if correlation is not None:
                api_correlations[correlation] += 1
            if _launch(event):
                launches.append(record(index,event))
            if re.search(r'(?:Begin|End)Capture',event['name']):
                captures.append(record(index,event))
        elif cat in {'kernel','gpu_memcpy','gpu_memset'}:
            if correlation is not None:
                gpu_correlations[correlation] += 1
                current = (identity(args, ('context','context id')),
                           identity(args, ('device','device id')),
                           identity(args, ('process id','process_id','cpu_pid')))
                if correlation in gpu_identity and gpu_identity[correlation] != current:
                    identity_conflicts.add(correlation)
                gpu_identity[correlation] = current
            if cat == 'kernel':
                kernels.append((index,correlation,sys.intern(event['name']),event['dur'],
                    args.get('stream'),identity(args,('context','context id')),
                    identity(args,('device','device id'))))
        elif cat == 'user_annotation' and event['name'] in scope_labels:
            annotations.append(dict(record(index,event), scope=scope_labels[event['name']]))

    # Runtime and driver capture APIs, if nested, are paired separately by
    # flavor and CPU thread. Do not infer a stream/context field when absent.
    active, intervals, unmatched = defaultdict(list), [], []
    for row in sorted(captures,key=lambda row:(row['start_us'],row['index'])):
        flavor = 'cuda' if row['name'].startswith('cuda') else 'cu'
        key = row['pid'],row['tid'],flavor
        if 'BeginCapture' in row['name']:
            active[key].append(row)
        elif active[key]:
            begin = active[key].pop()
            intervals.append(dict(begin=begin,end=row))
        else:
            unmatched.append(row)
    unmatched.extend(row for stack in active.values() for row in stack)

    replay_by_thread = defaultdict(list)
    for row in annotations:
        if row['scope']['stage'] == 'graph_replay':
            replay_by_thread[row['pid'],row['tid']].append(row)
    for values in replay_by_thread.values():
        values.sort(key=lambda row:row['start_us'])
    replay_starts = {key:[row['start_us'] for row in values] for key,values in replay_by_thread.items()}
    graph_launches, replay_by_correlation, unmatched_graph = [], {}, []
    unbacked = []
    for row in launches:
        cid = row['args'].get('correlation')
        if cid is None or cid not in gpu_correlations:
            unbacked.append(row)
        if not re.match(r'^(?:cuda|cu)GraphLaunch',row['name']):
            continue
        graph_launches.append(row)
        key = row['pid'],row['tid']
        i = bisect_right(replay_starts.get(key,[]),row['start_us'])-1
        scope = replay_by_thread[key][i] if i>=0 else None
        if scope is None or not row['end_us'] <= scope['end_us']:
            unmatched_graph.append(row)
        elif cid in replay_by_correlation:
            raise ValueError('duplicate Graph launch correlation')
        else:
            replay_by_correlation[cid] = scope['scope']

    explanations = []
    for launch in unbacked:
        enclosed = [item for item in intervals
            if item['begin']['pid']==launch['pid'] and item['begin']['tid']==launch['tid']
            and item['begin']['end_us'] <= launch['start_us']
            and launch['end_us'] <= item['end']['start_us']]
        setup = [row['scope'] for row in annotations if row['scope']['stage']=='first_input_graph_setup'
            and row['pid']==launch['pid'] and row['tid']==launch['tid']
            and row['start_us'] <= launch['start_us'] <= launch['end_us'] <= row['end_us']]
        launch_stream = identity(launch['args'],('stream','stream id','streamId','stream handle'))
        launch_context = identity(launch['args'],('context','context id','contextId'))
        records = []
        for item in enclosed:
            begin,end = item['begin'],item['end']
            stream = identity(begin['args'],('stream','stream id','streamId','stream handle'))
            context = identity(begin['args'],('context','context id','contextId'))
            records.append(dict(begin=begin,end=end,stream=stream,context=context,
                stream_match='Verified' if stream is not None and launch_stream==stream else 'Unknown',
                context_match='Verified' if context is not None and launch_context==context else 'Unknown'))
        explanations.append(dict(launch=launch,capture_intervals=records,
            enclosing_setup_scopes=[{k:row[k] for k in ('id','layer','call','stage')} for row in setup],
            classification='CAPTURE_DEFINITION_ENQUEUE' if enclosed and len(setup)==1 else 'UNEXPLAINED',
            basis='same CPU thread; launch fully after capture-begin return and before capture-end entry; source build Graph body',
            gpu_activity_with_this_correlation=gpu_correlations.get(launch['args'].get('correlation'),0)))

    resources = defaultdict(lambda:dict(count=0,duration_us=0.))
    names = defaultdict(lambda:dict(count=0,duration_us=0.))
    by_call = defaultdict(Counter)
    for index,cid,name,duration,stream,context,device in kernels:
        scope = replay_by_correlation.get(cid)
        if scope is None:
            continue
        layer,call = scope['layer'],scope['call']
        for key in ((str(layer),family(name)),('all',family(name))):
            value=resources[key]
            value['count']+=1
            value['duration_us']+=duration
        value=names[layer,name]
        value['count']+=1
        value['duration_us']+=duration
        by_call[layer,call][family(name)]+=1
    result=dict(run=run,event_categories=dict(category_counts),capture_api_records=captures,
        capture_intervals=len(intervals),unmatched_capture_api_records=unmatched,
        launch_api_count=len(launches),unbacked_launch_count=len(unbacked),unbacked_launches=explanations,
        explained_capture_enqueues=sum(row['classification']=='CAPTURE_DEFINITION_ENQUEUE' for row in explanations),
        gpu_correlation_identity_conflicts=sorted(identity_conflicts),
        duplicate_api_correlations=sum(count>1 for count in api_correlations.values()),
        duplicate_graph_launch_correlations=0,graph_launch_count=len(graph_launches),
        graph_launches_without_replay_scope=unmatched_graph,
        replay_resources=[dict(layer=layer,family=family_name,**value) for (layer,family_name),value in sorted(resources.items())],
        replay_kernel_names=[dict(layer=layer,kernel=name,**value) for (layer,name),value in sorted(names.items())],
        replay_call_count=len(by_call),replay_call_family_count_patterns=dict(Counter(str(dict(value)) for value in by_call.values())),
        scope='Captured GPU kernel duration sums linked to real cuda/cuGraphLaunch within graph_replay scopes only; excludes warmups and capture-definition calls',
        limitations=['Capture Runtime/Driver records may omit stream/context identity; absence is retained, not guessed',
            'Host/thread containment plus source capture body identifies recording calls, not full graph topology',
            'Explaining these no-activity calls does not prove all other activity was captured',
            'Kernel duration sums are resource work, not additive request latency or measured HBM traffic'])
    return result


result=dict(schema='kvzap-capture-enqueue-review-1',runs=[audit(run) for run in ('05_bench_full_T','04_bench_fixed_T')],
    source_basis=dict(files=[dict(file='kvpress/research/sparse_kv_streaming.py',lines='118-139'),
        dict(file='kvpress/research/sparse_kv_slot_reuse.py',lines='176-198'),
        dict(file='kvpress/research/sparse_kv_live.py',lines='154-169')],
        cuda_reference='https://docs.nvidia.com/cuda/cuda-programming-guide/04-special-topics/cuda-graphs.html#stream-capture',
        behavior='three warmups/restores precede with torch.cuda.graph(...): self._device_step(); later Graph.replay executes recorded operations'),
    verdict='Unbacked-launch findings are classified individually; global coverage remains unverified')
path=HERE/'review_capture_enqueues.json'
path.write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(dict(output=str(path),runs=[{key:run[key] for key in ('run','capture_intervals','unbacked_launch_count','explained_capture_enqueues','graph_launch_count','replay_call_count')} for run in result['runs']])),flush=True)
