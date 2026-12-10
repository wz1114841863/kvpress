#!/usr/bin/env python3
"""Frozen layer/context pilot: functional validation and explicit four-shape O/memory study.

Reuse the actual model path, independent numeric oracles, exact terminal checks
and resident reset gates. Each case has independent evidence and JIT caches.
The three-layer anchors must still match their existing original-path proofs.
"""
import argparse
import gc
import json
import os
import statistics
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.run_kvzap_paired_measurement import _validate_sample, run_sequence, expansion_schedule, paired_stats
from tools.run_kvzap_single_path import build_parser, check_gate, compare_terminal, compare_terminal_numeric, run
from tools.run_kvzap_live_comparison import memory_snapshot

LAYER_SETS = {
    3: (0, 17, 35),
    9: (0, 4, 9, 13, 17, 22, 26, 31, 35),
    18: (0, 2, 4, 6, 9, 10, 13, 14, 17, 18, 20, 22, 24, 26, 28, 31, 32, 35),
    36: tuple(range(36)),
}
CASES = {f'short_{n}': (192, LAYER_SETS[n], 130) for n in LAYER_SETS}
CASES.update({f'l{n}_c{context}': (context, LAYER_SETS[n], 257)
              for context in (4096, 16384) for n in (3, 36)})
RESET_ORDER = ('full', 'fixed', 'full', 'fixed')
MEASUREMENT_CASES = ('l3_c4096', 'l36_c4096', 'l3_c16384', 'l36_c16384')


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    with path.open('w') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')


def proof_path(options, variant):
    return options.root / options.case / f'{variant}_validate' / 'summary.json'


def request_args(options, variant, action, output):
    context, layers, steps = CASES[options.case]
    args = build_parser().parse_args([
        action, '--model', str(options.model), '--predictor', str(options.predictor),
        '--input-jsonl', str(options.input_jsonl), '--request-id', 'cached_book__row000000',
        '--context-tokens', str(context), '--steps', str(steps), '--capacity', '257',
        '--layers', *map(str, layers), '--threshold', '-4', '--seed', '42',
        '--device', 'cuda:0', '--selected-cache', 'backend', '--output-views', 'original',
        '--score-execution', 'post', '--path', 'full' if variant == 'full' else 'sparse',
        '--selection-dispatch', 'generic' if variant == 'full' else 'fixed',
        '--output', str(output),
    ])
    args.numerical_policy = getattr(options, 'numerical_policy', 'strict')
    if action == 'check':
        args.proof = proof_path(options, variant)
    elif options.case in {'short_3', 'l3_c4096'}:
        size = 'short' if options.case == 'short_3' else 'long'
        args.proof = options.anchor_root / size / f'{variant}_validate' / 'summary.json'
    elif options.case == 'short_9' and variant == 'full':
        # Explicit Y reference; fresh validation must still pass every numeric
        # and exact-terminal gate. A failed historical report is never promoted.
        args.proof = getattr(options, 'short_nine_full_reference', None)
    if options.case == 'l36_c4096' and variant == 'full' and args.numerical_policy == 'strict':
        args.reviewed_attention_exception = getattr(options, 'reviewed_attention_exception', None)
    return args


def resource_ok(root):
    if (root / 'run/resource_conflict').exists():
        raise RuntimeError('resource conflict: preserve this case and stop')


def reference(options, variant):
    proof = read(proof_path(options, variant))
    check_gate(proof, proof['contract'], CASES[options.case][2],
               allow_reviewed_exception=getattr(options, 'reviewed_attention_exception', None) is not None,
               allow_numerical_differences=getattr(options, 'numerical_policy', 'strict') == 'record')
    compact = {key: proof[key] for key in
               ('contract', 'token_ids', 'cache_state', 'cache_handoff', 'selector_posts')}
    return compact, proof['jit_entries_after']


