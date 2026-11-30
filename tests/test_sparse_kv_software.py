"""Small CPU checks for native KVzap boundaries and reference data ownership.

Fixed scores exercise the real DMS hook.  These are synthetic correctness
cases, not saved model outputs or GPU performance measurements.
"""

from dataclasses import replace
from types import SimpleNamespace

import pytest
import torch

from kvpress import DMSPress
from kvpress.presses.scorer_press import ScorerPress
from kvpress.research.sparse_kv import NativeKVzapAdapter, SoftwareReference, audit_native_lifecycle_events


class FixedScorer(ScorerPress):
    def score(self, module, hidden_states, keys, values, attentions, kwargs):
        return self.fixed_scores


def native_history(monkeypatch, *, append_next=True):
    """Use DMS's masks, including a threshold tie and head-dependent maturity."""
    keys = torch.arange(36, dtype=torch.float32).reshape(1, 2, 6, 3)
    values = keys + 1000
    cache = {"tokens": 4}
    monkeypatch.setattr(
        "kvpress.presses.dms_press.extract_keys_and_values",
        lambda _cache, _layer: (keys[:, :, :cache["tokens"]], values[:, :, :cache["tokens"]]),
    )
    scorer = FixedScorer()
    scorer.fixed_scores = torch.tensor([[[-1., 0., 1., -1.], [1., -1., -1., 1.]]])
    events = []
    press = DMSPress(
        press=scorer, threshold=0.0, sliding_window_size=2,
        decoding=True, trace_callback=lambda **event: events.append(event),
    )
    module = SimpleNamespace(layer_idx=0, masked_key_indices=None)
    adapter = NativeKVzapAdapter("synthetic-native", 0, 2)

    def post_hook(positions):
        press.forward_hook(
            module, [],
            {"hidden_states": torch.zeros(1, len(positions), 3),
             "past_key_values": object(), "cache_position": torch.tensor(positions)},
            (torch.zeros(1),),
        )
        event = events[-1]
        return adapter.observe_post_hook(
            matured_start=event["matured_start"],
            matured_drop_mask=event["matured_drop_mask"],
            score_buffer_length=event["score_buffer_length"],
            masked_indices=module.masked_key_indices,
        )

    initial = adapter.observe_attention(total_tokens=4, new_positions=range(4))
    post = post_hook(list(range(4)))
    current = adapter.observe_attention(
        total_tokens=5, new_positions=[4], masked_indices=module.masked_key_indices,
    )
    cache["tokens"] = 5
    scorer.fixed_scores = torch.ones(1, 2, 1)
    after = post_hook([4])
    next_input = None
    if append_next:
        next_input = adapter.observe_attention(
            total_tokens=6, new_positions=[5], masked_indices=module.masked_key_indices,
        )
    return SimpleNamespace(
        adapter=adapter, initial=initial, post=post, current=current,
        after=after, next_input=next_input, keys=keys, values=values,
        masked_indices=module.masked_key_indices,
    )


def selected_positions(snapshot, head):
    return torch.where(snapshot.selected[head])[0].tolist()


def make_task(history, *, snapshot=None, runtime=None):
    runtime = SoftwareReference() if runtime is None else runtime
    snapshot = history.next_input if snapshot is None else snapshot
    tokens = snapshot.selected.shape[1]
    source = runtime.bind_source(snapshot, history.keys[:, :, :tokens], history.values[:, :, :tokens])
    return runtime, source, runtime.prepare(snapshot, source)


def test_native_post_hook_does_not_delete_the_oldest_hot_record_before_attention(monkeypatch):
    h = native_history(monkeypatch)
    assert h.initial.protected.all()
    assert selected_positions(h.post, 0) == [1, 2, 3]
    assert selected_positions(h.post, 1) == [0, 2, 3]
    # The new query is appended before the post-hook matures position 2.
    assert h.current.protected[0].nonzero().flatten().tolist() == [2, 3, 4]
    assert h.current.protected[1].nonzero().flatten().tolist() == [2, 3, 4]
    assert h.current.selected[:, 2].all()
    assert h.after.selected[:, 2].tolist() == [True, False]
    assert h.after.protected[0].nonzero().flatten().tolist() == [3, 4]
    assert h.next_input.protected[0].nonzero().flatten().tolist() == [3, 4, 5]
    assert h.post.final_keep[0, 1]  # DMS keeps a score equal to the threshold.
    assert h.after.boundary == "cache_commit"
    assert h.next_input.boundary == "attention_input"
    assert h.next_input.supersedes == h.after.version
    assert h.next_input.selection_epoch == h.after.selection_epoch


