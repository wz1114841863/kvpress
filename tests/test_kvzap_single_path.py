"""Single-reader lifecycle with real update kernels; no model or latency claims."""
import sys
import weakref
import copy
import gc
import json
from collections import Counter
from types import SimpleNamespace

import pytest
import torch

from tools import run_kvzap_single_path as single
from tests.test_sparse_kv_live import current_reader, produce_current
from tests.test_sparse_kv_paged_triton import pytestmark as requires_cuda


@pytest.mark.parametrize('variant', [None, 'P0', 'P1', 'P2', 'P3', 'P4'])
def test_predictor_diagnostic_preserves_real_fixed_transition_and_live_lifetime(monkeypatch, variant):
    """Exercise the actual hook with CPU storage; no CUDA/model claim."""
    producer = single.load_research('sparse_kv_producer')
    frontend = producer.FixedSingleKVzapFrontend.__new__(producer.FixedSingleKVzapFrontend)
    owner, module, output = object(), object(), object()
    frontend.module, frontend.owner = module, owner
    frontend.window = torch.zeros(1, 8, 128, dtype=torch.bfloat16)
    frontend.mature_score = torch.empty(1, 8, 1, dtype=torch.bfloat16)
    frontend.drop = torch.empty(1, 8, 1, dtype=torch.bool)
    frontend.input_dim, frontend.dtype = 16, torch.bfloat16
    frontend.cursor, frontend.post_call, frontend.decode_posts, frontend.validate = 0, 0, 0, False
    frontend.pair = SimpleNamespace(layer=0, call=1, initial_tokens=192)
    frontend.consumer = SimpleNamespace(call=1, capacity=257, phase='await_post', published_call=0, post_version=1)
    frontend.producer = SimpleNamespace(closed=False, current_call=1, post_call=0)
    monkeypatch.setattr(torch.cuda, 'current_device', lambda: None)
    monkeypatch.setattr(torch.cuda, 'current_stream', lambda *_: owner)
    live_refs, calls = [], []

    def predictor(hidden):
        assert variant in {None, 'P0', 'P1'}, 'P2 must not call the Decode Predictor'
        calls.append('predictor')
        result = torch.full((1, 1, 8), -3, dtype=torch.bfloat16)
        live_refs.append(weakref.ref(result))
        return result

    def mature(window, scores, old, drop, cursor):
        assert variant != 'P4'
        assert frontend.consumer.phase == 'await_post'
        if variant in {None, 'P0', 'P1'}:
            assert live_refs[0]() is not None, 'P1 discarded its output too early'
        calls.append('mature')
        old.copy_(window[..., cursor:cursor+1])
        drop.copy_(old < -4)
        window[..., cursor:cursor+1].copy_(scores)

    frontend.predictor, frontend.update_window = predictor, mature
    recorded = torch.full((1, 8, 1), -5, dtype=torch.bfloat16)
    if variant is not None:
        def supply(current, live):
            assert current is frontend
            assert (live is None) == (variant in {'P2', 'P3'})
            calls.append('supply')
            return live if variant == 'P0' else recorded
        def publish(current):
            if variant in {'P3', 'P4'}:
                calls.append('decision_copy')
                current.drop.copy_(torch.zeros_like(current.drop))
        frontend.predictor_diagnostic = SimpleNamespace(execute_predictor=variant in {'P0','P1'},
            execute_mature=variant != 'P4', mature_seen={0: 0}, publish_drop=publish, observe=False, score=supply)
    hidden = torch.zeros(1, 1, 16, dtype=torch.bfloat16)
    assert frontend.forward_hook(module, (), {'hidden_states': hidden}, output) is output
    assert calls == ({None:['predictor','mature'], 'P0':['predictor','supply','mature'],
                      'P1':['predictor','supply','mature'], 'P2':['supply','mature'],
                      'P3':['supply','mature','decision_copy'], 'P4':['decision_copy']}[variant])
    assert frontend.cursor == frontend.post_call == frontend.decode_posts == 1
    assert frontend.consumer.phase == 'ready' and frontend.consumer.post_version == 3
    assert frontend.consumer.published_call == frontend.producer.post_call == 1
    assert frontend.consumer.pending_mature_position == 64
    assert frontend.consumer.pending_drop_cuda is frontend.drop
    assert torch.equal(frontend.window[..., :1], torch.zeros_like(recorded) if variant == 'P4' else
                       recorded if variant in {'P1', 'P2', 'P3'} else torch.full((1,8,1),-3,dtype=torch.bfloat16))
    assert not frontend.drop.any()  # old zero score, not newly injected -5
    calls.clear()
    with pytest.raises(ValueError, match='next post'):
        frontend.forward_hook(module, (), {'hidden_states': hidden}, output)
    assert calls == []  # No Predictor or overwrite before the original guard.


@pytest.mark.parametrize('layer_count, selected', [(3, (0, 2)), (36, tuple(range(36)))])
def test_backend_owned_cache_keeps_positions_but_releases_selected_history(layer_count, selected):
    from transformers.cache_utils import DynamicCache
    producer = single.load_research('sparse_kv_producer')
    cache = DynamicCache()
    for layer in range(layer_count):
        cache.update(torch.randn(1, 8, 192, 128), torch.randn(1, 8, 192, 128), layer)
    untouched = {layer: cache.layers[layer] for layer in range(layer_count) if layer not in selected}
    old_keys = [weakref.ref(cache.layers[layer].keys) for layer in selected]
    adapters = {}
    for layer in selected:
        slots = SimpleNamespace(qkv=tuple(torch.empty(1, h, 1, 128) for h in (32, 8, 8)),
                                current_call=0, closed=False, owner_check=lambda: None)
        pair = SimpleNamespace(producer=slots, call=0, initial_tokens=192, initial=None,
                               contexts={'full': SimpleNamespace(call=0, phase='ready')})
        adapters[layer] = SimpleNamespace(pair=pair, slots=slots, backend_takeover='full')
    receipt = producer.handoff_selected_cache(cache, adapters)
    assert receipt['released_native_storage_bytes'] == len(selected)*2*8*192*128*4
    assert all(ref() is None for ref in old_keys)
    assert all(cache.layers[layer] is value for layer, value in untouched.items())
    assert cache.get_seq_length() == 192
    # Transformers 5.0 takes cache_position; 5.2 (local check environment) takes
    # query_length. In both versions the inherited mask contract must use the
    # original-position extent rather than the one-row backing.
    import inspect
    mask_arg = torch.tensor([192]) if 'cache_position' in inspect.signature(
        cache.layers[0].get_mask_sizes).parameters else 1
    assert cache.layers[0].get_mask_sizes(mask_arg) == (193, 0)
    for call in range(1, 131):
        for layer in selected:
            pair = adapters[layer].pair
            pair.producer.current_call = call
            kv = pair.producer.qkv[1:]
            for t in kv:
                t.fill_(call)
            result = cache.update(*kv, layer)
            assert all(a is b for a, b in zip(result, kv))
            assert cache.get_seq_length(layer) == 192 + call
            assert cache.layers[layer].keys.shape[2] == 1
            pair.call = call
        for layer in untouched:
            cache.update(torch.zeros(1, 8, 1, 128), torch.zeros(1, 8, 1, 128), layer)
            assert cache.layers[layer].keys.shape[2] == 192 + call
        assert cache.get_seq_length() == 192 + call
    with pytest.raises(ValueError, match='next published'):
        cache.update(*adapters[0].slots.qkv[1:], 0)
    with pytest.raises(NotImplementedError, match='single-request'):
        cache.layers[0].crop(128)
    with pytest.raises(ValueError, match='after the initial backend'):
        producer.handoff_selected_cache(cache, adapters)


@pytest.mark.parametrize('instance_forward', [False, True])
def test_native_diagnostic_cleanup_restores_forward_only_once(monkeypatch, instance_forward):
    producer = single.load_research('sparse_kv_producer')
    class Attention(torch.nn.Module):
        def forward(self, value):
            return value
    module = Attention()
    module.q_proj = SimpleNamespace(weight=torch.empty(0))
    if instance_forward:
        module.forward = lambda value: value + 1
    original = module.forward
    adapter = producer.Qwen3ProducerAdapter.__new__(producer.Qwen3ProducerAdapter)
    adapter.module, adapter.slots = module, None
    adapter.had_forward = 'forward' in module.__dict__
    adapter.original_attr = module.__dict__.get('forward')
    module.forward = lambda value: value + 2
    drains = []
    monkeypatch.setattr(torch.cuda, 'current_stream', lambda device: SimpleNamespace(
        synchronize=lambda: drains.append(device)))
    pending = {17: adapter}
    single.close_adapters(pending)  # Timed finish.
    single.close_adapters(pending)  # Finally must not close it a second time.
    assert not pending and len(drains) == 1
    assert module.forward == original
    assert ('forward' in module.__dict__) == instance_forward


def test_cleanup_failure_keeps_only_unfinished_adapters():
    calls = []
    def close_first():
        calls.append('first')
    def close_second():
        calls.append('second')
        if calls.count('second') == 1:
            raise RuntimeError('drain failed')
    pending = {0: SimpleNamespace(close=close_first), 17: SimpleNamespace(close=close_second)}
    with pytest.raises(RuntimeError, match='drain failed'):
        single.close_adapters(pending)
    assert tuple(pending) == (17,)
    single.close_adapters(pending)
    assert not pending and calls == ['first', 'second', 'second']


def test_score_frontend_cleanup_does_not_repeat_successful_drains():
    calls = []
    def first():
        calls.append('first')
    def second():
        calls.append('second')
        if calls.count('second') == 1:
            raise RuntimeError('score stream drain failed')
    pending = {0: SimpleNamespace(close=first), 17: SimpleNamespace(close=second)}
    with pytest.raises(RuntimeError, match='score stream drain failed'):
        single.close_score_frontends(pending)
    assert tuple(pending) == (17,)
    single.close_score_frontends(pending)
    single.close_score_frontends(pending)
    assert not pending and calls == ['first', 'second', 'second']


@pytest.mark.parametrize('field', ['selected', 'keys', 'logits'])
def test_score_selection_reference_rejects_exact_terminal_changes(field):
    expected = {'logits': torch.ones(2), '0': {'selected': torch.tensor([True, False]),
                'keys': torch.ones(2), 'values': torch.zeros(2)}}
    single.compare_terminal(copy.deepcopy(expected), expected, 'serial reference')
    changed = copy.deepcopy(expected)
    if field == 'logits':
        changed[field][0] += 1
    elif field == 'selected':
        changed['0'][field][0] = False
    else:
        changed['0'][field][0] += 1
    with pytest.raises(AssertionError, match='serial reference'):
        single.compare_terminal(changed, expected, 'serial reference')


