"""CPU-only checks for bounded NVTX collection and safe observer cleanup.

These replace every CUDA entry point used by LaunchTrace and forbid lazy CUDA
initialization. They do not establish Nsight activity coverage or model speed.
"""
import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

from tests.test_kvzap_request_trace import TinyModel, hook_counts


_spec = importlib.util.spec_from_file_location(
    'launch_observation_test_module',
    Path(__file__).resolve().parents[1]/'kvpress/research/sparse_kv_timeline.py')
timeline = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(timeline)


@pytest.fixture
def fake_cuda(monkeypatch):
    events, ranges = [], []

    def forbidden(*args, **kwargs):
        pytest.fail('CPU observation test attempted an unmocked CUDA operation')

    def push(label):
        ranges.append(label)
        events.append(('push', label))
        return len(ranges) - 1

    def pop():
        assert ranges, 'NVTX pop without matching push'
        events.append(('pop', ranges.pop()))
        return len(ranges)

    monkeypatch.setattr(torch.cuda, '_lazy_init', forbidden)
    for name in ('Event', 'current_stream', 'current_device'):
        monkeypatch.setattr(torch.cuda, name, forbidden)
    monkeypatch.setattr(torch.cuda.nvtx, 'range_push', push)
    monkeypatch.setattr(torch.cuda.nvtx, 'range_pop', pop)
    monkeypatch.setattr(torch.cuda.profiler, 'start', lambda: events.append(('start', None)))
    monkeypatch.setattr(torch.cuda.profiler, 'stop', lambda: events.append(('stop', None)))
    monkeypatch.setattr(torch.cuda, 'synchronize', lambda device=None: events.append(('sync', device)))
    return events, ranges


def assert_clock_brackets(spans):
    for span in spans:
        assert span['start_perf_ns'] <= span['start_after_perf_ns']
        assert span['start_after_perf_ns'] <= span['end_before_perf_ns'] <= span['end_perf_ns']


def test_marker_only_collects_selected_window_without_profiler_or_fence(tmp_path, fake_cuda):
    events, ranges = fake_cuda
    model = TinyModel().eval()
    expected_model = copy.deepcopy(model)
    counts_before = hook_counts(model)
    recorder = timeline.LaunchTrace(tmp_path, mode='nvtx', window=(2, 3), layers=[1])
    recorder.install_model(model)
    request_start = timeline.time.perf_counter_ns()
    with torch.no_grad():
        for call in range(1, 5):
            hidden = torch.full((1, 3), float(call))
            recorder.before_step(call)
            assert torch.equal(model(hidden), expected_model(hidden))
            recorder.after_step(call)
    request_end = timeline.time.perf_counter_ns()
    recorder.close()
    recorder.export(request_start=request_start, request_end=request_end)
    assert not ranges
    assert not any(name in {'start', 'stop', 'sync'} for name, _ in events)
    assert recorder.counts['cuda_profiler_start'] == recorder.counts['cuda_profiler_stop'] == 0
    assert recorder.counts['device_synchronize'] == 0
    assert recorder.counts['decode_steps'] == 2
    assert recorder.counts['nvtx_push'] == recorder.counts['nvtx_pop']
    assert hook_counts(model) == counts_before
    assert {span['call'] for span in recorder.spans} == {2, 3}
    assert {span['layer'] for span in recorder.spans} <= {None, 1}
    assert {'decode_step', 'attention', 'o_proj', 'ffn'} <= {s['stage'] for s in recorder.spans}
    assert_clock_brackets(recorder.spans)
    capture = json.loads((tmp_path/'launch_observation.json').read_text())
    assert capture['spans'] == recorder.spans
    with pytest.raises((ValueError, FileExistsError)):
        recorder.export(request_start=request_start, request_end=request_end)


def test_nsys_collection_has_one_start_and_one_tail_drain_outside_step_scopes(tmp_path, fake_cuda):
    events, ranges = fake_cuda
    recorder = timeline.LaunchTrace(tmp_path, mode='nsys', window=(2, 3), layers=[0])
    request_start = timeline.time.perf_counter_ns()
    for call in range(1, 5):
        recorder.before_step(call)
        recorder.after_step(call)
    request_end = timeline.time.perf_counter_ns()
    recorder.close()
    recorder.close()
    recorder.export(request_start=request_start, request_end=request_end)
    control = [name for name, _ in events if name in {'start', 'stop', 'sync'}]
    assert control == ['start', 'sync', 'stop']
    assert not ranges
    first_push = next(i for i, row in enumerate(events) if row[0] == 'push')
    last_pop = max(i for i, row in enumerate(events) if row[0] == 'pop')
    assert events.index(('start', None)) < first_push
    assert last_pop < next(i for i, row in enumerate(events) if row[0] == 'sync')
    assert recorder.counts['cuda_profiler_start'] == recorder.counts['cuda_profiler_stop'] == 1
    assert recorder.counts['device_synchronize'] == 1
    assert recorder.counts['decode_steps'] == 2
    assert_clock_brackets(recorder.spans)