@pytest.mark.parametrize("bad_mask", [
    ([0, 0], [1, 1], [1, 2]),  # Resurrect head 0's old DROP at position 0.
    ([0, 0, 0, 0], [0, 0, 1, 1], [0, 1, 1, 2]),  # Revoke head 0's final KEEP at 1.
])
def test_adapter_rejects_native_mask_that_revokes_or_resurrects_old_decisions(monkeypatch, bad_mask):
    h = native_history(monkeypatch, append_next=False)
    with pytest.raises(ValueError):
        h.adapter.observe_attention(
            total_tokens=6, new_positions=[5],
            masked_indices=tuple(torch.tensor(x) for x in bad_mask),
        )
    assert h.adapter.current is h.after


def test_packing_keeps_exact_values_and_identity_for_unequal_head_lengths(monkeypatch):
    h = native_history(monkeypatch)
    runtime, source, task = make_task(h)
    completion = runtime.execute(task)
    assert completion.counts == (5, 4)
    assert task.destination.keys.shape == (9, 1, 3)
    assert task.destination.positions == ((1, 2, 3, 4, 5), (0, 3, 4, 5))
    for head, positions in enumerate(task.destination.positions):
        key, value = task.destination.head(head)
        assert torch.equal(key, h.keys[0, head, list(positions)])
        assert torch.equal(value, h.values[0, head, list(positions)])
        assert task.destination.serials[head] == positions
        assert h.next_input.record_ids(head) == tuple(
            ("synthetic-native", 0, head, position) for position in positions
        )
    assert source.keys.data_ptr() != h.keys.data_ptr()
    assert task.destination.keys.data_ptr() != source.keys.data_ptr()


def test_queue_pins_source_and_retired_reader_delays_reclamation(monkeypatch):
    h = native_history(monkeypatch)
    runtime, source, task = make_task(h)
    source.owner = False  # A queued task must pin the view independently of ownership.
    with pytest.raises(ValueError, match="references"):
        runtime.reclaim(source)
    completion = runtime.execute(task)
    with pytest.raises(ValueError, match="consumer-visible"):
        runtime.publish(h.next_input, completion, query_position=5, call_index=h.next_input.call_index)
    runtime.make_visible(completion)
    plan = runtime.publish(h.next_input, completion, query_position=5, call_index=h.next_input.call_index)
    runtime.reclaim(source)
    assert source.reclaimed
    token = runtime.begin_read(plan)
    runtime.retire_current()
    with pytest.raises(ValueError, match="old plan"):
        runtime.begin_read(plan)
    with pytest.raises(ValueError, match="references"):
        runtime.reclaim(plan.backing)
    runtime.end_read(plan, token)
    runtime.reclaim(plan.backing)
    assert plan.backing.reclaimed


def test_completion_mismatch_and_cache_only_snapshot_cannot_publish(monkeypatch):
    h = native_history(monkeypatch)
    runtime, _source, task = make_task(h, snapshot=h.after)
    completion = runtime.execute(task)
    assert completion.task_id == ("synthetic-native", 0, 0)
    with pytest.raises(ValueError, match="completion does not match"):
        runtime.make_visible(replace(completion, task_id=("foreign", 0, 0)))
    with pytest.raises(ValueError, match="completion does not match"):
        runtime.make_visible(replace(completion, snapshot_version=completion.snapshot_version + 1))
    with pytest.raises(ValueError, match="completion does not match"):
        runtime.make_visible(replace(completion, counts=(999, 999)))
    runtime.make_visible(completion)
    with pytest.raises(ValueError, match="complete Attention snapshot"):
        runtime.publish(h.after, completion, query_position=4, call_index=h.after.call_index)
    with pytest.raises(ValueError, match="complete Attention snapshot"):
        runtime.publish(h.next_input, completion, query_position=5, call_index=h.next_input.call_index)
    assert runtime.current_plan is None