@pytest.mark.parametrize('actual,reference,expected', [
    ([[1, 2]], [[1, 2]], None),
    ([[1, 8, 3]], [[1, 2, 3]], dict(batch_1based=1, token_1based=2, actual=8, reference=2)),
    ([[1, 2]], [[1, 2, 3]], dict(batch_1based=1, token_1based=3, actual=None, reference=3)),
    ([[1, 2]], [[1]], dict(batch_1based=1, token_1based=2, actual=2, reference=None)),
    ([[1], [2, 8]], [[1], [2, 3]], dict(batch_1based=2, token_1based=2, actual=8, reference=3)),
])
def test_failure_first_token_difference_uses_generated_one_based_index(actual, reference, expected):
    assert single.first_token_difference(actual, reference) == expected


def test_failure_snapshot_uses_actual_positions_without_borrowing_reference_selection():
    physical = torch.tensor([40., 0., 20., 30., 10.]).reshape(-1, 1, 1)
    positions = (torch.tensor([4, 0, 2]), torch.tensor([3, 1]))
    state = SimpleNamespace(heads=2, total_tokens=5, positions=positions,
                            materialize=lambda: (physical, physical + 1))
    pair = SimpleNamespace(contexts={'sparse': SimpleNamespace(state=state, graph_output=torch.ones(1))})
    frontend = SimpleNamespace(window=torch.arange(8).reshape(1, 2, 4),
                               mature_score=torch.tensor([[[2], [3]]]),
                               drop=torch.tensor([[[False], [True]]]))
    result = single.capture_failure_terminal(path='sparse', layers=[0], pairs={0: pair},
        frontends={0: frontend}, output=None, final_logits=torch.tensor([1., 2.]))
    row = result['0']
    assert torch.equal(row['keys'].flatten(), torch.tensor([0., 20., 40., 10., 30.]))
    assert torch.equal(row['values'], row['keys'] + 1)
    assert all(torch.equal(a, b) for a, b in zip(row['physical_positions'], positions))
    assert torch.equal(row['selected'], torch.tensor([[True, False, True, False, True],
                                                     [False, True, False, True, False]]))
    assert torch.equal(row['score_ring'], frontend.window)
    assert torch.equal(row['pending_drop'], frontend.drop)


def failure_context_for_test():
    return dict(action='validate', contract=dict(path='sparse', layers=[0], seed=42),
                request_clock=dict(start_perf_ns=100, end_perf_ns=200),
                timing=dict(decode=dict(wall_us=1.)),
                results=[dict(layer=0, posts=[dict(call=1, post_version=3,
                    matured_start=0, drop_bits=[False, True])], checks=[dict(lengths=[2, 3])])],
                frontends=[dict(layer=0, score_launches=2)], adapters=[dict(layer=0, backend_calls=2)])


def test_failure_trajectory_artifacts_preserve_tokens_state_reports_and_pass_files(tmp_path):
    reference = tmp_path/'reference'
    reference.mkdir()
    reference_terminal = {'logits': torch.tensor([1., 2.]), '0': {'keys': torch.tensor([3.])}}
    torch.save(reference_terminal, reference/'terminal.pt')
    output = tmp_path/'failed'
    output.mkdir()
    (output/'summary.json').write_text('existing summary must remain unchanged')
    (output/'terminal.pt').write_bytes(b'existing terminal must remain unchanged')
    actual = {'logits': torch.tensor([1., 3.]), '0': {'keys': torch.tensor([4.])}}
    context = failure_context_for_test()
    with pytest.raises(AssertionError, match='score scheduling changed the frozen fixed selection trajectory'):
        try:
            raise AssertionError('score scheduling changed the frozen fixed selection trajectory')
        except AssertionError as error:
            single.record_validation_failure(output, kind='selection_trajectory', error=error,
                token_ids=[[7, 8]], reference_tokens=[[7, 9]],
                reference_path=reference/'summary.json', context=context, terminal_factory=lambda: actual)
            raise
    report = json.loads((output/'failure.json').read_text())
    assert report['status'] == 'FAIL' and report['kind'] == 'selection_trajectory'
    assert report['actual_token_ids'] == [[7, 8]] and report['reference_token_ids'] == [[7, 9]]
    assert report['first_differing_token_1based'] == 2
    for key, value in context.items():
        assert report[key] == value
    saved = torch.load(output/'failure_terminal.pt', map_location='cpu', weights_only=True)
    assert torch.equal(saved['actual']['logits'], actual['logits'])
    assert torch.equal(saved['reference']['0']['keys'], reference_terminal['0']['keys'])
    assert {x['field'] for x in report['common_tensor_mismatches']} == {'/logits', '/0/keys'}
    assert (output/'summary.json').read_text() == 'existing summary must remain unchanged'
    assert (output/'terminal.pt').read_bytes() == b'existing terminal must remain unchanged'


def test_failure_terminal_comparison_retains_compared_actual_and_original_assertion(tmp_path):
    actual = {'logits': torch.tensor([1.]), '0': {'selected': torch.tensor([True, False])}}
    expected = {'logits': torch.tensor([1.]), '0': {'selected': torch.tensor([False, True])}}
    with pytest.raises(AssertionError, match='frozen selection terminal state differs at 0'):
        try:
            single.compare_terminal(actual, expected, 'frozen selection')
        except AssertionError as error:
            single.record_validation_failure(tmp_path, kind='selection_terminal', error=error,
                token_ids=[[1]], reference_tokens=[[1]], reference_path=tmp_path/'reference/summary.json',
                context=failure_context_for_test(), terminal_factory=lambda: actual,
                reference_terminal=expected, compared_terminal=actual)
            raise
    report = json.loads((tmp_path/'failure.json').read_text())
    assert report['first_difference'] is None and report['first_differing_token_1based'] is None
    assert report['common_tensor_mismatches'][0]['field'] == '/0/selected'
    saved = torch.load(tmp_path/'failure_terminal.pt', map_location='cpu', weights_only=True)
    assert torch.equal(saved['compared_actual']['0']['selected'], actual['0']['selected'])
    assert torch.equal(saved['reference']['0']['selected'], expected['0']['selected'])
    assert not (tmp_path/'terminal.pt').exists() and not (tmp_path/'summary.json').exists()


def test_failure_snapshot_error_is_recorded_without_replacing_original_assertion(tmp_path):
    original = AssertionError('score scheduling changed the frozen fixed selection trajectory')

    def cannot_snapshot():
        raise RuntimeError('simulated snapshot read failure')

    with pytest.raises(AssertionError, match='score scheduling changed the frozen fixed selection trajectory'):
        try:
            raise original
        except AssertionError as error:
            single.record_validation_failure(tmp_path, kind='selection_trajectory', error=error,
                token_ids=[[1, 2]], reference_tokens=[[1, 3]], reference_path=None,
                context=failure_context_for_test(), terminal_factory=cannot_snapshot)
            raise
    report = json.loads((tmp_path/'failure.json').read_text())
    assert report['actual_token_ids'] == [[1, 2]] and report['first_differing_token_1based'] == 2
    assert 'simulated snapshot read failure' in report['snapshot_error']
    assert any('simulated snapshot read failure' in note for note in original.__notes__)
    assert not (tmp_path/'summary.json').exists()


@pytest.mark.parametrize('mode', ['pre_aux', 'post_aux_join', 'post_aux_deferred'])
def test_score_branch_proof_requires_each_launch_join_and_frozen_selection(mode):
    steps = 2
    contract = dict(path='sparse', layers=[0], selection_dispatch='fixed_single_fused_w128_v1',
                    score_execution=mode)
    proof = dict(schema=single.SCHEMA, contract=contract, status='PASS', action='validate', steps=steps,
        generation_checks=[True] * (steps + 1), selector_posts=steps + 1,
        results=[dict(completed_calls=steps, checks=[dict(finite=True, copied_kv_exact=True,
            max_abs_error=0., allowed_max_abs_error=.01)] * steps, terminal={'sparse': dict(
                phase='closed', call=steps, post_version=2*steps+1,
                accounting=dict(registered_future_input_views=0, decision_tape_bytes=0))})],
        adapters=[dict(qkv_exact=steps, projection_exact=steps, backend_calls=steps,
                       native_decode=0, native_prefill=1, readers=1)],
        frontends=[dict(score_exact_checks=steps+1, window_exact_checks=steps+1,
                       selection_dispatch=contract['selection_dispatch'], decode_posts=steps,
                       fused_maturity_launches=steps, score_execution=mode,
                       score_launches=steps, score_joins=steps, pending_score=False)],
        selection_reference={'status': 'PASS'})
    if mode.startswith('post_aux_'):
        deferred = mode == 'post_aux_deferred'
        proof['frontends'][0].update(hidden_input_copies=steps, hidden_input_bytes=8192,
            score_branch_closed=True, post_joins=0 if deferred else steps,
            consumer_joins=steps-1 if deferred else 0, terminal_joins=1 if deferred else 0,
            score_branch_drained=True, shared_score_stream=True,
            last_consumer_call=steps, joined_call=steps, functional_event_records=2*steps,
            functional_stream_waits=2*steps, validation_ready_waits=steps)
    single.check_gate(proof, contract, steps)
    for field, value in (('score_launches', steps-1), ('score_joins', steps-1), ('pending_score', True)):
        changed = copy.deepcopy(proof)
        changed['frontends'][0][field] = value
        with pytest.raises(ValueError, match='score branch'):
            single.check_gate(changed, contract, steps)
    if mode.startswith('post_aux_'):
        for field, value in (('hidden_input_copies', steps-1), ('hidden_input_bytes', 16384),
                             ('score_branch_closed', False), ('terminal_joins', 2),
                             ('consumer_joins', steps), ('post_joins', steps+1)):
            changed = copy.deepcopy(proof)
            changed['frontends'][0][field] = value
            with pytest.raises(ValueError, match='post auxiliary'):
                single.check_gate(changed, contract, steps)
    proof.pop('selection_reference')
    with pytest.raises(ValueError, match='score branch'):
        single.check_gate(proof, contract, steps)


