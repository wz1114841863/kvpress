"""Single-query sparse-KV attention and independent same-set references.

This file only imports PyTorch and the standard library, so an existing
FlashAttention environment can load it by file without importing ``kvpress``.
Keys must already carry the model's original-position RoPE. The caller owns
position/identity validation and must select no key later than the query.
"""

from __future__ import annotations

import math

import torch


class AttentionValidationError(AssertionError):
    """The unchanged numerical gate failed; retain its actual inputs/results."""

    def __init__(self, stats, tensors):
        super().__init__(f"same-set attention error envelope failed: {stats}")
        self.stats, self.tensors = stats, tensors


def _query_shape(query: torch.Tensor, kv_heads: int) -> tuple[int, int]:
    if query.ndim != 4 or query.shape[0] != 1 or query.shape[2] != 1:
        raise ValueError("query must be [1, query_heads, 1, head_dim]")
    if kv_heads <= 0 or query.shape[1] % kv_heads:
        raise ValueError("query heads must be divisible by nonzero KV heads")
    return query.shape[1] // kv_heads, query.shape[-1]


def _check_source(
    query: torch.Tensor,
    keys: torch.Tensor,
    values: torch.Tensor,
    selected: torch.Tensor,
) -> tuple[int, int]:
    if keys.ndim != 4 or keys.shape[0] != 1 or values.shape != keys.shape:
        raise ValueError("source K/V must be matching [1, KV_heads, tokens, head_dim]")
    groups, dim = _query_shape(query, keys.shape[1])
    if keys.shape[-1] != dim:
        raise ValueError("query and source K/V head dimensions differ")
    if selected.dtype != torch.bool or selected.shape != keys.shape[1:3]:
        raise ValueError("selected must be bool [KV_heads, tokens]")
    if keys.dtype != query.dtype or values.dtype != query.dtype:
        raise ValueError("query and source K/V must have the same dtype")
    if keys.device != query.device or values.device != query.device:
        raise ValueError("query and source K/V must share a device")
    if bool((selected.sum(dim=1) == 0).any()):
        raise ValueError("zero-length KV heads are outside this consumer profile")
    return groups, dim


def flash_attention(
    query: torch.Tensor,
    packed_keys: torch.Tensor,
    packed_values: torch.Tensor,
    lengths: tuple[int, ...],
    scale: float,
) -> torch.Tensor:
    """Consume head-contiguous KV with one pseudo-sequence per KV head.

    No K/V head replication is required: each pseudo-sequence has one KV head
    and ``query_heads / KV_heads`` query heads. The full-context, single-query
    causal mask admits all selected records. No sparse-access fallback is used.
    """
    groups, dim = _query_shape(query, len(lengths))
    if any(length <= 0 for length in lengths):
        raise ValueError("zero-length KV heads are outside this consumer profile")
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("attention scale must be finite and positive")
    expected_shape = (sum(lengths), 1, dim)
    if packed_keys.shape != expected_shape or packed_values.shape != expected_shape:
        raise ValueError("packed K/V shape does not match per-head lengths")
    if query.device.type != "cuda":
        raise ValueError("FlashAttention consumer requires CUDA tensors")
    if packed_keys.device != query.device or packed_values.device != query.device:
        raise ValueError("query and packed K/V must share a CUDA device")
    if packed_keys.dtype != query.dtype or packed_values.dtype != query.dtype:
        raise ValueError("query and packed K/V must have the same dtype")
    if not packed_keys.is_contiguous() or not packed_values.is_contiguous():
        raise ValueError("packed K/V must be head-contiguous")

    from flash_attn import flash_attn_varlen_func

    boundaries = [0]
    for length in lengths:
        boundaries.append(boundaries[-1] + length)
    cu_k = torch.tensor(boundaries, dtype=torch.int32, device=query.device)
    cu_q = torch.arange(len(lengths) + 1, dtype=torch.int32, device=query.device)
    q = query[0, :, 0].reshape(len(lengths), groups, dim).contiguous()
    result = flash_attn_varlen_func(
        q,
        packed_keys,
        packed_values,
        cu_seqlens_q=cu_q,
        cu_seqlens_k=cu_k,
        max_seqlen_q=1,
        max_seqlen_k=max(lengths),
        dropout_p=0.0,
        softmax_scale=scale,
        causal=True,
        window_size=(-1, -1),
    )
    return result.reshape_as(query)


