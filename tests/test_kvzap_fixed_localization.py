"""CPU tests for observation boundaries and retained gates, not GPU/model proof."""
from contextlib import nullcontext
import copy
from pathlib import Path
import sys
from types import SimpleNamespace
import weakref

import pytest
import torch

from tools import run_kvzap_fixed_localization as locate
from tools import run_kvzap_minimal_control as control
from tools import run_kvzap_single_path as single
from tests.test_kvzap_minimal_control import GPU, artifacts, frozen


@pytest.fixture
def small_schema(monkeypatch):
    # Exercise full call/order/coverage logic with small CPU tensors. A separate
    # test checks the production endpoints and exact storage/copy budget.
    decode = {'input_ids': ((1, 1), torch.int64), 'layer0/hidden': ((1, 1, 4), torch.bfloat16)}
    prefill = {'input_ids': ((1, 4096), torch.int64), 'layer0/hidden': decode['layer0/hidden']}
    monkeypatch.setattr(locate, 'DECODE', decode)
    monkeypatch.setattr(locate, 'PREFILL', prefill)


def write_trace(folder, tokens, *, difference=None, prefill_ids=None):
    tensors, records = {}, []
    for call, name in locate.expected_entries():
        shape, dtype = (locate.PREFILL if call == 0 else locate.DECODE)[name]
        value = torch.zeros(shape, dtype=dtype)
        if name == 'input_ids':
            value.copy_(torch.tensor([prefill_ids or [1]*4096] if call == 0 else [[tokens[call-1]]]))
        if difference == (call, name):
            value.view(-1)[0] += 1
        tensors[locate.tensor_key(call, name)] = value
        records.append(dict(call=call, endpoint=name, shape=list(shape), dtype=str(dtype),
            stride=list(value.stride()), storage_offset=0, data_ptr=256, owner_stream=1,
            bytes=value.numel()*value.element_size()))
    size = sum(r['bytes'] for r in records)
    metadata = dict(schema=locate.SCHEMA, complete=True, steps=locate.STEPS, diagnostic_only=True,
        transfers_complete=True, completed_model_calls=list(range(locate.STEPS+1)),
        submitted_entries=len(records), expected_entries=len(records), payload_bytes=size,
        allocated_pinned_host_bytes=size, source_gpu_objects_retained=False, scope=locate.SCOPE)
    data = dict(metadata=metadata, records=records, tensors=tensors)
    torch.save(data, folder/'fixed_trace.pt')
    control.write_json(folder/'fixed_trace.json', metadata)
    return data


def mark_report(folder):
    path = folder/('failure.json' if (folder/'failure.json').exists() else 'summary.json')
    report = control.read_json(path)
    report['fixed_localization'] = locate.SCHEMA
    control.write_json(path, report)
    return report


def test_production_schema_budget_and_fixed_only_command(frozen, tmp_path):
    assert len(locate.DECODE) == 13 and len(locate.PREFILL) == 5
    total = sum(torch.empty(shape, dtype=dtype).numel()*torch.empty((), dtype=dtype).element_size()
                for shape, dtype in locate.PREFILL.values())
    total += 257*sum(torch.empty(shape, dtype=dtype).numel()*torch.empty((), dtype=dtype).element_size()
                     for shape, dtype in locate.DECODE.values())
    assert total == 19015688
    argv = control.command('F1', frozen[1]['contract'], frozen[0], tmp_path/'F1', fixed_localization=True)
    args = single.build_parser().parse_args(argv[5:])
    locate.validate_args(args)
    assert 'run_kvzap_fixed_localization' in argv[4]
    with pytest.raises(ValueError, match='fixed-only'):
        control.command('P0', frozen[1]['contract'], frozen[0], tmp_path/'P0', fixed_localization=True)
    for key, bad in [('action', 'bench'), ('score_execution', 'post_aux_deferred'), ('steps', 130),
                     ('proof', None), ('request_trace', True), ('launch_observation', 'nvtx')]:
        changed = copy.copy(args)
        setattr(changed, key, bad)
        with pytest.raises(ValueError, match='frozen'):
            locate.validate_args(changed)