@requires_cuda
@pytest.mark.parametrize('kind', ['full', 'sparse', 'sparse_recorded', 'sparse_graph'])
@pytest.mark.parametrize('current_only', [False, True])
def test_single_reader_without_per_step_oracle_or_drop_for_full(monkeypatch, kind, current_only):
    graph_drop = kind == 'sparse_graph'
    recorded = kind in {'sparse_recorded', 'sparse_graph'}
    steps = 257 if graph_drop else 130
    kind = 'sparse' if recorded else kind
    monkeypatch.setitem(sys.modules, 'flash_attn', SimpleNamespace(flash_attn_with_kvcache=current_reader))
    producer = single.load_research('sparse_kv_producer')
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        cls = single.SingleFull if kind == 'full' else single.SingleSparse
        pair = cls(17, 192, steps+30, False, None)
        pair.producer = producer.FixedProducerSlots(device='cuda', initial_tokens=192, capacity=steps+30)
        generator = torch.Generator(device='cuda').manual_seed(52)
        raw = tuple(torch.randn(1, 8, 192, 128, generator=generator, device='cuda',
                                dtype=torch.bfloat16)/16 for _ in range(2))
        query = torch.zeros(1, 32, 192, 128, device='cuda', dtype=torch.bfloat16)
        pair.before_attention(query, *raw, 128**-.5)
        selected = torch.ones(8, 192, dtype=torch.bool)
        selected[:, :-128] = (torch.arange(8)[:, None]+torch.arange(64)[None]) % 3 != 0
        if kind == 'sparse':
            pair.post(dict(cache_len=192, prefilling=True, q_len=192, matured_start=0,
                           matured_drop_mask=(~selected[:, :-128])[None].cuda(), score_buffer_length=128))
        else:
            pair.post()
            def forbid_drop(*args):
                raise AssertionError('Full requested a sparse decision')
            pair.producer.drop_output = forbid_drop
        assert len(pair.producer.readers) == 1 and tuple(pair.contexts) == (kind,)
        pair.current_only = current_only
        if recorded:
            # Exercise actual decision publisher plus unchanged supply/update
            # Graph. Source loading/identity is covered by the controller tests.
            cls = single.load_research('sparse_kv_predictor_ablation').PredictorDiagnostic
            diagnostic = cls.__new__(cls)
            diagnostic.variant, diagnostic.prepared, diagnostic.observe = ('P4_graph' if graph_drop else 'P4'), True, False
            diagnostic.execute_mature, diagnostic.expected_steps = False, steps
            diagnostic.score_seen, diagnostic.mature_seen = {17:0}, {17:0}
            diagnostic.decision_seen, diagnostic.drop_supply_seen = {17:0}, {17:0}
            diagnostic.tokens_seen = []
            drop_table = (torch.arange(8,device='cuda')[None,:] + torch.arange(1,steps+31,device='cuda')[:,None]).remainder(3).eq(0)
            diagnostic.drop_views = {17:tuple(drop_table[i].view(1,8,1) for i in range(steps))}
            front = SimpleNamespace(pair=pair, producer=pair.producer, drop=pair.producer.drop)
            original_pointer = pair.producer.drop.data_ptr()
            if graph_drop:
                context = pair.contexts['sparse']
                with torch.cuda.stream(torch.cuda.Stream()), pytest.raises(ValueError, match='owning stream'):
                    context.bind_diagnostic_drop_tape(drop_table)
                with pytest.raises(ValueError, match='shape/device/storage'):
                    context.bind_diagnostic_drop_tape(drop_table[:-1])
                context.bind_diagnostic_drop_tape(drop_table)
                diagnostic.graph_bound_layers = {17}
                with pytest.raises(ValueError, match='fresh'):
                    context.bind_diagnostic_drop_tape(drop_table)
                pair.producer.drop.fill_(True)  # U1 must not read this poison.
                if current_only:
                    context._build_graph()
                    assert pair.producer.drop.all() and context.position_cuda.item() == 192
        for call in range(1, steps+1):
            q, k, v, drop = produce_current(call)
            raw = tuple(torch.cat((a, b), dim=2) for a, b in zip(raw, (k, v)))
            visible = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
            with monkeypatch.context() as guard:
                for name in ('cpu', 'item', 'tolist', 'nonzero'):
                    original = getattr(torch.Tensor, name)
                    def no_readback(tensor, *args, _original=original, **kwargs):
                        if tensor.is_cuda:
                            raise AssertionError('per-step device readback in ordinary single path')
                        return _original(tensor, *args, **kwargs)
                    guard.setattr(torch.Tensor, name, no_readback)
                pair.producer.begin_current(call)
                for slot, source in zip(pair.producer.qkv, (q, k, v)):
                    slot.copy_(source)
                pair.producer.publish_current(call)
                output = pair.before_attention(q, *((k, v) if current_only else raw), 128**-.5)
                assert output is pair.contexts[kind].graph_output
                if graph_drop and call == 2:
                    with pytest.raises(ValueError, match='published predecessor'):
                        pair.contexts[kind].execute_fixed(call+1)
                if kind == 'sparse':
                    if recorded:
                        diagnostic.tokens_seen.append(call)
                        diagnostic.publish_drop(front)
                        assert pair.producer.drop.data_ptr() == original_pointer
                    else:
                        pair.producer.drop_output(drop).copy_(drop)
                    pair.post(dict(cache_len=192+call, prefilling=False, q_len=1,
                                   matured_start=192+call-129, matured_drop_mask=pair.producer.drop,
                                   score_buffer_length=128))
                else:
                    pair.post()
            if graph_drop:
                assert torch.equal(pair.contexts[kind].state.keep_cuda.cpu(),
                                   torch.ones(8, dtype=torch.bool) if call == 1 else ~drop_table[call-2].cpu())
                assert torch.equal(pair.producer.drop.reshape(8), drop_table[call-1])
            selected = visible.clone()
            selected[:, 192+call-129] = ~drop[0, :, 0].cpu()
        if recorded:
            assert diagnostic.drop_supply_seen[17] == diagnostic.decision_seen[17] == steps
        result = pair.finish()
        assert result['terminal'][kind]['phase'] == 'closed'
        assert pair.producer.current_call == pair.producer.post_call == steps
        if graph_drop:
            assert torch.equal(drop_table.cpu(), (torch.arange(8)[None,:] + torch.arange(1,steps+31)[:,None]).remainder(3).eq(0))
            a = result['terminal'][kind]['accounting']
            assert a['decision_tape_bytes'] == (steps+30)*8
            assert a['graph_drop_staging_calls'] == steps and a['graph_drop_snapshot_bytes'] == 8
        final = pair.final_tensors({'selected': visible})
        mask = visible if kind == 'sparse' else torch.ones_like(visible)
        for name, source in zip(('keys', 'values'), raw):
            expected = torch.cat([source[0, h, mask[h].cuda()] for h in range(8)]).unsqueeze(1).cpu()
            assert torch.equal(final[name], expected)
        assert pair.raw is None and not pair.checks
        pair.producer.close()


def test_async_diagnostics_do_not_insert_waits(monkeypatch):
    events = []
    class Event:
        def __init__(self, **kwargs):
            events.append(self)
        def record(self):
            pass
        def elapsed_time(self, other):
            return .1
        def synchronize(self):
            pytest.fail('diagnostic must not wait per stage')
    monkeypatch.setattr(torch.cuda, 'Event', Event)
    d = single.AsyncDiagnostics([1])
    assert d.call(17, 0, 'full', 'skip', lambda: 3) == 3
    assert not events
    assert d.call(17, 1, 'full', 'outer', lambda: d.detail('inner', lambda: 4)) == 4
    rows = d.finish()
    assert [r['stage'] for r in rows] == ['inner', 'outer']
    assert [r['depth'] for r in rows] == [1, 0]


def test_fixed_diagnostic_wrappers_preserve_original_hook_and_do_not_wait(monkeypatch):
    class Event:
        def __init__(self, **kwargs):
            pass
        def record(self):
            pass
        def elapsed_time(self, other):
            return .1
        def synchronize(self):
            pytest.fail('fixed diagnostic must not wait per stage')
    monkeypatch.setattr(torch.cuda, 'Event', Event)
    operations = []
    class Frontend:
        def __init__(self):
            self.pair = SimpleNamespace(layer=17, call=1, recorder=None)
        def _check_decode(self, value):
            operations.append(('check', value))
        def predictor(self, value):
            operations.append(('predictor', value))
            return value + 1
        def update_window(self, value):
            operations.append(('window', value))
        def forward_hook(self, value):
            self._check_decode(value)
            self.update_window(self.predictor(value))
            operations.append(('publish', value))
            return value
    frontend = Frontend()
    recorder = single.AsyncDiagnostics([1])
    hook = single.instrument_fixed_frontend(frontend, recorder)
    assert hook(4) == 4
    assert operations == [('check', 4), ('predictor', 4), ('window', 5), ('publish', 4)]
    rows = recorder.finish()
    assert [r['stage'] for r in rows] == [
        'fixed_state_check', 'fixed_predictor_mlp', 'fixed_window_update',
        'fixed_publish_tail', 'fixed_frontend_total']
    assert [r['depth'] for r in rows] == [1, 1, 1, 1, 0]
    assert all(r['path'] == 'selector' and r['layer'] == 17 and r['call'] == 1 for r in rows)
    with pytest.raises(ValueError, match='installed once'):
        single.instrument_fixed_frontend(frontend, recorder)


@pytest.mark.parametrize('layers', [(), (0, 17)])
def test_outer_diagnostics_only_times_whole_hook_and_two_decode_boundaries(monkeypatch, layers):
    events, records, calls = [], [], []
    class Event:
        def __init__(self, **kwargs):
            events.append(self)
        def record(self, stream):
            records.append((self, stream))
        def elapsed_time(self, other):
            return 7.5
        def synchronize(self):
            pytest.fail('outer diagnostics must reuse the existing drain')
    monkeypatch.setattr(torch.cuda, 'Event', Event)
    ticks = iter(range(0, 100000, 1000))
    monkeypatch.setattr(single.time, 'perf_counter_ns', lambda: next(ticks))
    owner = object()
    diagnostic = single.OuterDiagnostics(layers, 4, owner)
    assert len(events) == len(records) == 2  # Materialized before request.
    for layer in layers:
        pair = SimpleNamespace(call=0)
        def hook(module, inputs, kwargs, output):
            calls.append((module, inputs, kwargs, output))
            return output
        wrapped = diagnostic.wrap_frontend(layer, pair, hook)
        sentinel = object()
        for call in range(5):
            pair.call = call
            assert wrapped(layer, (), {'call': call}, sentinel) is sentinel
            assert len(events) == len(records) == 2  # No CUDA observation in hook.
    diagnostic.begin_decode_span()
    diagnostic.end_decode_span()
    report = diagnostic.finish()
    assert len(events) == 2 and len(records) == 4
    assert all(stream is owner for _, stream in records)
    assert report['frontend_host_us'] == {str(layer): [1.] * 5 for layer in layers}
    assert report['decode_span'] == dict(first_call=2, last_call=4, forwards=3, event_us=7500.)
    assert report['frontend_cuda_events'] == report['added_gpu_synchronizations'] == 0
    assert len(calls) == len(layers) * 5


