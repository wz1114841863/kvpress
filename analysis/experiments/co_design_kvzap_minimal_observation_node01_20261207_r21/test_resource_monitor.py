"""CPU fault injection for the experiment's bounded resource observer.

Run with system Python. No Torch, CUDA, nvidia-smi, real sleep or model executes.
The tests use temporary artifact directories and the monitor's public functions.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest
from unittest import mock


SPEC = importlib.util.spec_from_file_location(
    'resource_monitor_under_test', Path(__file__).with_name('resource_monitor.py'))
monitor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(monitor)
GPU = 'GPU-test-only'
GPU_CSV = f'3, {GPU}, NVIDIA A100-PCIE-40GB, 17, 40310, 0, 0, 210, 1215, 36, 35\n'


class FakeClock:
    def __init__(self, seconds=100.):
        self.seconds = seconds
        self.sleeps = []
        self.on_sleep = None

    def monotonic(self):
        return self.seconds

    def perf_counter_ns(self):
        return round(self.seconds * 1_000_000_000)

    def sleep(self, seconds):
        if seconds < 0:
            raise AssertionError('negative wait')
        self.sleeps.append(seconds)
        self.seconds += seconds
        if len(self.sleeps) > 10000 or self.seconds > 1000:
            raise AssertionError('unbounded simulated wait')
        if self.on_sleep is not None:
            self.on_sleep()


class ResourceMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='kvzap-resource-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.run = self.root / 'run'
        self.run.mkdir()
        self.clock = FakeClock()
        self.handlers = {}
        (self.run / 'stage_roots.jsonl').write_text(json.dumps(
            dict(pid=101, start_ticks=10, stage='model')) + '\n')

    def read_json(self, name):
        return json.loads((self.run / name).read_text())

    def read_lines(self, name):
        path = self.run / name
        return [json.loads(row) for row in path.read_text().splitlines()] if path.exists() else []

    def run_monitor(self, query, *, samples=1, snapshot=None, after_status=None):
        """Stop after persisted evidence, rather than racing a fake query's return."""
        snapshot = snapshot or {101: dict(ppid=1, start_ticks=10, state='S')}
        original_write = monitor.atomic_json
        statuses = []

        def write(path, value):
            original_write(path, value)
            if path.name == 'resource_monitor_status.json':
                statuses.append(dict(value))
                if after_status is not None:
                    after_status(value)
                if samples is not None and value.get('samples', 0) >= samples:
                    self.handlers[signal.SIGTERM](signal.SIGTERM, None)

        def target_query(command):
            self.assertIn('-i', command)
            self.assertEqual(command[command.index('-i')+1], GPU)
            return query(command)

        with mock.patch.object(monitor, 'time', self.clock), \
                mock.patch.object(monitor, 'query', side_effect=target_query) as call, \
                mock.patch.object(monitor, 'processes', return_value=snapshot), \
                mock.patch.object(monitor.signal, 'signal', side_effect=lambda sig, fn: self.handlers.update({sig: fn})), \
                mock.patch.object(monitor, 'atomic_json', side_effect=write):
            monitor.monitor(self.root, GPU)
        return call, statuses

    def status(self, *, state='RUNNING', start_ns=None, end_ns=None):
        end_ns = self.clock.perf_counter_ns() if end_ns is None else end_ns
        start_ns = end_ns - 100_000_000 if start_ns is None else start_ns
        value = dict(status=state, monitor_pid=123, gpu_uuid=GPU, samples=1,
                     last_sample_monotonic=end_ns/1_000_000_000,
                     last_sample_start_perf_ns=start_ns,
                     last_sample_end_perf_ns=end_ns,
                     observed_gpu_pids=[], owned_processes={})
        monitor.atomic_json(self.run / 'resource_monitor_status.json', value)
        return value

    def call_gate(self, **kwargs):
        with mock.patch.object(monitor, 'time', self.clock):
            return monitor.gate(self.root, GPU, **kwargs)

    def test_query_has_finite_30_second_timeout_and_reports_nonzero_exit(self):
        with mock.patch.object(monitor.subprocess, 'run', return_value=subprocess.CompletedProcess(
                ['nvidia-smi'], 0, stdout='ok', stderr='')) as call:
            self.assertEqual(monitor.query(['nvidia-smi']), 'ok')
            self.assertEqual(call.call_args.kwargs['timeout'], 30)
        with mock.patch.object(monitor.subprocess, 'run', return_value=subprocess.CompletedProcess(
                ['nvidia-smi'], 1, stdout='', stderr='driver query failed')):
            with self.assertRaisesRegex(RuntimeError, 'driver query failed'):
                monitor.query(['nvidia-smi'])

    def test_one_timeout_recovers_without_sticky_conflict_and_keeps_gap(self):
        calls = 0

        def query(command):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.clock.seconds += 30
                raise subprocess.TimeoutExpired(command, 30)
            self.clock.seconds += .1
            return GPU_CSV if any(x.startswith('--query-gpu=') for x in command) else ''

        call, statuses = self.run_monitor(query)
        self.assertEqual(call.call_count, 3)  # failed GPU query, then both queries
        self.assertIn('RECOVERING', [x['status'] for x in statuses])
        self.assertIn('RUNNING', [x['status'] for x in statuses])
        self.assertEqual(self.read_json('resource_monitor_status.json')['status'], 'STOPPED')
        self.assertFalse((self.run / 'resource_conflict').exists())
        self.assertEqual(len(self.read_lines('resource_samples.jsonl')), 1)
        gaps = self.read_lines('resource_gaps.jsonl')
        self.assertTrue(gaps)
        self.assertTrue(any(x['end_perf_ns'] - x['start_perf_ns'] >= 30_000_000_000 for x in gaps))
        self.assertEqual(self.read_json('resource_monitor_status.json')['recovered_samples'], 1)

    def test_two_attempt_failures_stop_without_unbounded_retry(self):
        calls = 0

        def query(command):
            nonlocal calls
            calls += 1
            self.clock.seconds += 30
            raise subprocess.TimeoutExpired(command, 30)

        with self.assertRaises((subprocess.TimeoutExpired, RuntimeError)):
            self.run_monitor(query, samples=None)
        self.assertEqual(calls, 2)
        self.assertEqual(self.read_json('resource_monitor_status.json')['status'], 'FAILED')
        self.assertFalse((self.run / 'resource_conflict').exists())
        self.assertFalse(self.read_lines('resource_samples.jsonl'))
        self.assertLess(self.clock.seconds, 165)

    def test_foreign_gpu_pid_remains_sticky_after_later_empty_sample(self):
        calls = 0

        def query(command):
            nonlocal calls
            calls += 1
            self.clock.seconds += .1
            if any(x.startswith('--query-gpu=') for x in command):
                return GPU_CSV
            return f'{GPU}, 999, 512\n' if calls == 2 else ''

        self.run_monitor(query, samples=2)
        rows = self.read_lines('resource_samples.jsonl')
        self.assertEqual(rows[0]['foreign_or_unresolved_pids'], [999])
        self.assertEqual(rows[1]['foreign_or_unresolved_pids'], [])
        self.assertEqual(self.read_json('resource_monitor_status.json')['status'], 'STOPPED_WITH_CONFLICT')
        self.assertTrue((self.run / 'resource_conflict').exists())
        # Even an apparently fresh RUNNING status cannot erase the recorded conflict.
        self.status()
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0)

    def test_long_successful_query_is_recorded_as_unknown_gap(self):
        def query(command):
            self.clock.seconds += 7 if any(x.startswith('--query-gpu=') for x in command) else .1
            return GPU_CSV if any(x.startswith('--query-gpu=') for x in command) else ''

        self.run_monitor(query)
        self.assertFalse((self.run / 'resource_conflict').exists())
        self.assertTrue(self.read_lines('resource_gaps.jsonl'))
        self.status()
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0, since_perf_ns=100_000_000_000)

    def test_slow_successful_sample_interval_is_a_gap_even_when_queries_are_fast(self):
        delayed = False

        def after_status(value):
            nonlocal delayed
            if not delayed and value.get('samples') == 1:
                delayed = True
                self.clock.seconds += 7

        def query(command):
            self.clock.seconds += .1
            return GPU_CSV if any(x.startswith('--query-gpu=') for x in command) else ''

        self.run_monitor(query, samples=2, after_status=after_status)
        gaps = self.read_lines('resource_gaps.jsonl')
        self.assertTrue(any(x['end_perf_ns']-x['start_perf_ns'] > 6_000_000_000 for x in gaps))
        self.assertEqual(len(self.read_lines('resource_samples.jsonl')), 2)
        attempts = self.read_lines('resource_query_attempts.jsonl')
        self.assertTrue(attempts)
        self.assertTrue(all(x['end_perf_ns']-x['start_perf_ns'] < 1_000_000_000 for x in attempts))

    def test_failure_gap_covers_last_reliable_sample_through_recovery(self):
        calls = 0

        def query(command):
            nonlocal calls
            calls += 1
            if calls == 3:
                self.clock.seconds += 30
                raise subprocess.TimeoutExpired(command, 30)
            self.clock.seconds += .1
            return GPU_CSV if any(x.startswith('--query-gpu=') for x in command) else ''

        self.run_monitor(query, samples=2)
        self.assertEqual(calls, 5)
        gaps = self.read_lines('resource_gaps.jsonl')
        self.assertTrue(any(x['start_perf_ns'] <= 100_000_000_000 and
                            x['end_perf_ns'] >= self.clock.perf_counter_ns() for x in gaps))
        self.status()
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0, since_perf_ns=101_000_000_000)

    def test_fresh_running_status_is_accepted(self):
        self.status()
        result = self.call_gate(wait_seconds=0)
        self.assertEqual(result['status'], 'NO_SAMPLED_CONFLICT')
        self.assertEqual(self.clock.sleeps, [])

    def test_recovering_status_waits_for_new_success(self):
        self.status(state='RECOVERING')
        self.clock.on_sleep = lambda: self.status()
        result = self.call_gate(wait_seconds=2)
        self.assertEqual(result['status'], 'NO_SAMPLED_CONFLICT')
        self.assertTrue(self.clock.sleeps)

    def test_recovery_wait_is_finite(self):
        self.status(state='RECOVERING')
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=2)
        self.assertLessEqual(self.clock.seconds, 102.5)

    def test_failed_status_is_not_accepted(self):
        self.status(state='FAILED')
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=2)
        self.assertEqual(self.clock.sleeps, [])

    def test_old_running_sample_is_not_fresh_merely_because_status_is_running(self):
        self.status(start_ns=70_000_000_000, end_ns=71_000_000_000)
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0)

    def test_after_requires_new_sample_start_not_merely_a_new_end(self):
        self.status(start_ns=99_000_000_000, end_ns=100_000_000_000)
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0, after_perf_ns=99_500_000_000)
        self.status(start_ns=99_500_000_000, end_ns=100_000_000_000)
        result = self.call_gate(wait_seconds=0, after_perf_ns=99_500_000_000)
        self.assertEqual(result['status'], 'NO_SAMPLED_CONFLICT')

    def test_gate_can_wait_for_a_sample_wholly_after_requested_boundary(self):
        self.status(start_ns=99_000_000_000, end_ns=100_000_000_000)
        self.clock.on_sleep = lambda: self.status(start_ns=self.clock.perf_counter_ns(),
                                                  end_ns=self.clock.perf_counter_ns())
        result = self.call_gate(wait_seconds=2, after_perf_ns=100_000_000_000)
        self.assertEqual(result['status'], 'NO_SAMPLED_CONFLICT')
        self.assertTrue(self.clock.sleeps)

    def test_recovered_gap_still_invalidates_formal_since_window(self):
        self.status()
        (self.run / 'resource_gaps.jsonl').write_text(json.dumps(dict(
            kind='query_timeout_recovered', start_perf_ns=95_000_000_000,
            end_perf_ns=98_000_000_000)) + '\n')
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0, since_perf_ns=96_000_000_000)
        # A later formal interval may begin after that historical gap.
        result = self.call_gate(wait_seconds=0, since_perf_ns=98_000_000_000)
        self.assertEqual(result['status'], 'NO_SAMPLED_CONFLICT')

    def test_gap_after_formal_request_end_does_not_retroactively_invalidate_it(self):
        self.clock.seconds = 112
        self.status(start_ns=111_000_000_000, end_ns=112_000_000_000)
        (self.run / 'resource_gaps.jsonl').write_text(json.dumps(dict(
            kind='post_request_timeout', start_perf_ns=106_000_000_000,
            end_perf_ns=110_000_000_000)) + '\n')
        result = self.call_gate(wait_seconds=0, since_perf_ns=100_000_000_000,
                                after_perf_ns=105_000_000_000)
        self.assertEqual(result['status'], 'NO_SAMPLED_CONFLICT')

    def test_recovered_gap_crossing_formal_end_still_invalidates_request(self):
        self.clock.seconds = 112
        self.status(start_ns=111_000_000_000, end_ns=112_000_000_000)
        (self.run / 'resource_gaps.jsonl').write_text(json.dumps(dict(
            kind='crossing_timeout', start_perf_ns=104_000_000_000,
            end_perf_ns=110_000_000_000)) + '\n')
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0, since_perf_ns=100_000_000_000,
                           after_perf_ns=105_000_000_000)

    def test_partial_gap_append_never_authorizes_an_unknown_formal_window(self):
        self.status()
        (self.run / 'resource_gaps.jsonl').write_text('{"kind":"query_failure",')
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0, since_perf_ns=98_000_000_000)

    def test_wrong_gpu_status_cannot_authorize_target_gpu(self):
        value = self.status()
        value['gpu_uuid'] = 'GPU-another-device'
        monitor.atomic_json(self.run / 'resource_monitor_status.json', value)
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0)

    def test_new_status_cannot_authorize_before_all_gap_rows_become_visible(self):
        value = self.status()
        value['gap_count'] = 1
        monitor.atomic_json(self.run / 'resource_monitor_status.json', value)
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0, since_perf_ns=99_000_000_000)

        def make_gap_visible():
            (self.run / 'resource_gaps.jsonl').write_text(json.dumps(dict(
                kind='old_gap', start_perf_ns=95_000_000_000,
                end_perf_ns=98_000_000_000)) + '\n')

        self.clock.on_sleep = make_gap_visible
        result = self.call_gate(wait_seconds=2, since_perf_ns=99_000_000_000)
        self.assertEqual(result['status'], 'NO_SAMPLED_CONFLICT')
        self.assertTrue(self.clock.sleeps)

    def test_missing_status_is_not_zero_activity(self):
        with self.assertRaises(RuntimeError):
            self.call_gate(wait_seconds=0)

    def test_pid_reuse_cannot_inherit_root_or_descendant_authorization(self):
        snapshot = {101: dict(ppid=1, start_ticks=20),
                    102: dict(ppid=101, start_ticks=21)}
        self.assertEqual(monitor.descendants(snapshot, {101: 10}), {})
        self.assertEqual(monitor.descendants(snapshot, {101: 20}), {101: 20, 102: 21})

    def test_signal_during_successful_query_does_not_start_second_query(self):
        def query(command):
            self.handlers[signal.SIGTERM](signal.SIGTERM, None)
            return GPU_CSV

        call, _ = self.run_monitor(query, samples=None)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(self.read_json('resource_monitor_status.json')['status'], 'STOPPED')
        self.assertFalse(self.read_lines('resource_samples.jsonl'))
        self.assertFalse((self.run / 'resource_conflict').exists())

    def test_signal_during_failed_query_does_not_start_another_attempt(self):
        calls = 0

        def query(command):
            nonlocal calls
            calls += 1
            self.handlers[signal.SIGTERM](signal.SIGTERM, None)
            raise subprocess.TimeoutExpired(command, 30)

        try:
            self.run_monitor(query, samples=None)
        except (subprocess.TimeoutExpired, RuntimeError):
            pass  # Failure classification is allowed; retry after stop is not.
        self.assertEqual(calls, 1)
        self.assertLess(self.clock.seconds, 102)


if __name__ == '__main__':
    unittest.main(verbosity=2)
