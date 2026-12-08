"""Host-only observer tests; fake CUDA calls test ordering, never GPU timing."""
from contextlib import contextmanager
import copy
import json
from types import SimpleNamespace as NS

import pytest
import torch

from tests.test_kvzap_launch_observation import timeline, fake_cuda
from tests.test_kvzap_request_trace import hook_counts
from tools.run_kvzap_single_path import load_research
from tools.analyze_kvzap_launch_trace import analyze_host


class Norm(torch.nn.Module):
    def forward(self, x):
        return x + 1


class Attention(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.o_proj = Norm()
        self.consume = lambda: None

    def forward(self, *, hidden_states):
        self.consume()
        return self.o_proj(hidden_states)


class Block(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.input_layernorm, self.mlp = Norm(), Norm()
        self.self_attn = Attention()

    def forward(self, x):
        x = self.self_attn(hidden_states=self.input_layernorm(x))
        return self.mlp(x) + x  # Residual after FFN: successor must include it.


class Model(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.model = torch.nn.Module()
        self.model.layers = torch.nn.ModuleList([Block() for _ in range(36)])
        self.model.norm = Norm()

    def forward(self, x):
        for block in self.model.layers:
            x = block(x)
        return self.model.norm(x)


def make_frontend(variant, layer, module, operations, owner, aux):
    producer = load_research('sparse_kv_producer')
    cls = producer.FixedGraphKVzapFrontend if variant == 'fixed_graph' else producer.PostAuxKVzapFrontend
    f = cls.__new__(cls)
    f.module = module
    f.owner, f.score_stream = owner, aux
    if variant == 'fixed_graph':
        del f.score_stream
    f.window, f.hidden_input = torch.zeros(1), torch.zeros(1, 1, 3)
    f.dtype, f.input_dim = torch.float32, 3
    f.drop, f.mature_score, f.graph_scores = torch.zeros(1), torch.zeros(1), torch.zeros(1, 1, 3)
    f.pair = NS(layer=layer, call=127, initial_tokens=4096, capacity=257)
    f.producer = NS(current_call=127, post_call=127, closed=False, owner_check=lambda: operations.append((layer, 'owner_check')))
    f.consumer = NS(capacity=257, call=127, phase='ready', published_call=127, post_version=255)
    f.cursor, f.post_call, f.decode_posts = 127, 127, 127
    f.validate, f.closed, f.drained = False, False, False
    f.mode, f.graph_mlp = variant, True
    f.after_ffn = variant == 'post_aux_after_ffn_graph'
    f.pending_call, f.prepared_call = 127, None
    f.last_consumer_call, f.joined_call = 127, 126
    f.score_launches, f.score_joins = 127, 126
    f.post_joins, f.consumer_joins, f.terminal_joins = 0, 126, 0
    f.post_prepare_calls = f.decoder_submit_calls = f.deferred_submit_calls = 0
    f.hidden_input_copies = f.frontend_graph_replays = 0
    f._observations = {}
    f.input_ready = NS(record=lambda stream: operations.append((layer, 'input_ready')))
    f.score_ready = NS(record=lambda stream: operations.append((layer, 'score_ready')))
    f.predictor_graph = NS(replay=lambda: operations.append((layer, 'predictor')))
    f.update_window = lambda *a: operations.append((layer, 'mature'))
    if variant == 'fixed_graph':
        f.predictor = f._graph_predictor
    def backend(*args):
        f.pair.call += 1
        f.consumer.call = f.pair.call
        f.consumer.phase = 'await_post'
        f.consumer.post_version = 2*f.pair.call-1
        operations.append((layer, 'backend'))
    f.pair.before_attention = backend
    def consume():
        f.producer.current_call = f.pair.call+1
        if variant != 'fixed_graph':
            f.before_consumer(f.pair.call+1)
        f.pair.before_attention()
    module.consume = consume
    return f


def exercise(tmp_path, monkeypatch, variant, mode, *, fail=False):
    operations = []
    owner = NS(wait_event=lambda event: operations.append(('owner', 'wait')))
    aux = NS(wait_event=lambda event: operations.append(('aux', 'wait')))
    @contextmanager
    def stream(value):
        operations.append(('stream', 'enter'))
        yield
        operations.append(('stream', 'exit'))
    monkeypatch.setattr(torch.cuda, 'current_device', lambda: None)
    monkeypatch.setattr(torch.cuda, 'current_stream', lambda *a: owner)
    monkeypatch.setattr(torch.cuda, 'stream', stream)
    model = Model()
    observer = None if mode == 'none' else timeline.HostSubmissionTrace(tmp_path, mode=mode, window=(128, 131), layers=(0,17,35))
    frontends, handles, originals = [], [], []
    for layer in (0, 17, 35):
        block = model.model.layers[layer]
        f = make_frontend(variant, layer, block.self_attn, operations, owner, aux)
        originals.append({k: v for k, v in f.__dict__.items() if callable(v)})
        frontends.append(f)
        if observer:
            observer.attach_pair(f.pair, f)
        handles.append(block.self_attn.register_forward_hook(f.forward_hook, with_kwargs=True))
        if f.after_ffn:
            handles.append(block.register_forward_hook(f.after_decoder_hook))
    before = hook_counts(model)
    if observer:
        observer.install_model(model)
    start = timeline.time.perf_counter_ns()
    error = None
    try:
        for call in range(128, 132):
            if observer:
                observer.before_step(call)
            if fail:
                frontends[0].cursor = 12
            value = model(torch.ones(1, 1, 3))
            if observer:
                observer.after_step(call)
    except BaseException as exc:
        error = exc
    finally:
        end = timeline.time.perf_counter_ns()
        if observer:
            observer.close(error)
            observer.close()
    assert hook_counts(model) == before
    for f, original in zip(frontends, originals):
        assert {k: v for k, v in f.__dict__.items() if callable(v)} == original
    if fail:
        assert isinstance(error, ValueError)
        assert operations[-1] == (0, 'backend')  # Failed check precedes scoring/copy publication.
        with pytest.raises(ValueError):
            observer.export(request_start=start, request_end=end)
        return
    assert error is None, repr(error)
    if observer:
        observer.export(request_start=start, request_end=end)
        # Synthetic phase clocks only exercise offline closure, not model timing.
        timing = {p: dict(start_perf_ns=a, end_perf_ns=b, wall_us=(b-a)/1000)
                  for p, a, b in [('setup',start,start),('prefill',start,start),('decode',start,end),('finish',end,end)]}
        summary = dict(contract=dict(score_execution='post_graph' if variant == 'fixed_graph' else variant),
                       request_clock=dict(start_perf_ns=start,end_perf_ns=end),timing=timing,
                       request_wall_us=(end-start)/1000,request_plus_reset_wall_us=(end-start)/1000)
        (tmp_path/'summary.json').write_text(json.dumps(summary))
        result = analyze_host(tmp_path)
        assert len(result['cases']) == 9
        for row in result['cases']:
            assert sum(row['exclusive_host_ns'].values()) == row['successor_entry_span_ns']
            assert row['successor_return_span_ns'] >= row['successor_entry_span_ns']
            assert row['gpu_wait_time'] is row['ordinary_critical_path_cost'] is None
    return operations, value, [(f.post_call, f.cursor, f.consumer.phase, f.consumer.published_call) for f in frontends]


@pytest.mark.parametrize('variant', ['fixed_graph','post_aux_graph','post_aux_after_ffn_graph'])
def test_host_modes_preserve_original_calls_states_endpoints_and_cleanup(tmp_path, monkeypatch, fake_cuda, variant):
    outputs = []
    for mode in ('none', 'host_m0', 'host_m1'):
        folder = tmp_path/mode
        folder.mkdir()
        outputs.append(exercise(folder, monkeypatch, variant, mode))
    for actual in outputs[1:]:
        assert actual[0] == outputs[0][0]
        assert torch.equal(actual[1], outputs[0][1])
        assert actual[2] == outputs[0][2]
    assert fake_cuda == ([], [])


@pytest.mark.parametrize('mode', ['host_m0', 'host_m1'])
def test_failed_original_check_still_stops_and_restores(tmp_path, monkeypatch, fake_cuda, mode):
    exercise(tmp_path, monkeypatch, 'post_aux_after_ffn_graph', mode, fail=True)
    assert fake_cuda == ([], [])


def test_host_schedule_has_24_measurements_and_uninstrumented_brackets():
    from tools.run_kvzap_launch_observation import host_observation_schedule, request_schedule
    rows = [r for group in (0,1) for variant,modes in host_observation_schedule(group)
            for r in request_schedule(variant,modes) if r[0]=='measured']
    assert len(rows) == 24
    assert sum(r[2]=='none' for r in rows) == 12
    assert sum(r[2]=='host_m0' for r in rows) == sum(r[2]=='host_m1' for r in rows) == 6
    with pytest.raises(ValueError):
        request_schedule('post_aux_deferred', ('none','host_m0','host_m1','none'))
    with pytest.raises(ValueError):
        request_schedule('post_aux_graph', ('host_m1',))


def test_host_opt_in_keeps_ordinary_gates_and_rejects_cuda_markers():
    from tools.run_kvzap_paired_measurement import _validate_sample
    from tests.test_kvzap_single_path import host_submit_sample
    sample,reference = host_submit_sample('post_aux_graph')
    sample['launch_observation'] = dict(schema='kvzap-host-observation-1', mode='host_m1', window=[128,131],
        status='HOST_CAPTURED_UNREVIEWED',counts=dict(decode_steps=4,host_begin=100,host_end=100,
        nvtx_push=0,nvtx_pop=0,cuda_profiler_start=0,cuda_profiler_stop=0,device_synchronize=0))
    opts = dict(action='bench',jit_entries=['compiled'],host_submit=True)
    with pytest.raises(AssertionError):
        _validate_sample(sample,'post_aux_graph','O',reference,**opts)
    _validate_sample(sample,'post_aux_graph','O',reference,launch_observation='host_m1',**opts)
    sample['launch_observation']['counts']['device_synchronize'] = 1
    with pytest.raises(AssertionError):
        _validate_sample(sample,'post_aux_graph','O',reference,launch_observation='host_m1',**opts)


def test_source_region_drift_is_an_error():
    def work(self):
        return self
    with pytest.raises(ValueError, match='source region changed'):
        timeline.host_instrumented_method(work, None, [('bad','missing()','missing()')])


@pytest.mark.parametrize('defect', ['missing_successor', 'wrong_endpoint', 'missing_check', 'cuda_query', 'overflow'])
def test_host_analysis_rejects_incomplete_or_contaminated_capture(tmp_path, monkeypatch, fake_cuda, defect):
    exercise(tmp_path, monkeypatch, 'post_aux_after_ffn_graph', 'host_m1')
    path = tmp_path/'launch_observation.json'
    side = json.loads(path.read_text())
    if defect == 'missing_successor':
        side['spans'] = [r for r in side['spans'] if r['stage'] != 'successor_norm']
    elif defect == 'wrong_endpoint':
        next(r for r in side['spans'] if r['stage']=='successor_norm')['stage'] = 'ffn'
    elif defect == 'missing_check':
        next(r for r in side['spans'] if r['stage']=='check_decode')['stage'] = 'other'
    elif defect == 'cuda_query':
        side['added_cuda_queries'] = 1
    else:
        side['counts']['host_begin'] += 1
    path.write_text(json.dumps(side))
    with pytest.raises(ValueError):
        analyze_host(tmp_path)


def test_host_prepare_reuses_monitor_and_exact_validation_without_launching(tmp_path, monkeypatch):
    import subprocess
    from pathlib import Path
    from tools.run_kvzap_launch_observation import prepare_host_study, host_study_plan, request_schedule
    template = Path(__file__).resolve().parents[1]/'analysis/experiments/co_design_kvzap_minimal_observation_node01_20261207_r21'
    def forbidden(*args, **kwargs):
        pytest.fail('preparation attempted to launch a process')
    monkeypatch.setattr(subprocess, 'run', forbidden)
    monkeypatch.setattr(subprocess, 'Popen', forbidden)
    output = tmp_path/'new_root'
    result = prepare_host_study(template, output)
    assert result['status'] == 'PREPARED_NOT_LAUNCHED'
    for file in ('resource_monitor.py', 'test_resource_monitor.py'):
        assert (template/file).read_bytes() == (output/file).read_bytes()
    old, new = [(p/'run_observation.sh').read_text() for p in (template, output)]
    assert old[old.index('guard_idle()'):old.index('run_stage()')] == new[new.index('guard_idle()'):new.index('run_stage()')]
    assert 'nsys profile' not in new and 'capture_mode_probe' not in new
    assert 'Set the authorized idle GPU UUID' in new and '--review-host-study' in new
    assert all(f'run_child {s["label"]} ' in new for s in host_study_plan())
    assert new.count('--modes none host_m0 host_m1 none') == 3
    assert new.count('--modes none host_m1 host_m0 none') == 3
    assert '--selection-reference "$FROZEN_LONG"' in new
    assert 'fixed_after_$variant' in new and 'smoke_fixed_after_$variant' in new
    assert len(request_schedule(reset=True,host_study=True)) == 10
    with pytest.raises(FileExistsError):
        prepare_host_study(template, output)


@pytest.mark.parametrize('mode', ['host_m0', 'host_m1'])
@pytest.mark.parametrize('change', [dict(launch_window=[124,132]),dict(score_execution='post_aux_deferred'),
                                   dict(path='full'),dict(action='validate'),dict(score_diagnostics=True)])
def test_host_cli_rejects_changed_contract(mode, change, fake_cuda):
    from tests.test_kvzap_launch_observation import launch_args
    from tools.run_kvzap_single_path import validate_launch_observation_args
    options = dict(launch_observation=mode, launch_window=[128,131],score_execution='post_aux_graph')
    options.update(change)
    with pytest.raises(ValueError):
        validate_launch_observation_args(launch_args(**options))
    assert fake_cuda == ([], [])