def test_boundary_diagnostics_preserves_hook_without_host_reads_or_waits(monkeypatch):
    records = []
    class Event:
        def __init__(self, **kwargs):
            pass
        def record(self, stream):
            records.append(stream)
        def elapsed_time(self, other):
            return 2.
        def synchronize(self):
            pytest.fail('boundary observation must reuse the existing drain')
    monkeypatch.setattr(torch.cuda, 'Event', Event)
    monkeypatch.setattr(single.time, 'perf_counter_ns', lambda: pytest.fail('boundary mode read Host clock'))
    owner = object()
    diagnostic = single.OuterDiagnostics([0, 17, 35], 4, owner, host=False)
    calls = []
    def hook(*args):
        calls.append(args)
        return args[-1]
    wrapped = diagnostic.wrap_frontend(17, SimpleNamespace(call=0), hook)
    assert wrapped is hook
    sentinel = object()
    assert wrapped(17, (), {}, sentinel) is sentinel
    diagnostic.begin_decode_span()
    diagnostic.end_decode_span()
    report = diagnostic.finish()
    assert records == [owner] * 4  # Two materialization records and two boundaries.
    assert report['mode'] == 'decode_boundary_only_v1'
    assert report['frontend_host_us'] == {}
    assert report['frontend_clock_reads_per_call'] == report['added_gpu_synchronizations'] == 0
    assert report['decode_span'] == dict(first_call=2, last_call=4, forwards=3, event_us=2000.)
    assert len(calls) == 1


def test_model_bindings_detects_request_hooks_and_instance_forward_residue():
    model = torch.nn.Sequential(torch.nn.Linear(2, 2))
    module = model[0]
    original = single.model_bindings(model)
    hook = module.register_forward_hook(lambda *args: None, with_kwargs=True, always_call=True)
    assert single.model_bindings(model) != original
    hook.remove()
    assert single.model_bindings(model) == original
    before = module.register_forward_pre_hook(lambda *args: None, with_kwargs=True)
    assert single.model_bindings(model) != original
    before.remove()
    assert single.model_bindings(model) == original
    module.forward = lambda value: value
    assert single.model_bindings(model) != original
    del module.forward
    assert single.model_bindings(model) == original
    module.masked_key_indices = torch.tensor([1])
    assert single.model_bindings(model) != original
    del module.masked_key_indices
    assert single.model_bindings(model) == original


def test_request_weakrefs_does_not_keep_graph_cache_or_frontend_cycles_alive():
    class Node:
        pass
    def make_request():
        cache, pair, producer, context, state, graph, press, scorer, predictor, frontend = (
            Node() for _ in range(10))
        cache.pair, pair.cache = pair, cache
        pair.producer, pair.contexts = producer, {'sparse': context}
        producer.readers, context.producer = [context], producer
        context.state, context.graph, graph.context = state, graph, context
        state.keys, state.values = torch.empty(2), torch.empty(2)
        press.press, scorer.kvzap_model = scorer, predictor
        press.selection_frontends, frontend.press = {17: frontend}, press
        frontend.pair, frontend.window = pair, torch.empty(2)
        return single.request_weakrefs({17: pair}, {17: frontend}, press, cache)
    refs = make_request()
    assert {name for name, _ in refs} == {
        'cache', 'press', 'predictor', '17/pair', '17/producer', '17/sparse/context',
        '17/sparse/state', '17/sparse/graph', '17/sparse/keys', '17/sparse/values',
        '17/frontend', '17/window'}
    assert all(isinstance(ref, weakref.ReferenceType) for _, ref in refs)
    gc.collect()
    assert all(ref() is None for _, ref in refs)


def test_paired_measurement_has_fixed_blocks_balanced_ordinary_repeats_and_modes():
    from tools.run_kvzap_paired_measurement import block_schedule, reset_check_schedule
    total, warmups, middle_orders = Counter(), Counter(), Counter()
    for block in range(6):
        schedule = block_schedule(block)
        assert len(schedule) == 15
        assert all(role == 'warmup' for role, _, _ in schedule[:3])
        assert all(role == 'formal' for role, _, _ in schedule[3:])
        warmups.update((variant, mode) for role, variant, mode in schedule if role == 'warmup')
        formal = [(variant, mode) for role, variant, mode in schedule if role == 'formal']
        assert Counter(formal) == Counter({(v, m): 2 if m == 'O' else 1
                                          for v in ('full', 'generic', 'fixed') for m in ('O', 'E', 'H')})
        ordinary = [variant for variant, mode in formal if mode == 'O']
        assert ordinary[0] == ordinary[-1] == 'full'
        middle = tuple(ordinary[1:-1])
        assert middle in (('generic', 'fixed', 'fixed', 'generic'),
                          ('fixed', 'generic', 'generic', 'fixed'))
        middle_orders[middle] += 1
        total.update(formal)
    assert sum(total.values()) == 72 and sum(warmups.values()) == 18
    assert set(middle_orders.values()) == {3}
    assert Counter(reset_check_schedule()) == Counter({('check', v, m): 2 if m == 'O' else 1
        for v in ('full', 'generic', 'fixed') for m in ('O', 'E', 'H')})
    with pytest.raises(ValueError, match='six blocks'):
        block_schedule(6)


@pytest.mark.parametrize('post_aux', [False, True])
def test_score_comparison_balances_all_paths_and_never_mixes_diagnostics(post_aux):
    from tools.run_kvzap_paired_measurement import SCORE_VARIANTS, POST_AUX_VARIANTS, score_schedule
    variants = POST_AUX_VARIANTS if post_aux else SCORE_VARIANTS
    total, warmups, sparse_orders = Counter(), Counter(), set()
    for block in range(6):
        schedule = score_schedule(block, post_aux=post_aux)
        assert len(schedule) == 12 and all(m == 'O' for _, _, m in schedule)
        assert [r for r, _, _ in schedule] == ['warmup'] * 4 + ['formal'] * 8
        warmups.update(v for r, v, _ in schedule if r == 'warmup')
        formal = [v for r, v, _ in schedule if r == 'formal']
        assert formal == formal[::-1] and formal[0] == 'full'
        assert Counter(formal) == Counter({v: 2 for v in variants})
        assert {sum(i for i, v in enumerate(formal) if v == path) for path in variants} == {7}
        sparse_orders.add(tuple(formal[1:4]))
        total.update(formal)
    assert len(sparse_orders) == 6 and sum(total.values()) == 48
    assert warmups == Counter({v: 6 for v in variants})
    reset = score_schedule(post_aux=post_aux)
    assert [v for _, v, _ in reset] == [*variants, *reversed(variants)]
    assert all(r == 'check' and m == 'O' for r, _, m in reset)
    with pytest.raises(ValueError, match='six score-comparison'):
        score_schedule(6, post_aux=post_aux)


def test_host_submit_comparison_balances_six_paths_and_preserves_ordinary_only_requests():
    from tools.run_kvzap_paired_measurement import HOST_SUBMIT_VARIANTS, host_submit_schedule
    totals, warmups = Counter(), Counter()
    positions = {variant: Counter() for variant in HOST_SUBMIT_VARIANTS}
    for block in range(6):
        schedule = host_submit_schedule(block)
        assert len(schedule) == 18 and all(mode == 'O' for _, _, mode in schedule)
        assert [role for role, _, _ in schedule] == ['warmup'] * 6 + ['formal'] * 12
        warmups.update(variant for role, variant, _ in schedule if role == 'warmup')
        formal = [variant for role, variant, _ in schedule if role == 'formal']
        assert formal == formal[::-1]
        assert Counter(formal) == Counter({variant: 2 for variant in HOST_SUBMIT_VARIANTS})
        assert {sum(index for index, variant in enumerate(formal) if variant == path)
                for path in HOST_SUBMIT_VARIANTS} == {11}
        for index, variant in enumerate(formal[:6]):
            positions[variant][index] += 1
        totals.update(formal)
    assert sum(totals.values()) == 72 and sum(warmups.values()) == 36
    assert warmups == Counter({variant: 6 for variant in HOST_SUBMIT_VARIANTS})
    assert all(counts == Counter(range(6)) for counts in positions.values())
    reset = host_submit_schedule()
    assert [variant for _, variant, _ in reset] == [*HOST_SUBMIT_VARIANTS, *reversed(HOST_SUBMIT_VARIANTS)]
    assert all(role == 'check' and mode == 'O' for role, _, mode in reset)
    with pytest.raises(ValueError, match='six Host-submit'):
        host_submit_schedule(6)


def test_host_submit_factorial_cost_contrasts_use_six_paired_blocks():
    from tools.run_kvzap_paired_measurement import host_submit_contrasts
    blocks = [dict(post_aux_deferred=100.+offset, post_aux_after_ffn=90.+offset,
                   post_aux_graph=80.+offset, post_aux_after_ffn_graph=65.+offset)
              for offset in range(6)]
    contrasts = host_submit_contrasts(blocks)
    expected = dict(after_ffn_without_graph=-10., after_ffn_with_graph=-15.,
                    graph_at_post=-20., graph_after_ffn=-25., after_ffn_x_graph_interaction=-5.)
    for name, cost in expected.items():
        assert contrasts[name]['mean_ms'] == cost
        assert contrasts[name]['block_differences_ms'] == [cost] * 6
        assert contrasts[name]['ci95_ms'] == [cost, cost]
        assert contrasts[name]['n_independent_process_blocks'] == 6
    with pytest.raises(ValueError, match='six process-block'):
        host_submit_contrasts(blocks[:5])


