"""CPU checks for selecting an unmodified real request and an exact prefix."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch


_spec = importlib.util.spec_from_file_location(
    "kvzap_software_loop", Path(__file__).parents[1] / "tools/run_kvzap_software_loop.py"
)
capture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(capture)


@pytest.fixture
def requests(tmp_path):
    records = [
        {"request_id": "short", "context": "abc", "question": "q"},
        {"request_id": "long", "context": "abcdefgh", "question": "xyz"},
    ]
    path = tmp_path / "input.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    return path, records


def tokenizer(text, return_tensors):
    assert return_tensors == "pt"
    return SimpleNamespace(input_ids=torch.tensor([[ord(char) for char in text]]))


def test_capture_defaults_to_first_record_and_selects_existing_id(requests):
    path, records = requests
    assert capture.select_capture_request(path) == records[0]
    assert capture.select_capture_request(path, "long") == records[1]


def test_capture_rejects_missing_request_id(requests):
    path, _ = requests
    with pytest.raises(ValueError, match="not found"):
        capture.select_capture_request(path, "missing")


def test_prefix_preserves_real_order_and_reports_full_source_length(requests):
    _, records = requests
    ids, total = capture.capture_prefix(tokenizer, records[1], 7)
    assert total == 12  # eight context chars, newline, three question chars
    assert ids.shape == (1, 7)
    assert ids.tolist() == [[ord(char) for char in "abcdefg"]]


def test_prefix_accepts_exact_source_length_including_question(requests):
    _, records = requests
    ids, total = capture.capture_prefix(tokenizer, records[0], 5)
    assert total == 5
    assert ids.tolist() == [[ord(char) for char in "abc\nq"]]


def test_prefix_rejects_silent_shortening(requests):
    _, records = requests
    with pytest.raises(ValueError, match="5 tokens.*requested 6"):
        capture.capture_prefix(tokenizer, records[0], 6)


def test_prefix_rejects_nonpositive_length(requests):
    _, records = requests
    with pytest.raises(ValueError, match="positive"):
        capture.capture_prefix(tokenizer, records[0], 0)


@pytest.fixture
def compact_evidence():
    initial_keys = torch.arange(12, dtype=torch.float32).reshape(1, 2, 3, 2)
    initial_values = initial_keys + 100

    def masked(heads, positions):
        return [torch.zeros(len(heads), dtype=torch.long), torch.tensor(heads), torch.tensor(positions)]

    mask0 = masked([0], [0])
    mask1 = masked([0, 1], [0, 1])
    frames = [
        {"layer": 0, "call_index": 0, "query_position": 2, "total_tokens": 3,
         "new_positions": torch.arange(3), "keys": initial_keys, "values": initial_values,
         "masked_before": None,
         "post_hook": {"masked_indices": mask0, "score_buffer_length": 2}},
        {"layer": 0, "call_index": 1, "query_position": 3, "total_tokens": 4,
         "new_positions": torch.tensor([3]), "new_keys": torch.full((1, 2, 1, 2), 20.),
         "new_values": torch.full((1, 2, 1, 2), 120.), "masked_before": mask0,
         "post_hook": {"masked_indices": mask1, "score_buffer_length": 2}},
        {"layer": 0, "call_index": 2, "query_position": 4, "total_tokens": 5,
         "new_positions": torch.tensor([4]), "new_keys": torch.full((1, 2, 1, 2), 30.),
         "new_values": torch.full((1, 2, 1, 2), 130.), "masked_before": mask1,
         "post_hook": {"masked_indices": mask1, "score_buffer_length": 2}},
    ]
    return {"schema": "kvzap-native-software-loop-delta-input-1", "frames": frames}


def test_compact_frames_roundtrip_creation_values_and_native_boundary(compact_evidence, tmp_path):
    path = tmp_path / "compact.pt"
    torch.save(compact_evidence, path)
    evidence = torch.load(path, weights_only=True)
    frames = list(capture.iter_native_frames(evidence, 0))
    assert [f["keys"].shape[2] for f in frames] == [3, 4, 5]
    assert torch.equal(frames[2]["keys"][:, :, :3], evidence["frames"][0]["keys"])
    assert torch.equal(frames[2]["values"][:, :, 3:4], evidence["frames"][1]["new_values"])
    assert torch.equal(frames[2]["keys"][:, :, 4:], evidence["frames"][2]["new_keys"])
    assert frames[0]["selected"].all()
    assert frames[0]["protected"].sum(1).tolist() == [3, 3]
    assert frames[0]["post_protected"].sum(1).tolist() == [2, 2]
    assert frames[1]["protected"].sum(1).tolist() == [3, 3]
    assert not frames[1]["selected"][0, 0]
    assert frames[1]["selected"][1, 1]  # maturity DROP takes effect only after Attention
    assert not frames[1]["post_selected"][1, 1]
    assert not frames[2]["selected"][1, 1]
    assert "keys" not in evidence["frames"][1]
    assert "selected" not in evidence["frames"][1]


@pytest.mark.parametrize("field,value", [("call_index", 3), ("new_positions", torch.tensor([4]))])
def test_compact_frames_reject_missing_or_out_of_order_append(compact_evidence, field, value):
    compact_evidence["frames"][1][field] = value
    with pytest.raises(ValueError, match="consecutive calls and contiguous new positions"):
        list(capture.iter_native_frames(compact_evidence, 0))


def test_compact_frames_reject_incomplete_new_kv(compact_evidence):
    compact_evidence["frames"][1]["new_keys"] = torch.empty(1, 2, 0, 2)
    with pytest.raises(ValueError, match="new K/V"):
        list(capture.iter_native_frames(compact_evidence, 0))


def test_original_capture_frames_pass_through_unchanged():
    frame = {"layer": 17, "keys": torch.zeros(1, 2, 3, 2)}
    evidence = {"schema": "kvzap-native-software-loop-input-1", "frames": [frame]}
    result, = capture.iter_native_frames(evidence, 17)
    assert result is frame
