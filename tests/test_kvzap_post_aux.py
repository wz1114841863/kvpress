"""CPU checks of generation, consumer waits and mandatory terminal drain.

Real stream/ring/Graph behavior is covered by the CUDA test in single_path;
these fakes check protocol rejection and cleanup without CUDA initialization.
"""
from types import SimpleNamespace
from contextlib import nullcontext

import pytest

from tools import run_kvzap_single_path as single

DEFERRED_MODES = ('post_aux_deferred', 'post_aux_after_ffn', 'post_aux_graph',
                  'post_aux_after_ffn_graph')
AFTER_FFN_MODES = ('post_aux_after_ffn', 'post_aux_after_ffn_graph')


def protocol_frontend(mode='post_aux_deferred'):
    producer = single.load_research('sparse_kv_producer')
    frontend = producer.PostAuxKVzapFrontend.__new__(producer.PostAuxKVzapFrontend)
    operations = []
    frontend.owner = SimpleNamespace(
        wait_event=lambda event: operations.append(('wait', event)),
        synchronize=lambda: operations.append(('owner_sync', None)))
    frontend.score_stream = SimpleNamespace(synchronize=lambda: operations.append(('aux_sync', None)))
    frontend.score_ready = object()
    frontend.producer = SimpleNamespace(owner_check=lambda: None, current_call=1, post_call=0)
    frontend.consumer = SimpleNamespace(capacity=3, phase='ready', published_call=0)
    frontend.pair = SimpleNamespace(call=0)
    frontend.mode = mode
    frontend.closed = frontend.drained = False
    frontend.pending_call = frontend.prepared_call = None
    frontend.last_consumer_call = frontend.joined_call = frontend.post_call = 0
    frontend.score_launches = frontend.score_joins = 0
    frontend.post_joins = frontend.consumer_joins = frontend.terminal_joins = 0
    frontend._observations = {}
    return frontend, operations


@pytest.mark.parametrize('mode', ['post_aux_join', *DEFERRED_MODES])
def test_first_consumer_needs_no_predecessor_and_cannot_be_repeated(mode):
    frontend, operations = protocol_frontend(mode)
    frontend.before_consumer(1)
    assert frontend.last_consumer_call == 1
    assert not operations
    with pytest.raises(ValueError, match='next consumer'):
        frontend.before_consumer(1)
    assert not operations


@pytest.mark.parametrize('mode', ['post_aux_join', *DEFERRED_MODES])
def test_consumer_waits_its_own_predecessor_generation(mode):
    frontend, operations = protocol_frontend(mode)
    frontend.before_consumer(1)
    frontend.producer.current_call = 2
    frontend.producer.post_call = frontend.post_call = frontend.pair.call = 1
    frontend.consumer.published_call = 1
    if mode != 'post_aux_join':
        frontend.pending_call = 1
    else:
        frontend.joined_call = frontend.score_joins = frontend.post_joins = 1
    frontend.before_consumer(2)
    assert frontend.last_consumer_call == 2
    assert frontend.joined_call == frontend.score_joins == 1
    assert frontend.pending_call is None
    assert operations == ([('wait', frontend.score_ready)] if mode != 'post_aux_join' else [])
    assert frontend.consumer_joins == (1 if mode != 'post_aux_join' else 0)
    assert frontend.terminal_joins == 0


@pytest.mark.parametrize('defect', ['missing_ready', 'wrong_ready', 'wrong_publication',
                                  'unpublished_qkv', 'closed', 'drained'])
def test_consumer_rejects_missing_or_mismatched_generation(defect):
    frontend, operations = protocol_frontend()
    frontend.last_consumer_call = 1
    frontend.producer.current_call = 2
    frontend.producer.post_call = frontend.post_call = frontend.pair.call = 1
    frontend.consumer.published_call = frontend.pending_call = 1
    if defect == 'missing_ready':
        frontend.pending_call = None
    elif defect == 'wrong_ready':
        frontend.pending_call = 2
    elif defect == 'wrong_publication':
        frontend.consumer.published_call = 0
    elif defect == 'unpublished_qkv':
        frontend.producer.current_call = 1
    else:
        setattr(frontend, defect, True)
    with pytest.raises(ValueError):
        frontend.before_consumer(2)
    assert not operations
    assert frontend.last_consumer_call == 1 and frontend.score_joins == 0