def reset_case(options):
    import torch
    directory = options.root / options.case / 'reset_check'
    directory.mkdir(exist_ok=False)
    resident, rows = {}, []
    for index, variant in enumerate(RESET_ORDER):
        resource_ok(options.root)
        ref, entries = reference(options, variant)
        os.environ['TRITON_CACHE_DIR'] = str(options.root / f'triton_{options.case}_{variant}')
        output = directory / f'{index:02d}_{variant}'
        torch.cuda.reset_peak_memory_stats()
        summary = run(request_args(options, variant, 'check', output), resident=resident)
        summary['validation_memory'] = dict(memory_snapshot(),
            scope='Whole no-oracle check including untimed terminal inspection; not an ordinary O memory result.')
        if (summary.get('resident_reset', {}).get('status') != 'BINDINGS_RESTORED'
                or summary['resident_model_reused'] != (index > 0)
                or (index > 0 and summary['model_tokenizer_setup_us'] != 0)):
            raise AssertionError('resident model or binding restoration differs')
        start = time.perf_counter_ns()
        collected = gc.collect()
        torch.cuda.current_stream().synchronize()
        refs = resident.pop('_request_refs')
        alive = [name for name, ref in refs if ref() is not None]
        if not refs or alive:
            raise AssertionError(f'request state survived reset: {alive}')
        elapsed = (time.perf_counter_ns() - start) / 1000
        summary['resident_reset'].update(status='PASS', tracked_objects=len(refs), dead_objects=len(refs),
                                        cleanup_wall_us=elapsed, collected_objects=collected)
        summary['request_plus_reset_wall_us'] = (summary['request_wall_us']
                                               + summary['resident_reset_host_us'] + elapsed)
        _validate_sample(summary, variant, 'O', ref, action='check', jit_entries=entries,
                         execution_shape=CASES[options.case],
                         allow_numerical_differences=getattr(options, 'numerical_policy', 'strict') == 'record')
        resource_ok(options.root)
        write(output / 'summary.json', summary)
        rows.append(dict(index=index, variant=variant, status=summary['status'], summary=str(output / 'summary.json')))
        print(json.dumps(dict(event='RESET_COMPLETE', **rows[-1])), flush=True)
        del summary
    status = ('COMPLETED_WITH_NUMERICAL_DIFFERENCES' if any(
        row['status'] == 'COMPLETED_WITH_NUMERICAL_DIFFERENCES' for row in rows) else 'PASS')
    write(directory / 'result.json', dict(status=status, rows=rows,
          scope='No-oracle terminals and fresh request state; recorded differences are not numerical validation PASS. '
                'Not ordinary performance samples.'))