def test_observed_success_and_failure_keep_original_gates(frozen, tmp_path, small_schema):
    path, reference, terminal = frozen
    reference['contract']['prefill_token_ids'] = [1]*4096
    for stage, failed in [('F0', False), ('F1', True)]:
        folder = artifacts(tmp_path, frozen, stage, fail=failed)
        report = mark_report(folder)
        tokens = report.get('actual_token_ids', report.get('token_ids'))[0]
        write_trace(folder, tokens)
        if not failed:
            with pytest.raises(ValueError, match='ordinary validation'):
                single.check_gate(report, reference['contract'], control.STEPS)
        with pytest.raises(ValueError, match='observation mode|ordinary validation'):
            control.audit_request(folder, int(failed), path, reference, terminal, GPU)
        assert control.audit_request(folder, int(failed), path, reference, terminal, GPU,
            fixed_localization=True)['status'] == ('MODEL_FAILED_RECORDED' if failed else 'PASS')
        assert locate.audit_trace(folder, reference)['complete']
    report = control.read_json(tmp_path/'F0/summary.json')
    report['adapters'][0]['qkv_exact'] -= 1
    with pytest.raises(ValueError, match='gate failed'):
        single.check_gate(report, reference['contract'], control.STEPS, fixed_localization=True)


@pytest.mark.parametrize('defect', ['missing', 'reordered', 'nan', 'dtype', 'unread', 'incomplete',
                                  'bytes', 'owner', 'tokens', 'prefill'])
def test_incomplete_or_inconsistent_trace_is_rejected(tmp_path, frozen, small_schema, defect):
    _, reference, _ = frozen
    reference['contract']['prefill_token_ids'] = [1]*4096
    folder = artifacts(tmp_path, frozen, 'F0')
    mark_report(folder)
    data = write_trace(folder, reference['token_ids'][0])
    if defect == 'missing':
        del data['tensors']['u62/layer0/hidden']
    elif defect == 'reordered':
        data['records'][2:4] = reversed(data['records'][2:4])
    elif defect == 'nan':
        data['tensors']['u62/layer0/hidden'][0, 0, 0] = float('nan')
    elif defect == 'dtype':
        data['tensors']['u62/layer0/hidden'] = data['tensors']['u62/layer0/hidden'].float()
    elif defect == 'unread':
        data['metadata']['transfers_complete'] = False
    elif defect == 'incomplete':
        data['metadata']['completed_model_calls'].pop()
    elif defect == 'bytes':
        data['metadata']['payload_bytes'] += 1
    elif defect == 'owner':
        data['records'][3]['owner_stream'] = 2
    elif defect == 'tokens':
        data['tensors']['u119/input_ids'][0, 0] += 1
    elif defect == 'prefill':
        data['tensors']['u0/input_ids'][0, 0] += 1
    torch.save(data, folder/'fixed_trace.pt')
    control.write_json(folder/'fixed_trace.json', data['metadata'])
    with pytest.raises(ValueError):
        locate.audit_trace(folder, reference)


@pytest.mark.parametrize('difference,before', [((62, 'layer0/hidden'), True),
    ((119, 'layer0/hidden'), False), ((0, 'layer0/hidden'), True), (None, False)])
def test_cpu_comparison_keeps_feedback_and_observation_limits(tmp_path, small_schema, difference, before):
    left, right = tmp_path/'F0', tmp_path/'F1'
    left.mkdir()
    right.mkdir()
    tokens = [11]*257
    write_trace(left, tokens)
    tokens[118] = 1030
    write_trace(right, tokens, difference=difference)
    result = locate.compare_traces(left, right)
    assert result['first_different_input_call'] == 119
    row = result['first_observed_before_input_feedback']
    assert bool(row) == before
    if before:
        assert (row['call'], row['endpoint']) == difference
    else:
        assert result['first_observed_difference']['endpoint'] == 'input_ids'