def _cache_consumer_inputs(query, keys, values, lengths_cuda, scale, *, measure=None):
    """Check shared cache inputs; length reduction/sync belongs to the call cost."""
    def check_layout():
        if keys.ndim != 4 or values.shape != keys.shape or keys.shape[2] != 1:
            raise ValueError("cache K/V must be matching [pages_or_heads, capacity, 1, dim]")
        if lengths_cuda.ndim != 1 or lengths_cuda.dtype != torch.int32 or not lengths_cuda.is_contiguous():
            raise ValueError("cache lengths must be a contiguous CUDA int32 vector")
        heads = lengths_cuda.numel()
        groups, dim = _query_shape(query, heads)
        if keys.shape[-1] != dim or keys.shape[0] < 1 or keys.shape[1] < 1:
            raise ValueError("cache dimensions do not match the query or have no capacity")
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError("attention scale must be finite and positive")
        if query.device.type != "cuda" or any(x.device != query.device for x in (keys, values, lengths_cuda)):
            raise ValueError("query, cache K/V and lengths must share a CUDA device")
        if query.dtype not in (torch.float16, torch.bfloat16) or keys.dtype != query.dtype or values.dtype != query.dtype:
            raise ValueError("query and cache K/V must share FP16 or BF16 dtype")
        if keys.stride(-1) != 1 or values.stride(-1) != 1:
            raise ValueError("cache K/V must have contiguous last dimensions")
        return heads, groups, dim

    heads, groups, dim = (check_layout() if measure is None else
                          measure("cpu_consumer_layout", check_layout))
    max_length = (int(lengths_cuda.max().item()) if measure is None else
                  measure("consumer_length_sync", lambda: int(lengths_cuda.max().item())))
    if max_length < 1:
        raise ValueError("this single-query profile requires a nonempty cache")
    return heads, groups, dim, max_length


def flash_paged_attention(
    query, paged_keys, paged_values, block_table, lengths_cuda, scale, *, consumer="varlen", measure=None,
):
    """Read one independently paged sequence per original KV head.

    Page K/V are ``[num_pages, page_size, 1, D]``; the caller owns valid page
    IDs and a compact logical prefix, without holes before the final page.
    Original-position RoPE has already been applied. No append or extra rotary
    transform is requested. Length reduction, table slicing, metadata creation,
    Q preparation and the Consumer all belong inside the measured call.
    Optional diagnostic hooks preserve the operations and add no fences. The
    length scalar read can wait for earlier stream work; its Host span is not
    isolated Attention kernel time. Default calls do not create timing events.
    """
    heads, groups, dim, max_length = _cache_consumer_inputs(
        query, paged_keys, paged_values, lengths_cuda, scale, measure=measure,
    )

    def prepare_layout():
        page_size = paged_keys.shape[1]
        if page_size % 256:
            raise ValueError("FlashAttention paged KV requires page size divisible by 256")
        if (block_table.ndim != 2 or block_table.shape[0] != heads or
                block_table.dtype != torch.int32 or block_table.device != query.device or
                block_table.stride(-1) != 1):
            raise ValueError("block table must be CUDA int32 [heads, max_pages] with contiguous last dimension")
        used_columns = (max_length + page_size - 1) // page_size
        if used_columns > block_table.shape[1]:
            raise ValueError("block table does not cover the actual cache lengths")
        # This row-strided view is accepted by both native entrypoints. In
        # with_kvcache, table width controls the sequence-capacity upper bound.
        return block_table[:, :used_columns]

    active_table = (prepare_layout() if measure is None else
                    measure("cpu_consumer_layout", prepare_layout))
    q = (query[0, :, 0].reshape(heads, groups, dim).contiguous() if measure is None else
         measure("consumer_query_layout", lambda: query[0, :, 0].reshape(heads, groups, dim).contiguous()))
    if consumer == "varlen":
        from flash_attn import flash_attn_varlen_func

        def prepare_metadata():
            cu_q = torch.arange(heads + 1, dtype=torch.int32, device=query.device)
            cu_k = torch.empty(heads + 1, dtype=torch.int32, device=query.device)
            cu_k[0] = 0
            torch.cumsum(lengths_cuda, dim=0, out=cu_k[1:])
            return cu_q, cu_k

        cu_q, cu_k = (prepare_metadata() if measure is None else
                       measure("consumer_metadata", prepare_metadata))

        def attend():
            return flash_attn_varlen_func(
                q, paged_keys, paged_values,
                cu_seqlens_q=cu_q, cu_seqlens_k=cu_k,
                max_seqlen_q=1, max_seqlen_k=max_length,
                dropout_p=0.0, softmax_scale=scale, causal=True,
                window_size=(-1, -1), block_table=active_table,
            )

        output = attend() if measure is None else measure("attention", attend)
    elif consumer == "kvcache":
        from flash_attn import flash_attn_with_kvcache

        def attend():
            return flash_attn_with_kvcache(
                q.unsqueeze(1), paged_keys, paged_values,
                k=None, v=None, rotary_cos=None, rotary_sin=None,
                cache_seqlens=lengths_cuda, block_table=active_table,
                softmax_scale=scale, causal=True, window_size=(-1, -1),
            )

        output = attend() if measure is None else measure("attention", attend)
    else:
        raise ValueError("paged consumer must be varlen or kvcache")
    return (output.reshape_as(query) if measure is None else
            measure("cpu_consumer_output", lambda: output.reshape_as(query)))