def review_case(options):
    import torch
    directory = options.root / options.case
    reset = read(directory / 'reset_check/result.json')
    record_numeric = getattr(options, 'numerical_policy', 'strict') == 'record'
    allowed_status = {'PASS', 'COMPLETED_WITH_NUMERICAL_DIFFERENCES'} if record_numeric else {'PASS'}
    if reset['status'] not in allowed_status or [row['variant'] for row in reset['rows']] != list(RESET_ORDER):
        raise AssertionError('incomplete reset sequence')
    tensors = 0
    request_statuses = []
    for variant in ('full', 'fixed'):
        ref, entries = reference(options, variant)
        expected = torch.load(proof_path(options, variant).parent / 'terminal.pt',
                              map_location='cpu', weights_only=True)
        for index, current in enumerate(RESET_ORDER):
            if current != variant:
                continue
            folder = directory / 'reset_check' / f'{index:02d}_{variant}'
            summary = read(folder / 'summary.json')
            _validate_sample(summary, variant, 'O', ref, action='check', jit_entries=entries,
                             execution_shape=CASES[options.case],
                             allow_numerical_differences=record_numeric)
            actual = torch.load(folder / 'terminal.pt', map_location='cpu', weights_only=True)
            if record_numeric:
                differences = compare_terminal_numeric(actual, expected)
                recorded = [row for row in summary.get('numerical_differences', []) if row.get('kind') == 'own_terminal']
                if ((bool(differences) != bool(recorded)) or len(recorded) > 1
                        or (recorded and recorded[0].get('differences') != differences)):
                    raise AssertionError('terminal differences differ from the recorded evidence')
            else:
                compare_terminal(actual, expected, str(folder))
            request_statuses.append(summary['status'])
            for value in actual.values():
                for tensor in (value.values() if isinstance(value, dict) else (value,)):
                    if not bool(torch.isfinite(tensor).all()):
                        raise AssertionError('nonfinite terminal tensor')
                    tensors += 1
            del actual, summary
        del expected
    resource_ok(options.root)
    numerical = {v: read(proof_path(options,v))['status'] for v in ('full','fixed')}
    has_differences = 'COMPLETED_WITH_NUMERICAL_DIFFERENCES' in (*numerical.values(), *request_statuses)
    status = ('COMPLETED_WITH_NUMERICAL_DIFFERENCES' if has_differences else
              'PASS_WITH_REVIEWED_EXCEPTION' if 'PASS_WITH_REVIEWED_EXCEPTION' in numerical.values() else 'PASS')
    expected_reset = ('COMPLETED_WITH_NUMERICAL_DIFFERENCES' if
                      'COMPLETED_WITH_NUMERICAL_DIFFERENCES' in request_statuses else 'PASS')
    if reset['status'] != expected_reset:
        raise AssertionError('reset status does not account for numerical differences')
    result = dict(status=status, numerical_policy='record' if record_numeric else 'strict',
                  numerical_validation=numerical, original_gate_pass=status == 'PASS',
                  case=options.case, execution_shape=CASES[options.case],
                  reset_requests=4, finite_terminal_tensors=tensors,
                  scope='Functional evidence only. Monitor final shutdown requires independent review.')
    if not has_differences:
        result['finite_exact_terminal_tensors'] = tensors
    write(directory / 'validation_review.json', result)
    print(json.dumps(result), flush=True)


def measurement_references(options):
    if options.case not in MEASUREMENT_CASES or options.numerical_policy != 'record' or options.evidence_root is None:
        raise ValueError('measurement is limited to four authorized cases with explicit record policy and evidence')
    folder = options.evidence_root / options.case
    review = read(folder/'validation_review.json')
    if (review['status'] not in {'PASS', 'COMPLETED_WITH_NUMERICAL_DIFFERENCES'}
            or review['reset_requests'] != 4 or review['execution_shape'] != json.loads(json.dumps(CASES[options.case]))):
        raise ValueError('incomplete expansion functional evidence')
    references = {}
    for variant in ('full', 'fixed'):
        proof = read(folder/f'{variant}_validate/summary.json')
        check_gate(proof, proof['contract'], 257, allow_numerical_differences=True)
        references[variant] = {k: proof[k] for k in
            ('contract', 'token_ids', 'cache_state', 'cache_handoff', 'selector_posts')}
    return references


def measure_case(options):
    references = measurement_references(options)
    folder = options.root/options.case
    folder.mkdir(exist_ok=True)
    if options.action == 'first-jit':
        if options.variant not in ('full', 'fixed'):
            raise ValueError('first-jit requires a variant')
        args = request_args(options, options.variant, 'first_jit', folder/f'{options.variant}_first_jit')
        args.steps, args.proof, args.numerical_policy = 1, None, 'strict'
        os.environ['TRITON_CACHE_DIR'] = str(folder/f'triton_{options.variant}')
        summary = run(args)
        if (summary['contract'] != references[options.variant]['contract'] or summary['jit_entries_before']
                or not summary['jit_entries_after'] or summary['status'] != 'PASS'):
            raise AssertionError('first JIT contract or cold-cache evidence differs')
        return
    if options.action == 'analyze':
        return analyze_measurement(options, references)
    if options.action == 'block' and options.block is None:
        raise ValueError('block requires --block')
    if options.action != 'block' and options.block is not None:
        raise ValueError('only block accepts --block')
    if options.action == 'memory' and (options.variant not in ('full', 'fixed') or options.repeat not in (0, 1)):
        raise ValueError('memory requires variant and repeat 0/1')
    base = request_args(options, 'full', 'check', folder/'unused')
    run_sequence(base, task_root=folder, evidence_root=options.evidence_root/options.case,
                 block=options.block, expansion=True,
                 memory_variant=options.variant if options.action == 'memory' else None,
                 memory_repeat=options.repeat, resource_root=options.root)


