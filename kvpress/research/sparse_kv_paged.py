"""Bounded per-head paged KV reference with immutable cold pages.

Only complete pages of final KEEP records are sealed. The remaining final
records and protected suffix share a compact mutable tail, so the consumer
sees a logical prefix without holes between cold and hot data. Updates rewrite
only that tail. This is a serial, single-stream reference: its caller must drain
old readers before overwriting the tail. It is not an asynchronous page manager.
"""

from __future__ import annotations

import torch


def _load_local_kernels():
    # This module is also loaded as a standalone CPU reference. Do not import
    # kvpress's optional press catalogue or require Triton for the old paths.
    import importlib.util
    from pathlib import Path
    import sys

    name = "sparse_kv_paged_triton"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            del sys.modules[name]
            raise
    return sys.modules[name]


def plan_native_local_update(cold_count, tail_count, keep, *, first_update=False):
    """Scalar specification of one P256/W128 native head update, on CPU only.

    Counts describe the previous visible cache, not a newly selected snapshot.
    U1 appends after the initial post-hook P128 state. Later updates consume
    the preceding post-hook decision at old_extent - 129, then append new KV.
    ``keep`` is that final decision; this function never scores or selects KV.

    Offsets are compact row ranks within one head's reserved region, NOT
    original positions or physical addresses. Add the head's row base only
    when accessing its backing. A DROP shifts exactly 128 following records;
    the caller must stage their values before overlapping destination writes.
    Sealing changes counts only. Task/version, capacity and record-identity
    validation remain the caller's responsibility.

    This executable rule is used by CPU reference checks, not by the measured
    Batch path. It neither defines a GPU kernel nor supplies a cost estimate.
    """
    if not isinstance(keep, bool):
        raise ValueError("keep must be a final bool decision")
    protected = 128 if first_update else 129
    if cold_count < 0 or cold_count % 256 or not protected <= tail_count <= protected + 255:
        raise ValueError("counts must describe a sealed P256 prefix and native bounded tail")
    if first_update and not keep:
        raise ValueError("first update cannot drop before its post-hook")
    drop = int(not keep)
    mature_offset = None if first_update else cold_count + tail_count - 129
    append_offset = cold_count + tail_count - drop
    unsealed_count = tail_count - drop + 1
    promoted = ((unsealed_count - 129) // 256) * 256
    return {
        "mature_offset": mature_offset,
        "shift_source": mature_offset + 1 if drop else None,
        "shift_destination": mature_offset if drop else None,
        "shift_count": 128 if drop else 0,
        "append_offset": append_offset,
        "length_after": append_offset + 1,
        "promoted_count": promoted,
        "cold_after": cold_count + promoted,
        "tail_after": unsealed_count - promoted,
    }


def _source_shape(keys, values):
    if keys.ndim != 4 or keys.shape[0] != 1 or values.shape != keys.shape or keys.shape[1] == 0:
        raise ValueError("K/V must match [1, nonzero heads, tokens, dim]")
    if keys.device != values.device or keys.dtype != values.dtype:
        raise ValueError("K/V must share dtype and device")
    if not keys.is_contiguous() or not values.is_contiguous():
        raise ValueError("source K/V must be contiguous; normalization must be charged separately")


def _snapshot(selected, protected, heads, tokens):
    if (selected.device.type != "cpu" or protected.device.type != "cpu" or
            selected.dtype != torch.bool or protected.dtype != torch.bool or
            selected.shape != (heads, tokens) or protected.shape != selected.shape):
        raise ValueError("snapshot S/P must be CPU bool [heads, total tokens]")
    if bool((protected & ~selected).any()):
        raise ValueError("protected records must be selected")
    counts_tensor = protected.sum(dim=1)
    counts = tuple(counts_tensor.tolist())
    max_count = max(counts, default=0)
    if max_count:
        expected = torch.arange(max_count).unsqueeze(0) >= (max_count - counts_tensor).unsqueeze(1)
        # The total count plus this suffix excludes any protected prefix rows.
        if not torch.equal(protected[:, -max_count:], expected):
            raise ValueError("this profile requires a contiguous protected suffix")
    return counts


class PagedKV:
    """Fixed per-head page reservations, with a compact bounded mutable tail.

    ``max_append`` is a declared capacity bound, not a future retention oracle.
    K/V page pools are [num_pages, page_size, 1, dim]. Treating heads as pseudo-
    sequences lets a paged Attention consumer use independent row lengths.
    Positions are CPU int64 tensors; ``positions`` and ``materialize`` are
    correctness helpers and are not needed by the Attention execution path.
    """

    @classmethod
    def create(cls, keys, values, selected, protected, *, max_append, page_size=256, measure=None):
        """Build the same page pool, optionally exposing diagnostic call spans.

        ``measure(label, function)`` executes and returns ``function()``. It may
        record host/device diagnostics, but must not change inputs or defer the
        function. This library adds no events, synchronization or profiler.
        """
        run = measure if measure is not None else lambda label, function: function()

        def plan_initial():
            _source_shape(keys, values)
            if page_size <= 0 or page_size % 256:
                raise ValueError("this FlashAttention profile requires page_size to be a positive multiple of 256")
            if max_append < 0:
                raise ValueError("max_append must be nonnegative")
            heads, tokens, dim = keys.shape[1:]
            window_counts = _snapshot(selected, protected, heads, tokens)
            positions = tuple(torch.where(row)[0] for row in selected)
            counts = tuple(len(row) for row in positions)
            capacity_pages = tuple(max(1, (count + max_append + page_size - 1) // page_size) for count in counts)
            starts = []
            next_page = 0
            for count in capacity_pages:
                starts.append(next_page)
                next_page += count
            return heads, tokens, dim, window_counts, positions, counts, capacity_pages, starts, next_page

        heads, tokens, dim, window_counts, positions, counts, capacity_pages, starts, next_page = run(
            "cpu_init_plan", plan_initial)
        state = cls()

        def assign_initial():
            state.page_size = page_size
            state.max_append = max_append
            state.appended = 0
            state.total_tokens = tokens
            state.heads = heads
            state.dim = dim
            state.window_counts = window_counts
            state.capacity_pages = capacity_pages
            state.page_starts = tuple(starts)
            state.initial_selected_counts = counts

        run("cpu_init_commit", assign_initial)
        shape = (next_page, page_size, 1, dim)
        state.keys, state.values = run("init_allocate", lambda: (
            torch.empty(shape, dtype=keys.dtype, device=keys.device),
            torch.empty(shape, dtype=values.dtype, device=values.device)))
        table = run("cpu_init_plan", lambda: torch.zeros((heads, max(capacity_pages)), dtype=torch.int32))
        cold, tail, tail_protected = [], [], []
        sealed = []
        state.metadata_upload_bytes = table.numel() * table.element_size() + heads * 4
        for head, pos in enumerate(positions):
            def plan_head():
                table[head, :capacity_pages[head]] = torch.arange(
                    starts[head], starts[head] + capacity_pages[head], dtype=torch.int32,
                )
                final_count = counts[head] - window_counts[head]
                cold_count = (final_count // page_size) * page_size
                cold.append(pos[:cold_count].clone())
                tail.append(pos[cold_count:].clone())
                tail_protected.append(protected[head].index_select(0, tail[-1]))
                sealed.append(cold_count // page_size)

            run("cpu_init_head", plan_head)
            if counts[head]:
                indices = run("init_index_upload", lambda: pos.to(keys.device))
                state.metadata_upload_bytes += indices.numel() * indices.element_size()
                dst_k = state._head_rows(state.keys, head, 0, counts[head])
                dst_v = state._head_rows(state.values, head, 0, counts[head])

                def gather_initial():
                    torch.index_select(keys[0, head], 0, indices, out=dst_k)
                    torch.index_select(values[0, head], 0, indices, out=dst_v)

                run("init_gather", gather_initial)
        state.block_table = run("init_table_upload", lambda: table.to(keys.device))

        def assign_positions():
            state.cold_positions = tuple(cold)
            state.tail_positions = tuple(tail)
            state.tail_protected = tuple(tail_protected)
            state.lengths_cpu = counts

        run("cpu_init_commit", assign_positions)
        state.lengths_cuda = run("init_length_upload", lambda: torch.tensor(
            counts, dtype=torch.int32, device=keys.device))

        def finish_initial():
            state.last_sealed_pages = tuple(sealed)
            state.seal_events = [
                {"total_tokens": tokens, "head": head, "sealed_pages": count, "initial": True}
                for head, count in enumerate(sealed) if count
            ]
            state.max_tail_tokens = tuple(len(row) for row in tail)
            state.max_update_rows = tuple(len(row) for row in tail)
            payload = sum(counts) * dim * keys.element_size() * 2
            state.last_copy_bytes = {"initial_payload": payload, "tail_gather": 0,
                                     "tail_concat": 0, "tail_write": 0}
            state.total_copy_bytes = dict(state.last_copy_bytes)

        run("cpu_init_commit", finish_initial)
        return state

    def _head_rows(self, pool, head, offset, count):
        start = self.page_starts[head]
        end = start + self.capacity_pages[head]
        return pool[start:end].view(-1, self.dim)[offset:offset + count]

    @property
    def cold_pages(self):
        return tuple(len(row) // self.page_size for row in self.cold_positions)

    @property
    def positions(self):
        """Materialize ordered IDs for untimed correctness checks only."""
        return tuple(torch.cat((cold, tail)) for cold, tail in zip(self.cold_positions, self.tail_positions))

    @property
    def serials(self):
        # Creation serial equals original position only in this native profile;
        # the caller still owns the request/layer/head identity namespace.
        return self.positions

    def update(self, selected, protected, new_keys, new_values, new_positions, *, measure=None):
        """Apply one exact current-Attention snapshot after previous post-hook.

        Historical rows come only from this page pool. Post-hook DROP removal
        may wait for this call, but no removed row is visible to its Attention.
        Scratch is built before tail overwrite; sealed cold pages never move.
        The caller keeps logical post commits and serial reader dependencies.
        The optional diagnostic hook follows ``create`` and adds no fences.
        """
        run = measure if measure is not None else lambda label, function: function()

        def validate():
            _source_shape(new_keys, new_values)
            heads, new_rows, dim = new_keys.shape[1:]
            if (heads != self.heads or dim != self.dim or new_keys.dtype != self.keys.dtype or
                    new_keys.device != self.keys.device):
                raise ValueError("new K/V must match the page pool")
            positions = tuple(new_positions)
            if (not positions or len(positions) != new_rows or
                    positions != tuple(range(self.total_tokens, self.total_tokens + new_rows))):
                raise ValueError("new positions must be the contiguous end of the record domain")
            if self.appended + new_rows > self.max_append:
                raise ValueError("declared append reservation exhausted")
            extent = self.total_tokens + new_rows
            protected_counts = _snapshot(selected, protected, heads, extent)
            if not bool(protected[:, self.total_tokens:].all()):
                raise ValueError("new native KV records must be protected and selected")
            if any(count > window + new_rows for count, window in zip(protected_counts, self.window_counts)):
                raise ValueError("current protected suffix exceeds the declared native window plus new records")
            return heads, new_rows, dim, positions, extent, protected_counts, torch.tensor(positions, dtype=torch.int64)

        heads, new_rows, dim, new_positions, extent, protected_counts, new_position_tensor = run(
            "cpu_validate", validate)

        def plan_heads():
            plans = []
            selected_counts = selected[:, :self.total_tokens].sum(dim=1).tolist()
            # Prepare all heads before modifying the pool, so an invalid snapshot
            # cannot partially publish a new logical state.
            for head, (cold, tail) in enumerate(zip(self.cold_positions, self.tail_positions)):
                if cold.numel() and (not bool(selected[head].index_select(0, cold).all()) or
                                     bool(protected[head].index_select(0, cold).any())):
                    raise ValueError("sealed mature KEEP records cannot be revoked or protected again")
                keep = selected[head].index_select(0, tail)
                if bool((~self.tail_protected[head] & ~keep).any()):
                    raise ValueError("mature KEEP records in the tail cannot be revoked")
                if bool((~self.tail_protected[head] & protected[head].index_select(0, tail)).any()):
                    raise ValueError("mature KEEP records in the tail cannot be protected again")
                keep_count = int(keep.sum())
                if len(cold) + keep_count != selected_counts[head]:
                    raise ValueError("a selected historical KV record is unavailable; DROP cannot resurrect")
                indices = None if keep_count == len(tail) else torch.where(keep)[0]
                retained = tail if indices is None else tail.index_select(0, indices)
                pos = torch.cat((retained, new_position_tensor))
                flags = protected[head].index_select(0, pos)
                final_count = len(pos) - protected_counts[head]
                # Ordered positions cover all selected non-cold rows, so the
                # checked global protection suffix also orders these flags.
                promote = (final_count // self.page_size) * self.page_size
                # The remaining length is final_count % page_size + protected
                # count; the checked protection bound also bounds the tail.
                plans.append((indices, pos, flags, promote))
            return plans

        plans = run("cpu_plan", plan_heads)
        pair_bytes = self.dim * self.keys.element_size() * 2
        copied = {"initial_payload": 0, "tail_gather": 0, "tail_concat": 0, "tail_write": 0}
        next_cold, next_tail, next_protected, lengths, sealed = [], [], [], [], []
        for head, (indices_cpu, pos, flags, promote) in enumerate(plans):
            cold_count = len(self.cold_positions[head])
            old_tail_count = len(self.tail_positions[head])
            old_k = self._head_rows(self.keys, head, cold_count, old_tail_count)
            old_v = self._head_rows(self.values, head, cold_count, old_tail_count)
            if indices_cpu is not None:
                indices = run("index_upload", lambda: indices_cpu.to(self.keys.device))
                self.metadata_upload_bytes += indices.numel() * indices.element_size()
                old_k, old_v = run("tail_gather", lambda: (
                    old_k.index_select(0, indices), old_v.index_select(0, indices)))
                copied["tail_gather"] += old_k.shape[0] * pair_bytes
            scratch_k, scratch_v = run("tail_concat", lambda: (
                torch.cat((old_k, new_keys[0, head]), dim=0),
                torch.cat((old_v, new_values[0, head]), dim=0)))
            count = len(pos)
            copied["tail_concat"] += count * pair_bytes

            def write_tail():
                self._head_rows(self.keys, head, cold_count, count).copy_(scratch_k)
                self._head_rows(self.values, head, cold_count, count).copy_(scratch_v)

            run("tail_write", write_tail)
            copied["tail_write"] += count * pair_bytes

            def commit_head():
                cold = self.cold_positions[head]
                next_cold.append(torch.cat((cold, pos[:promote])) if promote else cold)
                next_tail.append(pos[promote:].clone())
                next_protected.append(flags[promote:].clone())
                lengths.append(cold_count + count)
                sealed.append(promote // self.page_size)
                if promote:
                    self.seal_events.append({"total_tokens": extent, "head": head,
                                             "sealed_pages": promote // self.page_size, "initial": False})

            run("cpu_head_commit", commit_head)

        def assign_positions():
            self.cold_positions = tuple(next_cold)
            self.tail_positions = tuple(next_tail)
            self.tail_protected = tuple(next_protected)
            self.lengths_cpu = tuple(lengths)

        run("cpu_commit", assign_positions)
        run("length_upload", lambda: self.lengths_cuda.copy_(torch.tensor(lengths, dtype=torch.int32)))

        def finish_commit():
            self.metadata_upload_bytes += self.lengths_cuda.numel() * self.lengths_cuda.element_size()
            self.last_sealed_pages = tuple(sealed)
            self.max_tail_tokens = tuple(max(previous, len(current))
                                         for previous, current in zip(self.max_tail_tokens, self.tail_positions))
            self.max_update_rows = tuple(max(previous, len(plan[1])) for previous, plan in zip(self.max_update_rows, plans))
            self.last_copy_bytes = copied
            for name, count in copied.items():
                self.total_copy_bytes[name] += count
            self.appended += new_rows
            self.total_tokens = extent

        run("cpu_commit", finish_commit)
        return self

    def materialize(self):
        """Read the exact selected prefix in head order, for correctness only."""
        return tuple(torch.cat([self._head_rows(pool, h, 0, count)
                                for h, count in enumerate(self.lengths_cpu)], dim=0).unsqueeze(1)
                     for pool in (self.keys, self.values))

    def accounting(self):
        """Owned storage and logical writes; no HBM-transaction claim."""
        active_pages = sum((count + self.page_size - 1) // self.page_size for count in self.lengths_cpu)
        allocated_pages = sum(self.capacity_pages)
        live_records = sum(self.lengths_cpu)
        tail_page_empty = active_pages * self.page_size - live_records
        pair_bytes = self.dim * self.keys.element_size() * 2
        return {
            "page_size": self.page_size, "allocated_pages": allocated_pages, "active_pages": active_pages,
            "allocated_record_slots": allocated_pages * self.page_size, "live_records": live_records,
            "tail_page_empty_slots": tail_page_empty,
            "reserved_unused_page_slots": (allocated_pages - active_pages) * self.page_size,
            "kv_pool_bytes": self.keys.numel() * self.keys.element_size() * 2,
            "live_kv_payload_bytes": live_records * pair_bytes,
            "gpu_metadata_bytes": self.block_table.numel() * self.block_table.element_size() +
                                  self.lengths_cuda.numel() * self.lengths_cuda.element_size(),
            "cpu_position_bytes": sum(row.numel() * row.element_size()
                                      for row in self.cold_positions + self.tail_positions),
            "metadata_upload_payload_bytes": self.metadata_upload_bytes,
            "window_counts": list(self.window_counts), "max_append": self.max_append,
            "appended": self.appended, "cold_pages": list(self.cold_pages),
            "tail_tokens": [len(row) for row in self.tail_positions],
            "max_tail_tokens": list(self.max_tail_tokens), "max_update_rows": list(self.max_update_rows),
            "last_sealed_pages": list(self.last_sealed_pages),
            "last_logical_kv_write_bytes": dict(self.last_copy_bytes),
            "total_logical_kv_write_bytes": dict(self.total_copy_bytes),
            "scope": "fixed reservation and owned metadata; logical explicit writes, not measured HBM traffic; materialize is untimed oracle work",
        }


class NativeBatchPagedKV:
    """One native single-token task across all heads, with device-side counts.

    The producer supplies the *actual final* maturity KEEP bits, not arbitrary
    full snapshots. It owns canonical native-selection validation. This API
    can only finalize the next protected record; it cannot revoke old KEEP or
    resurrect DROP. Old readers and update/Attention use serial stream order.
    ``positions``, CPU lengths and accounting are untimed inspection helpers.
    """

    # Fixed implementation choice, not a runtime option. Local updates share
    # the page layout but never allocate the generic rebuild's index helpers.
    _uses_tail_rebuild = True

    @classmethod
    def create(cls, keys, values, selected, protected, *, max_append, page_size=256, window=128):
        _source_shape(keys, values)
        heads, tokens, dim = keys.shape[1:]
        if page_size != 256 or window != 128 or tokens < window:
            raise ValueError("native batch requires P256, W128 and at least 128 initial tokens")
        counts = _snapshot(selected, protected, heads, tokens)
        if any(count != window for count in counts):
            raise ValueError("native batch requires a complete initial protected window")
        initial = PagedKV.create(keys, values, selected, protected, max_append=max_append, page_size=page_size)
        state = cls()
        state.keys, state.values = initial.keys, initial.values
        state.block_table, state.lengths_cuda = initial.block_table, initial.lengths_cuda
        state.page_size, state.window = page_size, window
        state.heads, state.dim = heads, dim
        state.max_append, state.appended, state.total_tokens = max_append, 0, tokens
        state.page_starts, state.capacity_pages = initial.page_starts, initial.capacity_pages
        state.initial_selected_counts = initial.initial_selected_counts
        state.window_counts = counts
        device = keys.device
        state.row_bases_cuda = torch.tensor(initial.page_starts, dtype=torch.int64, device=device) * page_size
        if cls._uses_tail_rebuild:
            state.capacity_rows_cuda = torch.tensor(initial.capacity_pages, dtype=torch.int64, device=device) * page_size
        state.cold_counts_cuda = torch.tensor([len(row) for row in initial.cold_positions], dtype=torch.int64, device=device)
        state.tail_counts_cuda = torch.tensor([len(row) for row in initial.tail_positions], dtype=torch.int64, device=device)
        if cls._uses_tail_rebuild:
            state.ranks_cuda = torch.arange(page_size + window + 1, dtype=torch.int64, device=device).unsqueeze(0)
        # Original-position sidecar follows the physical record, including cold
        # pages, so independent identity checks never reconstruct it from S.
        state.position_pool = torch.full((state.keys.shape[0] * page_size,), -1, dtype=torch.int64, device=device)
        for head, (cold, tail) in enumerate(zip(initial.cold_positions, initial.tail_positions)):
            positions = torch.cat((cold, tail)).to(device)
            start = initial.page_starts[head] * page_size
            state.position_pool[start:start + len(positions)].copy_(positions)
        if cls._uses_tail_rebuild:
            state._last_written_records = state._total_written_records = 0
        state._last_promoted_cuda = state.cold_counts_cuda.clone()
        state._initial_payload = sum(initial.initial_selected_counts) * dim * keys.element_size() * 2
        # Row bases, cold/tail counts, and only for rebuild: capacity rows.
        state.metadata_upload_bytes = (initial.metadata_upload_bytes + heads * (3 + int(cls._uses_tail_rebuild)) * 8
                                       + sum(initial.initial_selected_counts) * 8)
        return state

    def update_native(self, keep_cpu, new_keys, new_values, new_position, *, call_index, mature_position, measure=None):
        """Apply one ready task; no GPU item/readback occurs in this method.

        A single H-boolean upload and one dynamic-size ``nonzero`` remain real,
        charged PyTorch costs. The latter can synchronize CUDA with the Host.
        This is a batched reference, not a fused-kernel or GPU lower bound.
        Optional ``measure(label, function)`` hooks add no library-side fences.
        """
        run = measure if measure is not None else lambda label, function: function()

        def validate():
            if (not isinstance(keep_cpu, torch.Tensor) or keep_cpu.device.type != "cpu" or
                    keep_cpu.dtype != torch.bool or keep_cpu.shape != (self.heads,)):
                raise ValueError("keep must be CPU bool [heads]")
            if call_index != self.appended + 1:
                raise ValueError("call index must be the next native update")
            if new_position != self.total_tokens:
                raise ValueError("new position must be the contiguous next original position")
            if self.appended >= self.max_append:
                raise ValueError("declared append reservation exhausted")
            expected_mature = None if self.appended == 0 else self.total_tokens - self.window - 1
            if mature_position != expected_mature:
                raise ValueError("mature position does not match the predecessor post boundary")
            if self.appended == 0 and not bool(keep_cpu.all()):
                raise ValueError("first update cannot drop a record before its post-hook")
            _source_shape(new_keys, new_values)
            if (new_keys.shape != (1, self.heads, 1, self.dim) or new_keys.dtype != self.keys.dtype or
                    new_keys.device != self.keys.device):
                raise ValueError("new K/V must match the pool and contain one record per head")

        run("cpu_update_validate", validate)
        keep_cuda = run("keep_upload", lambda: keep_cpu.to(self.keys.device))

        def plan_indices():
            nonlocal keep_cuda
            drop = (~keep_cuda).to(torch.int64)
            del keep_cuda
            retained = self.tail_counts_cuda - drop
            mature_rank = self.tail_counts_cuda - (self.window + 1)
            source_rank = self.ranks_cuda + (drop[:, None] * (self.ranks_cuda >= mature_rank[:, None]))
            source_offset = torch.minimum(self.cold_counts_cuda[:, None] + source_rank,
                                          self.capacity_rows_cuda[:, None] - 1)
            source_rows = (self.row_bases_cuda[:, None] + source_offset).flatten()
            rows, width = self.heads, self.ranks_cuda.shape[1]
            historical = self.ranks_cuda < retained[:, None]
            flat_k, flat_v = self.keys.view(-1, self.dim), self.values.view(-1, self.dim)
            return (drop, retained, mature_rank, source_rank, source_offset, source_rows,
                    rows, width, historical, flat_k, flat_v)

        (drop, retained, mature_rank, source_rank, source_offset, source_rows,
         rows, width, historical, flat_k, flat_v) = run("index_plan", plan_indices)
        # All source data is gathered before any pool write. Invalid fixed-size
        # scratch rows only read clamped addresses and are never published.
        old_k, old_v, old_pos = run("tail_gather", lambda: (
            flat_k.index_select(0, source_rows).view(rows, width, self.dim),
            flat_v.index_select(0, source_rows).view(rows, width, self.dim),
            self.position_pool.index_select(0, source_rows).view(rows, width)))
        packed_k, packed_v, packed_pos = run("tail_form", lambda: (
            torch.where(historical[:, :, None], old_k, new_keys[0]),
            torch.where(historical[:, :, None], old_v, new_values[0]),
            torch.where(historical, old_pos, new_position)))

        def plan_valid():
            count = retained + 1
            valid = self.ranks_cuda < count[:, None]
            return count, valid

        count, valid = run("valid_plan", plan_valid)
        valid_rows = run("valid_rows_sync", lambda: valid.flatten().nonzero(as_tuple=False).flatten())

        def plan_destination():
            destination = (self.row_bases_cuda[:, None] + self.cold_counts_cuda[:, None] + self.ranks_cuda).flatten()
            return destination.index_select(0, valid_rows)

        destination = run("destination_plan", plan_destination)
        # Effective destinations are unique, stay inside the original reserved
        # head regions, and begin after every pre-existing immutable cold page.
        def write_tail():
            flat_k.index_copy_(0, destination, packed_k.reshape(-1, self.dim).index_select(0, valid_rows))
            flat_v.index_copy_(0, destination, packed_v.reshape(-1, self.dim).index_select(0, valid_rows))
            self.position_pool.index_copy_(0, destination, packed_pos.flatten().index_select(0, valid_rows))

        run("tail_writeback", write_tail)

        def commit_gpu_state():
            lengths = self.cold_counts_cuda + count
            promote = torch.div(count - (self.window + 1), self.page_size, rounding_mode="floor") * self.page_size
            self.cold_counts_cuda = self.cold_counts_cuda + promote
            self.tail_counts_cuda = count - promote
            self.lengths_cuda.copy_(lengths)
            self._last_promoted_cuda = promote
            return lengths, promote

        lengths, promote = run("gpu_state_commit", commit_gpu_state)
        # nonzero already established its dynamic output size on the Host;
        # inspecting numel adds no new GPU reduction/readback for accounting.
        def commit_cpu_state():
            self._last_written_records = valid_rows.numel()
            self._total_written_records += self._last_written_records
            self.metadata_upload_bytes += keep_cpu.numel() * keep_cpu.element_size()
            self.appended += 1
            self.total_tokens += 1

        run("cpu_update_commit", commit_cpu_state)
        return self

    @property
    def lengths_cpu(self):
        return tuple(self.lengths_cuda.cpu().tolist())

    @property
    def cold_pages(self):
        return tuple((self.cold_counts_cuda // self.page_size).cpu().tolist())

    @property
    def last_sealed_pages(self):
        return tuple((self._last_promoted_cuda // self.page_size).cpu().tolist())

    @property
    def positions(self):
        return tuple(self.position_pool[start * self.page_size:start * self.page_size + length].cpu()
                     for start, length in zip(self.page_starts, self.lengths_cpu))

    @property
    def serials(self):
        return self.positions

    def materialize(self):
        lengths = self.lengths_cpu
        return tuple(torch.cat([pool[start:start + pages].view(-1, self.dim)[:length]
                                for start, pages, length in zip(self.page_starts, self.capacity_pages, lengths)],
                               dim=0).unsqueeze(1) for pool in (self.keys, self.values))

    def _copy_bytes(self, *, total):
        steps = self.appended if total else min(self.appended, 1)
        records = self._total_written_records if total else self._last_written_records
        fixed_records = steps * self.heads * self.ranks_cuda.shape[1]
        pair_bytes = self.dim * self.keys.element_size() * 2
        return {
            "initial_payload": self._initial_payload if total or not self.appended else 0,
            "tail_gather": fixed_records * pair_bytes,
            "tail_compact": fixed_records * pair_bytes,
            "tail_selected": records * pair_bytes,
            "tail_write": records * pair_bytes,
            "position_gather": fixed_records * 8,
            "position_compact": fixed_records * 8,
            "position_selected": records * 8,
            "position_write": records * 8,
        }

    @property
    def last_copy_bytes(self):
        return self._copy_bytes(total=False)

    @property
    def total_copy_bytes(self):
        return self._copy_bytes(total=True)

    def accounting(self):
        lengths, cold = self.lengths_cpu, self.cold_pages
        active_pages = sum((n + self.page_size - 1) // self.page_size for n in lengths)
        allocated_pages, live = sum(self.capacity_pages), sum(lengths)
        metadata = (self.block_table, self.lengths_cuda, self.row_bases_cuda,
                    self.cold_counts_cuda, self.tail_counts_cuda, self.position_pool, self._last_promoted_cuda)
        copies = self.total_copy_bytes
        if self._uses_tail_rebuild:
            metadata += (self.capacity_rows_cuda, self.ranks_cuda)
            source_kv, source_position = copies["tail_gather"], copies["position_gather"]
        else:
            source_kv, source_position = copies["tail_stage"], copies["position_stage"]
        return {
            "page_size": self.page_size, "allocated_pages": allocated_pages, "active_pages": active_pages,
            "allocated_record_slots": allocated_pages * self.page_size, "live_records": live,
            "tail_page_empty_slots": active_pages * self.page_size - live,
            "reserved_unused_page_slots": (allocated_pages - active_pages) * self.page_size,
            "kv_pool_bytes": self.keys.numel() * self.keys.element_size() * 2,
            "live_kv_payload_bytes": live * self.dim * self.keys.element_size() * 2,
            "gpu_metadata_bytes": sum(x.numel() * x.element_size() for x in metadata),
            "cpu_position_bytes": 0, "metadata_upload_payload_bytes": self.metadata_upload_bytes,
            "logical_tail_source_read_payload_bytes": source_kv,
            "logical_position_source_read_payload_bytes": source_position,
            "window_counts": list(self.window_counts), "max_append": self.max_append,
            "appended": self.appended, "cold_pages": list(cold),
            "tail_tokens": [n - c * self.page_size for n, c in zip(lengths, cold)],
            "last_sealed_pages": list(self.last_sealed_pages),
            "last_logical_kv_write_bytes": self.last_copy_bytes,
            "total_logical_kv_write_bytes": copies,
            "scope": "native H-head task; fixed 385-row scratch plus valid-row selection/pool writes; logical payload counters include padded/duplicate source requests, not HBM traffic; inspection reads only outside timing",
        }


class NativeLocalPagedKV(NativeBatchPagedKV):
    """Opt-in three-kernel update, reusing B's page layout and identity sidecar.

    H8/D128/BF16, P256/W128, one new row/head and one owning CUDA stream.
    No changes to B's execution path, arbitrary selection updates or Attention.
    Inputs must be ready on the owning stream and new KV must not alias mutable
    pool/scratch storage.
    As in B, inspection/accounting may read back; update never reads GPU counts.
    """

    _uses_tail_rebuild = False

    @classmethod
    def create(cls, keys, values, selected, protected, *, max_append, page_size=256, window=128):
        _source_shape(keys, values)
        if keys.device.type != "cuda" or keys.dtype != torch.bfloat16 or (keys.shape[1], keys.shape[-1]) != (8, 128):
            raise ValueError("local Triton update requires CUDA BF16 H8/D128")
        if torch.cuda.current_device() != keys.device.index:
            raise ValueError("local Triton update requires the matching current CUDA device")
        kernels = _load_local_kernels()
        state = super().create(keys, values, selected, protected, max_append=max_append,
                               page_size=page_size, window=window)
        state._kernels = kernels
        state._owner_stream = torch.cuda.current_stream(keys.device)
        shape = (state.heads, 128, state.dim)
        state.scratch_keys = torch.empty(shape, dtype=keys.dtype, device=keys.device)
        state.scratch_values = torch.empty_like(state.scratch_keys)
        state.scratch_positions = torch.empty((state.heads, 128), dtype=torch.int64, device=keys.device)
        state.keep_cuda = torch.empty(state.heads, dtype=torch.bool, device=keys.device)
        state._last_drop_count = state._total_drop_count = 0
        return state

    def update_native(self, keep_cpu, new_keys, new_values, new_position, *, call_index, mature_position, measure=None):
        run = measure if measure is not None else lambda label, function: function()

        def validate():
            if (not isinstance(keep_cpu, torch.Tensor) or keep_cpu.device.type != "cpu" or
                    keep_cpu.dtype != torch.bool or keep_cpu.shape != (self.heads,)):
                raise ValueError("keep must be CPU bool [heads]")
            if call_index != self.appended + 1 or new_position != self.total_tokens:
                raise ValueError("call index and new position must follow the current native cache")
            if self.appended >= self.max_append:
                raise ValueError("declared append reservation exhausted")
            expected = None if self.appended == 0 else self.total_tokens - 129
            if mature_position != expected:
                raise ValueError("mature position does not match the predecessor post boundary")
            if self.appended == 0 and not bool(keep_cpu.all()):
                raise ValueError("first update cannot drop before its post-hook")
            _source_shape(new_keys, new_values)
            if (new_keys.shape != (1, self.heads, 1, self.dim) or new_keys.dtype != self.keys.dtype or
                    new_keys.device != self.keys.device):
                raise ValueError("new K/V must match the pool and contain one record per head")
            if (torch.cuda.current_device() != self.keys.device.index or
                    torch.cuda.current_stream(self.keys.device) != self._owner_stream):
                raise ValueError("local update must use its owning device and CUDA stream")
            mutable = (self.keys, self.values, self.position_pool,
                       self.scratch_keys, self.scratch_values, self.scratch_positions)
            storage = {x.untyped_storage().data_ptr() for x in mutable}
            if any(x.untyped_storage().data_ptr() in storage for x in (new_keys, new_values)):
                raise ValueError("new K/V must not alias mutable pool/scratch storage")
            return keep_cpu.tolist().count(False)

        drops = run("cpu_local_validate", validate)
        run("keep_upload", lambda: self.keep_cuda.copy_(keep_cpu))
        run("local_stage_drop", lambda: self._kernels.stage_drop(self))
        run("local_write_append", lambda: self._kernels.write_append(self, new_keys, new_values, new_position))
        run("local_commit_counts", lambda: self._kernels.commit_counts(self))
        self._last_drop_count = drops
        self._total_drop_count += drops
        self.metadata_upload_bytes += keep_cpu.numel()
        self.appended += 1
        self.total_tokens += 1
        return self

    def _copy_bytes(self, *, total):
        steps = self.appended if total else min(self.appended, 1)
        shifts = 128 * (self._total_drop_count if total else self._last_drop_count)
        appends = steps * self.heads
        pair_bytes = self.dim * self.keys.element_size() * 2
        return {
            "initial_payload": self._initial_payload if total or not self.appended else 0,
            "tail_stage": shifts * pair_bytes, "tail_shift": shifts * pair_bytes,
            "append": appends * pair_bytes,
            "position_stage": shifts * 8, "position_shift": shifts * 8, "position_append": appends * 8,
        }

    def accounting(self):
        data = super().accounting()
        scratch = (self.scratch_keys, self.scratch_values, self.scratch_positions)
        data.update(
            gpu_metadata_bytes=data["gpu_metadata_bytes"] + self.keep_cuda.numel(),
            scratch_bytes=sum(x.numel() * x.element_size() for x in scratch),
            scope="local three-kernel update; fixed reusable 128-row/head scratch; KEEP never copies old KV; source/staging/pool writes are logical payload counts, not HBM traffic; inspection only outside execution")
        return data