def flash_dense_cache_attention(query, cache_keys, cache_values, lengths_cuda, scale):
    """Read preallocated ``[KV_heads, capacity, 1, D]`` without gathering KV.

    The runtime owns append and original-position RoPE. Each original KV head
    is one pseudo-batch entry with its existing GQA query group.
    """
    heads, groups, dim, max_length = _cache_consumer_inputs(
        query, cache_keys, cache_values, lengths_cuda, scale,
    )
    if cache_keys.shape[0] != heads or max_length > cache_keys.shape[1]:
        raise ValueError("dense cache head count or capacity differs from its lengths")
    from flash_attn import flash_attn_with_kvcache

    q = query[0, :, 0].reshape(heads, 1, groups, dim).contiguous()
    output = flash_attn_with_kvcache(
        q, cache_keys, cache_values,
        k=None, v=None, rotary_cos=None, rotary_sin=None,
        cache_seqlens=lengths_cuda, softmax_scale=scale,
        causal=True, window_size=(-1, -1),
    )
    return output.reshape_as(query)


def flash_capacity_cache_attention(query, cache_keys, cache_values, lengths_cuda, scale, *, block_table=None, measure=None):
    """Read a validated capacity-bound cache without a device length readback.

    The runtime owns capacity checks, valid CUDA lengths and stream ordering.
    Paged callers pass the same full reserved table used at initialization;
    table width is a declared capacity bound, not a future selection oracle.
    Full and both Paged B candidates use this identical preparation strategy.
    Optional ``measure(label, function)`` hooks add no library-side fences.
    """
    run = measure if measure is not None else lambda label, function: function()

    def prepare():
        from flash_attn import flash_attn_with_kvcache

        heads = lengths_cuda.numel()
        groups, dim = _query_shape(query, heads)
        return flash_attn_with_kvcache, heads, groups, dim

    flash_attn_with_kvcache, heads, groups, dim = run("cpu_consumer_prepare", prepare)
    q = run("consumer_query_layout", lambda: query[0, :, 0].reshape(heads, 1, groups, dim).contiguous())
    output = run("attention", lambda: flash_attn_with_kvcache(
        q, cache_keys, cache_values, k=None, v=None,
        rotary_cos=None, rotary_sin=None, cache_seqlens=lengths_cuda,
        block_table=block_table, softmax_scale=scale, causal=True,
        window_size=(-1, -1)))
    return run("cpu_consumer_output", lambda: output.reshape_as(query))


def dense_reference(
    query: torch.Tensor,
    keys: torch.Tensor,
    values: torch.Tensor,
    selected: torch.Tensor,
    scale: float,
    *,
    upcast: bool = True,
    reorder_ops: bool = False,
) -> torch.Tensor:
    """Index raw selected records and follow FlashAttention's reference math.

    The no-dropout/no-bias/full-context specialization follows
    ``tests/test_flash_attn.py:attention_ref`` at FlashAttention v2.8.3:
    QK/PV einsums, scaling Q (or K for ``reorder_ops``), softmax cast to V dtype,
    and final cast to the original query dtype. TF32 is disabled and restored.
    """
    groups, _ = _check_source(query, keys, values, selected)
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("attention scale must be finite and positive")
    original_dtype = query.dtype
    # The official reference divides by sqrt(D). This also accepts an explicit
    # model scale without changing the dtype/order of that division.
    divisor = 1.0 / scale
    previous_tf32 = torch.backends.cuda.matmul.allow_tf32
    torch.backends.cuda.matmul.allow_tf32 = False
    try:
        outputs = []
        for head in range(keys.shape[1]):
            mask = selected[head].to(device=keys.device)
            q = query[:, head * groups : (head + 1) * groups].transpose(1, 2)
            k = keys[:, head, mask].unsqueeze(2)
            v = values[:, head, mask].unsqueeze(2)
            if upcast:
                q, k, v = q.float(), k.float(), v.float()
            k = k.repeat_interleave(groups, dim=2)
            v = v.repeat_interleave(groups, dim=2)
            if reorder_ops:
                scores = torch.einsum("bthd,bshd->bhts", q, k / divisor)
            else:
                scores = torch.einsum("bthd,bshd->bhts", q / divisor, k)
            attention = torch.softmax(scores, dim=-1).to(v.dtype)
            out = torch.einsum("bhts,bshd->bthd", attention, v)
            outputs.append(out.to(dtype=original_dtype).transpose(1, 2))
        return torch.cat(outputs, dim=1)
    finally:
        torch.backends.cuda.matmul.allow_tf32 = previous_tf32


