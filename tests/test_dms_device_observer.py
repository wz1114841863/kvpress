"""Checks that live DMS observation preserves actual selection and lifetime.

Synthetic scorer inputs exercise the original DMS hook; a bounded GPU test
compares the fused score ring to the original operations. No model or timing.
"""

from types import SimpleNamespace
import copy
import importlib.util

import pytest
import torch

from kvpress import DMSPress
from kvpress.presses.scorer_press import ScorerPress
from kvpress.presses.kvzap_press import KVzapConfig, KVzapModel, KVzapPress
from tools.run_kvzap_software_loop import load_research


class FixedScorer(ScorerPress):
    def score(self, module, hidden_states, keys, values, attentions, kwargs):
        return self.current


def exercise(monkeypatch, *, observed, initial=192, steps=130, decoding=True, transform=None):
    tokens = initial + steps
    positions = torch.arange(tokens)
    scores = ((positions[None, :] + torch.arange(8)[:, None]) % 3 - 1).float().unsqueeze(0)
    scores[:, 0] = 0  # strict-threshold ties are KEEP
    scores[:, 1] = -1  # consistently DROP after protection ends
    source = torch.zeros(1, 8, tokens, 4)
    extent = {"tokens": initial}
    monkeypatch.setattr("kvpress.presses.dms_press.extract_keys_and_values",
                        lambda cache, layer: (source[:, :, :extent["tokens"]], source[:, :, :extent["tokens"]]))
    scorer = FixedScorer()
    events, stages, states = [], [], []
    press = DMSPress(press=scorer, threshold=0, sliding_window_size=128, decoding=decoding,
                     drop_mask_transform=transform,
                     device_callback=(lambda **event: events.append(event)) if observed else None,
                     stage_callback=(lambda *event: stages.append(event)) if observed else None)
    module = SimpleNamespace(layer_idx=0, masked_key_indices=None)
    output = (torch.tensor([13.]),)
    for call in range(steps + 1):
        start = 0 if call == 0 else initial + call - 1
        end = initial + call
        extent["tokens"] = end
        scorer.current = scores[:, :, start:end]
        returned = press.forward_hook(module, [], {
            "hidden_states": torch.zeros(1, end - start, 4), "past_key_values": object(),
            "cache_position": torch.arange(start, end),
        }, output)
        assert returned is output
        mask = torch.ones(8, end, dtype=torch.bool)
        if module.masked_key_indices is not None:
            _, heads, indices = module.masked_key_indices
            mask[heads, indices] = False
        states.append((mask, press.scores_buffer[0].clone(), dict(press.compression_ratios)))
    return scores, events, stages, states


def test_device_observation_preserves_w128_selection_and_native_readbacks(monkeypatch):
    original_item = torch.Tensor.item
    calls = []

    def item(tensor, *args, **kwargs):
        calls.append(tensor.shape)
        return original_item(tensor, *args, **kwargs)

    with monkeypatch.context() as count:
        count.setattr(torch.Tensor, "item", item)
        _, _, _, baseline = exercise(monkeypatch, observed=False)
        baseline_readbacks = len(calls)
        calls.clear()
        scores, events, stages, actual = exercise(monkeypatch, observed=True)
        # The original is_prefilling scalar read remains. Publication adds none.
        assert len(calls) == baseline_readbacks == 131
    assert len(events) == 131
    for call, (old, new, event) in enumerate(zip(baseline, actual, events)):
        assert torch.equal(old[0], new[0]) and torch.equal(old[1], new[1]) and old[2] == new[2]
        end = 192 + call
        expected = torch.ones(8, end, dtype=torch.bool)
        expected[:, :end - 128] = scores[0, :, :end - 128] >= 0
        assert torch.equal(new[0], expected)
        start = 0 if call == 0 else end - 129
        assert event["matured_start"] == start and event["cache_len"] == end
        assert event["q_len"] == (192 if call == 0 else 1)
        assert event["score_buffer_length"] == 128
        assert type(event["cache_len"]) is int and type(event["matured_start"]) is int
        assert torch.equal(event["matured_drop_mask"], scores[:, :, start:end - 128] < 0)
    expected_stages = [(0, stage, phase) for stage in
                       ("setup", "predictor", "maturity", "native_mask_maintenance", "native_ratio")
                       for phase in ("begin", "end")]
    assert stages == expected_stages * 131
    # The first Decode-born record reaches the actual native post129 boundary.
    assert events[129]["matured_start"] == 192