def host_submit_sample(variant):
    """Ordinary receipt with complete handoff and request-plus-reset accounting."""
    graph = variant in {'post_aux_graph', 'post_aux_after_ffn_graph'}
    after_ffn = variant in {'post_aux_after_ffn', 'post_aux_after_ffn_graph'}
    front = dict(validation_oracle=False, score_exact_checks=0, window_exact_checks=0,
        future_score_table_bytes=0, post_call=257, cursor=1, decode_posts=257,
        fused_maturity_launches=257, score_execution=variant, score_launches=257,
        score_joins=257, pending_score=False, score_branch_closed=True,
        hidden_input_bytes=8192, hidden_input_copies=257, score_branch_drained=True,
        shared_score_stream=True, validation_ready_waits=0, post_joins=0,
        consumer_joins=256, terminal_joins=1, last_consumer_call=257, joined_call=257,
        functional_event_records=514, functional_stream_waits=514,
        post_prepare_calls=257, decoder_submit_calls=257 if after_ffn else 0,
        deferred_submit_calls=257 if after_ffn else 0, prepared_call=None,
        frontend_graph_replays=257 if graph else 0, frontend_graph_builds=1 if graph else 0,
        frontend_graph_warmups=3 if graph else 0, frontend_graph_setup_in_request=True,
        frontend_graph_setup_wall_us=15. if graph else 0.)
    summary = dict(status='PASS', action='bench', contract=dict(path='sparse', context_tokens=4096,
        layers=[0, 17, 35], score_execution=variant), token_ids=[[1]], steps=257,
        jit_entries_before=['compiled'], jit_entries_after=['compiled'],
        resident_request=True, resident_reset=dict(status='PASS', tracked_objects=8,
            dead_objects=8, cleanup_wall_us=2.), diagnostics=[], memory=None,
        request_trace=None, launch_observation=None, request_wall_us=8.,
        resident_reset_host_us=1., request_plus_reset_wall_us=11., model_tokenizer_setup_us=0.,
        cache_state=[], cache_handoff={}, selector_posts=258, generation_checks=[],
        timing={phase: dict(wall_us=1., event_us=.5) for phase in ('setup', 'prefill', 'decode', 'finish')},
        results=[dict(completed_calls=257, checks=[], terminal={'sparse': dict(phase='closed',
            call=257, post_version=515, accounting=dict(registered_future_input_views=0,
            decision_tape_bytes=0))}) for _ in range(3)],
        adapters=[dict(backend_calls=257, native_prefill=1, native_decode=0, readers=1,
            qkv_exact=0, projection_exact=0) for _ in range(3)],
        frontends=[dict(front) for _ in range(3)], outer_diagnostics=None, score_diagnostics=None)
    reference = {key: copy.deepcopy(summary[key]) for key in
                 ('contract', 'token_ids', 'cache_state', 'cache_handoff', 'selector_posts')}
    return summary, reference


@pytest.mark.parametrize('variant', ['post_aux_deferred', 'post_aux_after_ffn',
                                    'post_aux_graph', 'post_aux_after_ffn_graph'])
def test_host_submit_sample_gate_accepts_completed_preparation_and_graph_lifecycle(variant):
    from tools.run_kvzap_paired_measurement import _validate_sample
    sample, reference = host_submit_sample(variant)
    _validate_sample(sample, variant, 'O', reference, action='bench', jit_entries=['compiled'], host_submit=True)


@pytest.mark.parametrize('field,value', [
    ('post_prepare_calls', 256), ('decoder_submit_calls', 0), ('deferred_submit_calls', 256),
    ('prepared_call', 257), ('frontend_graph_replays', 256), ('frontend_graph_builds', 0),
    ('frontend_graph_warmups', 2), ('frontend_graph_setup_in_request', False),
    ('frontend_graph_setup_wall_us', -1.), ('frontend_graph_setup_wall_us', float('nan')),
    ('terminal_joins', 0), ('validation_ready_waits', 1), ('functional_event_records', 515),
])
def test_host_submit_sample_gate_rejects_incomplete_handoff_or_unbilled_graph(field, value):
    from tools.run_kvzap_paired_measurement import _validate_sample
    variant = 'post_aux_after_ffn_graph'
    sample, reference = host_submit_sample(variant)
    sample['frontends'][0][field] = value
    with pytest.raises(AssertionError):
        _validate_sample(sample, variant, 'O', reference, action='bench', jit_entries=['compiled'], host_submit=True)


def test_host_submit_new_gates_do_not_reject_historical_deferred_reports():
    from tools.run_kvzap_paired_measurement import _validate_sample
    sample, reference = host_submit_sample('post_aux_deferred')
    for front in sample['frontends']:
        for key in tuple(front):
            if key.startswith('frontend_graph_') or key in {
                    'post_prepare_calls', 'decoder_submit_calls', 'deferred_submit_calls', 'prepared_call'}:
                del front[key]
    _validate_sample(sample, 'post_aux_deferred', 'O', reference, action='bench', jit_entries=['compiled'])
    with pytest.raises(AssertionError, match='Host-submit'):
        _validate_sample(sample, 'post_aux_deferred', 'O', reference, action='bench',
                         jit_entries=['compiled'], host_submit=True)
    complete, reference = host_submit_sample('post_aux_deferred')
    complete['frontends'][0]['frontend_graph_setup_wall_us'] = 1.
    with pytest.raises(AssertionError, match='MLP Graph setup cost'):
        _validate_sample(complete, 'post_aux_deferred', 'O', reference, action='bench',
                         jit_entries=['compiled'], host_submit=True)


def test_host_submit_analysis_keeps_all_request_bills_and_factorial_comparisons(tmp_path, monkeypatch):
    from tools import run_kvzap_paired_measurement as paired
    references, entries, receipts = {}, {}, {}
    variants = paired.HOST_SUBMIT_VARIANTS
    for variant in variants:
        template, reference = host_submit_sample(variant)
        if variant == 'full':
            template['contract']['path'] = 'full'
            template['frontends'] = []
            for result in template['results']:
                result['terminal']['full'] = result['terminal'].pop('sparse')
        reference['contract'] = copy.deepcopy(template['contract'])
        references[variant], entries[variant] = reference, ['compiled']
        receipts[variant] = template
    records = {}
    for block in (None, *range(6)):
        folder = 'reset_check' if block is None else f'block_{block}'
        rows = []
        for index, (role, variant, mode) in enumerate(paired.host_submit_schedule(block)):
            sample = copy.deepcopy(receipts[variant])
            sample.update(action='check' if block is None else 'bench',
                resident_model_reused=index > 0, model_tokenizer_setup_us=0. if index else 5.)
            # A distinct Finish cost verifies that delayed final work remains billed.
            sample['timing']['decode']['wall_us'] = 10. + variants.index(variant)
            sample['timing']['finish']['wall_us'] = 3.
            sample['request_wall_us'] = 100. + variants.index(variant)
            sample['request_plus_reset_wall_us'] = sample['request_wall_us'] + 3.
            location = tmp_path / folder / f'{index:02d}_{variant}.json'
            records[location] = sample
            rows.append(dict(index=index, role=role, variant=variant, mode=mode, summary=str(location)))
        records[tmp_path / folder / 'sequence_summary.json'] = dict(status='PASS', rows=rows,
            model_setup_us=5., measurement_evidence_prepare_us=2., cleanup_gc_us=2.*len(rows),
            sequence_wall_us=1000.)
    records[tmp_path / 'run/resource_gate.json'] = dict(status='PASS')
    monkeypatch.setattr(paired, '_compact_references', lambda root, paths: (references, entries))
    monkeypatch.setattr(paired, '_read', lambda path: records[path])
    report = paired.analyze_score(tmp_path, tmp_path, host_submit=True)
    assert report['schema'] == 'kvzap-host-submit-paired-analysis-1'
    assert (report['blocks'], report['formal_requests'], report['warmup_requests'],
            report['correctness_requests']) == (6, 72, 36, 12)
    assert set(report['metrics']) == {'decode', 'decode_finish', 'request', 'request_plus_reset'}
    assert len(report['separate_process_and_warmup_bills']) == 6
    for metric in report['metrics'].values():
        assert len(metric['comparisons']) == 12
        assert len(metric['factorial_contrasts']) == 5
        assert len(metric['block_means_ms']) == 6
    assert report['metrics']['decode_finish']['block_means_ms'][0]['full'] == .013
    assert report['metrics']['request_plus_reset']['block_means_ms'][0]['full'] == .103
    assert (tmp_path / 'paired_analysis.json').is_file()


def test_paired_statistics_requires_process_blocks_and_does_not_force_a_sign():
    from tools.run_kvzap_paired_measurement import paired_stats
    for count in (5, 12, 257):
        with pytest.raises(ValueError, match='six process-block'):
            paired_stats([-1.] * count)
    stable = paired_stats([-12., -10., -11., -9., -10., -11.])
    assert stable['n_independent_process_blocks'] == 6
    assert stable['faster_blocks'] == 6 and stable['ci95_ms'][1] < 0
    uncertain = paired_stats([-100., 90., -80., 70., -60., 50.])
    assert uncertain['mean_ms'] < 0
    assert uncertain['ci95_ms'][0] < 0 < uncertain['ci95_ms'][1]


def request_trace_samples(path):
    """Minimal completed request receipt, with one selected layer and two calls."""
    steps, layers = 2, [0]
    timing = {phase: dict(wall_us=1., event_us=.5, start_perf_ns=index*2000,
                          end_perf_ns=index*2000+1000)
              for index, phase in enumerate(('setup', 'prefill', 'decode', 'finish'))}
    sample = dict(status='PASS', action='bench', contract=dict(path=path, layers=layers),
        steps=steps, token_ids=[[1, 2]], generation_checks=[], diagnostics=[],
        outer_diagnostics=None, score_diagnostics=None, memory=None,
        jit_entries_before=['compiled'], jit_entries_after=['compiled'],
        results=[dict(layer=0, completed_calls=steps, checks=[], terminal={path: dict(
            phase='closed', call=steps, post_version=5,
            accounting=dict(registered_future_input_views=0, decision_tape_bytes=0))})],
        adapters=[dict(layer=0, backend_calls=steps, native_decode=0, native_prefill=1,
                       readers=1, qkv_exact=0, projection_exact=0)],
        frontends=[] if path == 'full' else [dict(layer=0, validation_oracle=False,
            score_exact_checks=0, window_exact_checks=0, future_score_table_bytes=0,
            post_call=steps, cursor=steps, decode_posts=steps, fused_maturity_launches=steps)],
        cache_state=[dict(layer=0, logical_tokens=194, backing_rows=1)],
        cache_handoff=dict(released=True), selector_posts=3 if path == 'sparse' else 0,
        request_clock=dict(start_perf_ns=0, end_perf_ns=8000), request_wall_us=8.,
        timing=timing, device_identity=dict(uuid='GPU-test', logical_device='cuda:0'),
        request_trace=None, resident_request=False, resident_model_reused=False)
    traced = copy.deepcopy(sample)
    traced['request_trace'] = dict(status='CAPTURED_UNREVIEWED')
    return sample, traced, copy.deepcopy(sample)