def test_incomplete_nsys_capture_cannot_export_and_exception_cleanup_drains_once(tmp_path, fake_cuda):
    events, ranges = fake_cuda
    model = TinyModel()
    counts_before = hook_counts(model)
    recorder = timeline.LaunchTrace(tmp_path, mode='nsys', window=(1, 2), layers=[0])
    recorder.install_model(model)
    recorder.before_step(1)
    with pytest.raises(ValueError):
        recorder.export(request_start=1, request_end=2)
    recorder.close(RuntimeError('request aborted inside selected step'))
    recorder.close()
    assert not ranges and hook_counts(model) == counts_before
    assert [name for name, _ in events if name in {'start', 'sync', 'stop'}] == ['start', 'sync', 'stop']
    with pytest.raises(ValueError):
        recorder.export(request_start=1, request_end=2)
    assert not (tmp_path/'launch_observation.json').exists()


def test_frontend_wrappers_preserve_calls_and_restore_instance_attributes(tmp_path, fake_cuda):
    operations = []

    class Pair:
        layer, call = 17, 0

        def before_attention(self, value):
            self.call += 1
            operations.append(('backend', self.call, value))
            return value + 1

    class Frontend:
        def __init__(self):
            self.predictor = lambda value: value * 2
            self.update_window = lambda value: operations.append(('mature', value))

        def forward_hook(self, value):
            self.update_window(self.predictor(value))
            self._join(1, 'post')
            return value

        def before_consumer(self, call):
            return self._join(call - 1, 'consumer')

        def _join(self, call, kind):
            operations.append(('join', call, kind))
            return call

    pair, frontend = Pair(), Frontend()
    original_pair = pair.before_attention
    original_frontend = dict(frontend.__dict__)
    recorder = timeline.LaunchTrace(tmp_path, mode='nvtx', window=(1, 1), layers=[17])
    recorder.attach_pair(pair, frontend)
    recorder.before_step(1)
    assert pair.before_attention(3) == 4
    assert frontend.forward_hook(5) == 5
    assert frontend.before_consumer(2) == 1
    recorder.after_step(1)
    recorder.close()
    assert operations == [('backend', 1, 3), ('mature', 10),
                          ('join', 1, 'post'), ('join', 1, 'consumer')]
    assert pair.before_attention == original_pair and 'before_attention' not in pair.__dict__
    assert frontend.__dict__ == original_frontend
    assert {'backend', 'post', 'predictor', 'mature', 'join_post',
            'before_consumer', 'join_consumer'} <= {span['stage'] for span in recorder.spans}
    assert not fake_cuda[1]
    assert_clock_brackets(recorder.spans)


def launch_args(**changes):
    values = dict(launch_observation='nsys', launch_window=[124, 132], action='bench',
                  path='sparse', selected_cache='backend', selection_dispatch='fixed',
                  score_execution='post_aux_deferred', steps=257, request_trace=False,
                  outer_diagnostics=False, boundary_diagnostics=False, score_diagnostics=False,
                  jit_proof=Path('first_jit/summary.json'))
    values.update(changes)
    return SimpleNamespace(**values)


def test_default_ordinary_contract_does_not_require_a_capture_window(tmp_path, fake_cuda):
    from tools import run_kvzap_single_path as single
    args = single.build_parser().parse_args(['bench', '--path', 'full', '--model', str(tmp_path),
        '--predictor', str(tmp_path), '--input-jsonl', str(tmp_path/'input.jsonl'),
        '--output', str(tmp_path/'output'), '--steps', '1'])
    assert args.launch_observation == 'none'
    assert single.validate_launch_observation_args(args)[0] == 'none'
    assert fake_cuda[0] == []


@pytest.mark.parametrize('defect', [
    {'action': 'profile'}, {'action': 'memory'}, {'action': 'validate'},
    {'request_trace': True}, {'outer_diagnostics': True},
    {'boundary_diagnostics': True}, {'score_diagnostics': True},
    {'selected_cache': 'retained'}, {'path': 'native'},
    {'selection_dispatch': 'generic'}, {'score_execution': 'pre_aux'},
    {'launch_window': [0, 2]}, {'launch_window': [130, 128]},
    {'launch_window': [128, 258]},
])
def test_launch_capture_rejects_incompatible_observation_modes(defect, fake_cuda):
    from tools import run_kvzap_single_path as single
    with pytest.raises(ValueError):
        single.validate_launch_observation_args(launch_args(**defect))
    assert fake_cuda[0] == []