def test_device_callback_short_prefill_and_disabled_decode(monkeypatch):
    _, events, stages, states = exercise(monkeypatch, observed=True, initial=64, steps=2, decoding=False)
    assert len(events) == 1 and events[0]["matured_drop_mask"] is None
    assert events[0]["matured_start"] is None and events[0]["score_buffer_length"] == 64
    assert stages[-4:] == [(0, "setup", "begin"), (0, "setup", "end")] * 2
    assert all(bool(state[0].all()) for state in states)


def test_device_callback_publishes_transformed_final_mask_and_same_tensor_as_trace(monkeypatch):
    source = torch.zeros(1, 8, 192, 4)
    monkeypatch.setattr("kvpress.presses.dms_press.extract_keys_and_values", lambda cache, layer: (source, source))
    scorer = FixedScorer()
    scorer.current = torch.full((1, 8, 192), -1.)
    final = torch.zeros(1, 8, 64, dtype=torch.bool)
    final[0, 3, 0] = True
    events, traced = [], []
    press = DMSPress(press=scorer, threshold=0, sliding_window_size=128, decoding=True,
                     drop_mask_transform=lambda scores, threshold, start: final,
                     device_callback=lambda **event: events.append(event),
                     trace_callback=lambda **event: traced.append(event))
    module = SimpleNamespace(layer_idx=0, masked_key_indices=None)
    press.forward_hook(module, [], {"hidden_states": torch.zeros(1, 192, 4),
                                  "past_key_values": object(), "cache_position": torch.arange(192)}, ())
    assert events[0]["matured_drop_mask"] is final
    assert traced[0]["matured_drop_mask"] is final
    assert module.masked_key_indices[1].tolist() == [3]
    assert module.masked_key_indices[2].tolist() == [0]


def test_callback_failure_is_not_hidden(monkeypatch):
    def fail(*args):
        raise RuntimeError("observer failed")

    scorer = FixedScorer()
    press = DMSPress(press=scorer, stage_callback=fail)
    with pytest.raises(RuntimeError, match="observer failed"):
        press.forward_hook(SimpleNamespace(layer_idx=0), [], {}, ())


def test_fixed_decode_drop_out_preserves_threshold_and_prefill(monkeypatch):
    source = torch.zeros(1, 8, 194, 4)
    extent = [192]
    monkeypatch.setattr("kvpress.presses.dms_press.extract_keys_and_values",
                        lambda cache, layer: (source[:, :, :extent[0]], source[:, :, :extent[0]]))
    scorer = FixedScorer()
    slot = torch.zeros(1, 8, 1, dtype=torch.bool)
    values = torch.tensor([-1., 0., 1., float('nan'), -float('inf'), float('inf'), -2., 2.])
    score = values[None, :, None].expand(1, 8, 194).clone()
    snapshots = []
    press = DMSPress(press=scorer, threshold=0., decoding=True,
                     decode_drop_output=lambda layer, scores: slot,
                     device_callback=lambda **e: snapshots.append((e["matured_drop_mask"].clone(),
                                                                  e["matured_drop_mask"] is slot)))
    module = SimpleNamespace(layer_idx=0, masked_key_indices=None)
    for call in range(3):
        start = 0 if call == 0 else 191 + call
        extent[0] = 192 + call
        scorer.current = score[:, :, start:extent[0]]
        press.forward_hook(module, [], {"hidden_states": torch.zeros(1, extent[0]-start, 4),
            "past_key_values": object(), "cache_position": torch.arange(start, extent[0])}, ())
    assert snapshots[0][1] is False and all(x[1] for x in snapshots[1:])
    for value, _ in snapshots[1:]:
        assert torch.equal(value[0, :, 0], values < 0)
    press.drop_mask_transform = lambda *args: slot
    with pytest.raises(ValueError, match="without transform"):
        press.forward_hook(module, [], {"hidden_states": torch.zeros(1, 1, 4), "past_key_values": object(),
                                       "cache_position": torch.tensor([194])}, ())


@pytest.mark.parametrize("device,dtype", [("cpu", torch.float32), pytest.param(
    "cuda:0", torch.bfloat16, marks=pytest.mark.skipif(not torch.cuda.is_available(), reason="CUDA unavailable"))])