def test_copy_requires_cuda_and_pinned_destination():
    with pytest.raises(ValueError, match='direct'):
        locate.copy_to_host(torch.zeros(2), torch.zeros(2))


def test_observer_copies_without_retaining_source_and_rejects_wrong_order(tmp_path, monkeypatch, small_schema):
    drains = []
    owner = SimpleNamespace(cuda_stream=1, synchronize=lambda: drains.append(True))
    monkeypatch.setattr(torch.cuda, 'current_stream', lambda *_: owner)
    monkeypatch.setattr(locate, 'copy_to_host', lambda source, dest: dest.copy_(source))
    obs = locate.Observation(steps=1)
    obs.owner = owner
    obs.buffers = {prefix+'/'+name: torch.empty((1, *shape), dtype=dtype)
        for prefix, specs in [('prefill', locate.PREFILL), ('decode', locate.DECODE)]
        for name, (shape, dtype) in specs.items()}
    obs.call = 0
    with pytest.raises(ValueError, match='reordered'):
        obs.enqueue('layer0/hidden', torch.zeros(1, 1, 4, dtype=torch.bfloat16))
    for call, specs in [(0, locate.PREFILL), (1, locate.DECODE)]:
        obs.call = call
        for name, (shape, dtype) in specs.items():
            source = torch.ones(shape, dtype=dtype)
            ref = weakref.ref(source)
            obs.enqueue(name, source)
            source.fill_(2)  # Saved CPU copy must not alias the reused output.
            del source
            assert ref() is None
        obs.completed_calls.append(call)
    assert not drains
    obs.close(tmp_path)
    assert drains == [True]
    data = torch.load(tmp_path/'fixed_trace.pt', weights_only=True)
    assert data['metadata']['complete']
    assert all(torch.equal(t, torch.ones_like(t)) for t in data['tensors'].values())


def test_actual_module_hooks_preserve_outputs_and_boundary_order(tmp_path, monkeypatch):
    # Real torch Module hooks and shapes, CPU arithmetic only. This catches a
    # hook returning a copied CPU Tensor or observing the wrong forward boundary.
    owner = SimpleNamespace(cuda_stream=1, synchronize=lambda: None)
    monkeypatch.setattr(torch.cuda, 'current_stream', lambda *_: owner)
    monkeypatch.setattr(locate, 'copy_to_host', lambda source, dest: dest.copy_(source))
    obs = locate.Observation(steps=2)
    def allocate(_):
        obs.owner = owner
        obs.buffers = {prefix+'/'+name: torch.empty((count, *shape), dtype=dtype)
            for prefix, specs, count in [('prefill', locate.PREFILL, 1), ('decode', locate.DECODE, 2)]
            for name, (shape, dtype) in specs.items()}
    monkeypatch.setattr(obs, 'allocate', allocate)
    class Attention(torch.nn.Module):
        def __init__(self, layer, observed):
            super().__init__()
            self.pair = SimpleNamespace(layer=layer, call=-1)
            self.observed = observed
            self.o_proj = torch.nn.Identity()
        def forward(self, *, hidden_states):
            query = hidden_states[:, -1:].reshape(1, 32, 1, 128).contiguous()
            key = query[:, :8].contiguous()
            value = key.clone()
            def before(pair, q, k, v):
                pair.call += 1
                return None if pair.call == 0 else q.clone()
            output = (obs.before_attention(before, self.pair, query, key, value) if self.observed else
                      before(self.pair, query, key, value))
            source = hidden_states if output is None else output.reshape(1, 1, 4096)
            return self.o_proj(source), None
    class Block(torch.nn.Module):
        def __init__(self, layer, observed):
            super().__init__()
            self.self_attn = Attention(layer, observed)
        def forward(self, value):
            return value + self.self_attn(hidden_states=value)[0]
    class Model(torch.nn.Module):
        def __init__(self, observed):
            super().__init__()
            self.model = torch.nn.Module()
            self.model.layers = torch.nn.ModuleList([Block(i, observed) if i in (0, 17)
                                                    else torch.nn.Identity() for i in range(18)])
        def forward(self, *, input_ids):
            # Two Prefill rows suffice to verify that the observer takes only
            # the last row; the request input IDs retain the real 4096 shape.
            x = torch.ones(1, 2 if input_ids.numel() > 1 else 1, 4096, dtype=torch.bfloat16)
            for block in self.model.layers:
                x = block(x)
            return x
    observed, plain = Model(True), Model(False)
    obs.install(observed)
    for size in (4096, 1, 1):
        ids = torch.ones(1, size, dtype=torch.int64)
        assert torch.equal(observed(input_ids=ids), plain(input_ids=ids))
    assert [(r['call'], r['endpoint']) for r in obs.records] == locate.expected_entries(2)
    obs.close(tmp_path)
    assert not any(module._forward_hooks or module._forward_pre_hooks for module in observed.modules())


