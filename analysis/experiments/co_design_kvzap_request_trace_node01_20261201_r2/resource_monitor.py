#!/usr/bin/env python3
"""Sample one GPU; authorize only registered stage roots and their descendants."""
import argparse
import csv
import datetime
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import time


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
    result = subprocess.run(command, capture_output=True, text=True, timeout=7)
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
    run = root/'run'
    stopped = False
    def stop(_signum, _frame):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    known, observed, sample_count = {}, set(), 0
    status = dict(status='STARTING', monitor_pid=os.getpid(), gpu_uuid=gpu,
        scope='Two-second samples and process ancestry; not proof of zero interference or Host jitter')
    try:
        with (run/'resource_samples.jsonl').open('x') as output:
            while not stopped:
                started = time.monotonic()
                roots = read_roots(run/'stage_roots.jsonl')
                snapshot = processes()
                known.update(descendants(snapshot, roots))
                gpu_state = query(['nvidia-smi', '-i', gpu,
                    '--query-gpu=index,uuid,name,memory.used,memory.free,utilization.gpu,utilization.memory,clocks.sm,clocks.mem,power.draw,temperature.gpu',
                    '--format=csv,noheader,nounits'])
                raw = query(['nvidia-smi', '--query-compute-apps=gpu_uuid,pid,used_gpu_memory',
                             '--format=csv,noheader,nounits'])
                # Refresh after the API query: a new nested model process may
                # have started since the first snapshot.
                snapshot = processes()
                roots = read_roots(run/'stage_roots.jsonl')
                known.update(descendants(snapshot, roots))
                active = [int(row[1].strip()) for row in csv.reader(io.StringIO(raw))
                          if row and row[0].strip() == gpu]
                foreign = [pid for pid in active if pid not in known or
                           (pid in snapshot and known[pid] != snapshot[pid]['start_ticks'])]
                observed.update(active)
                sample_count += 1
                row = dict(sample=sample_count, timestamp=datetime.datetime.now().astimezone().isoformat(),
                    perf_ns=time.perf_counter_ns(), gpu_state_csv=gpu_state.strip(),
                    compute_apps_csv=raw.strip(), active_gpu_pids=active, foreign_or_unresolved_pids=foreign,
                    owned_processes=known, registered_roots=roots,
                    loadavg=Path('/proc/loadavg').read_text().strip(),
                    io_pressure=Path('/proc/pressure/io').read_text().strip(),
                    current_stage=(run/'current_stage').read_text().strip() if (run/'current_stage').exists() else None)
                output.write(json.dumps(row)+'\n')
                output.flush()
                if foreign and not (run/'resource_conflict').exists():
                    (run/'resource_conflict').write_text(json.dumps(dict(reason='foreign or unresolved GPU PID', pids=foreign))+'\n')
                status.update(status='CONFLICT' if (run/'resource_conflict').exists() else 'RUNNING',
                    samples=sample_count, last_sample_monotonic=time.monotonic(),
                    observed_gpu_pids=sorted(observed), owned_processes=known)
                atomic_json(run/'resource_monitor_status.json', status)
                if not (run/'resource_monitor_ready.json').exists():
                    with (run/'resource_monitor_ready.json').open('x') as ready:
                        json.dump(status, ready)
                # Interruptible in small slices, so the exit trap can join us.
                until = started+2
                while not stopped and time.monotonic() < until:
                    time.sleep(max(0., min(.2, until-time.monotonic())))
    except BaseException as error:
        status.update(status='FAILED', error=repr(error))
        if not (run/'resource_conflict').exists():
            (run/'resource_conflict').write_text(json.dumps(dict(reason='resource monitor failed', error=repr(error)))+'\n')
        atomic_json(run/'resource_monitor_status.json', status)
        raise
    else:
        status.update(status='STOPPED_WITH_CONFLICT' if (run/'resource_conflict').exists() else 'STOPPED', samples=sample_count)
        atomic_json(run/'resource_monitor_status.json', status)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--gpu', required=True)
    parser.add_argument('--register', type=int)
    parser.add_argument('--stage')
    parser.add_argument('--gate', action='store_true')
    args = parser.parse_args()
    run = args.root/'run'
    if args.register is not None:
        try:
            ticks = process_info((Path('/proc')/str(args.register)/'stat').read_text())['start_ticks']
        except FileNotFoundError:
            ticks = None  # A CPU-only gate may already have exited; grants no authorization.
        row = dict(pid=args.register, start_ticks=ticks, stage=args.stage,
                   registration='EXITED_BEFORE_REGISTRATION' if ticks is None else 'REGISTERED')
        with (run/'stage_roots.jsonl').open('a') as output:
            output.write(json.dumps(row)+'\n')
        print(json.dumps(row))
    elif args.gate:
        if (run/'resource_conflict').exists():
            raise RuntimeError((run/'resource_conflict').read_text())
        status = json.loads((run/'resource_monitor_status.json').read_text())
        if status['status'] != 'RUNNING' or not status.get('samples') or time.monotonic()-status['last_sample_monotonic'] > 15:
            raise RuntimeError(f'resource monitor is failed or stale: {status}')
        print(json.dumps(dict(status='NO_SAMPLED_CONFLICT', samples=status['samples'], scope=status['scope'])))
    else:
        monitor(args.root, args.gpu)


if __name__ == '__main__':
    main()