@pytest.mark.parametrize('mode', ['nvtx', 'ready_query', 'event_order', 'host_m0', 'host_m1'])
@pytest.mark.parametrize('entrypoint', ['run_sequence', 'run_request_trace_comparison'])
def test_paired_entrypoints_reject_launch_markers_before_io_or_child_start(
        tmp_path, monkeypatch, fake_cuda, entrypoint, mode):
    from tools import run_kvzap_paired_measurement as paired

    def forbidden(*args, **kwargs):
        pytest.fail('contaminated paired request reached evidence reads or a child launch')

    monkeypatch.setattr(paired, '_compact_references', forbidden)
    monkeypatch.setattr(paired.subprocess, 'run', forbidden)
    task_root = tmp_path/entrypoint
    base = launch_args(launch_observation=mode, score_execution='post')
    with pytest.raises(ValueError, match='launch observation|request comparison'):
        getattr(paired, entrypoint)(base, task_root=task_root, evidence_root=tmp_path/'missing_evidence')
    assert not task_root.exists()
    assert fake_cuda[0] == []


def completion_frontend(operations):
    pair = SimpleNamespace(layer=1, call=0)

    class Ready:
        def query(self):
            operations.append(('query', pair.call))
            return pair.call == 1

    class Frontend:
        mode = 'post_aux_deferred'

        def __init__(self):
            self.owner, self.score_stream = object(), object()
            self.score_ready = Ready()
            self.predictor = lambda value: value
            self.update_window = lambda value: operations.append(('mature', pair.call, value))

        def forward_hook(self, value):
            operations.append(('post_begin', pair.call))
            self.update_window(value)
            operations.append(('post_return', pair.call))
            return value

    return pair, Frontend()


def test_ready_query_only_samples_existing_event_after_original_post(tmp_path, fake_cuda):
    events, ranges = fake_cuda
    operations = []
    pair, frontend = completion_frontend(operations)
    original = dict(frontend.__dict__)
    probe = timeline.BranchCompletionProbe(tmp_path, mode='ready_query', window=(1, 2), layers=[1])
    probe.attach_pair(pair, frontend)
    model = TinyModel()
    before = hook_counts(model)
    probe.install_model(model)
    assert hook_counts(model) == before and not probe.handles
    assert frontend.predictor is original['predictor']
    assert frontend.update_window is original['update_window']
    sentinel = object()
    start = timeline.time.perf_counter_ns()
    for call in (1, 2, 3):
        pair.call = call
        probe.before_step(call)
        assert frontend.forward_hook(sentinel) is sentinel
        probe.after_step(call)
    end = timeline.time.perf_counter_ns()
    probe.close()
    probe.export(request_start=start, request_end=end)
    assert operations == [
        ('post_begin', 1), ('mature', 1, sentinel), ('post_return', 1), ('query', 1),
        ('post_begin', 2), ('mature', 2, sentinel), ('post_return', 2), ('query', 2),
        ('post_begin', 3), ('mature', 3, sentinel), ('post_return', 3)]
    assert frontend.__dict__ == original
    assert not events and not ranges
    assert probe.counts['event_queries'] == 2
    assert probe.counts['timing_event_records'] == probe.counts['setup_event_records'] == 0
    capture = json.loads((tmp_path/'launch_observation.json').read_text())
    assert [row['ready'] for row in capture['rows']] == [True, False]
    assert [row['call'] for row in capture['rows']] == [1, 2]
    for row in capture['rows']:
        assert row['post_before_perf_ns'] <= row['post_after_perf_ns'] <= row['query_before_perf_ns']
        assert row['query_before_perf_ns'] <= row['query_after_perf_ns']
        assert row['post_host_us'] == (row['post_after_perf_ns']-row['post_before_perf_ns'])/1000
        assert row['query_wall_us'] >= 0


