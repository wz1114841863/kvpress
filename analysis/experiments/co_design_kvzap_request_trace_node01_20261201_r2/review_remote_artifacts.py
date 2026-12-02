"""CPU-only audit of completed artifacts; original files are never rewritten."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys


def compact_analysis(path):
    # Execute on node01, whose available RAM was checked. Local WSL has 12GB;
    # it must use the bounded streaming reader for these 1.4GB files instead.
    with path.open() as stream:
        data = json.load(stream)
    fields = ('schema', 'status', 'functional_status', 'clock', 'ordinary_control',
              'activity_counts', 'resources', 'latency', 'perturbation', 'limitations')
    result = {key: data.get(key) for key in fields}
    coverage = data['coverage']
    large = ('spans', 'unresolved_gpu_correlations', 'missing_graph_families',
             'unbacked_launch_api_indexes')
    result['coverage'] = {key: value for key, value in coverage.items() if key not in large}
    for key in large:
        values = coverage.get(key, [])
        result['coverage'][key+'_count'] = len(values)
        if key != 'spans':
            result['coverage'][key+'_examples'] = values[:12]
    result['coverage']['span_states'] = dict(Counter(
        state for row in coverage['spans'] for state in row['states']))
    dag = data['dag']
    result['dag'] = dict(scope=dag['scope'], nodes=len(dag['nodes']), edges=len(dag['edges']),
        node_kinds=dict(Counter(row['kind'] for row in dag['nodes'])),
        edge_types=dict(Counter(row['type'] for row in dag['edges'])),
        complete_critical_path_us=dag.get('complete_critical_path_us'),
        resource_relation_count=len(dag['resource_relations']),
        resource_contention=[row for row in dag['resource_relations']
                             if row.get('kind') == 'resource_contention'])
    slack = data['scheduling_slack']
    rows = slack.get('per_score', [])
    result['scheduling_slack'] = {key: value for key, value in slack.items() if key != 'per_score'}
    result['scheduling_slack'].update(score_rows=len(rows),
        scores_by_layer=dict(Counter(row['layer'] for row in rows)),
        observed_mature_rows=sum(row['mature_host_scope_id'] is not None for row in rows),
        observed_consumer_rows=sum(row['consumer_host_scope_id'] is not None for row in rows),
        numerical_slack_rows=sum(row.get('usable_slack_us') is not None for row in rows))
    return result


def main():
    root = Path(sys.argv[1])
    output = root/'artifact_review'
    output.mkdir(exist_ok=False)
    jobs = ('00_check_full_T', '01_check_fixed_T', '04_bench_fixed_T', '05_bench_full_T')

    def audit_raw(name):
        command = ['/usr/bin/python3', '-B', str(root/'review_trace_stream.py'), 'raw',
                   str(root/'request_trace_comparison'/name),
                   '--output', str(output/(name+'_raw.json'))]
        with (output/(name+'.log')).open('x') as log:
            process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
        if process.returncode:
            raise RuntimeError('raw artifact audit failed: '+name)
        return name

    with ThreadPoolExecutor(max_workers=2) as workers:
        pending = list(workers.map(audit_raw, jobs))
    for name in ('fixed', 'full'):
        result = compact_analysis(root/('analysis_'+name)/'analysis.json')
        with (output/(name+'_analysis_compact.json')).open('x') as stream:
            json.dump(result, stream, indent=2)
    (output/'review_status.json').write_text(json.dumps(dict(
        status='CPU_ARTIFACT_AUDITS_COMPLETE', raw_audits=pending,
        scope='Original completed artifacts only; no model, GPU or new measurement')))


if __name__ == '__main__':
    main()