def test_failed_tail_drain_never_reads_or_exports_host_buffers(tmp_path):
    obs = locate.Observation()
    obs.owner = SimpleNamespace(synchronize=lambda: (_ for _ in ()).throw(RuntimeError('drain failed')))
    with pytest.raises(RuntimeError, match='drain failed'):
        obs.close(tmp_path)
    assert not list(tmp_path.iterdir())


def test_real_slot_reuse_build_restores_all_written_persistent_state(monkeypatch):
    # Execute the actual _build_graph control flow with a CPU device-step stand-in.
    # This checks all four restoration points; it does not test CUDA/FA kernels.
    from tools.run_kvzap_software_loop import load_research
    reuse = load_research('sparse_kv_slot_reuse')
    fields = ('keys', 'values', 'lengths_cuda', 'position_pool', 'recent_slots_cuda')
    state = SimpleNamespace(**{name: torch.arange(8) for name in fields}, keep_cuda=torch.zeros(8))
    context = SimpleNamespace(state=state, position_cuda=torch.tensor(4096), build_timing_us={})
    snapshots = {name: getattr(state, name).clone() for name in fields}
    stream = SimpleNamespace(synchronize=lambda: None, wait_stream=lambda _: None)
    context.owner = stream
    entries = []
    def step():
        entries.append(len(entries))
        assert int(context.position_cuda) == 4096
        for name in fields:
            assert torch.equal(getattr(state, name), snapshots[name])
            getattr(state, name).add_(10)
        context.position_cuda.add_(1)
        # The fixed supply overwrites KEEP before every read; it need not be
        # restored. QKV execution slots have the same overwrite-before-read rule.
        state.keep_cuda.fill_(1)
        return torch.ones(1)
    context._device_step = step
    monkeypatch.setattr(torch.cuda, 'Stream', lambda **_: stream)
    monkeypatch.setattr(torch.cuda, 'stream', lambda _: nullcontext())
    monkeypatch.setattr(torch.cuda, 'CUDAGraph', lambda: object())
    monkeypatch.setattr(torch.cuda, 'graph', lambda *_, **__: nullcontext())
    reuse.SlotReuseExecution._build_graph(context)
    assert len(entries) == 4 and int(context.position_cuda) == 4096
    assert all(torch.equal(getattr(state, name), value) for name, value in snapshots.items())
    assert torch.equal(state.keep_cuda, torch.ones(8))


@pytest.mark.parametrize('failed,expected,count', [((), 'NOT_REPRODUCED', 3),
    (('F1',), 'PAIRED_FIXED_FAILURE', 2), (('F0',), 'PAIRED_FIXED_FAILURE', 2),
    (('F0', 'F1', 'F2'), 'NO_PASSING_REFERENCE', 3), ((), 'INCOMPLETE', 1)])