@pytest.mark.parametrize('defect', ['missing_consumer', 'unconsumed_result'])
def test_post_cannot_overwrite_input_before_the_current_consumer(defect):
    frontend, operations = protocol_frontend()
    frontend.pair.call = 1
    frontend._check_decode = lambda module, hidden: None  # Focus on the cross-stream generation guard.
    if defect == 'unconsumed_result':
        frontend.last_consumer_call = 1
        frontend.pending_call = 1
    with pytest.raises(ValueError, match='unconsumed generation'):
        frontend.forward_hook(object(), (), {'hidden_states': object()}, object())
    assert not operations


@pytest.mark.parametrize('mode', DEFERRED_MODES)
def test_tail_drain_joins_last_post_without_an_extra_consumer(mode):
    frontend, operations = protocol_frontend(mode)
    frontend.pending_call = frontend.post_call = frontend.last_consumer_call = 1
    frontend.drain()
    assert operations == [('wait', frontend.score_ready), ('aux_sync', None)]
    assert frontend.drained and frontend.pending_call is None
    assert frontend.joined_call == frontend.score_joins == frontend.terminal_joins == 1
    assert frontend.consumer_joins == frontend.post_joins == 0
    assert frontend.last_consumer_call == 1  # No fabricated U(2).
    frontend.drain()
    assert operations == [('wait', frontend.score_ready), ('aux_sync', None)]
    frontend.close()
    frontend.close()
    assert operations[-1] == ('owner_sync', None)
    assert len(operations) == 3


def test_incomplete_submission_cannot_be_reported_as_a_successful_tail_drain():
    frontend, operations = protocol_frontend()
    frontend.pending_call = frontend.last_consumer_call = 1
    with pytest.raises(ValueError, match='partially submitted'):
        frontend.drain()
    assert not operations and not frontend.drained
    frontend.close()  # Exception cleanup drains storage without inventing a successful join.
    assert operations == [('aux_sync', None), ('owner_sync', None)]
    assert frontend.closed and frontend.pending_call is None
    assert frontend.score_joins == frontend.terminal_joins == 0
    assert not frontend.drained
    with pytest.raises(ValueError, match='successful request drain'):
        frontend.finish_diagnostics()


def test_immediate_join_still_requires_auxiliary_finish_drain():
    frontend, operations = protocol_frontend('post_aux_join')
    frontend.post_call = frontend.last_consumer_call = frontend.joined_call = 1
    frontend.score_joins = frontend.post_joins = 1
    frontend.drain()
    assert operations == [('aux_sync', None)]
    assert frontend.terminal_joins == frontend.consumer_joins == 0


def staged_frontend(monkeypatch, mode):
    """Fake CUDA only; execute the real prepare/block-submit state machine."""
    import torch
    frontend, operations = protocol_frontend(mode)
    frontend.after_ffn = True
    frontend.graph_mlp = mode.endswith('_graph')
    frontend.validate = False
    frontend.module = object()
    frontend.pair.call, frontend.pair.initial_tokens = 1, 192
    frontend.producer.current_call = frontend.last_consumer_call = 1
    frontend.consumer.phase = 'await_post'
    frontend._check_decode = lambda *_: operations.append(('check', None))
    frontend.post_prepare_calls = frontend.decoder_submit_calls = frontend.deferred_submit_calls = 0
    frontend.hidden_input_copies = frontend.decode_posts = 0
    frontend.frontend_graph_replays = 0
    frontend.cursor = 0
    frontend.window, frontend.mature_score, frontend.drop = object(), object(), object()

    class Input:
        value = None

        def copy_(self, other):
            self.value = other.value
            operations.append(('copy', self.value))

    class Score:
        def transpose(self, *args):
            return self

    frontend.hidden_input = Input()
    frontend.input_ready = SimpleNamespace(record=lambda stream: operations.append(('fork', stream)))
    frontend.score_ready = SimpleNamespace(record=lambda stream: operations.append(('ready', stream)))
    frontend.score_stream.wait_event = lambda event: operations.append(('wait_input', event))
    frontend.predictor = lambda value: operations.append(('predict', value.value)) or Score()
    frontend.update_window = lambda *args: operations.append(('mature', None))
    frontend.graph_scores = Score()
    frontend.predictor_graph = (SimpleNamespace(replay=lambda: operations.append(
        ('graph_predict', frontend.hidden_input.value))) if frontend.graph_mlp else None)
    monkeypatch.setattr(torch.cuda, 'stream', lambda stream: nullcontext())
    return frontend, operations


