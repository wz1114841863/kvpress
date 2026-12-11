"""Phase C capture ordering and on-disk source identity; no model/CUDA runs."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

from tests.test_kvzap_attention_layout_validation import sample
from tools import run_kvzap_attention_layout_capture as capture


def options(context=4096):
    return SimpleNamespace(context_tokens=context, calls=[1, 130, 257], model=Path('/model'),
        predictor=Path('/predictor'), input_jsonl=Path('/input.jsonl'), output=Path('/output'),
        request_id='cached_book__row000000')


@pytest.mark.parametrize('context', [4096, 16384])
def test_request_uses_original_all_layer_validation_with_numeric_ledger(context):
    args = capture.request_args(options(context))
    assert args.context_tokens == context
    assert args.layers == list(range(36))
    assert args.steps == args.capacity == 257
    assert args.path == 'sparse' and args.selection_dispatch == 'fixed'
    assert args.selected_cache == 'backend' and args.output_views == 'original'
    assert args.score_execution == 'post' and args.threshold == -4
    assert args.action == 'validate' and args.numerical_policy == 'record'
    assert args.proof is None and not args.request_trace


@pytest.mark.parametrize('field,value', [('context_tokens', 8192), ('calls', [1, 129, 257]),
                                        ('calls', [1, 130, 130, 257])])
def test_shape_and_sampling_are_frozen(field, value):
    args = options()
    setattr(args, field, value)
    with pytest.raises(ValueError, match='common calls'):
        capture.request_args(args)


def fake_pair(source, state):
    context = SimpleNamespace(call=1, published_call=0, phase='await_post', post_version=1)
    for key, value in source.items():
        if key.startswith('backend/'):
            setattr(context, key.split('/', 1)[1], value)
    context.state = SimpleNamespace(**{key.split('/', 1)[1]: value
        for key, value in source.items() if key.startswith('state/')})
    context.state.keep_cuda = torch.ones(8, dtype=torch.bool)
    context.state.recent_slots_cuda = torch.zeros(8, 128, dtype=torch.int64)
    producer = SimpleNamespace(current_call=1, post_call=0, owner_check=lambda: None,
        qkv=tuple(source['producer/' + key] for key in ('query', 'key', 'value')),
        drop=torch.zeros(1, 8, 1, dtype=torch.bool))
    identity = capture.layouts.validate_layer(source, state, full_capacity=262)
    return SimpleNamespace(call=1, layer=0, initial_tokens=5, validate=True,
        contexts={'sparse': context}, producer=producer,
        raw=(source['raw_history/keys'], source['raw_history/values']),
        visible_selected=identity['selected'], checks=[{'call': 1, 'numerical_warning': True}])


def test_snapshot_preserves_own_storage_and_consumed_post(sample, tmp_path):
    source, state = sample
    pair = fake_pair(source, state)
    recorder = capture.Capture(tmp_path, 5, calls=(1,), layers=(0,))
    recorder.snapshot(pair)
    recorder.check_complete()
    row = recorder.rows[0]
    metadata = json.loads((tmp_path / row['metadata']).read_text())
    saved = torch.load(tmp_path / row['source_inputs'], map_location='cpu', weights_only=True)
    assert metadata['status'] == 'PASS'
    assert metadata['state']['context_phase'] == 'await_post'
    assert metadata['state']['context_post_version'] == 1
    assert metadata['state']['producer_post_call'] == 0
    assert metadata['source_attention_check']['numerical_warning'] is True
    assert metadata['identity']['selected_exact']
    assert metadata['tensor_bytes'] == sum(t.numel() * t.element_size() for t in saved.values())
    before = saved['raw_history/keys'].clone()
    pair.raw[0].zero_()
    assert torch.equal(saved['raw_history/keys'], before)
    assert all(t.device.type == 'cpu' for t in saved.values())
    assert all(v >= 0 for v in metadata['capture_timing'].values())
    with pytest.raises(AssertionError, match='duplicate'):
        recorder.snapshot(pair)


@pytest.mark.parametrize('field,value', [('phase', 'ready'), ('published_call', 1),
                                        ('post_version', 3), ('call', 0)])
def test_capture_rejects_wrong_lifecycle(sample, tmp_path, field, value):
    pair = fake_pair(*sample)
    setattr(pair.contexts['sparse'], field, value)
    recorder = capture.Capture(tmp_path, 5, calls=(1,), layers=(0,))
    with pytest.raises(AssertionError, match='before current post'):
        recorder.snapshot(pair)
    assert not recorder.rows


def test_snapshot_identity_rejection_preserves_source(sample, tmp_path):
    pair = fake_pair(*sample)
    pair.visible_selected[0, 0] = True
    recorder = capture.Capture(tmp_path, 5, calls=(1,), layers=(0,))
    with pytest.raises(AssertionError, match='selection oracle'):
        recorder.snapshot(pair)
    folder = tmp_path / 'snapshots/u001_layer_00'
    assert (folder / 'source_inputs.pt').is_file()
    assert json.loads((folder / 'metadata.json').read_text())['status'] == 'ERROR'
    with pytest.raises(AssertionError, match='incomplete'):
        recorder.check_complete()


def test_interceptor_observes_after_original_and_restores_on_exception(monkeypatch):
    seen = []
    output = object()
    pair = SimpleNamespace(call=0)

    def original(current, *args, **kwargs):
        current.call = 1
        seen.append('original')
        return output

    def snapshot(current):
        assert current.call == 1
        seen.append('snapshot')

    monkeypatch.setattr(capture.single.SingleSparse, 'before_attention', original)
    with pytest.raises(RuntimeError, match='later failure'):
        with capture.install_capture(SimpleNamespace(snapshot=snapshot)):
            assert capture.single.SingleSparse.before_attention(pair) is output
            raise RuntimeError('later failure')
    assert seen == ['original', 'snapshot']
    assert capture.single.SingleSparse.before_attention is original


def test_unselected_call_does_not_access_context(tmp_path):
    recorder = capture.Capture(tmp_path, 4096)
    recorder.snapshot(SimpleNamespace(call=129, layer=0))
    assert not recorder.rows and not list(tmp_path.iterdir())