def test_bounded_driver_with_real_cpu_gates_and_trace_audit(
        tmp_path, frozen, monkeypatch, small_schema, failed, expected, count):
    root = tmp_path/'batch'
    frozen[1]['contract']['prefill_token_ids'] = [1]*4096
    monkeypatch.setattr(control, 'preflight', lambda _, fixed_only: (*frozen, {'F': tmp_path}))
    monkeypatch.setattr(control, 'guard_idle', lambda *_: None)
    gates, launched = [], []
    def gate(*_, **kw):
        gates.append(kw)
        return dict(status='NO_SAMPLED_CONFLICT')
    monkeypatch.setattr(control.runpy, 'run_path', lambda _: dict(QUERY_TIMEOUT_SECONDS=30,
        SAMPLE_ATTEMPTS=2, gate=gate, process_info=lambda _: dict(start_ticks=1)))
    class Process:
        def __init__(self, argv, **kwargs):
            self.pid, self.returncode = control.os.getpid(), None
            self.stage = Path(argv[argv.index('--output')+1]).name if '--output' in argv else None
            if self.stage:
                assert 'run_kvzap_fixed_localization' in argv[4]
                assert '--proof' in argv and '--selection-reference' not in argv
                assert kwargs['env']['TRITON_CACHE_DIR'] == str(tmp_path)
                launched.append(self.stage)
        def wait(self, **kwargs):
            if self.stage:
                folder = artifacts(root, frozen, self.stage, fail=self.stage in failed)
                report = mark_report(folder)
                now = control.time.perf_counter_ns()
                report['request_clock'] = dict(start_perf_ns=now-2, end_perf_ns=now-1)
                control.write_json(folder/('failure.json' if self.stage in failed else 'summary.json'), report)
                write_trace(folder, report.get('actual_token_ids', report.get('token_ids'))[0],
                            difference=(62, 'layer0/hidden') if self.stage in failed else None)
                if expected == 'INCOMPLETE':
                    (folder/'fixed_trace.pt').unlink()
            self.returncode = int(self.stage in failed)
            return self.returncode
        def poll(self):
            return self.returncode
        def terminate(self):
            assert self.stage is None
            control.write_json(root/'run/resource_monitor_status.json', dict(status='STOPPED'))
    monkeypatch.setattr(control.subprocess, 'Popen', Process)
    args = SimpleNamespace(output=root, base_root=tmp_path, monitor=tmp_path/'monitor.py', gpu=GPU,
                           fixed_localization=True)
    assert control.run(args) == (2 if expected == 'INCOMPLETE' else 0 if expected == 'NOT_REPRODUCED' else 1)
    result = control.read_json(root/'run/control.json')
    assert result['status'] == expected and launched == ['F0', 'F1', 'F2'][:count]
    assert len(gates) == count*2 and result['monitor_final']['status'] == 'STOPPED'
    if expected == 'PAIRED_FIXED_FAILURE':
        assert result['pairs'][0]['first_observed_before_input_feedback']['call'] == 62
    for record, after in zip(result['requests'], gates[1::2]):
        assert after == dict(after_perf_ns=record['end_perf_ns'], since_perf_ns=record['start_perf_ns'])


def test_capture_failure_is_attached_to_original_failure_and_blocks_acceptance(monkeypatch, tmp_path, frozen):
    error = AssertionError('original exact gate')
    class Broken:
        def close(self, folder):
            raise RuntimeError('tail drain failed')
    monkeypatch.setattr(locate, 'Observation', Broken)
    monkeypatch.setitem(sys.modules, 'transformers', SimpleNamespace(AutoModelForCausalLM=SimpleNamespace(
        from_pretrained=lambda: None)))
    monkeypatch.setattr(single, 'run', lambda _: (_ for _ in ()).throw(error))
    argv = control.command('F0', frozen[1]['contract'], frozen[0], tmp_path/'F0', fixed_localization=True)
    args = single.build_parser().parse_args(argv[5:])
    with pytest.raises(AssertionError) as caught:
        locate.observed_request(args)
    assert caught.value is error and 'tail drain failed' in error.__notes__[0]