@pytest.mark.parametrize('path', ['full', 'sparse'])
def test_request_trace_pair_accepts_completed_lifecycle_without_promoting_trace_quality(path):
    from tools.run_kvzap_paired_measurement import validate_request_trace_pair, request_trace_schedule
    ordinary, traced, reference = request_trace_samples(path)
    validate_request_trace_pair(ordinary, traced, reference, ['compiled'])
    assert traced['request_trace']['status'] == 'CAPTURED_UNREVIEWED'
    schedule = request_trace_schedule()
    assert schedule[:2] == [('check', 'full', 'T'), ('check', 'fixed', 'T')]
    assert Counter((variant, mode) for action, variant, mode in schedule if action == 'bench') == {
        ('full', 'O'): 1, ('full', 'T'): 1, ('fixed', 'O'): 1, ('fixed', 'T'): 1}


@pytest.mark.parametrize('defect', ['missing_results', 'open_reader', 'native_decode',
    'missing_frontend', 'future_scores', 'cursor', 'jit', 'tokens', 'phase_overlap',
    'wall_clock', 'unknown_device', 'different_device', 'resident', 'oracle', 'memory', 'trace_status'])
def test_request_trace_pair_rejects_incomplete_or_mismatched_observations(defect):
    from tools.run_kvzap_paired_measurement import validate_request_trace_pair
    ordinary, traced, reference = request_trace_samples('sparse')
    if defect == 'missing_results':
        traced['results'] = []
    elif defect == 'open_reader':
        traced['results'][0]['terminal']['sparse']['phase'] = 'ready'
    elif defect == 'native_decode':
        traced['adapters'][0]['native_decode'] = 1
    elif defect == 'missing_frontend':
        traced['frontends'] = []
    elif defect == 'future_scores':
        traced['frontends'][0]['future_score_table_bytes'] = 16
    elif defect == 'cursor':
        traced['frontends'][0]['cursor'] = 1
    elif defect == 'jit':
        traced['jit_entries_after'] = ['new']
    elif defect == 'tokens':
        traced['token_ids'] = [[1, 3]]
    elif defect == 'phase_overlap':
        traced['timing']['prefill']['start_perf_ns'] = 0
        traced['timing']['prefill']['end_perf_ns'] = 1000
    elif defect == 'wall_clock':
        traced['request_wall_us'] = 9.
    elif defect == 'unknown_device':
        ordinary['device_identity']['uuid'] = traced['device_identity']['uuid'] = 'Unknown'
    elif defect == 'different_device':
        traced['device_identity']['uuid'] = 'GPU-other'
    elif defect == 'resident':
        traced['resident_model_reused'] = True
    elif defect == 'oracle':
        traced['frontends'][0]['score_exact_checks'] = 1
    elif defect == 'memory':
        traced['memory'] = {'allocation': 1}
    elif defect == 'trace_status':
        traced['request_trace']['status'] = 'FAILED'
    with pytest.raises(AssertionError):
        validate_request_trace_pair(ordinary, traced, reference, ['compiled'])


def test_request_trace_launcher_resolves_inputs_and_preserves_failed_child_log(tmp_path, monkeypatch):
    from tools import run_kvzap_paired_measurement as paired
    monkeypatch.chdir(tmp_path)
    from pathlib import Path
    cache = tmp_path/'frozen/triton_full'
    cache.mkdir(parents=True)
    (cache/'compiled').write_text('frozen compiler cache')
    base = single.build_parser().parse_args(['bench', '--path', 'full', '--model', 'model',
        '--predictor', 'predictor', '--input-jsonl', 'input.jsonl', '--output', 'unused'])
    monkeypatch.setattr(paired, '_compact_references', lambda *args: ({}, {}))
    captured = {}

    def failed_child(command, *, cwd, env, stdout, stderr):
        captured.update(command=command, cwd=cwd, environment=env)
        stdout.write('native collector error retained\n')
        return SimpleNamespace(returncode=7)

    monkeypatch.setattr(paired.subprocess, 'run', failed_child)
    with pytest.raises(RuntimeError, match='subprocess failed'):
        paired.run_request_trace_comparison(base, task_root=Path('task'), evidence_root=Path('frozen'))
    command = captured['command']
    for flag in ('--model', '--predictor', '--input-jsonl', '--output', '--proof', '--jit-proof'):
        assert Path(command[command.index(flag)+1]).is_absolute()
    assert (tmp_path/'task/request_trace_comparison/00_check_full_T.log').read_text().startswith('native collector error')
    assert (cache/'compiled').read_text() == 'frozen compiler cache'
    assert Path(captured['environment']['TRITON_CACHE_DIR']) != cache


@requires_cuda
@pytest.mark.parametrize('validate_frontend', [False, True])
@pytest.mark.parametrize('score_mode,diagnostic_mode',
    [('post', mode) for mode in ('none', 'nested', 'boundary', 'outer')]
    + [('pre_serial', 'none'), ('pre_aux', 'none'), ('pre_aux', 'score')])