@pytest.mark.parametrize("native_mask,current_only", [(True, False), (False, False), (False, True)])
def test_prepared_frontend_preserves_scores_mask_and_two_ring_wraps(monkeypatch, device, dtype, native_mask, current_only):
    producer = load_research("sparse_kv_producer")
    torch.manual_seed(42)
    scorer = KVzapPress()
    scorer.kvzap_model = KVzapModel(KVzapConfig(input_dim=16, hidden_dim=32, output_dim=8, n_modules=1))
    with torch.no_grad():
        scorer.kvzap_model.layers[0][-1].weight[:2].zero_()
        scorer.kvzap_model.layers[0][-1].bias[0] = 0  # threshold equality is KEEP
        scorer.kvzap_model.layers[0][-1].bias[1] = -1
    initial, steps, extent = 192, 258, [192]
    backing = torch.zeros(1, 8, initial + steps, 4, device=device, dtype=dtype)
    monkeypatch.setattr("kvpress.presses.dms_press.extract_keys_and_values",
                        lambda *_: (backing[:, :, :extent[0]], backing[:, :, :extent[0]]))
    snapshots, stages = [[], []], [[], []]
    def witness(index, **e):
        snapshots[index].append({k: e[k].clone() if isinstance(e[k], torch.Tensor) else e[k]
                                 for k in ("scores", "matured_scores", "matured_drop_mask", "matured_start")})
    presses = [DMSPress(press=x, threshold=0., decoding=True,
        trace_callback=lambda index=i, **e: witness(index, **e),
        stage_callback=lambda *e, index=i: stages[index].append(e))
        for i,x in enumerate((scorer, copy.deepcopy(scorer)))]
    modules = [SimpleNamespace(layer_idx=0, masked_key_indices=None) for _ in range(2)]
    drop = torch.empty((1, 8, 1), device=device, dtype=torch.bool)
    pair = SimpleNamespace(layer=0, initial_tokens=initial, call=0,
                           current_only=current_only,
                           producer=SimpleNamespace(drop_output=lambda _: drop))
    published = []
    presses[1].device_callback = lambda **event: published.append(event)
    frontend = producer.SameStreamKVzapFrontend(pair, presses[1], device=device, dtype=dtype)
    presses[1].selection_frontends[0] = frontend
    if not native_mask:
        presses[1].native_mask_disabled_layers = {0}
    address = frontend.window.data_ptr()
    score_calls = []
    handle = frontend.predictor.register_forward_hook(lambda *args: score_calls.append(pair.call))
    original_cat = torch.cat
    def no_score_cat(tensors, *args, **kwargs):
        if tensors[0].dtype.is_floating_point:
            raise AssertionError("candidate must not concatenate score tensors")
        return original_cat(tensors, *args, **kwargs)  # native mask index cats remain
    def forbidden(*args, **kwargs):
        raise AssertionError("candidate repeated native preparation/Prefill scalar lookup")
    with torch.inference_mode():
        for call in range(steps + 1):
            pair.call, extent[0] = call, initial + call
            start = 0 if call == 0 else extent[0] - 1
            hidden = torch.randn(1, extent[0] - start, 16, device=device, dtype=dtype)
            kwargs = dict(hidden_states=hidden, past_key_values=object(),
                          cache_position=torch.arange(start, extent[0], device=device))
            presses[0].forward_hook(modules[0], [], kwargs, ())
            with monkeypatch.context() as guard:
                if current_only and call:
                    guard.setattr("kvpress.presses.dms_press.extract_keys_and_values",
                                  lambda *_: (backing[:, :, extent[0]-1:extent[0]],)*2)
                guard.setattr(frontend.predictor, "to", forbidden)
                guard.setattr(frontend.predictor, "eval", forbidden)
                guard.setattr(presses[1].press, "score", forbidden)
                guard.setattr("kvpress.presses.dms_press.is_prefilling", forbidden)
                guard.setattr(torch.Tensor, "item", forbidden)
                guard.setattr(torch, "cat", no_score_cat)
                if not native_mask:
                    guard.setattr(torch, "where", forbidden)
                presses[1].forward_hook(modules[1], [], kwargs, ())
            assert published[-1]['cache_len'] == initial + call
            assert published[-1]['matured_start'] == (0 if call == 0 else initial + call - 129)
            for key in snapshots[0][-1]:
                a,b = snapshots[0][-1][key], snapshots[1][-1][key]
                assert torch.equal(a,b) if isinstance(a,torch.Tensor) else a==b
            if native_mask:
                assert all(torch.equal(a,b) for a,b in zip(modules[0].masked_key_indices, modules[1].masked_key_indices))
                assert presses[0].compression_ratios == presses[1].compression_ratios
            else:
                assert modules[1].masked_key_indices is None and not presses[1].compression_ratios
            logical = torch.cat((frontend.window[..., frontend.cursor:], frontend.window[..., :frontend.cursor]), -1)
            assert torch.equal(logical, presses[0].scores_buffer[0])
            assert frontend.window.data_ptr() == address
            if call:
                assert snapshots[1][-1]["matured_start"] == initial + call - 129
    handle.remove()
    assert score_calls == list(range(steps + 1))
    expected_stages = (stages[0] if native_mask else
                       [x for x in stages[0] if x[1] not in ("native_mask_maintenance", "native_ratio")])
    assert expected_stages == stages[1]
    assert snapshots[1][129]["matured_start"] == initial
    assert frontend.cursor == 2 and frontend.post_call == steps
    assert frontend.oracle_window is None
    assert bool((~snapshots[1][-1]["matured_drop_mask"][:, 0]).all())
    assert bool(snapshots[1][-1]["matured_drop_mask"][:, 1].all())
    pair.call += 2
    with pytest.raises(ValueError, match="next contiguous"):
        frontend.begin(hidden)
    if device.startswith("cuda"):
        pair.call = steps + 1
        with torch.cuda.stream(torch.cuda.Stream()), pytest.raises(ValueError, match="owner stream"):
            frontend.begin(hidden)