def test_task_does_not_relabel_another_requests_or_positions_backing(monkeypatch):
    h = native_history(monkeypatch)
    runtime = SoftwareReference()
    source = runtime.bind_source(h.next_input, h.keys, h.values)
    with pytest.raises(ValueError, match="scopes"):
        runtime.prepare(replace(h.next_input, sequence_instance="different-request"), source)
    with pytest.raises(ValueError, match="original position"):
        runtime.prepare(replace(h.next_input, original_positions=tuple(range(100, 106))), source)
    with pytest.raises(ValueError, match="capacity"):
        runtime.prepare(h.next_input, source, capacity_records=8)
    assert source.task_refs == 0
    assert torch.equal(source.keys, h.keys)


def test_late_completion_cannot_replace_a_newer_published_call(monkeypatch):
    h = native_history(monkeypatch)
    runtime = SoftwareReference()
    _, _old_source, old_task = make_task(h, snapshot=h.current, runtime=runtime)
    old_completion = runtime.execute(old_task)
    runtime.make_visible(old_completion)
    new_source = runtime.bind_source(h.next_input, h.keys, h.values)
    with pytest.raises(ValueError, match="serially"):
        runtime.prepare(h.next_input, new_source)
    runtime.publish(h.current, old_completion, query_position=4, call_index=h.current.call_index)
    new_task = runtime.prepare(h.next_input, new_source)
    new_completion = runtime.execute(new_task)
    runtime.make_visible(new_completion)
    current = runtime.publish(
        h.next_input, new_completion, query_position=5, call_index=h.next_input.call_index,
    )
    with pytest.raises(ValueError):
        runtime.publish(h.current, old_completion, query_position=4, call_index=h.current.call_index)
    # A new task ID cannot make an old snapshot current again either.
    _, _late_source, late_task = make_task(h, snapshot=h.current, runtime=runtime)
    late_completion = runtime.execute(late_task)
    runtime.make_visible(late_completion)
    with pytest.raises(ValueError, match="old snapshot"):
        runtime.publish(h.current, late_completion, query_position=4, call_index=h.current.call_index)
    assert runtime.current_plan is current


def lifecycle_evidence(monkeypatch, *, compact=True, all_keep=False):
    """Capture five synthetic Decode calls from the real DMS post-hook."""
    initial_tokens, steps, heads = 4, 5, 2
    keys = torch.arange(heads * (initial_tokens + steps) * 3, dtype=torch.float32).reshape(1, heads, -1, 3)
    cache = {"tokens": initial_tokens}
    monkeypatch.setattr(
        "kvpress.presses.dms_press.extract_keys_and_values",
        lambda _cache, _layer: (keys[:, :, :cache["tokens"]], keys[:, :, :cache["tokens"]] + 100),
    )
    scorer = FixedScorer()
    events = []
    press = DMSPress(press=scorer, threshold=0.0, sliding_window_size=2,
                     decoding=True, trace_callback=lambda **event: events.append(event))
    module = SimpleNamespace(layer_idx=0, masked_key_indices=None)

    def masked_copy():
        return None if module.masked_key_indices is None else [x.clone() for x in module.masked_key_indices]

    frames = []
    for call in range(steps + 1):
        tokens = initial_tokens + call
        positions = list(range(initial_tokens)) if call == 0 else [tokens - 1]
        cache["tokens"] = tokens
        frame = {"layer": 0, "call_index": call, "new_positions": torch.tensor(positions),
                 "masked_before": masked_copy()}
        if compact:
            frame["total_tokens"] = tokens
            if call == 0:
                frame["keys"] = keys[:, :, :initial_tokens].clone()
        else:
            frame["keys"] = keys[:, :, :tokens].clone()
        if call == 0:
            scorer.fixed_scores = torch.ones(1, heads, initial_tokens)
        elif all_keep or call > 2:
            scorer.fixed_scores = torch.ones(1, heads, 1)
        else:
            scorer.fixed_scores = torch.tensor([[[1.], [-1.]]]) * (1 if call == 1 else -1)
        press.forward_hook(module, [], {"hidden_states": torch.zeros(1, len(positions), 3),
                           "past_key_values": object(), "cache_position": torch.tensor(positions)}, (torch.zeros(1),))
        event = events[-1]
        frame["post_hook"] = {
            "matured_start": event["matured_start"],
            "matured_drop_mask": event["matured_drop_mask"].clone(),
            "score_buffer_length": event["score_buffer_length"], "masked_indices": masked_copy(),
        }
        frames.append(frame)
    return {"profile": NativeKVzapAdapter.profile, "window": 2, "sequence_instance": "synthetic-lifecycle",
            "decode_steps": steps, "frames": frames}