def analyze_measurement(options, references):
    folder = options.root/options.case
    jit = {v: read(folder/f'{v}_first_jit/summary.json') for v in ('full', 'fixed')}
    for variant, report in jit.items():
        if (report['contract'] != references[variant]['contract'] or report['status'] != 'PASS'
                or report['action'] != 'first_jit' or report['steps'] != 1 or report['jit_entries_before']):
            raise AssertionError('invalid first-JIT bill')

    def sequence(name, schedule):
        report = read(folder/name/'sequence_summary.json')
        if (len(report['rows']) != len(schedule) or report['schedule'] != [
                dict(role=r, variant=v, mode=m) for r,v,m in schedule]):
            raise AssertionError('incomplete or changed paired schedule')
        samples=[]
        for index,(row,expected) in enumerate(zip(report['rows'],schedule)):
            if row['index'] != index or tuple(row[k] for k in ('role','variant','mode')) != expected:
                raise AssertionError('paired sample order differs')
            role,variant,mode=expected
            path=folder/name/Path(row['summary']).parent.name/'summary.json'
            s=read(path)
            action='check' if role=='check' else 'memory' if role=='memory' else 'bench'
            _validate_sample(s,variant,mode,references[variant],action=action,
                jit_entries=jit[variant]['jit_entries_after'],execution_shape=CASES[options.case],
                allow_numerical_differences=True,expansion_measurement=action!='check')
            if s['resident_model_reused'] != (index>0) or (index>0 and s['model_tokenizer_setup_us'] != 0):
                raise AssertionError('resident block reloaded the model')
            samples.append((role,variant,s))
        status='COMPLETED_WITH_NUMERICAL_DIFFERENCES' if any(s['status']!='PASS' for _,_,s in samples) else 'PASS'
        if report['status'] != status:
            raise AssertionError('sequence status lost numerical differences')
        return report,samples

    check_report,checks=sequence('reset_check',expansion_schedule())
    blocks=[];bills=[];all_samples=list(checks)
    for block in range(6):
        report,samples=sequence(f'block_{block}',expansion_schedule(block))
        if report['formal_requests']!=4 or report['warmup_requests']!=2:
            raise AssertionError('missing ordinary repetitions')
        blocks.append({v:[s for role,variant,s in samples if role=='formal' and v==variant] for v in ('full','fixed')})
        bills.append(dict(block=block,sequence_wall_us=report['sequence_wall_us'],
            model_setup_us=report['model_setup_us'],warmup_requests=[s for role,_,s in samples if role=='warmup']))
        all_samples+=samples
    memory=[]
    for repeat in (0,1):
        for variant in ('full','fixed'):
            report,samples=sequence(f'memory_{variant}_{repeat}',[('warmup',variant,'O'),('memory',variant,'O')])
            s=samples[-1][2];states=[row['terminal'][s['contract']['path']]['state'] for row in s['results']]
            memory.append(dict(variant=variant,repeat=repeat,memory=s['memory'],
                selected_kv_pool_bytes=sum(x['kv_pool_bytes'] for x in states),
                selected_live_kv_bytes=sum(x['live_kv_payload_bytes'] for x in states),
                request_status=s['status'],numerical_differences=s['numerical_differences'],
                sequence_wall_us=report['sequence_wall_us'],model_setup_us=report['model_setup_us'],
                warmup_request_wall_us=samples[0][2]['request_wall_us']))
            all_samples+=samples
    metrics={}
    for metric in ('setup','prefill','decode','finish','request','request_plus_reset',
                   'request_plus_validation_and_reset','post_request_validation'):
        def value(s):
            return (s['timing'][metric]['wall_us'] if metric in {'setup','prefill','decode','finish'} else
                    s['post_request_validation_us'] if metric=='post_request_validation' else s[metric+'_wall_us'])/1000
        means=[{v:statistics.mean(value(s) for s in b[v]) for v in ('full','fixed')} for b in blocks]
        metrics[metric]=dict(block_means_ms=means,
            means_ms={v:statistics.mean(b[v] for b in means) for v in ('full','fixed')},
            fixed_minus_full=paired_stats([b['fixed']-b['full'] for b in means]))
    numerical=[dict(role=role,variant=variant,status=s['status'],token_ids=s['token_ids'],
        differences=s['numerical_differences']) for role,variant,s in all_samples]
    result=dict(status='MEASUREMENT_COMPLETE_WITH_NUMERICAL_DIFFERENCES' if any(
        s['status']!='PASS' for _,_,s in all_samples) else 'MEASUREMENT_COMPLETE',
        case=options.case,execution_shape=CASES[options.case],ordinary_blocks=6,formal_requests=24,warmup_requests=12,
        reset_requests=4,memory_requests=4,memory_warmup_requests=4,
        reference_status=read(options.evidence_root/options.case/'validation_review.json')['status'],
        metrics=metrics,memory=memory,numerical_observations=numerical,
        first_jit_bills=jit,ordinary_process_and_warmup_bills=bills,
        scope='Four-shape pilot, free generation; numerical differences are retained, not quality equivalence. '
              'O and isolated memory are separate. Setup, Prefill, Decode including first Graph, Finish remain charged. '
              'Loading, cold JIT, warmups, post-request inspection and reset are retained separately. '
              'No outlier removal, no extra shapes or automatic follow-up; final monitor review still required.')
    resource_ok(options.root)
    write(folder/'paired_analysis.json',result)
    print(json.dumps(dict(case=options.case,status=result['status'],metrics=metrics)),flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('validate', 'reset', 'review', 'first-jit', 'measure-check', 'block', 'memory', 'analyze'))
    parser.add_argument('--case', choices=tuple(CASES), required=True)
    parser.add_argument('--variant', choices=('full', 'fixed'))
    parser.add_argument('--evidence-root', type=Path)
    parser.add_argument('--block', type=int, choices=range(6))
    parser.add_argument('--repeat', type=int, choices=(0,1))
    parser.add_argument('--numerical-policy', choices=('strict', 'record'), default='strict',
                        help='Record finite numerical differences and finish the functional matrix; never imply numerical PASS')
    parser.add_argument('--reviewed-attention-exception', type=Path)
    parser.add_argument('--short-nine-full-reference', type=Path,
                        help='Accepted short_9 Full validation reference; reset uses this run\'s new proof')
    for name in ('root', 'model', 'predictor', 'input-jsonl', 'anchor-root'):
        parser.add_argument('--' + name, type=Path, required=True)
    options = parser.parse_args()
    resource_ok(options.root)
    if options.action in {'first-jit','measure-check','block','memory','analyze'}:
        measure_case(options)
    elif options.action == 'validate':
        if options.variant is None:
            parser.error('validate requires --variant')
        os.environ['TRITON_CACHE_DIR'] = str(options.root / f'triton_{options.case}_{options.variant}')
        output = proof_path(options, options.variant).parent
        args = request_args(options, options.variant, 'validate', output)
        summary = run(args)
        check_gate(summary, summary['contract'], args.steps,
                   allow_reviewed_exception=options.reviewed_attention_exception is not None,
                   allow_numerical_differences=options.numerical_policy == 'record')
        summary['validation_memory'] = dict(memory_snapshot(),
            scope='Fresh process including model loading and numerical oracles; not ordinary O memory.')
        if options.case == 'short_9' and options.variant == 'full' and options.short_nine_full_reference is not None:
            summary['reference_selection'] = dict(id='r30-short-nine-full-Y',
                proof=str(options.short_nine_full_reference.resolve()),
                scope='User-authorized Y reference; original X failures retained, cause unresolved. '
                      'Fresh original numeric and terminal results retained; continuation follows the explicit numerical policy.')
        write(output / 'summary.json', summary)
        resource_ok(options.root)
    elif options.action == 'reset':
        reset_case(options)
    else:
        review_case(options)


if __name__ == '__main__':
    main()