def test_prepared_score_ring_preserves_nonfinite_threshold_rules():
    producer = load_research("sparse_kv_producer")
    scorer = KVzapPress()
    scorer.kvzap_model = KVzapModel(KVzapConfig(input_dim=4, hidden_dim=8, output_dim=8, n_modules=1))
    press = DMSPress(press=scorer, threshold=0., decoding=True)
    drop = torch.empty(1,8,1,dtype=torch.bool)
    pair = SimpleNamespace(layer=0, initial_tokens=192, call=0,
                           producer=SimpleNamespace(drop_output=lambda _:drop))
    frontend = producer.SameStreamKVzapFrontend(pair,press,device="cpu",dtype=torch.float32)
    values = torch.tensor([-1.,0.,1.,float('nan'),-float('inf'),float('inf'),-2.,2.])[None,:,None]
    fifo = values.expand(1,8,192).clone()
    for call in range(260):
        pair.call = call
        scores = fifo if call==0 else values.roll(call,dims=1)
        if call: fifo = torch.cat((fifo,scores),dim=-1)
        matured,actual,start = frontend.mature(scores)
        torch.testing.assert_close(matured,fifo[...,:-128],rtol=0,atol=0,equal_nan=True)
        assert torch.equal(actual,fifo[...,:-128]<0)
        fifo = fifo[...,-128:].clone()
        assert start == (0 if call==0 else 192+call-129)


@pytest.mark.skipif(
    not torch.cuda.is_available() or importlib.util.find_spec("triton") is None,
    reason="requires existing CUDA and Triton; never installs or falls back")
def test_fused_w128_ring_matches_original_operations_across_wraps():
    kernel = load_research("sparse_kv_producer_triton")
    # The adjacent BF16 values exercise strict threshold semantics, and the
    # nonfinite cases catch an incorrect logical-not-of-greater-equal rewrite.
    values = torch.tensor([-4.03125, -4., -3.984375, float("nan"),
                           -float("inf"), float("inf"), -8., 0.],
                          device="cuda", dtype=torch.bfloat16)
    owner = torch.cuda.Stream()
    owner.wait_stream(torch.cuda.current_stream())
    with torch.cuda.stream(owner), torch.inference_mode():
        window = values[None, :, None].expand(1, 8, 128).clone()
        expected = window.clone()
        mature = torch.empty(1, 8, 1, device="cuda", dtype=torch.bfloat16)
        drop = torch.empty(1, 8, 1, device="cuda", dtype=torch.bool)
        addresses = tuple(x.data_ptr() for x in (window, mature, drop))
        for call in range(258):
            cursor = call % 128
            scores = values.roll(call + 1).reshape(1, 8, 1)
            old = expected[..., cursor:cursor + 1].clone()
            expected_drop = old < -4.
            expected[..., cursor:cursor + 1].copy_(scores)
            kernel.mature(window, scores, mature, drop, cursor)
            # Full-window byte comparison also checks untouched slots and NaN
            # payload preservation. Observations are correctness-only.
            assert torch.equal(window.view(torch.uint8), expected.view(torch.uint8))
            assert torch.equal(mature.view(torch.uint8), old.view(torch.uint8))
            assert torch.equal(drop, expected_drop)
        assert tuple(x.data_ptr() for x in (window, mature, drop)) == addresses
        owner.synchronize()
