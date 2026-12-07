"""Small checks for continuous capture, observation-only hooks and safe cleanup.

The small modules below test instrumentation; they are not Qwen/FA correctness
or GPU performance evidence. Real record_function scopes are used throughout.
The CUDA Graph smoke checks collection capability, not complete trace coverage.
"""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import time

import pytest
import torch


_spec = importlib.util.spec_from_file_location(
    'request_trace_test_module',
    Path(__file__).resolve().parents[1]/'kvpress/research/sparse_kv_timeline.py')
timeline = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(timeline)
RequestTrace = timeline.RequestTrace


class FakeProfiler:
    """Replace only collection/export; Host scopes still use real Torch APIs."""
    def __init__(self, events, **configuration):
        self.events, self.configuration = events, configuration
        self.active = False

    def __enter__(self):
        assert not self.active
        self.events.append('profiler_enter')
        self.active = True
        return self

    def __exit__(self, *args):
        assert self.active
        self.events.append('profiler_exit')
        self.active = False

    def export_chrome_trace(self, path):
        assert not self.active, 'export must happen after collection stops'
        self.events.append('export')
        Path(path).write_text(json.dumps({'traceEvents': []}))


@pytest.fixture
def cpu_observation_only(monkeypatch):
    monkeypatch.setattr(torch.cuda, 'is_available', lambda: False)

    def forbidden(*args, **kwargs):
        pytest.fail('request recorder must not add CUDA events, waits or synchronization')

    for name in ('Event', 'synchronize', 'current_stream', 'current_device'):
        monkeypatch.setattr(torch.cuda, name, forbidden)


def fake_recorder(tmp_path, events, profiler_class=FakeProfiler):
    created = []

    def factory(**configuration):
        profiler = profiler_class(events, **configuration)
        created.append(profiler)
        return profiler

    return RequestTrace(tmp_path, profiler_factory=factory), created


def assert_endpoints(row):
    assert row['start_perf_ns'] <= row['start_after_perf_ns']
    assert row['start_after_perf_ns'] <= row['end_before_perf_ns']
    assert row['end_before_perf_ns'] <= row['end_perf_ns']


def test_one_capture_keeps_host_endpoints_and_exports_outside_request(
        tmp_path, cpu_observation_only):
    events = []
    recorder, created = fake_recorder(tmp_path, events)
    recorder.start()
    request_start = time.perf_counter_ns()
    with recorder.scope('request'):
        for call, phase in ((0, 'prefill'), (1, 'decode'), (2, 'decode')):
            recorder.call_index = call
            with recorder.scope(phase):
                events.append(phase)
                assert recorder.call(17, call, 'sparse', 'work', lambda: 7) == 7
        with recorder.scope('finish'):
            events.append('finish')
    request_end = time.perf_counter_ns()
    recorder.stop()
    assert events == ['profiler_enter', 'prefill', 'decode', 'decode', 'finish', 'profiler_exit']
    assert not (tmp_path/'request_trace_capture.json').exists()
    result = recorder.export(request_start=request_start, request_end=request_end)
    assert events[-1] == 'export' and len(created) == 1
    metadata = json.loads((tmp_path/'request_trace_capture.json').read_text())
    assert metadata['request_window'] == dict(start_perf_ns=request_start, end_perf_ns=request_end)
    assert result['status'] == metadata['status'] == 'CAPTURED_UNREVIEWED'
    assert metadata['scope_complete'] and not metadata['failed']
    assert metadata['configuration']['added_cuda_events'] == 0
    assert metadata['configuration']['added_cuda_waits'] == 0
    assert metadata['configuration']['added_cuda_synchronizations'] == 0
    assert not recorder.stack
    for row in metadata['spans']:
        assert_endpoints(row)
        assert request_start <= row['start_perf_ns'] <= row['end_perf_ns'] <= request_end
    assert {'start_wall_us', 'stop_wall_us', 'export_wall_us'} <= metadata['tool_timing'].keys()
    with pytest.raises(ValueError, match='already exported'):
        recorder.export(request_start=request_start, request_end=request_end)