@pytest.mark.parametrize('mode', AFTER_FFN_MODES)
def test_after_ffn_post_saves_input_and_only_decoder_hook_publishes(monkeypatch, mode):
    frontend, operations = staged_frontend(monkeypatch, mode)
    hidden, output = SimpleNamespace(value='original'), object()
    block = SimpleNamespace(self_attn=frontend.module)
    assert frontend.forward_hook(frontend.module, (), {'hidden_states': hidden}, output) is output
    assert frontend.prepared_call == frontend.pending_call == 1
    assert frontend.post_prepare_calls == frontend.hidden_input_copies == 1
    assert frontend.score_launches == frontend.decode_posts == 0
    assert frontend.producer.post_call == frontend.post_call == 0
    assert frontend.consumer.phase == 'await_post'
    assert not any(row[0] in {'predict', 'graph_predict', 'mature', 'ready'} for row in operations)
    hidden.value = 'caller reused original input'
    operations.append(('ffn_submitted', None))
    assert frontend.after_decoder_hook(block, (), output) is output
    expected = 'graph_predict' if frontend.graph_mlp else 'predict'
    assert (expected, 'original') in operations
    assert next(i for i, row in enumerate(operations) if row[0] == 'ffn_submitted') < next(
        i for i, row in enumerate(operations) if row[0] == expected)
    assert frontend.prepared_call is None and frontend.pending_call == 1
    assert frontend.score_launches == frontend.decode_posts == frontend.decoder_submit_calls == 1
    assert frontend.deferred_submit_calls == 1
    assert frontend.frontend_graph_replays == int(frontend.graph_mlp)
    assert frontend.post_call == frontend.producer.post_call == frontend.consumer.published_call == 1
    with pytest.raises(ValueError, match='prepared generation'):
        frontend.after_decoder_hook(block, (), output)
    frontend.drain()
    assert frontend.terminal_joins == frontend.score_joins == 1


@pytest.mark.parametrize('mode', AFTER_FFN_MODES)
def test_unsubmitted_decoder_generation_cannot_be_consumed_or_finished(monkeypatch, mode):
    frontend, operations = staged_frontend(monkeypatch, mode)
    frontend.forward_hook(frontend.module, (), {'hidden_states': SimpleNamespace(value='original')}, object())
    with pytest.raises(ValueError, match='own live decoder'):
        frontend.after_decoder_hook(SimpleNamespace(self_attn=object()), (), object())
    with pytest.raises(ValueError):
        frontend.before_consumer(2)
    with pytest.raises(ValueError, match='partially submitted'):
        frontend.drain()
    assert frontend.score_launches == frontend.score_joins == 0
    frontend.close()
    assert frontend.closed and frontend.pending_call is frontend.prepared_call is None
    assert frontend.score_joins == 0


@pytest.mark.parametrize('mode', AFTER_FFN_MODES)
def test_decoder_hook_skips_prefill_and_rejects_decode_without_prepare(monkeypatch, mode):
    frontend, operations = staged_frontend(monkeypatch, mode)
    block, output = SimpleNamespace(self_attn=frontend.module), object()
    frontend.pair.call = 0
    assert frontend.after_decoder_hook(block, (), output) is output
    assert not operations
    frontend.pair.call = 1
    with pytest.raises(ValueError, match='prepared generation'):
        frontend.after_decoder_hook(block, (), output)
    assert not operations