def test_event_order_materializes_in_setup_and_keeps_signed_finish_result(tmp_path, monkeypatch, fake_cuda):
    events, ranges = fake_cuda
    operations, allocated = [], []
    pair, frontend = completion_frontend(operations)

    class Event:
        def __init__(self, *, enable_timing):
            assert enable_timing
            self.index = len(allocated)
            allocated.append(self)

        def record(self, stream):
            operations.append(('record', self.index, stream))

        def query(self):
            pytest.fail('event-order observation must not poll or query events')

        def elapsed_time(self, other):
            operations.append(('elapsed', self.index, other.index))
            return .125 if self.index == 0 else -.250

    owner = SimpleNamespace(synchronize=lambda: operations.append(('setup_sync',)))
    frontend.owner = owner
    original = dict(frontend.__dict__)
    monkeypatch.setattr(torch.cuda, 'Event', Event)
    monkeypatch.setattr(torch.cuda, 'current_stream', lambda device=None: owner)
    probe = timeline.BranchCompletionProbe(tmp_path, mode='event_order', window=(1, 2), layers=[1])
    probe.attach_pair(pair, frontend)
    probe.install_model(TinyModel())
    assert not probe.handles and frontend.predictor is original['predictor']
    assert len(allocated) == 4
    assert sum(row[0] == 'record' for row in operations) == 4
    assert sum(row[0] == 'setup_sync' for row in operations) == 1
    operations.clear()
    start = timeline.time.perf_counter_ns()
    sentinel = object()
    for call in (1, 2, 3):
        pair.call = call
        probe.before_step(call)
        assert frontend.forward_hook(sentinel) is sentinel
        probe.after_step(call)
    end = timeline.time.perf_counter_ns()
    assert sum(row[0] == 'record' for row in operations) == 4
    assert [(row[1], row[2]) for row in operations if row[0] == 'record'] == [
        (0, frontend.score_stream), (1, owner), (2, frontend.score_stream), (3, owner)]
    assert not any(row[0] in {'setup_sync', 'query', 'elapsed'} for row in operations)
    # The real runner has already drained branches in Finish before export.
    probe.close()
    probe.export(request_start=start, request_end=end)
    assert not events and not ranges
    assert frontend.__dict__ == original
    assert probe.counts['setup_event_records'] == probe.counts['timing_event_records'] == 4
    assert probe.counts['setup_stream_synchronize'] == 1
    assert probe.counts['event_queries'] == 0
    capture = json.loads((tmp_path/'launch_observation.json').read_text())
    assert [row['done_to_post_exit_us'] for row in capture['rows']] == [125., -250.]
    for row in capture['rows']:
        assert row['post_before_perf_ns'] <= row['done_record_before_perf_ns']
        assert row['done_record_before_perf_ns'] <= row['done_record_after_perf_ns']
        assert row['done_record_after_perf_ns'] <= row['post_after_perf_ns']
        assert row['post_after_perf_ns'] <= row['post_exit_record_before_perf_ns']
        assert row['post_exit_record_before_perf_ns'] <= row['post_exit_record_after_perf_ns']


@pytest.mark.parametrize('mode', ['ready_query', 'event_order'])
@pytest.mark.parametrize('defect', [{'path': 'full'}, {'score_execution': 'post'}])
def test_completion_probes_require_auxiliary_sparse_frontend(mode, defect, fake_cuda):
    from tools import run_kvzap_single_path as single
    with pytest.raises(ValueError):
        single.validate_launch_observation_args(launch_args(launch_observation=mode, **defect))
    assert fake_cuda[0] == []


@pytest.mark.parametrize('mode', ['ready_query', 'event_order'])
@pytest.mark.parametrize('execution', ['post_aux_after_ffn', 'post_aux_graph', 'post_aux_after_ffn_graph'])
def test_old_completion_probes_cannot_mistake_prepared_or_graph_branch_for_current_ready(mode, execution):
    from tools import run_kvzap_single_path as single
    with pytest.raises(ValueError, match='completion probe'):
        single.validate_launch_observation_args(launch_args(launch_observation=mode, score_execution=execution))


def test_late_submission_trace_marks_prepare_and_actual_predictor_replay_separately(tmp_path, fake_cuda):
    from types import SimpleNamespace
    pair = SimpleNamespace(layer=17, call=1, before_attention=lambda: None)
    operations = []

    class Frontend:
        after_ffn = True

        def forward_hook(self):
            operations.append('copy')

        def _predict_scores(self):
            operations.append('graph_replay')

        def update_window(self):
            operations.append('mature')

        def after_decoder_hook(self):
            self._predict_scores()
            self.update_window()

    frontend = Frontend()
    trace = timeline.LaunchTrace(tmp_path, mode='nvtx', window=(1, 1), layers=[17])
    trace.attach_pair(pair, frontend)
    trace.before_step(1)
    frontend.forward_hook()
    frontend.after_decoder_hook()
    trace.after_step(1)
    trace.close()
    spans = {r['stage']: r for r in trace.spans}
    assert operations == ['copy', 'graph_replay', 'mature']
    assert spans['post_prepare']['parent_id'] == spans['post']['parent_id']
    assert spans['predictor']['parent_id'] == spans['mature']['parent_id'] == spans['post']['id']
    assert spans['post_prepare']['end_perf_ns'] <= spans['post']['start_perf_ns']