class TinyAttention(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.o_proj = torch.nn.Linear(3, 3, bias=False)

    def forward(self, value):
        return self.o_proj(value + 1)


class TinyBlock(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.self_attn = TinyAttention()
        self.mlp = torch.nn.Linear(3, 3, bias=False)

    def forward(self, value):
        return self.mlp(self.self_attn(value))


class TinyModel(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.model = torch.nn.Module()
        self.model.layers = torch.nn.ModuleList([TinyBlock(), TinyBlock()])

    def forward(self, value):
        for layer in self.model.layers:
            value = layer(value)
        return value


def hook_counts(model):
    return [(len(module._forward_pre_hooks), len(module._forward_hooks))
            for module in model.modules()]


def test_all_layer_hooks_preserve_outputs_and_use_request_call_not_stale_pair(
        tmp_path, cpu_observation_only):
    torch.manual_seed(13)
    model = TinyModel().eval()
    value = torch.randn(1, 3)
    with torch.no_grad():
        expected = model(value)
        expected_next = model(expected)
    before = hook_counts(model)
    recorder, _ = fake_recorder(tmp_path, [])
    recorder.register_pair(0, SimpleNamespace(call=99, contexts={}, producer=None))
    recorder.start(model)
    with torch.no_grad():
        recorder.call_index = 0
        actual = model(value)
        recorder.call_index = 1
        actual_next = model(actual)
    recorder.stop()
    assert torch.equal(actual, expected) and torch.equal(actual_next, expected_next)
    assert hook_counts(model) == before and not recorder.handles and not recorder.stack
    assert len(recorder.spans) == 2 * 2 * 4
    for call in (0, 1):
        for layer in (0, 1):
            rows = [r for r in recorder.spans if r['call'] == call and r['layer'] == layer]
            assert [r['stage'] for r in rows] == ['decoder_layer', 'attention', 'o_proj', 'ffn']
            by_stage = {r['stage']: r for r in rows}
            assert by_stage['attention']['parent_id'] == by_stage['decoder_layer']['id']
            assert by_stage['o_proj']['parent_id'] == by_stage['attention']['id']
            assert by_stage['ffn']['parent_id'] == by_stage['decoder_layer']['id']
            for row in rows:
                assert_endpoints(row)
                if layer == 0:
                    assert row['state_before']['pair_call'] == 99


def test_normal_module_inside_an_existing_exception_handler_is_not_failed(
        tmp_path, cpu_observation_only):
    model = TinyModel()
    recorder, _ = fake_recorder(tmp_path, [])
    recorder.start(model)
    recorder.call_index = 1
    try:
        raise RuntimeError('previously handled caller failure')
    except RuntimeError:
        output = model(torch.zeros(1, 3))
    recorder.stop()
    assert output.shape == (1, 3)
    assert not recorder.failed
    assert all(not row['failed'] for row in recorder.spans)


@pytest.mark.parametrize('leave_scope_open', [False, True])
def test_module_failure_preserves_original_exception_and_cleans_deep_scopes(
        tmp_path, cpu_observation_only, leave_scope_open):
    model = TinyModel()
    recorder, _ = fake_recorder(tmp_path, [])

    class Failure(torch.nn.Module):
        def forward(self, value):
            if leave_scope_open:
                recorder.begin(0, 1, 'model', 'aborted_inner_work')
            raise RuntimeError('original module failure')

    model.model.layers[0].mlp = Failure()
    before = hook_counts(model)
    recorder.start(model)
    recorder.call_index = 1
    caught = None
    try:
        with pytest.raises(RuntimeError, match='original module failure') as exc:
            with recorder.scope('request'):
                model(torch.zeros(1, 3))
        caught = exc.value
    finally:
        # Keep any original failure if instrumentation itself has also failed.
        recorder.close(caught or RuntimeError('request aborted'))
    assert not recorder.stack and not recorder.handles
    assert hook_counts(model) == before
    assert recorder.failed and recorder.stopped
    assert any(row['failed'] for row in recorder.spans)
    with pytest.raises(ValueError, match='successful'):
        recorder.export(request_start=1, request_end=2)


def test_out_of_order_close_is_rejected_without_losing_scopes(
        tmp_path, cpu_observation_only):
    recorder, _ = fake_recorder(tmp_path, [])
    recorder.start()
    outer = recorder.begin(None, 1, 'model', 'outer')
    recorder.begin(None, 1, 'model', 'inner')
    with pytest.raises(ValueError, match='nesting order'):
        recorder.end(outer)
    assert len(recorder.stack) == 2
    recorder.close(RuntimeError('abort'))
    assert not recorder.stack and recorder.stopped and recorder.failed


def test_cleanup_profiler_failure_does_not_replace_request_failure(
        tmp_path, cpu_observation_only):
    class ExitFailure(FakeProfiler):
        def __exit__(self, *args):
            super().__exit__(*args)
            raise RuntimeError('profiler exit failed')

    model = TinyModel()
    before = hook_counts(model)
    recorder, _ = fake_recorder(tmp_path, [], ExitFailure)
    recorder.start(model)
    error = RuntimeError('request failed')
    recorder.close(error)
    assert recorder.stopped and recorder.failed
    assert not recorder.handles and hook_counts(model) == before
    assert any('profiler exit failed' in note for note in getattr(error, '__notes__', []))
    recorder.close(error)


def test_failed_model_hook_install_restores_partial_hooks(tmp_path, cpu_observation_only):
    block = TinyBlock()
    del block.mlp
    model = SimpleNamespace(model=SimpleNamespace(layers=[block]))
    before = hook_counts(block)
    events = []
    recorder, _ = fake_recorder(tmp_path, events)
    with pytest.raises(AttributeError, match='mlp'):
        recorder.start(model)
    assert recorder.failed and recorder.stopped
    assert not recorder.handles and hook_counts(block) == before
    assert events == ['profiler_enter', 'profiler_exit']


def test_export_failure_never_writes_success_capture(tmp_path, cpu_observation_only):
    class ExportFailure(FakeProfiler):
        def export_chrome_trace(self, path):
            raise OSError('trace disk write failed')

    recorder, _ = fake_recorder(tmp_path, [], ExportFailure)
    recorder.start()
    recorder.call(None, 0, 'model', 'work', lambda: None)
    recorder.stop()
    with pytest.raises(OSError, match='trace disk write failed'):
        recorder.export(request_start=1, request_end=2)
    assert not recorder.exported
    assert not (tmp_path/'request_trace_capture.json').exists()


def test_profiler_stop_failure_invalidates_export_and_releases_request_state(
        tmp_path, cpu_observation_only):
    class ExitFailure(FakeProfiler):
        def __exit__(self, *args):
            super().__exit__(*args)
            raise RuntimeError('profiler stop failed')

    recorder, _ = fake_recorder(tmp_path, [], ExitFailure)
    recorder.register_pair(0, SimpleNamespace(call=0, contexts={}, producer=None))
    recorder.start()
    recorder.call(0, 0, 'model', 'work', lambda: None)
    with pytest.raises(RuntimeError, match='profiler stop failed'):
        recorder.stop()
    assert recorder.stopped and recorder.failed and not recorder.pairs
    with pytest.raises(ValueError, match='successful'):
        recorder.export(request_start=1, request_end=2)
    assert not (tmp_path/'request_trace.json').exists()
    assert not (tmp_path/'request_trace_capture.json').exists()
    recorder.close()  # A failed stop is not repeated after its cleanup ran.


@pytest.mark.parametrize('existing', ['request_trace.json', 'request_trace_capture.json'])
def test_export_does_not_overwrite_either_existing_artifact(
        tmp_path, cpu_observation_only, existing):
    events = []
    recorder, _ = fake_recorder(tmp_path, events)
    recorder.start()
    recorder.stop()
    old = b'preserved original evidence\n'
    (tmp_path/existing).write_bytes(old)
    with pytest.raises(FileExistsError):
        recorder.export(request_start=1, request_end=2)
    assert (tmp_path/existing).read_bytes() == old
    assert events == ['profiler_enter', 'profiler_exit']
    assert not recorder.exported
    other = 'request_trace_capture.json' if existing == 'request_trace.json' else 'request_trace.json'
    assert not (tmp_path/other).exists()


def test_partial_profiler_start_failure_is_drained_without_masking_original(
        tmp_path, cpu_observation_only):
    class EnterFailure(FakeProfiler):
        def __enter__(self):
            super().__enter__()
            raise RuntimeError('partial profiler start failed')

    events = []
    recorder, _ = fake_recorder(tmp_path, events, EnterFailure)
    with pytest.raises(RuntimeError, match='partial profiler start failed'):
        recorder.start()
    assert recorder.failed and recorder.stopped
    assert events == ['profiler_enter', 'profiler_exit']
    assert recorder.warning_context is None
    with pytest.raises(ValueError, match='successful'):
        recorder.export(request_start=1, request_end=2)


def test_state_snapshots_use_host_scalars_without_tensor_reads(
        tmp_path, monkeypatch, cpu_observation_only):
    tensor = torch.empty(1)
    producer = SimpleNamespace(current_call=1, post_call=0, qkv=(tensor, tensor, tensor), drop=tensor)
    consumer = SimpleNamespace(phase='await_post', call=1, post_version=1, published_call=0,
                               pending_mature_position=64, lengths_cuda=tensor)
    pair = SimpleNamespace(call=1, contexts={'sparse': consumer}, producer=producer)
    frontend = SimpleNamespace(cursor=0, post_call=0, window=tensor)
    recorder, _ = fake_recorder(tmp_path, [])
    recorder.register_pair(17, pair, frontend)

    def forbidden(*args, **kwargs):
        pytest.fail('Host state snapshot must not read tensor values')

    for method in ('cpu', 'item', 'tolist', 'nonzero', '__bool__'):
        monkeypatch.setattr(torch.Tensor, method, forbidden)
    recorder.start()
    with recorder.scope('post', layer=17, call=1, path='selector'):
        producer.post_call = consumer.published_call = frontend.post_call = 1
        consumer.phase, consumer.post_version = 'ready', 3
        frontend.cursor = 1
    recorder.ready(17, 2, 'current_qkv_ready')
    recorder.stop()
    row = recorder.spans[0]
    assert row['state_before']['producer_post_call'] == 0
    assert row['state_after']['producer_post_call'] == 1
    assert row['state_before']['phase'] == 'await_post' and row['state_after']['phase'] == 'ready'
    assert row['state_before']['score_cursor'] == 0 and row['state_after']['score_cursor'] == 1
    assert recorder.spans[1]['stage'] == 'host_boundary_current_qkv_ready'
    # A JSON round trip also rejects accidental Tensor references in metadata.
    assert json.loads(json.dumps(recorder.spans))[0]['state_after']['post_version'] == 3


def test_real_cpu_profiler_exports_matching_record_function_labels(
        tmp_path, cpu_observation_only):
    recorder = RequestTrace(tmp_path, profile_memory=False)
    recorder.start()
    start = time.perf_counter_ns()
    with recorder.scope('request'):
        with recorder.scope('compute', layer=0, call=1):
            result = torch.ones(2) + torch.ones(2)
    end = time.perf_counter_ns()
    recorder.stop()
    recorder.export(request_start=start, request_end=end)
    assert torch.equal(result, torch.full((2,), 2.))
    trace = json.loads((tmp_path/'request_trace.json').read_text())
    annotations = {event['name'] for event in trace['traceEvents']
                   if event.get('cat') == 'user_annotation'}
    assert {row['trace_label'] for row in recorder.spans} <= annotations
    assert all('CUDA' not in value for value in recorder.configuration['activities'])


@torch.inference_mode()
def test_real_cuda_graph_trace_capability(tmp_path):
    """Require internal activities for this tiny known Graph and every replay.

    Synchronization below belongs to this isolated fixture's warmup/drain, not
    RequestTrace. Use the real runner's inference mode throughout capture and
    replay, including when earlier CUDA tests initialized graph state there.
    Labels surround capture; no record_function is captured into
    the Graph. Missing CUPTI/Graph activities fail capability explicitly rather
    than turning a CPU-only export into a successful CUDA observation.
    """
    if not torch.cuda.is_available():
        pytest.skip('CUDA is required for the Graph trace capability smoke')

    from tools.analyze_kvzap_request_trace import correlate_activities

    replay_count = 3
    source = torch.arange(256, device='cuda', dtype=torch.float32)
    intermediate, output = torch.empty_like(source), torch.empty_like(source)
    expected = (source + replay_count) * 2 + 3
    torch.cuda.synchronize()
    graph, stream = torch.cuda.CUDAGraph(), torch.cuda.Stream()
    recorder = RequestTrace(tmp_path, profile_memory=False)

    def compute():
        torch.mul(source, 2, out=intermediate)
        torch.add(intermediate, 3, out=output)

    try:
        recorder.start()
        request_start = time.perf_counter_ns()
        with recorder.scope('request'):
            with recorder.scope('graph_warmup'):
                stream.wait_stream(torch.cuda.current_stream())
                with torch.cuda.stream(stream):
                    for _ in range(3):
                        compute()
                stream.synchronize()
            with recorder.scope('graph_capture'):
                with torch.cuda.graph(graph, stream=stream):
                    compute()
            for call in range(1, replay_count + 1):
                with recorder.scope('graph_input_update', call=call):
                    source.add_(1)
                with recorder.scope('graph_replay', call=call):
                    graph.replay()
            with recorder.scope('finish'):
                torch.cuda.synchronize()
        request_end = time.perf_counter_ns()
        recorder.stop()
    except BaseException as error:
        recorder.close(error)
        raise
    recorder.export(request_start=request_start, request_end=request_end)
    torch.testing.assert_close(output, expected, rtol=0, atol=0)

    trace_path = tmp_path/'request_trace.json'
    assert trace_path.is_file()
    events = json.loads(trace_path.read_text())['traceEvents']
    annotations = {e['name']: e for e in events
                   if e.get('ph') == 'X' and e.get('cat') == 'user_annotation'}
    assert {row['trace_label'] for row in recorder.spans} <= annotations.keys()
    apis = [(i, e) for i, e in enumerate(events) if e.get('ph') == 'X'
            and e.get('cat') in ('cuda_runtime', 'cuda_driver')]
    kernels = [(i, e) for i, e in enumerate(events)
               if e.get('ph') == 'X' and e.get('cat') == 'kernel']
    assert kernels, 'CUDA Graph trace capability unavailable: no GPU kernel activities'
    matches, _ = correlate_activities(apis, kernels)
    for row in recorder.spans:
        if row['stage'] != 'graph_replay':
            continue
        annotation = annotations[row['trace_label']]
        start, end = annotation['ts'], annotation['ts'] + annotation['dur']
        launches = {i for i, e in apis if e.get('name') in ('cudaGraphLaunch', 'cuGraphLaunch')
                    and e.get('pid') == annotation.get('pid')
                    and e.get('tid') == annotation.get('tid') and start <= e['ts'] <= end}
        assert launches, ('CUDA Graph trace capability unavailable: replay API missing '
                          f'for replay {row["call"]}')
        internal = [i for i, _ in kernels if matches.get(i) in launches]
        assert len(internal) >= 2, (
            'CUDA Graph trace capability unavailable: the two internal kernels are '
            f'not uniquely associated with replay {row["call"]}')
    metadata = json.loads((tmp_path/'request_trace_capture.json').read_text())
    assert metadata['status'] == 'CAPTURED_UNREVIEWED'
    assert not metadata['failed']
