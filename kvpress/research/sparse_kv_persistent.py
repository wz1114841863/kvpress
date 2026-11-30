"""Small PyTorch reference for updating a persistent head-contiguous KV cache.

The caller supplies the native post-hook choice. Physical removal of a DROP may
wait until the next update, but the next Attention must use the updated set.
Old records are read only from the previous packed tensor, never a dense cache.
This module does not choose tokens or provide asynchronous lifetime management.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import torch


@dataclass(frozen=True)
class PackedKV:
    keys: torch.Tensor
    values: torch.Tensor
    lengths: tuple[int, ...]
    positions: tuple[tuple[int, ...] | torch.Tensor, ...]
    # Logical K/V-pair payload copied by the operations below, not HBM traffic.
    copy_bytes: dict[str, int] = field(default_factory=dict)

    @property
    def serials(self):
        # This bounded native profile creates records at monotonically increasing
        # positions. Request/layer/head scope belongs to the caller's Record ID.
        return self.positions


def _source_shape(keys, values):
    if keys.ndim != 4 or keys.shape[0] != 1 or values.shape != keys.shape:
        raise ValueError("source K/V must be matching [1, heads, tokens, dim]")
    if keys.device != values.device or keys.dtype != values.dtype:
        raise ValueError("source K/V must share dtype and device")
    if not keys.is_contiguous() or not values.is_contiguous():
        raise ValueError("source K/V must be contiguous; normalize and charge separately")


def pack_initial(keys, values, selected, *, position_mode="python"):
    """Pack an actual initial snapshot; position bookkeeping is included here.

    ``selected`` may be on CPU or on the source device. Moving a CPU selection
    to the GPU is part of this operation; caller timing must include this call.
    ``tensor`` keeps positions as CPU int64 tensors, removing per-record Python
    bookkeeping. The default ``python`` implementation remains the comparison.
    """
    _source_shape(keys, values)
    if selected.dtype != torch.bool or selected.shape != keys.shape[1:3]:
        raise ValueError("selected must be bool [heads, tokens]")
    if position_mode not in {"python", "tensor"}:
        raise ValueError("position_mode must be python or tensor")
    selected_cpu = selected.detach().cpu()
    if position_mode == "tensor":
        positions = tuple(torch.where(row)[0] for row in selected_cpu)
    else:
        positions = tuple(tuple(torch.where(row)[0].tolist()) for row in selected_cpu)
    mask = selected.to(keys.device).flatten()
    dim = keys.shape[-1]
    packed_k = keys.view(-1, dim)[mask].unsqueeze(1)
    packed_v = values.view(-1, dim)[mask].unsqueeze(1)
    lengths = tuple(map(len, positions))
    return PackedKV(packed_k, packed_v, lengths, positions, {
        "initial_gather": sum(lengths) * dim * keys.element_size() * 2,
        "old_filter": 0, "head_concat": 0, "flatten_concat": 0,
    })


def transition_selection(previous_positions, selected_cpu, new_positions):
    """Compile exact snapshot membership into selectors on previous packed rows.

    CPU processing and any subsequent selector transfers are real preparation
    costs. A selected historical record missing from the previous cache is an
    error, not an invitation to fetch it again from the dense reference.
    """
    if selected_cpu.device.type != "cpu" or selected_cpu.dtype != torch.bool or selected_cpu.ndim != 2:
        raise ValueError("transition selection must be a CPU bool [heads, tokens]")
    if len(previous_positions) != selected_cpu.shape[0]:
        raise ValueError("transition head count differs from the previous cache")
    new_positions = tuple(new_positions)
    old_extent = selected_cpu.shape[1] - len(new_positions)
    if not new_positions or new_positions != tuple(range(old_extent, selected_cpu.shape[1])):
        raise ValueError("new positions must be the contiguous end of the record domain")
    if not bool(selected_cpu[:, old_extent:].all()):
        raise ValueError("new native KV records must be protected and selected")
    selectors = []
    for head, positions in enumerate(previous_positions):
        if isinstance(positions, torch.Tensor):
            if positions.device.type != "cpu" or positions.dtype != torch.int64 or positions.ndim != 1:
                raise ValueError("previous positions must be CPU int64 vectors")
            if positions.numel() and (int(positions[0]) < 0 or int(positions[-1]) >= old_extent):
                raise ValueError("previous cache positions overlap or exceed the new record domain")
            if bool((positions[1:] <= positions[:-1]).any()):
                raise ValueError("previous record positions must be strictly increasing")
            selector = selected_cpu[head].index_select(0, positions)
            # Unique, in-domain positions make equal selected counts an exact
            # availability check; no missing historical record may reappear.
            if int(selector.sum()) != int(selected_cpu[head, :old_extent].sum()):
                raise ValueError("a selected historical KV record is unavailable; DROP cannot resurrect")
            selectors.append(selector)
            continue
        if any(p < 0 or p >= old_extent for p in positions):
            raise ValueError("previous cache positions overlap or exceed the new record domain")
        wanted = set(torch.where(selected_cpu[head, :old_extent])[0].tolist())
        if not wanted.issubset(positions):
            raise ValueError("a selected historical KV record is unavailable; DROP cannot resurrect")
        selectors.append(torch.tensor([p in wanted for p in positions], dtype=torch.bool))
    return tuple(selectors)


def _append_positions(previous_positions, selector, new_positions, new_positions_tensor):
    if isinstance(previous_positions, torch.Tensor):
        retained = previous_positions[selector]
        if retained.numel() and new_positions[0] <= int(retained[-1]):
            raise ValueError("new record identities must follow retained historical records")
        return torch.cat((retained, new_positions_tensor))
    retained = tuple(p for p, keep in zip(previous_positions, selector.tolist()) if keep)
    if retained and new_positions[0] <= retained[-1]:
        raise ValueError("new record identities must follow retained historical records")
    return retained + new_positions


def update_packed(previous, keep_previous, new_keys, new_values, new_positions, *, measure=None, write_mode="concat"):
    """Rebuild each head from previous packed records and newly created K/V.

    All-keep old segments are views. Where a DROP exists, CPU selectors produce
    GPU row indices before ``index_select``. Per-head concatenation and the final
    flattening both copy data; the reference deliberately reports those costs.
    ``new_positions`` and old-row selectors must cover the next Attention set.

    An optional diagnostic ``measure(label, function)`` callback must execute
    ``function`` exactly once and return its result. It observes the same Torch
    operations; it does not select records or optimize the update. Ordinary
    execution does not dispatch through the callback. Shape checks, slicing and
    final accounting remain outside the named blocks and belong to residual
    control overhead in a diagnostic report.

    ``direct`` allocates the final head-contiguous output once and writes each
    head's retained and new records there. Index selection writes directly into
    the destination; it creates no filtered K/V or per-head concat tensors.
    """
    _source_shape(new_keys, new_values)
    new_positions = tuple(new_positions)
    heads, new_rows, dim = new_keys.shape[1:]
    if heads != len(previous.lengths) or len(keep_previous) != heads:
        raise ValueError("new K/V and selectors must match previous head count")
    if len(new_positions) != new_rows or not new_positions:
        raise ValueError("new positions must identify every newly created K/V row")
    if previous.keys.device != new_keys.device or previous.keys.dtype != new_keys.dtype:
        raise ValueError("old and new K/V must share dtype and device")
    if previous.keys.shape[-1] != dim:
        raise ValueError("old and new K/V dimensions differ")
    if write_mode not in {"concat", "direct"}:
        raise ValueError("write_mode must be concat or direct")
    key_heads, value_heads, positions = [], [], []
    new_positions_tensor = (torch.tensor(new_positions, dtype=torch.int64)
                            if isinstance(previous.positions[0], torch.Tensor) else None)
    offset = 0
    filtered_rows = 0
    destination_offset = 0
    if write_mode == "direct":
        for length, selector in zip(previous.lengths, keep_previous):
            if selector.device.type != "cpu" or selector.dtype != torch.bool or selector.shape != (length,):
                raise ValueError("old-row selectors must be CPU bool vectors matching packed head lengths")

        def output_layout():
            return tuple(int(selector.sum()) + new_rows for selector in keep_previous)

        output_lengths = output_layout() if measure is None else measure("cpu_output_layout", output_layout)

        def allocate_output():
            shape = (sum(output_lengths), 1, dim)
            return (torch.empty(shape, dtype=new_keys.dtype, device=new_keys.device),
                    torch.empty(shape, dtype=new_values.dtype, device=new_values.device))

        packed_k, packed_v = allocate_output() if measure is None else measure("allocate_output", allocate_output)
    for head, (length, selector) in enumerate(zip(previous.lengths, keep_previous)):
        if selector.device.type != "cpu" or selector.dtype != torch.bool or selector.shape != (length,):
            raise ValueError("old-row selectors must be CPU bool vectors matching packed head lengths")
        old_k = previous.keys[offset:offset + length, 0]
        old_v = previous.values[offset:offset + length, 0]
        offset += length

        def write_head():
            retained = output_lengths[head] - new_rows
            end = destination_offset + retained
            dst_k, dst_v = packed_k[destination_offset:end, 0], packed_v[destination_offset:end, 0]
            if indices is None:
                dst_k.copy_(old_k)
                dst_v.copy_(old_v)
            else:
                torch.index_select(old_k, 0, indices, out=dst_k)
                torch.index_select(old_v, 0, indices, out=dst_v)
            packed_k[end:end + new_rows, 0].copy_(new_keys[0, head])
            packed_v[end:end + new_rows, 0].copy_(new_values[0, head])

        indices = None
        if measure is None:
            if not bool(selector.all()):
                indices = torch.where(selector)[0].to(new_keys.device)
                if write_mode == "concat":
                    old_k, old_v = old_k.index_select(0, indices), old_v.index_select(0, indices)
                    filtered_rows += old_k.shape[0]
            positions.append(_append_positions(previous.positions[head], selector, new_positions, new_positions_tensor))
            if write_mode == "direct":
                write_head()
            else:
                key_heads.append(torch.cat((old_k, new_keys[0, head]), dim=0))
                value_heads.append(torch.cat((old_v, new_values[0, head]), dim=0))
        else:
            indices_cpu = measure(
                "cpu_index_processing", lambda: None if bool(selector.all()) else torch.where(selector)[0],
            )
            if indices_cpu is not None:
                indices = measure("index_upload", lambda: indices_cpu.to(new_keys.device))
                if write_mode == "concat":
                    old_k, old_v = measure(
                        "old_filter", lambda: (old_k.index_select(0, indices), old_v.index_select(0, indices)),
                    )
                    filtered_rows += old_k.shape[0]

            def update_positions():
                positions.append(_append_positions(previous.positions[head], selector, new_positions, new_positions_tensor))

            measure("cpu_position_update", update_positions)

            def concatenate_head():
                key_heads.append(torch.cat((old_k, new_keys[0, head]), dim=0))
                value_heads.append(torch.cat((old_v, new_values[0, head]), dim=0))

            if write_mode == "direct":
                measure("direct_write", write_head)
            else:
                measure("head_concat", concatenate_head)
        if write_mode == "direct":
            destination_offset += output_lengths[head]
    positions = tuple(positions)
    lengths = tuple(map(len, positions))
    pair_record_bytes = dim * new_keys.element_size() * 2
    copied = sum(lengths) * pair_record_bytes
    if write_mode == "direct":
        if lengths != output_lengths:
            raise ValueError("destination lengths differ from retained record identities")
        return PackedKV(packed_k, packed_v, lengths, positions, {
            "initial_gather": 0, "old_filter": 0, "head_concat": 0, "flatten_concat": 0,
            "direct_write": copied,
        })
    if measure is None:
        packed_k = torch.cat(key_heads, dim=0).unsqueeze(1)
        packed_v = torch.cat(value_heads, dim=0).unsqueeze(1)
    else:
        packed_k, packed_v = measure(
            "flatten_concat", lambda: (
                torch.cat(key_heads, dim=0).unsqueeze(1), torch.cat(value_heads, dim=0).unsqueeze(1),
            ),
        )
    return PackedKV(
        packed_k, packed_v,
        lengths, positions,
        {"initial_gather": 0, "old_filter": filtered_rows * pair_record_bytes,
         "head_concat": copied, "flatten_concat": copied},
    )


def _check_helper_device(keys):
    # The external wrapper has no dtype/device/stream guard. Keep this bounded
    # profile explicit; do not silently run its default-stream kernel elsewhere.
    if keys.device.type != "cuda" or keys.dtype != torch.bfloat16 or keys.shape != (1, 8, 1, 128):
        raise ValueError("flatten helper requires CUDA BF16 [1, 8, 1, 128] new KV")
    if (torch.cuda.current_device() != keys.device.index or
            torch.cuda.current_stream(keys.device) != torch.cuda.default_stream(keys.device)):
        raise ValueError("flatten helper requires the matching device and default CUDA stream")


def _append_flatten_cuda(cache, new_rows, lengths, offsets):
    # Import lazily so all pre-existing CPU/Torch paths remain usable. Missing
    # or incompatible extensions fail explicitly; no fallback or JIT build.
    from tiny_api_cuda import update_flatten_view

    return update_flatten_view(cache, new_rows, lengths, offsets)


def update_native_packed(previous, keep_cpu, new_keys, new_values, new_position, *,
                         mature_position, append_backend="helper", measure=None):
    """Apply one ready W128 maturity decision, then append one record/head.

    The canonical Adapter owns final-set validation. Only the predecessor's
    mature record can be removed here; old KEEP is never rescored or fetched
    from a dense source. Full-head compact rank is Lold-129, NOT a page-tail
    rank. U1 has no mature record and only appends.

    Both backends share filtering, positions and metadata. ``torch`` is the
    bounded cat/flatten mechanism control, not the unchanged historical concat
    path. The helper copies ALL retained history into a fresh destination.
    Returns (PackedKV, cu_k_for_attention, upload_payload_bytes). Payload counts
    are logical transfer sizes for the CUDA profile, not HBM transactions.
    """
    run = measure if measure is not None else lambda label, function: function()

    def validate():
        _source_shape(new_keys, new_values)
        heads, rows, dim = new_keys.shape[1:]
        if rows != 1 or heads != len(previous.lengths) or append_backend not in {"helper", "torch"}:
            raise ValueError("native packed update needs one new row/head and helper or torch backend")
        if (keep_cpu.device.type != "cpu" or keep_cpu.dtype != torch.bool or keep_cpu.shape != (heads,)):
            raise ValueError("native KEEP must be CPU bool [heads]")
        shape = (sum(previous.lengths), 1, dim)
        for data in (previous.keys, previous.values):
            if (data.shape != shape or data.dtype != new_keys.dtype or data.device != new_keys.device or
                    not data.is_contiguous()):
                raise ValueError("previous packed K/V must match lengths, dtype, device and contiguous layout")
        if len(previous.positions) != heads:
            raise ValueError("native positions must cover every head")
        if mature_position is None:
            if not bool(keep_cpu.all()):
                raise ValueError("first native update cannot DROP before the first Decode post-hook")
        elif mature_position != new_position - 129:
            raise ValueError("mature position must follow the predecessor post boundary")
        if append_backend == "helper":
            _check_helper_device(new_keys)
        return heads, dim

    heads, dim = run("cpu_native_validate", validate)

    def plan():
        keep = keep_cpu.tolist()
        lengths, positions, index_parts = [], [], []
        offset = 0
        has_drop = not all(keep)
        new_id = torch.tensor([new_position], dtype=torch.int64)
        for length, pos, retain in zip(previous.lengths, previous.positions, keep):
            if (not isinstance(pos, torch.Tensor) or pos.device.type != "cpu" or pos.dtype != torch.int64 or
                    pos.shape != (length,) or length < 128 or int(pos[-1]) != new_position - 1):
                raise ValueError("native positions must be ordered CPU int64 records ending before new KV")
            rank = length - 129
            if mature_position is not None and (rank < 0 or int(pos[rank]) != mature_position):
                raise ValueError("full-head mature compact rank does not match original position")
            if retain:
                positions.append(torch.cat((pos, new_id)))
                if has_drop:
                    index_parts.append(torch.arange(offset, offset + length, dtype=torch.int64))
            else:
                positions.append(torch.cat((pos[:rank], pos[rank + 1:], new_id)))
                index_parts.extend((torch.arange(offset, offset + rank, dtype=torch.int64),
                                    torch.arange(offset + rank + 1, offset + length, dtype=torch.int64)))
            lengths.append(length - int(not retain))
            offset += length
        indices = torch.cat(index_parts) if has_drop else None
        return tuple(lengths), tuple(positions), indices

    before_lengths, positions, indices_cpu = run("cpu_native_plan", plan)
    indices = None if indices_cpu is None else run("index_upload", lambda: indices_cpu.to(new_keys.device))
    if indices is None:
        source_k, source_v = previous.keys, previous.values
    else:
        source_k, source_v = run("old_filter", lambda: (
            previous.keys.index_select(0, indices), previous.values.index_select(0, indices)))

    def append_metadata():
        lengths_cpu = torch.tensor(before_lengths, dtype=torch.int32)
        offsets_cpu = torch.cat((lengths_cpu.new_zeros(1), lengths_cpu.cumsum(0, dtype=torch.int32)))
        return lengths_cpu.to(new_keys.device), offsets_cpu.to(new_keys.device)

    lengths_gpu, offsets_gpu = run("append_metadata", append_metadata)
    new_k, new_v = new_keys.view(heads, dim), new_values.view(heads, dim)

    def append():
        if append_backend == "helper":
            # Do not mutate/reuse either metadata allocation between these
            # asynchronous calls. All source/read/write work uses default stream.
            key = _append_flatten_cuda(source_k.view(-1, dim), new_k, lengths_gpu, offsets_gpu)
            value = _append_flatten_cuda(source_v.view(-1, dim), new_v, lengths_gpu, offsets_gpu)
        else:
            key_heads, value_heads = [], []
            offset = 0
            for head, count in enumerate(before_lengths):
                key_heads.append(torch.cat((source_k[offset:offset + count, 0], new_k[head:head + 1])))
                value_heads.append(torch.cat((source_v[offset:offset + count, 0], new_v[head:head + 1])))
                offset += count
            key, value = torch.cat(key_heads), torch.cat(value_heads)
        return key.unsqueeze(1), value.unsqueeze(1)

    packed_k, packed_v = run("helper_append" if append_backend == "helper" else "torch_append", append)
    lengths = tuple(n + 1 for n in before_lengths)

    def attention_metadata():
        # Exact CPU lengths are already known. No GPU max.item/nonzero or full
        # S/P upload is needed for the varlen metadata. cu_q is runtime-owned.
        cpu = torch.tensor((0, *lengths), dtype=torch.int32)
        return cpu.cumsum(0, dtype=torch.int32).to(new_keys.device)

    cu_k = run("attention_metadata", attention_metadata)
    pair_bytes = dim * new_keys.element_size() * 2
    copied = sum(lengths) * pair_bytes
    result = PackedKV(packed_k, packed_v, lengths, positions, {
        "initial_gather": 0,
        "old_filter": 0 if indices is None else sum(before_lengths) * pair_bytes,
        "helper_append": copied if append_backend == "helper" else 0,
        "head_concat": copied if append_backend == "torch" else 0,
        "flatten_concat": copied if append_backend == "torch" else 0,
    })
    uploads = {"index": 0 if indices_cpu is None else indices_cpu.numel() * indices_cpu.element_size(),
               "lengths_offsets": (heads + 2 * (heads + 1)) * 4}
    return result, cu_k, uploads
