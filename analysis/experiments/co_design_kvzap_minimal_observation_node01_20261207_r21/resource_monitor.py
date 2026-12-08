#!/usr/bin/env python3
"""Bounded target-GPU sampling; distinguish observation gaps from foreign work."""
import argparse
import csv
import datetime
import io
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import time


QUERY_TIMEOUT_SECONDS = 30
SAMPLE_ATTEMPTS = 2
GAP_SECONDS = 6


def process_info(text):
    fields = text[text.rfind(')') + 2:].split()
    return dict(ppid=int(fields[1]), start_ticks=int(fields[19]), state=fields[0])


def processes(proc=Path('/proc')):
    found = {}
    for path in proc.iterdir():
        if path.name.isdigit():
            try:
                found[int(path.name)] = process_info((path/'stat').read_text())
            except (OSError, ValueError, IndexError):
                pass  # A process may exit while the snapshot is read.
    return found


def descendants(snapshot, roots):
    """PID reuse cannot inherit a historical stage's authorization."""
    owned = {pid for pid, ticks in roots.items()
             if pid in snapshot and snapshot[pid]['start_ticks'] == ticks}
    changed = True
    while changed:
        added = {pid for pid, info in snapshot.items() if info['ppid'] in owned} - owned
        changed = bool(added)
        owned.update(added)
    return {pid: snapshot[pid]['start_ticks'] for pid in owned}


def atomic_json(path, value):
    temporary = path.with_name(path.name+'.tmp')
    temporary.write_text(json.dumps(value, indent=2)+'\n')
    temporary.replace(path)


def query(command):
    """One bounded attempt; callers decide whether a retry is appropriate."""
    result = subprocess.run(command, capture_output=True, text=True, timeout=QUERY_TIMEOUT_SECONDS)
    if result.returncode:
        raise RuntimeError(f'{command[0]} failed: {result.stderr.strip()}')
    return result.stdout


def read_roots(path):
    roots = {}
    if path.exists():
        for line in path.read_text().splitlines():
            row = json.loads(line)
            roots[row['pid']] = row['start_ticks']
    return roots