def test_fixed_selection_matches_generic_single_reader(monkeypatch, validate_frontend, diagnostic_mode, score_mode):
    # Actual MLP, fused maturity, supply/update kernels and Graph. The reader is
    # the existing data-sensitive test reader; this is not real-model evidence.
    DMSPress, KVzapPress = single.native_modules()
    from kvpress.presses.kvzap_press import KVzapConfig, KVzapModel
    monkeypatch.setitem(sys.modules, 'flash_attn', SimpleNamespace(flash_attn_with_kvcache=current_reader))
    producer = single.load_research('sparse_kv_producer')
    torch.manual_seed(29)
    scorer = KVzapPress()
    scorer.kvzap_model = KVzapModel(KVzapConfig(input_dim=16, hidden_dim=32, output_dim=8, n_modules=1))
    with torch.no_grad():
        scorer.kvzap_model.layers[0][-1].bias.fill_(-4)
        scorer.kvzap_model.layers[0][-1].weight[0].zero_()  # exact threshold stays KEEP
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        steps, initial = 258, 192
        rng = torch.Generator(device='cuda').manual_seed(31)
        raw = tuple(torch.randn(1, 8, initial, 128, generator=rng, device='cuda',
                                dtype=torch.bfloat16) / 16 for _ in range(2))
        hidden = torch.randn(1, initial, 16, generator=rng, device='cuda', dtype=torch.bfloat16)
        query = torch.zeros(1, 32, initial, 128, device='cuda', dtype=torch.bfloat16)
        backing = [raw]
        monkeypatch.setattr(sys.modules['kvpress.presses.dms_press'], 'extract_keys_and_values', lambda *_: backing[0])
        arms, outer_diagnostics = [], {}
        for fixed in (False, True):
            pair = single.SingleSparse(0, initial, steps, validate_frontend, None)
            pair.producer = producer.FixedProducerSlots(device='cuda', initial_tokens=initial, capacity=steps)
            press = DMSPress(press=copy.deepcopy(scorer), threshold=-4., decoding=True,
                             native_mask_disabled_layers={0})
            module = SimpleNamespace(layer_idx=0, masked_key_indices=None)
            branch = fixed and score_mode != 'post'
            cls = (producer.BranchedScoreKVzapFrontend if branch else
                   producer.FixedSingleKVzapFrontend if fixed else producer.SameStreamKVzapFrontend)
            extra = dict(mode=score_mode, observe_calls=(2, 128, 130, 258) if diagnostic_mode == 'score' else ()) if branch else {}
            frontend = cls(pair, press, device='cuda:0', dtype=torch.bfloat16, validate=validate_frontend, **extra)
            press.selection_frontends[0] = frontend
            press.device_callback = lambda pair=pair, **event: pair.post(event)
            if branch:
                frontend.forward_pre_hook(module, (), dict(hidden_states=hidden))
                assert frontend.score_launches == frontend.score_joins == 0
            pair.before_attention(query, *raw, 128**-.5,
                                  cache_positions=torch.arange(initial) if validate_frontend else None)
            hook = frontend.forward_hook if fixed else press.forward_hook
            if fixed and diagnostic_mode == 'nested':
                diagnostic = single.AsyncDiagnostics([0, 1, 128, 129, 258])
                hook = single.instrument_fixed_frontend(frontend, diagnostic)
            elif diagnostic_mode in {'boundary', 'outer'}:
                outer = single.OuterDiagnostics([0], steps, torch.cuda.current_stream(),
                                                host=diagnostic_mode == 'outer')
                outer_diagnostics[fixed] = outer
                original_hook = hook
                hook = outer.wrap_frontend(0, pair, hook)
                if diagnostic_mode == 'boundary':
                    assert hook is original_hook
            hook(module, (), dict(hidden_states=hidden, past_key_values=None), ())
            pair.current_only = True
            # Prefill and post snapshots use the real independent CPU ledger.
            # Decode's test reader is data-sensitive, not numerical Attention;
            # advance its oracle explicitly, leaving that numerical check to
            # the real-model gate. The actual fixed post invokes observe_post.
            pair.validate = False
            pair.raw = None
            arms.append((pair, frontend, press, module, hook))
        selected = torch.ones(8, initial, dtype=torch.bool)
        selected[:, :-128] = ~(arms[0][1].predictor(hidden).transpose(1, 2)[0, :, :-128] < -4).cpu()
        fixed_pair, fixed_front, fixed_press, fixed_module, fixed_hook = arms[1]
        with pytest.raises(ValueError, match='fresh Prefill'):
            fixed_hook(fixed_module, (), dict(hidden_states=hidden, past_key_values=None), ())

        def forbidden(*args, **kwargs):
            raise AssertionError('fixed Decode returned to generic dispatch or repeated publication checks')
        # All of these are still valid baseline methods; the fixed Decode must
        # bypass them, including when its independent score oracle is enabled.
        for obj, name in ((fixed_press, 'forward_hook'), (fixed_press, 'device_callback'),
                          (fixed_pair, 'post'), (fixed_pair.producer, 'drop_output'),
                          (fixed_pair.producer, 'commit_post'),
                          (fixed_front.consumer, 'publish_post'), (fixed_front.consumer, 'commit_post')):
            monkeypatch.setattr(obj, name, forbidden)
        for call in range(1, steps + 1):
            q, k, v, _ = produce_current(call)
            hidden = torch.randn(1, 1, 16, generator=rng, device='cuda', dtype=torch.bfloat16)
            raw = tuple(torch.cat((a, b), dim=2) for a, b in zip(raw, (k, v)))
            visible = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
            outputs = []
            for pair, frontend, press, module, hook in arms:
                branch = frontend is fixed_front and score_mode != 'post'
                if branch:
                    old_window, old_drop = frontend.window.clone(), pair.producer.drop.clone()
                    old_publication = (frontend.post_call, frontend.cursor, pair.producer.post_call,
                                       frontend.consumer.published_call, frontend.consumer.post_version)
                outer = outer_diagnostics.get(frontend is fixed_front)
                if call == 2 and outer is not None:
                    outer.begin_decode_span()
                with monkeypatch.context() as guard:
                    if not validate_frontend:
                        for name in ('cpu', 'item', 'tolist', 'nonzero'):
                            original = getattr(torch.Tensor, name)
                            def no_readback(tensor, *args, _original=original, **kwargs):
                                if tensor.is_cuda:
                                    raise AssertionError('per-step GPU readback')
                                return _original(tensor, *args, **kwargs)
                            guard.setattr(torch.Tensor, name, no_readback)
                        if call > 1:  # First Graph setup legitimately drains its warmup.
                            guard.setattr(torch.cuda.Stream, 'synchronize', lambda *args, **kwargs: (
                                pytest.fail('normal Decode must not synchronize a CUDA stream on the Host')))
                    if branch:
                        frontend.forward_pre_hook(module, (), dict(hidden_states=hidden))
                        if call == 1:
                            with pytest.raises(ValueError):
                                frontend.forward_pre_hook(module, (), dict(hidden_states=hidden))
                        assert (frontend.post_call, frontend.cursor, pair.producer.post_call,
                                frontend.consumer.published_call, frontend.consumer.post_version) == old_publication
                    p = pair.producer
                    p.begin_current(call)
                    for slot, source in zip(p.qkv, (q, k, v)):
                        slot.copy_(source)
                    p.publish_current(call)
                    backing[0] = p.qkv[1:]
                    if validate_frontend:
                        snapshot = pair.adapter.observe_attention(total_tokens=initial + call,
                            new_positions=[initial + call - 1], masked_indices=pair._takeover_reference_indices())
                        assert torch.equal(snapshot.selected, visible)
                    outputs.append(pair.before_attention(q, *backing[0], 128**-.5).clone())
                    pair.validate = validate_frontend
                    if branch:
                        # The early branch may only score: neither the current
                        # reader's predecessor DROP nor the score ring changed.
                        assert torch.equal(frontend.window, old_window)
                        assert torch.equal(pair.producer.drop, old_drop)
                        if call == 2:
                            with pytest.raises(ValueError):
                                hook(module, (), dict(hidden_states=hidden.clone()), ())
                    if frontend is fixed_front and call == 2:
                        with torch.cuda.stream(torch.cuda.Stream()), pytest.raises(ValueError, match='owner stream'):
                            hook(module, (), dict(hidden_states=hidden), ())
                    hook(module, (), dict(hidden_states=hidden, past_key_values=None), ())
                    if frontend is fixed_front and call in ((1, 129) if branch else (1, 129, 258)):
                        with pytest.raises(ValueError, match='next post'):
                            hook(module, (), dict(hidden_states=hidden), ())
                    pair.validate = False
                if call == steps and outer is not None:
                    outer.end_decode_span()
            assert torch.equal(outputs[0], outputs[1])
            assert torch.equal(arms[0][1].window, fixed_front.window)
            assert torch.equal(arms[0][1].mature_score, fixed_front.mature_score)
            assert torch.equal(arms[0][0].producer.drop, fixed_pair.producer.drop)
            for pair, frontend, *_ in arms:
                c = pair.contexts['sparse']
                assert c.phase == 'ready' and c.published_call == c.call == pair.producer.post_call == call
                assert c.post_version == 2 * call + 1 and c.pending_mature_position == initial + call - 129
                assert frontend.cursor == call % 128
            selected = visible.clone()
            selected[:, initial + call - 129] = ~fixed_pair.producer.drop[0, :, 0].cpu()
        for pair, frontend, *_ in arms:
            pair.finish()
            final = pair.final_tensors({'selected': visible})  # terminal post is not applied early
            for name, source in zip(('keys', 'values'), raw):
                expected = torch.cat([source[0, h, visible[h].cuda()] for h in range(8)]).unsqueeze(1).cpu()
                assert torch.equal(final[name], expected)
            assert not pair.checks and pair.raw is None
            assert frontend.score_exact_checks == (steps + 1 if validate_frontend else 0)
            assert frontend.window_exact_checks == (steps + 1 if validate_frontend else 0)
            if frontend is fixed_front and score_mode != 'post':
                assert frontend.score_launches == frontend.score_joins == steps
                assert frontend.report()['pending_score'] is False
                frontend.close()
                frontend.close()
                assert frontend.closed
            pair.producer.close()
        assert fixed_front.decode_posts == steps
        assert arms[0][0].posts == fixed_pair.posts
        assert len(fixed_pair.posts) == (steps + 1 if validate_frontend else 0)
        if score_mode == 'post':
            with pytest.raises(ValueError, match='next post'):
                fixed_hook(fixed_module, (), dict(hidden_states=hidden), ())
        if diagnostic_mode in {'boundary', 'outer'}:
            for outer in outer_diagnostics.values():
                report = outer.finish()
                if diagnostic_mode == 'outer':
                    assert len(report['frontend_host_us']['0']) == steps + 1
                    assert all(x >= 0 for x in report['frontend_host_us']['0'])
                else:
                    assert report['frontend_host_us'] == {}
                    assert report['frontend_clock_reads_per_call'] == 0
                assert report['decode_span']['forwards'] == steps - 1
                assert report['decode_span']['event_us'] > 0
            assert all(pair.recorder is None and press.stage_callback is None
                       for pair, _, press, *_ in arms)
        if diagnostic_mode == 'nested':
            # The deliberate post-close failure above records fresh diagnostic
            # events after producer.close already drained the request.
            torch.cuda.current_stream().synchronize()
            rows = diagnostic.finish()
            for call in (1, 128, 129, 258):
                stages = {r['stage'] for r in rows if r['call'] == call}
                assert {'fixed_frontend_total', 'fixed_state_check', 'fixed_predictor_mlp',
                        'fixed_window_update', 'fixed_publish_tail'} <= stages
        if diagnostic_mode == 'score':
            report = fixed_front.finish_diagnostics()
            assert report['mode'] == score_mode
            assert report['diagnostic_events'] == 7 * 4
            assert [row['call'] for row in report['rows']] == [2, 128, 130, 258]
            for row in report['rows']:
                assert row['score_interval_us'] >= 0
                assert row['main_interval_us'] >= 0
                assert row['ready_to_post_us'] >= row['offsets_us']['score_done']
                assert row['pre_hook_host_us'] >= 0 and row['join_submit_host_us'] >= 0
        elif score_mode != 'post':
            assert fixed_front.finish_diagnostics()['diagnostic_events'] == 0


@requires_cuda
@pytest.mark.parametrize('score_mode', ['pre_serial', 'pre_aux'])
@pytest.mark.parametrize('failure', ['missing_pre', 'aborted_before_post'])
def test_score_branch_rejects_missing_pre_and_drains_pending_on_abort(monkeypatch, score_mode, failure):
    DMSPress, KVzapPress = single.native_modules()
    from kvpress.presses.kvzap_press import KVzapConfig, KVzapModel
    monkeypatch.setitem(sys.modules, 'flash_attn', SimpleNamespace(flash_attn_with_kvcache=current_reader))
    producer = single.load_research('sparse_kv_producer')
    scorer = KVzapPress()
    scorer.kvzap_model = KVzapModel(KVzapConfig(input_dim=16, hidden_dim=32, output_dim=8, n_modules=1))
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        initial, steps = 192, 2
        pair = single.SingleSparse(0, initial, steps, False, None)
        pair.producer = producer.FixedProducerSlots(device='cuda:0', initial_tokens=initial, capacity=steps)
        press = DMSPress(press=scorer, threshold=-4., decoding=True, native_mask_disabled_layers={0})
        module = SimpleNamespace(layer_idx=0, masked_key_indices=None)
        frontend = producer.BranchedScoreKVzapFrontend(pair, press, device='cuda:0', dtype=torch.bfloat16,
                                                      mode=score_mode)
        press.selection_frontends[0] = frontend
        press.device_callback = lambda **event: pair.post(event)
        raw = tuple(torch.zeros(1, 8, initial, 128, device='cuda', dtype=torch.bfloat16) for _ in range(2))
        monkeypatch.setattr(sys.modules['kvpress.presses.dms_press'], 'extract_keys_and_values', lambda *_: raw)
        hidden = torch.zeros(1, initial, 16, device='cuda', dtype=torch.bfloat16)
        pair.before_attention(torch.zeros(1, 32, initial, 128, device='cuda', dtype=torch.bfloat16),
                              *raw, 128**-.5)
        frontend.forward_hook(module, (), dict(hidden_states=hidden, past_key_values=None), ())
        pair.current_only = True
        hidden = torch.zeros(1, 1, 16, device='cuda', dtype=torch.bfloat16)
        try:
            if failure == 'missing_pre':
                q, k, v, _ = produce_current(1)
                pair.producer.begin_current(1)
                for slot, source in zip(pair.producer.qkv, (q, k, v)):
                    slot.copy_(source)
                pair.producer.publish_current(1)
                pair.before_attention(q, k, v, 128**-.5)
                with pytest.raises(ValueError, match='own pending score'):
                    frontend.forward_hook(module, (), dict(hidden_states=hidden), ())
                assert frontend.score_launches == frontend.score_joins == 0
                assert frontend.post_call == pair.producer.post_call == 0
            else:
                frontend.forward_pre_hook(module, (), dict(hidden_states=hidden))
                borrowed = (weakref.ref(hidden), weakref.ref(frontend.pending_scores))
                del hidden
                assert all(ref() is not None for ref in borrowed)
                assert frontend.score_launches == 1 and frontend.score_joins == 0
                assert frontend.pending_call == 1 and frontend.report()['pending_score']
                frontend.close()
                gc.collect()
                assert all(ref() is None for ref in borrowed)
            frontend.close()
            frontend.close()
            assert frontend.closed
            assert frontend.pending_hidden is frontend.pending_scores is frontend.pending_call is None
            with pytest.raises(ValueError, match='closed'):
                frontend.forward_pre_hook(module, (), {})
        finally:
            frontend.close()
            pair.producer.close()


