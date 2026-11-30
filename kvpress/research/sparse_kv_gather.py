"""Untuned PyTorch GPU gather paths for one native KVzap snapshot.

The caller checks the snapshot, source rows and nonempty heads before timing.
Rows are flattened in KV-head/original-position order; K has its original RoPE.
These operations never change the selected set or keep data across snapshots.
"""

from __future__ import annotations

import torch


def boolean_gather(rows_k, rows_v, flat_mask):
    """Compact K/V directly from the same Boolean selection.

    Boolean indexing includes PyTorch's implicit index generation and dynamic
    output sizing, which can synchronize CUDA with the host. Both K and V calls
    are charged to this path; there is no separately free index-generation step.
    """
    return rows_k[flat_mask].unsqueeze(1), rows_v[flat_mask].unsqueeze(1)


def selection_indices(flat_mask):
    """Build ordered int64 row indices on the mask's device.

    CUDA nonzero has dynamic output size and can synchronize with the host.
    This cost belongs to the mask-input Index Gather path.
    """
    return flat_mask.nonzero(as_tuple=False).flatten()


def index_gather(rows_k, rows_v, indices):
    """Compact K/V with one shared, already-generated row-index vector."""
    return (
        rows_k.index_select(0, indices).unsqueeze(1),
        rows_v.index_select(0, indices).unsqueeze(1),
    )


def prepare_attention_metadata(mask):
    """Return (cu_q, cu_k, max_len_k) for one query per KV-head sequence.

    ``mask`` is Boolean [KV_heads, tokens]. The reductions, allocations and
    max().item() host synchronization are included in metadata preparation.
    """
    lengths = mask.sum(dim=1, dtype=torch.int32)
    cu_q = torch.arange(mask.shape[0] + 1, dtype=torch.int32, device=mask.device)
    cu_k = torch.cat((lengths.new_zeros(1), lengths.cumsum(0, dtype=torch.int32)))
    return cu_q, cu_k, int(lengths.max().item())


def flash_attention_prepared(query, packed_keys, packed_values, cu_q, cu_k, max_len_k, scale):
    """Use the existing single-query FA profile with prepared device metadata.

    Inputs were validated before timing. Query reshape and any required
    contiguous copy remain inside this call and are charged to Attention.
    """
    from flash_attn import flash_attn_varlen_func

    heads = cu_q.numel() - 1
    groups = query.shape[1] // heads
    q = query[0, :, 0].reshape(heads, groups, query.shape[-1]).contiguous()
    result = flash_attn_varlen_func(
        q,
        packed_keys,
        packed_values,
        cu_seqlens_q=cu_q,
        cu_seqlens_k=cu_k,
        max_seqlen_q=1,
        max_seqlen_k=max_len_k,
        dropout_p=0.0,
        softmax_scale=scale,
        causal=True,
        window_size=(-1, -1),
    )
    return result.reshape_as(query)
