"""CPU checks for the two gather implementations, without FlashAttention."""

import importlib.util
from pathlib import Path

import pytest
import torch


_spec = importlib.util.spec_from_file_location(
    "sparse_kv_gather", Path(__file__).parents[1] / "kvpress/research/sparse_kv_gather.py"
)
gather = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gather)


def test_bf16_gather_preserves_head_order_and_last_records():
    keys = torch.arange(60, dtype=torch.float32).reshape(3, 5, 4).to(torch.bfloat16)
    values = keys + 64
    positions = ((0, 4), (1, 2, 4), (3, 4))
    mask = torch.zeros(3, 5, dtype=torch.bool)
    for head, kept in enumerate(positions):
        for position in kept:
            mask[head, position] = True
    # The oracle uses original head/position identities, independent of flat indices.
    expected_keys = torch.stack([keys[h, p] for h, kept in enumerate(positions) for p in kept]).unsqueeze(1)
    expected_values = torch.stack([values[h, p] for h, kept in enumerate(positions) for p in kept]).unsqueeze(1)
    indices = gather.selection_indices(mask.flatten())
    assert indices.dtype == torch.int64
    assert indices.device == mask.device
    assert indices.tolist() == [0, 4, 6, 7, 9, 13, 14]

    for packed_keys, packed_values in (
        gather.boolean_gather(keys.reshape(-1, 4), values.reshape(-1, 4), mask.flatten()),
        gather.index_gather(keys.reshape(-1, 4), values.reshape(-1, 4), indices),
    ):
        assert packed_keys.shape == packed_values.shape == (7, 1, 4)
        assert packed_keys.dtype == packed_values.dtype == torch.bfloat16
        assert packed_keys.is_contiguous() and packed_values.is_contiguous()
        assert torch.equal(packed_keys, expected_keys)
        assert torch.equal(packed_values, expected_values)


@pytest.mark.parametrize("keep_all", [False, True])
def test_gather_handles_all_or_no_selected_rows(keep_all):
    keys = torch.arange(24, dtype=torch.float32).reshape(6, 4)
    values = keys + 100
    mask = torch.full((6,), keep_all, dtype=torch.bool)
    indices = gather.selection_indices(mask)
    expected_keys = keys if keep_all else keys[:0]
    expected_values = values if keep_all else values[:0]
    for packed_keys, packed_values in (
        gather.boolean_gather(keys, values, mask),
        gather.index_gather(keys, values, indices),
    ):
        assert packed_keys.shape == packed_values.shape == (6 if keep_all else 0, 1, 4)
        assert torch.equal(packed_keys[:, 0], expected_keys)
        assert torch.equal(packed_values[:, 0], expected_values)
    # Empty gathering is valid here; zero-length heads remain outside the FA profile.


@pytest.mark.parametrize(
    "mask, expected_cu_k, expected_max",
    [
        ([[True, False, True], [False, True, False], [True, True, True]], [0, 2, 3, 6], 3),
        ([[False, False], [False, False]], [0, 0, 0], 0),
    ],
)
def test_attention_metadata_matches_per_head_counts(mask, expected_cu_k, expected_max):
    mask = torch.tensor(mask, dtype=torch.bool)
    cu_q, cu_k, max_len_k = gather.prepare_attention_metadata(mask)
    assert cu_q.dtype == cu_k.dtype == torch.int32
    assert cu_q.device == cu_k.device == mask.device
    assert cu_q.tolist() == list(range(mask.shape[0] + 1))
    assert cu_k.tolist() == expected_cu_k
    assert isinstance(max_len_k, int) and max_len_k == expected_max