@requires_cuda
@pytest.mark.parametrize('mode', ['post_aux_join', 'post_aux_deferred'])
def test_post_aux_matches_serial_reader_without_per_step_host_wait(monkeypatch, mode):
    """Actual asynchronous MLP/ring/Graph with input reuse and two wrap boundaries.

    The old serial frontend is the independent score-window/decision reference.
    Test-only witnesses are copied on each producer stream and compared after
    draining; no per-step equality check may accidentally hide a missing wait.
    The data-sensitive reader is a stub, so this is no real-model timing proof.
    """
    DMSPress, KVzapPress = single.native_modules()
    from kvpress.presses.kvzap_press import KVzapConfig, KVzapModel
    monkeypatch.setitem(sys.modules, 'flash_attn', SimpleNamespace(flash_attn_with_kvcache=current_reader))
    producer = single.load_research('sparse_kv_producer')
    torch.manual_seed(97)
    scorer = KVzapPress()
    scorer.kvzap_model = KVzapModel(KVzapConfig(input_dim=16, hidden_dim=32, output_dim=8, n_modules=1))
    with torch.no_grad():
        scorer.kvzap_model.layers[0][-1].bias.fill_(-4)
        scorer.kvzap_model.layers[0][-1].weight[0].zero_()  # equality must remain KEEP
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        steps, initial = 258, 192
        owner = torch.cuda.current_stream()
        auxiliary = torch.cuda.Stream()
        rng = torch.Generator(device='cuda').manual_seed(101)
        raw = tuple(torch.randn(1, 8, initial, 128, generator=rng, device='cuda',
                                dtype=torch.bfloat16) / 16 for _ in range(2))
        hidden = torch.randn(1, initial, 16, generator=rng, device='cuda', dtype=torch.bfloat16)
        query = torch.zeros(1, 32, initial, 128, device='cuda', dtype=torch.bfloat16)
        backing = [raw]
        monkeypatch.setattr(sys.modules['kvpress.presses.dms_press'], 'extract_keys_and_values',
                            lambda *_: backing[0])
        arms = []
        for asynchronous in (False, True):
            pair = single.SingleSparse(0, initial, steps, False, None)
            pair.producer = producer.FixedProducerSlots(device='cuda:0', initial_tokens=initial, capacity=steps)
            press = DMSPress(press=copy.deepcopy(scorer), threshold=-4., decoding=True,
                             native_mask_disabled_layers={0})
            module = SimpleNamespace(layer_idx=0, masked_key_indices=None)
            frontend = (producer.PostAuxKVzapFrontend(pair, press, device='cuda:0', dtype=torch.bfloat16,
                                                     mode=mode, score_stream=auxiliary)
                        if asynchronous else producer.SameStreamKVzapFrontend(
                            pair, press, device='cuda:0', dtype=torch.bfloat16))
            press.selection_frontends[0] = frontend
            press.device_callback = lambda pair=pair, **event: pair.post(event)
            pair.before_attention(query, *raw, 128**-.5)
            hook = frontend.forward_hook if asynchronous else press.forward_hook
            hook(module, (), dict(hidden_states=hidden, past_key_values=None), ())
            pair.current_only = True
            arms.append((pair, frontend, module, hook))
        witnesses = [[], []]
        for call in range(1, steps + 1):
            q, k, v, _ = produce_current(call)
            hidden = torch.randn(1, 1, 16, generator=rng, device='cuda', dtype=torch.bfloat16)
            for index, (pair, frontend, module, hook) in enumerate(arms):
                with monkeypatch.context() as guard:
                    for name in ('cpu', 'item', 'tolist', 'nonzero'):
                        original = getattr(torch.Tensor, name)
                        def no_readback(tensor, *args, _original=original, **kwargs):
                            if tensor.is_cuda:
                                raise AssertionError('ordinary post branch read back GPU data')
                            return _original(tensor, *args, **kwargs)
                        guard.setattr(torch.Tensor, name, no_readback)
                    if call > 1:  # Graph setup legitimately drains warmup on the first call.
                        guard.setattr(torch.cuda.Stream, 'synchronize', lambda *args: pytest.fail(
                            'ordinary post branch synchronized a CUDA stream on the Host'))
                    p = pair.producer
                    p.begin_current(call)
                    for slot, source in zip(p.qkv, (q, k, v)):
                        slot.copy_(source)
                    p.publish_current(call)
                    if index:
                        frontend.before_consumer(call)
                    output = pair.before_attention(q, k, v, 128**-.5).clone()
                    backing[0] = p.qkv[1:]
                    hook(module, (), dict(hidden_states=hidden, past_key_values=None), ())
                    # Preserve branch state on its own stream, rather than
                    # synchronizing the main stream with the branch to inspect it.
                    with torch.cuda.stream(auxiliary if index else owner):
                        state = tuple(t.clone() for t in (frontend.window, frontend.mature_score, p.drop))
                    witnesses[index].append((output, state))
            # Both arms have copied/scored this input. A delayed branch must
            # still use the original values, even if the caller reuses hidden.
            hidden.fill_(float('nan'))
        frontend = arms[1][1]
        assert frontend.report()['hidden_input_copies'] == steps
        if mode == 'post_aux_deferred':
            assert frontend.report()['pending_score'] is True
            assert frontend.report()['consumer_joins'] == steps - 1
        frontend.drain()
        owner.synchronize()
        for expected, actual in zip(*witnesses):
            assert torch.equal(expected[0], actual[0])
            assert all(torch.equal(a, b) for a, b in zip(expected[1], actual[1]))
        report = frontend.report()
        assert report['score_launches'] == report['score_joins'] == steps
        assert report['hidden_input_bytes'] == 16 * 2
        assert report['pending_score'] is False
        assert report['post_joins'] == (steps if mode == 'post_aux_join' else 0)
        assert report['terminal_joins'] == (1 if mode == 'post_aux_deferred' else 0)
        for pair, _, _, _ in arms:
            pair.finish()
        expected_state = arms[0][0].contexts['sparse'].state
        actual_state = arms[1][0].contexts['sparse'].state
        assert all(torch.equal(a, b) for a, b in zip(expected_state.positions, actual_state.positions))
        assert all(torch.equal(a, b) for a, b in zip(expected_state.materialize(), actual_state.materialize()))
        frontend.close()
        frontend.close()
        for pair, _, _, _ in arms:
            pair.producer.close()


def test_same_stream_graph_gate_requires_full_charging_without_auxiliary_handoff():
    from tools.run_kvzap_paired_measurement import _validate_sample
    sample, _ = host_submit_sample('post_aux_graph')
    sample['contract']['score_execution'] = 'post_graph'
    for front in sample['frontends']:
        for key in ('score_launches', 'score_joins', 'pending_score', 'score_branch_closed',
                    'score_branch_drained', 'shared_score_stream', 'validation_ready_waits', 'post_joins',
                    'consumer_joins', 'terminal_joins', 'last_consumer_call', 'joined_call',
                    'post_prepare_calls', 'decoder_submit_calls', 'deferred_submit_calls', 'prepared_call'):
            front.pop(key)
        front.update(score_execution='post_graph', runtime_same_stream=True,
                     functional_event_records=0, functional_stream_waits=0)
    reference = {key: copy.deepcopy(sample[key]) for key in
                 ('contract', 'token_ids', 'cache_state', 'cache_handoff', 'selector_posts')}
    def check(s):
        _validate_sample(s, 'fixed_graph', 'O', reference, action='bench', jit_entries=['compiled'])
    check(sample)
    for defect in ({'functional_stream_waits': 1}, {'frontend_graph_replays': 256},
                   {'frontend_graph_setup_wall_us': float('nan')}, {'hidden_input_copies': 0},
                   {'consumer_joins': 0}):
        wrong = copy.deepcopy(sample)
        wrong['frontends'][0].update(defect)
        with pytest.raises(ValueError, match='same-stream MLP Graph'):
            check(wrong)


def test_launch_sample_gate_requires_explicit_mode_and_end_drain_accounting():
    from tools.run_kvzap_paired_measurement import _validate_sample
    sample, reference = host_submit_sample('post_aux_graph')
    sample['launch_observation'] = dict(schema='kvzap-launch-observation-1', mode='nsys', window=[124, 132],
        counts=dict(decode_steps=9, nvtx_push=20, nvtx_pop=20, cuda_profiler_start=1,
                    cuda_profiler_stop=1, device_synchronize=1))
    kwargs = dict(action='bench', jit_entries=['compiled'])
    with pytest.raises(AssertionError, match='contract'):
        _validate_sample(sample, 'post_aux_graph', 'O', reference, **kwargs)
    _validate_sample(sample, 'post_aux_graph', 'O', reference, launch_observation='nsys', **kwargs)
    sample['launch_observation']['counts']['device_synchronize'] = 0
    with pytest.raises(AssertionError, match='synchronization'):
        _validate_sample(sample, 'post_aux_graph', 'O', reference, launch_observation='nsys', **kwargs)


def test_cached_output_proof_requires_original_reference_and_binding():
    contract = dict(path='full', layers=[0], output_views='cached_alias_v1')
    proof = dict(schema=single.SCHEMA, contract=contract, status='PASS', action='validate', steps=1,
        generation_checks=[True, True], selector_posts=0, frontends=[],
        results=[dict(completed_calls=1, checks=[dict(finite=True, copied_kv_exact=True,
            max_abs_error=0., allowed_max_abs_error=.01)], terminal={'full': dict(
                phase='closed', call=1, post_version=3,
                accounting=dict(registered_future_input_views=0, decision_tape_bytes=0))})],
        adapters=[dict(qkv_exact=1, projection_exact=1, backend_calls=1, native_decode=0,
            native_prefill=1, readers=1, cached_output_views=True, output_view_bindings=1,
            view_binding_host_us=3.)], selection_reference={'status': 'PASS'})
    single.check_gate(proof, contract, 1)
    for field, value in [('cached_output_views', False), ('output_view_bindings', 0),
                         ('view_binding_host_us', float('nan'))]:
        changed = copy.deepcopy(proof)
        changed['adapters'][0][field] = value
        with pytest.raises(ValueError, match='binding or setup'):
            single.check_gate(changed, contract, 1)
    proof.pop('selection_reference')
    with pytest.raises(ValueError, match='original-path reference'):
        single.check_gate(proof, contract, 1)