@pytest.mark.parametrize("compact", [True, False])
def test_lifecycle_audit_tracks_keep_and_drop_through_next_attention(monkeypatch, compact):
    evidence = lifecycle_evidence(monkeypatch, compact=compact)
    result = audit_native_lifecycle_events(evidence, 0, target_births=2)
    assert result["chain_status"] == "PASS"
    assert result["expected_target_records"] == result["consumed_records"] == 4
    assert result["global_both_branches"] and result["global_missing_branches"] == []
    by_head_birth = {(row["head"], row["birth"]): row for row in result["records"]}
    assert by_head_birth[0, 1] == {
        "head": 0, "position": 4, "expected_birth": 1, "birth": 1,
        "expected_mature": 3, "mature": 3, "expected_first_consumed": 4, "first_consumed": 4, "keep": True,
    }
    assert by_head_birth[1, 1]["keep"] is False
    assert by_head_birth[0, 2]["keep"] is False and by_head_birth[0, 2]["first_consumed"] == 5
    assert by_head_birth[1, 2]["keep"] is True
    for row in result["per_head"]:
        assert row["keep_decisions"] == row["drop_decisions"] == 1
        assert row["keep_consumed"] == row["drop_consumed"] == 1
        assert row["missing_branches"] == []


@pytest.mark.parametrize("steps,consumed,status", [(2, 0, "INCOMPLETE"), (3, 0, "INCOMPLETE"),
                                                   (4, 2, "INCOMPLETE"), (5, 4, "PASS")])
def test_lifecycle_prefix_requires_consumption_after_maturity(monkeypatch, steps, consumed, status):
    result = audit_native_lifecycle_events(lifecycle_evidence(monkeypatch), 0, steps=steps, target_births=2)
    assert result["consumed_records"] == consumed
    assert result["chain_status"] == status
    if steps == 3:
        assert result["records"][0]["mature"] == 3 and result["records"][0]["first_consumed"] is None


def test_lifecycle_complete_chain_does_not_fabricate_missing_drop_coverage(monkeypatch):
    result = audit_native_lifecycle_events(lifecycle_evidence(monkeypatch, all_keep=True), 0, target_births=2)
    assert result["chain_status"] == "PASS" and result["consumed_records"] == 4
    assert not result["global_both_branches"] and result["global_missing_branches"] == ["DROP"]
    assert all(row["missing_branches"] == ["DROP"] for row in result["per_head"])
    short = audit_native_lifecycle_events(lifecycle_evidence(monkeypatch), 0)
    assert short["chain_status"] == "INCOMPLETE" and short["expected_target_records"] == 256
    assert short["records"][-1]["birth"] is None


@pytest.mark.parametrize("field,value", [("score_buffer_length", 1), ("matured_start", 5)])
def test_lifecycle_audit_rejects_corrupted_post_hook_boundary(monkeypatch, field, value):
    evidence = lifecycle_evidence(monkeypatch)
    evidence["frames"][3]["post_hook"][field] = value
    with pytest.raises(ValueError):
        audit_native_lifecycle_events(evidence, 0, target_births=2)


def test_lifecycle_audit_rejects_corrupted_next_attention_selection(monkeypatch):
    evidence = lifecycle_evidence(monkeypatch)
    masked = evidence["frames"][4]["masked_before"]
    evidence["frames"][4]["masked_before"] = [
        torch.cat((axis, torch.tensor([value]))) for axis, value in zip(masked, (0, 0, 4))
    ]
    with pytest.raises(ValueError, match="preceding post-hook"):
        audit_native_lifecycle_events(evidence, 0, target_births=2)