def monitor(root, gpu):
    run = Path(root)/'run'
    stopped = False

    def stop(_signum, _frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    known, observed, sample_count = {}, set(), 0
    last_sample_start = last_sample_end = None
    status = dict(status='STARTING', monitor_pid=os.getpid(), gpu_uuid=gpu,
        samples=0, gap_count=0, query_attempts=0, query_failures=0,
        sample_attempt_failures=0, recovered_samples=0,
        scope='Two-second target-GPU samples and process ancestry; explicit gaps remain unobserved. '
              'Sampling is not proof of zero interference or Host jitter.')
    atomic_json(run/'resource_monitor_status.json', status)

    def publish(value):
        status['status'] = value
        atomic_json(run/'resource_monitor_status.json', status)

    def pause(seconds):
        until = time.monotonic()+seconds
        while not stopped and time.monotonic() < until:
            time.sleep(max(0., min(.2, until-time.monotonic())))

    try:
        with (run/'resource_samples.jsonl').open('x') as output, \
                (run/'resource_query_attempts.jsonl').open('x') as queries, \
                (run/'resource_gaps.jsonl').open('x') as gaps:
            def record(stream, value):
                stream.write(json.dumps(value)+'\n')
                stream.flush()

            def gap(kind, start, end, **details):
                record(gaps, dict(kind=kind, start_perf_ns=start, end_perf_ns=end, **details))
                status['gap_count'] += 1

            while not stopped:
                iteration_started = time.monotonic()
                iteration_start = time.perf_counter_ns()
                had_failure = False
                completed = False
                failure_gap_start = last_sample_start if last_sample_start is not None else iteration_start
                for attempt in range(1, SAMPLE_ATTEMPTS+1):
                    if stopped:
                        break
                    sample_start = time.perf_counter_ns()
                    roots = read_roots(run/'stage_roots.jsonl')
                    snapshot = processes()
                    known.update(descendants(snapshot, roots))
                    values, intervals = {}, []
                    failed = False
                    commands = (
                        ('gpu_state', ['nvidia-smi', '-i', gpu,
                            '--query-gpu=index,uuid,name,memory.used,memory.free,utilization.gpu,utilization.memory,clocks.sm,clocks.mem,power.draw,temperature.gpu',
                            '--format=csv,noheader,nounits']),
                        ('processes', ['nvidia-smi', '-i', gpu,
                            '--query-compute-apps=gpu_uuid,pid,used_gpu_memory',
                            '--format=csv,noheader,nounits']))
                    for role, command in commands:
                        if stopped:
                            break
                        query_start = time.perf_counter_ns()
                        status['query_attempts'] += 1
                        try:
                            values[role] = query(command)
                        except Exception as error:
                            query_end = time.perf_counter_ns()
                            row = dict(sample=sample_count+1, attempt=attempt, query=role,
                                command=command, start_perf_ns=query_start, end_perf_ns=query_end,
                                status='FAILED', error=repr(error))
                            record(queries, row)
                            status['query_failures'] += 1
                            status['sample_attempt_failures'] += 1
                            status['last_error'] = repr(error)
                            status['last_failure_perf_ns'] = query_end
                            status['recovering_gap_start_perf_ns'] = failure_gap_start
                            gap('query_failure', failure_gap_start, query_end, attempt=attempt,
                                query=role, error=repr(error), failed_query_start_perf_ns=query_start)
                            had_failure = failed = True
                            publish('RECOVERING')
                            break
                        query_end = time.perf_counter_ns()
                        row = dict(sample=sample_count+1, attempt=attempt, query=role,
                            command=command, start_perf_ns=query_start, end_perf_ns=query_end,
                            status='PASS')
                        record(queries, row)
                        intervals.append(row)
                        if query_end-query_start > GAP_SECONDS*1_000_000_000:
                            gap('slow_successful_query', failure_gap_start, query_end,
                                attempt=attempt, query=role, query_start_perf_ns=query_start)
                        if stopped:
                            break
                    if stopped:
                        break
                    if failed:
                        if attempt == SAMPLE_ATTEMPTS:
                            raise RuntimeError('resource sample failed after two bounded attempts: '
                                               +status['last_error'])
                        pause(1.)
                        continue
                    # Refresh after the two API queries, as children may have started.
                    snapshot = processes()
                    roots = read_roots(run/'stage_roots.jsonl')
                    known.update(descendants(snapshot, roots))
                    raw = values['processes']
                    active = [int(row[1].strip()) for row in csv.reader(io.StringIO(raw))
                              if row and row[0].strip() == gpu]
                    foreign = [pid for pid in active if pid not in known or
                               (pid in snapshot and known[pid] != snapshot[pid]['start_ticks'])]
                    sample_end = time.perf_counter_ns()
                    if had_failure:
                        gap('recovered_query_interval', failure_gap_start, sample_end,
                            successful_attempt=attempt)
                        status['recovered_samples'] += 1
                    if sample_end-sample_start > GAP_SECONDS*1_000_000_000:
                        gap('slow_successful_sample', failure_gap_start, sample_end,
                            successful_attempt=attempt, sample_start_perf_ns=sample_start)
                    if last_sample_end is not None and sample_end-last_sample_end > GAP_SECONDS*1_000_000_000:
                        gap('successful_sample_interval', last_sample_start, sample_end,
                            previous_sample_end_perf_ns=last_sample_end)
                    observed.update(active)
                    sample_count += 1
                    row = dict(sample=sample_count, timestamp=datetime.datetime.now().astimezone().isoformat(),
                        perf_ns=sample_end, sample_start_perf_ns=sample_start, sample_end_perf_ns=sample_end,
                        successful_attempt=attempt, query_intervals=intervals,
                        gpu_state_csv=values['gpu_state'].strip(), compute_apps_csv=raw.strip(),
                        active_gpu_pids=active, foreign_or_unresolved_pids=foreign,
                        owned_processes=known, registered_roots=roots,
                        loadavg=Path('/proc/loadavg').read_text().strip(),
                        io_pressure=Path('/proc/pressure/io').read_text().strip(),
                        current_stage=(run/'current_stage').read_text().strip()
                            if (run/'current_stage').exists() else None)
                    record(output, row)
                    if foreign and not (run/'resource_conflict').exists():
                        (run/'resource_conflict').write_text(json.dumps(dict(
                            reason='foreign or unresolved GPU PID', pids=foreign,
                            sample=sample_count, sample_start_perf_ns=sample_start,
                            sample_end_perf_ns=sample_end))+'\n')
                    status.update(samples=sample_count, last_sample_monotonic=time.monotonic(),
                        last_sample_start_perf_ns=sample_start, last_sample_end_perf_ns=sample_end,
                        observed_gpu_pids=sorted(observed), owned_processes=known)
                    status.pop('recovering_gap_start_perf_ns', None)
                    publish('CONFLICT' if (run/'resource_conflict').exists() else 'RUNNING')
                    if not (run/'resource_monitor_ready.json').exists():
                        with (run/'resource_monitor_ready.json').open('x') as ready:
                            json.dump(status, ready)
                    last_sample_start, last_sample_end = sample_start, sample_end
                    completed = True
                    break
                if not completed and stopped:
                    break
                pause(max(0., iteration_started+2-time.monotonic()))
    except BaseException as error:
        status.update(error=repr(error))
        publish('FAILED')
        # Observation failure is separate from a genuine foreign-process conflict.
        raise
    else:
        publish('STOPPED_WITH_CONFLICT' if (run/'resource_conflict').exists() else 'STOPPED')


def _gaps(path):
    """Return complete JSONL rows; a concurrent partial append requires another read."""
    if not path.exists():
        return [], False
    raw = path.read_text()
    lines = raw.splitlines()
    partial = bool(raw and not raw.endswith('\n'))
    if partial:
        lines = lines[:-1]
    return [json.loads(line) for line in lines if line], partial


def gate(root, gpu, *, wait_seconds=150., after_perf_ns=None, since_perf_ns=None):
    if not math.isfinite(wait_seconds) or wait_seconds < 0:
        raise ValueError('gate wait must be finite and nonnegative')
    if any(value is not None and value < 0 for value in (after_perf_ns, since_perf_ns)):
        raise ValueError('gate boundaries must be nonnegative perf timestamps')
    run = Path(root)/'run'
    started = time.monotonic()
    deadline = started+wait_seconds
    last_reason = 'monitor has not published status'
    while True:
        if (run/'resource_conflict').exists():
            raise RuntimeError((run/'resource_conflict').read_text())
        path = run/'resource_monitor_status.json'
        status = json.loads(path.read_text()) if path.exists() else None
        partial_gap = False
        complete_gap_snapshot = True
        if since_perf_ns is not None:
            gaps, partial_gap = _gaps(run/'resource_gaps.jsonl')
            # Status is atomic, while the append-only gap file may be stale on NFS.
            complete_gap_snapshot = status is not None and len(gaps) >= status.get('gap_count', 0)
            interval_end = after_perf_ns if after_perf_ns is not None else time.perf_counter_ns()
            if interval_end < since_perf_ns:
                raise ValueError('formal interval ends before its start')
            crossing = [gap for gap in gaps if since_perf_ns < interval_end
                        and gap['end_perf_ns'] > since_perf_ns
                        and gap['start_perf_ns'] < interval_end]
            if crossing:
                raise RuntimeError('resource observation gap intersects the formal interval: '
                                   +json.dumps(crossing[0]))
        if status is not None:
            if status.get('gpu_uuid') != gpu:
                raise RuntimeError('resource monitor GPU identity differs')
            state = status.get('status')
            if state in {'FAILED', 'CONFLICT', 'STOPPED', 'STOPPED_WITH_CONFLICT'}:
                raise RuntimeError('resource monitor cannot authorize a request: '+json.dumps(status))
            age = time.monotonic()-status.get('last_sample_monotonic', float('-inf'))
            after = (after_perf_ns is None or
                     status.get('last_sample_start_perf_ns', -1) >= after_perf_ns)
            if state == 'RUNNING' and status.get('samples', 0) and 0 <= age <= 15 and after and not partial_gap and complete_gap_snapshot:
                result = {key: status.get(key) for key in (
                    'samples', 'scope', 'gpu_uuid', 'monitor_pid', 'observed_gpu_pids',
                    'gap_count', 'query_attempts', 'query_failures', 'sample_attempt_failures',
                    'recovered_samples', 'last_sample_start_perf_ns', 'last_sample_end_perf_ns',
                    'last_sample_monotonic')}
                result.update(status='NO_SAMPLED_CONFLICT', gate_wait_seconds=time.monotonic()-started,
                    sample_age_seconds=age, after_perf_ns=after_perf_ns, since_perf_ns=since_perf_ns)
                return result
            last_reason = f'state={state}, sample_age_seconds={age}, after_boundary_satisfied={after}'
        if time.monotonic() >= deadline:
            raise RuntimeError(f'resource gate timed out after {wait_seconds}s: {last_reason}')
        time.sleep(min(.2, max(0., deadline-time.monotonic())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--gpu', required=True)
    parser.add_argument('--register', type=int)
    parser.add_argument('--stage')
    parser.add_argument('--gate', action='store_true')
    parser.add_argument('--wait-seconds', type=float, default=150.)
    parser.add_argument('--after-perf-ns', type=int)
    parser.add_argument('--since-perf-ns', type=int)
    args = parser.parse_args()
    run = args.root/'run'
    if args.register is not None:
        try:
            ticks = process_info((Path('/proc')/str(args.register)/'stat').read_text())['start_ticks']
        except FileNotFoundError:
            ticks = None
        row = dict(pid=args.register, start_ticks=ticks, stage=args.stage,
                   registration='EXITED_BEFORE_REGISTRATION' if ticks is None else 'REGISTERED')
        with (run/'stage_roots.jsonl').open('a') as output:
            output.write(json.dumps(row)+'\n')
        print(json.dumps(row))
    elif args.gate:
        print(json.dumps(gate(args.root, args.gpu, wait_seconds=args.wait_seconds,
                             after_perf_ns=args.after_perf_ns, since_perf_ns=args.since_perf_ns)))
    else:
        monitor(args.root, args.gpu)


if __name__ == '__main__':
    main()