def validate_attention(
    query: torch.Tensor,
    keys: torch.Tensor,
    values: torch.Tensor,
    selected: torch.Tensor,
    packed_keys: torch.Tensor,
    packed_values: torch.Tensor,
    lengths: tuple[int, ...],
    scale: float,
    *,
    actual_output: torch.Tensor | None = None,
    on_numerical_error=None,
) -> dict:
    """Hard-check exact KV packing and the predeclared BF16 error envelope.

    References index raw K/V with the original selected mask. Packed candidate
    data is used only for FlashAttention and exact copy checks, never to produce
    either numerical reference. ``actual_output`` can supply the result already
    computed by a paged or dense-cache Consumer; the exact materialized K/V check
    and independent references remain unchanged. No error floor or numerical
    fallback is added.
    """
    groups, _ = _check_source(query, keys, values, selected)
    actual_lengths = tuple(int(n) for n in selected.sum(dim=1).cpu().tolist())
    if tuple(lengths) != actual_lengths:
        raise ValueError("length metadata differs from the raw selected mask")
    raw_keys = torch.cat([keys[0, h, selected[h].to(keys.device)] for h in range(len(lengths))]).unsqueeze(1)
    raw_values = torch.cat([values[0, h, selected[h].to(values.device)] for h in range(len(lengths))]).unsqueeze(1)
    if not torch.equal(packed_keys, raw_keys) or not torch.equal(packed_values, raw_values):
        raise AssertionError("packed K/V differ from raw selected records in per-head order")

    if actual_output is not None:
        if (actual_output.shape != query.shape or actual_output.dtype != query.dtype or
                actual_output.device != query.device):
            raise ValueError("actual Attention output must match query shape, dtype and device")
        output = actual_output
    else:
        output = flash_attention(query, packed_keys, packed_values, lengths, scale)
    reference_fp32 = dense_reference(query.float(), keys.float(), values.float(), selected, scale)
    reference = reference_fp32.to(query.dtype)
    pytorch_baseline = dense_reference(query, keys, values, selected, scale, upcast=False, reorder_ops=True)
    fa_error = (output.float() - reference.float()).abs()
    pt_error = (pytorch_baseline.float() - reference.float()).abs()
    e_fa, e_pt = float(fa_error.max()), float(pt_error.max())
    finite = all(bool(torch.isfinite(item).all()) for item in (output, reference_fp32, reference, pytorch_baseline))
    max_output_ulps = None
    if query.dtype == torch.bfloat16:
        def ordered_bits(tensor):
            bits = tensor.contiguous().view(torch.int16).to(torch.int32)
            return torch.where(bits < 0, 32768 - (bits & 32767), bits + 32768)
        max_output_ulps = int((ordered_bits(output) - ordered_bits(reference)).abs().max())
    stats = {
        "finite": finite,
        "copied_kv_exact": True,
        "lengths": list(lengths),
        "max_abs_error": e_fa,
        "mean_abs_error": float(fa_error.mean()),
        "max_output_ulps_diagnostic": max_output_ulps,
        "pytorch_max_abs_error": e_pt,
        "allowed_max_abs_error": 2 * e_pt,
        "fa_vs_fp32_max_abs_error": float((output.float() - reference_fp32).abs().max()),
        "per_kv_head": [
            {
                "kv_head": h,
                "max_abs_error": float(fa_error[:, h * groups : (h + 1) * groups].max()),
                "mean_abs_error": float(fa_error[:, h * groups : (h + 1) * groups].mean()),
                "pytorch_max_abs_error": float(pt_error[:, h * groups : (h + 1) * groups].max()),
            }
            for h in range(len(lengths))
        ],
    }
    if not finite or e_fa > 2 * e_pt:
        error = AttentionValidationError(stats, dict(query=query, keys=keys, values=values,
            selected=selected, packed_keys=packed_keys, packed_values=packed_values,
            output=output, reference_fp32=reference_fp32, reference_bf16=reference,
            pytorch_baseline=pytorch_baseline))
        # Functional exploration only: exact KV checks above remain fatal.
        # The callback must persist evidence; capture failures also propagate.
        if finite and on_numerical_error is not None:
            on_numerical_error(error)
            stats = dict(stats, numerical_warning=True)
        else:
            raise error
    return stats