def test_minimal_observation_schedule_separates_profiler_and_balances_controls():
    from collections import Counter
    from tools.run_kvzap_launch_observation import SPARSE, VARIANTS, observation_schedule, request_schedule
    measured, warmups = Counter(), 0
    for group in (0, 1):
        rows = observation_schedule(group)
        assert [v for v, kind, _ in rows if kind == 'controls'] == list(SPARSE if group == 0 else reversed(SPARSE))
        assert [kind for _, kind, _ in rows[:2]] == (['controls', 'trace'] if group == 0 else ['trace', 'controls'])
        for variant, kind, modes in rows:
            assert ('nsys' in modes) == (kind == 'trace')
            for role, v, mode in request_schedule(variant, modes):
                if role == 'warmup':
                    warmups += 1
                else:
                    measured[v, mode] += 1
    assert warmups == 24
    assert measured == Counter({(v, m): 2 for v in SPARSE for m in ('none', 'nvtx', 'nsys')})
    reset = request_schedule(reset=True)
    assert [v for _, v, _ in reset] == [*VARIANTS, *reversed(VARIANTS)]
    with pytest.raises(ValueError, match='separate workers'):
        request_schedule('fixed', ('none', 'nsys'))


def test_consumer_link_tracks_latest_event_generation_and_next_step():
    from tools.analyze_kvzap_launch_trace import event_links, consumer_link
    # Same Event is re-recorded each step; join scope.call labels its result,
    # while the parent step labels the real consumer execution.
    spans = {
        1: dict(id=1, stage='decode_step', call=128, parent_id=None),
        2: dict(id=2, stage='post', layer=17, call=128, parent_id=1),
        3: dict(id=3, stage='decode_step', call=129, parent_id=None),
        4: dict(id=4, stage='join_consumer', layer=17, call=128, parent_id=3),
        5: dict(id=5, stage='backend', layer=17, call=129, parent_id=3),
        6: dict(id=6, stage='post', layer=17, call=129, parent_id=3),
    }
    def api(i, scope, start, name):
        return dict(id=i, scope_id=scope, start=start, end=start+2, globalTid=1,
                    correlationId=i, name=name)
    apis = [api('old', 2, 100, 'cudaEventRecord'), api('wait', 4, 200, 'cudaStreamWaitEvent'),
            api('backend', 5, 210, 'cudaGraphLaunch'), api('new', 6, 240, 'cudaEventRecord')]
    def event(i, start):
        return dict(correlationId=i, eventId=8, globalPid=0, deviceId=0, contextId=1,
                    streamId=2 if i != 'wait' else 1, start=start, end=start+1)
    backend = dict(id='kernel', kind='KERNEL', api_id='backend', scope_id=5,
                   start=220, end=230, deviceId=0, contextId=1, streamId=1)
    data = dict(apis=apis, gpu=[backend], cuda_events=[event('old', 100), event('new', 240)],
                synchronization=[event('wait', 200)])
    dependencies = event_links(data, spans)
    branch = [dict(start=120, end=190)]
    row = consumer_link(17, 128, (0, 1, 1), branch, data, spans, dependencies, 'post_aux_graph')
    assert row['status'] == 'captured_dependency', row
    assert row['waits'][0]['latest_captured_record']['api_id'] == 'old'
    assert row['consumer_call'] == 129 and row['consumer_backend_kernel_count'] == 1
    assert row['branch_kernels_complete_before_arrival_lower_bound'] is True
    assert row['actual_gpu_wait_us'] is None and row['actual_gpu_wait_status'] == 'Unknown'
    assert row['arrival_to_backend_upper_bound_us'] == .020
    # The same event id on another layer cannot establish this dependency.
    spans[2]['layer'] = 35
    row = consumer_link(17, 128, (0, 1, 1), branch, data, spans, event_links(data, spans), 'post_aux_graph')
    assert 'consumer_event_record_generation_unresolved' in row['issues']
    data['cuda_events'] = []
    row = consumer_link(17, 128, (0, 1, 1), branch, data, spans, event_links(data, spans), 'post_aux_graph')
    assert row['status'] == 'requires_review' and row['actual_gpu_wait_us'] is None