@pytest.mark.parametrize('mode,validate_frontend', [
    ('post_aux_after_ffn', False), ('post_aux_graph', False),
    ('post_aux_after_ffn_graph', False), ('post_aux_after_ffn_graph', True),
    ('post_graph', False), ('post_graph', True),
])
def test_gpu_late_or_graph_mlp_preserves_input_window_and_reader(monkeypatch, mode, validate_frontend):
    """Real small MLP/Graph/ring; compare witnesses after a single final drain.

    The actual C update kernels run, with the established data-sensitive test
    reader. This is neither Qwen accuracy nor a GPU performance measurement.
    """
    import copy
    import importlib.util
    import sys
    import torch
    if not torch.cuda.is_available() or importlib.util.find_spec('triton') is None:
        pytest.skip('requires existing CUDA and Triton; no fallback or install')
    from tests.test_sparse_kv_live import current_reader, produce_current
    from kvpress.presses.kvzap_press import KVzapConfig, KVzapModel

    DMSPress, KVzapPress = single.native_modules()
    monkeypatch.setitem(sys.modules, 'flash_attn', SimpleNamespace(flash_attn_with_kvcache=current_reader))
    producer = single.load_research('sparse_kv_producer')
    torch.manual_seed(197)
    scorer = KVzapPress()
    scorer.kvzap_model = KVzapModel(KVzapConfig(input_dim=16, hidden_dim=32, output_dim=8, n_modules=1))
    with torch.no_grad():
        scorer.kvzap_model.layers[0][-1].bias.fill_(-4)
        scorer.kvzap_model.layers[0][-1].weight[0].zero_()  # exact threshold stays KEEP
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        serial_graph = mode == 'post_graph'
        steps, initial = 258, 192
        owner, auxiliary = torch.cuda.current_stream(), torch.cuda.Stream()
        rng = torch.Generator(device='cuda').manual_seed(201)
        raw = tuple(torch.randn(1, 8, initial, 128, generator=rng, device='cuda',
                                dtype=torch.bfloat16) / 16 for _ in range(2))
        hidden = torch.randn(1, initial, 16, generator=rng, device='cuda', dtype=torch.bfloat16)
        query = torch.zeros(1, 32, initial, 128, device='cuda', dtype=torch.bfloat16)
        ffn_marker = torch.zeros(1, device='cuda')
        backing = [raw]
        monkeypatch.setattr(sys.modules['kvpress.presses.dms_press'], 'extract_keys_and_values',
                            lambda *_: backing[0])
        arms = []
        for candidate in (False, True):
            pair = single.SingleSparse(0, initial, steps, False, None)
            pair.producer = producer.FixedProducerSlots(device='cuda:0', initial_tokens=initial, capacity=steps)
            press = DMSPress(press=copy.deepcopy(scorer), threshold=-4., decoding=True,
                             native_mask_disabled_layers={0})
            module = SimpleNamespace(layer_idx=0, masked_key_indices=None)
            frontend = (producer.FixedGraphKVzapFrontend(pair, press, device='cuda:0', dtype=torch.bfloat16,
                        validate=validate_frontend) if candidate and serial_graph else producer.PostAuxKVzapFrontend(pair, press, device='cuda:0', dtype=torch.bfloat16,
                        mode=mode, score_stream=auxiliary, validate=validate_frontend) if candidate else
                        producer.SameStreamKVzapFrontend(pair, press, device='cuda:0',
                                                       dtype=torch.bfloat16, validate=validate_frontend))
            press.selection_frontends[0] = frontend
            press.device_callback = lambda pair=pair, **event: pair.post(event)
            pair.before_attention(query, *raw, 128**-.5)
            hook = frontend.forward_hook if candidate else press.forward_hook
            hook(module, (), dict(hidden_states=hidden, past_key_values=None), ())
            if candidate and getattr(frontend, 'after_ffn', False):
                frontend.after_decoder_hook(SimpleNamespace(self_attn=module), (), ())
            pair.current_only = True
            arms.append((pair, frontend, module, hook))
        witnesses = [[], []]
        for call in range(1, steps + 1):
            q, k, v, _ = produce_current(call)
            hidden = torch.randn(1, 1, 16, generator=rng, device='cuda', dtype=torch.bfloat16)
            for index, (pair, frontend, module, hook) in enumerate(arms):
                with monkeypatch.context() as guard:
                    if not validate_frontend:
                        for name in ('cpu', 'item', 'tolist', 'nonzero'):
                            original = getattr(torch.Tensor, name)
                            def no_readback(tensor, *args, _original=original, **kwargs):
                                if tensor.is_cuda:
                                    raise AssertionError('ordinary candidate read back device data')
                                return _original(tensor, *args, **kwargs)
                            guard.setattr(torch.Tensor, name, no_readback)
                        if call > 1:
                            guard.setattr(torch.cuda.Stream, 'synchronize', lambda *args: pytest.fail(
                                'ordinary Decode performed a Host stream synchronization'))
                    p = pair.producer
                    p.begin_current(call)
                    for slot, source in zip(p.qkv, (q, k, v)):
                        slot.copy_(source)
                    p.publish_current(call)
                    if index and not serial_graph:
                        frontend.before_consumer(call)
                    output = pair.before_attention(q, k, v, 128**-.5).clone()
                    backing[0] = p.qkv[1:]
                    hook(module, (), dict(hidden_states=hidden, past_key_values=None), ())
                    if index:
                        hidden.fill_(float('nan'))
                        ffn_marker.add_(1)  # Stand-in model work is queued before decoder hook.
                        if getattr(frontend, 'after_ffn', False):
                            assert frontend.prepared_call == call
                            assert frontend.score_launches == call - 1
                            frontend.after_decoder_hook(SimpleNamespace(self_attn=module), (), ())
                    with torch.cuda.stream(auxiliary if index and not serial_graph else owner):
                        state = tuple(t.clone() for t in (frontend.window, frontend.mature_score, p.drop))
                    witnesses[index].append((output, state))
        frontend = arms[1][1]
        if not serial_graph:
            assert frontend.prepared_call is None and frontend.pending_call == steps
            frontend.drain()
        owner.synchronize()
        for expected, actual in zip(*witnesses):
            assert torch.equal(expected[0], actual[0])
            assert all(torch.equal(a, b) for a, b in zip(expected[1], actual[1]))
        report = frontend.report()
        assert report['cursor'] == steps % 128
        if serial_graph:
            assert report['hidden_input_copies'] == report['frontend_graph_replays'] == steps
            assert report['frontend_graph_builds'] == 1 and report['frontend_graph_warmups'] == 3
            assert report['runtime_same_stream']
            assert report['functional_event_records'] == report['functional_stream_waits'] == 0
            assert not hasattr(frontend, 'score_stream')
        else:
            assert report['post_prepare_calls'] == report['hidden_input_copies'] == steps
            assert report['score_launches'] == report['score_joins'] == steps
            assert report['decoder_submit_calls'] == report['deferred_submit_calls'] == (
                steps if frontend.after_ffn else 0)
            assert report['frontend_graph_replays'] == (steps if frontend.graph_mlp else 0)
            assert report['frontend_graph_builds'] == int(frontend.graph_mlp)
            assert report['frontend_graph_warmups'] == (3 if frontend.graph_mlp else 0)
            assert (frontend.predictor_graph is not None) == frontend.graph_mlp
            assert report['prepared_call'] is None and report['pending_score'] is False
            assert report['consumer_joins'] == steps - 1 and report['terminal_joins'] == 1
        if validate_frontend:
            assert report['score_exact_checks'] == report['window_exact_checks'] == steps + 1
        for pair, _, _, _ in arms:
            pair.finish()
        expected_state, actual_state = (pair.contexts['sparse'].state for pair, *_ in arms)
        assert all(torch.equal(a, b) for a, b in zip(expected_state.positions, actual_state.positions))
        assert all(torch.equal(a, b) for a, b in zip(expected_state.materialize(), actual_state.materialize()))
        # Exercise failure-state capture against actual GPU C state, without a
        # frozen selection mask or fabricated failure. Reader output is only a
        # copy sentinel here; this small test has no language-model logits.
        snapshot = single.capture_failure_terminal(path='sparse', layers=[0],
            pairs={0: arms[1][0]}, frontends={0: frontend}, output=None,
            final_logits=witnesses[1][-1][0])
        row = snapshot['0']
        positions = actual_state.positions
        selected = torch.zeros((actual_state.heads, actual_state.total_tokens), dtype=torch.bool)
        for head, pos in enumerate(positions):
            selected[head, pos] = True
        canonical, lengths, _ = single.inspect_reuse_state(actual_state, selected)
        assert all(torch.equal(a, b) for a, b in zip(row['physical_positions'], positions))
        assert torch.equal(row['lengths'], torch.tensor(lengths))
        assert torch.equal(row['selected'], selected)
        assert torch.equal(row['keys'], canonical[0].cpu())
        assert torch.equal(row['values'], canonical[1].cpu())
        assert torch.equal(row['score_ring'], frontend.window.cpu())
        assert torch.equal(row['mature_score'], frontend.mature_score.cpu())
        assert torch.equal(row['pending_drop'], frontend.drop.cpu())
        assert torch.equal(snapshot['logits'], witnesses[1][-1][0].cpu())
        assert all(t.device.type == 'cpu' for t in row['physical_positions'])
        assert all(t.device.type == 'cpu' for t in row.values() if isinstance(t, torch.Tensor))
        if not serial_graph:
            frontend.close()
        for pair, _, _, _ in arms:
            pair.producer.close()
