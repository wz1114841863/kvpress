#!/usr/bin/env python3
"""Check and independently measure a bounded paged KV lifecycle.

Every candidate builds and updates its own backing from initial K/V and actual
new K/V. Future dense GPU sources are never preloaded. Full-KV is an execution
control on the saved sparse-model trajectory, not a separate model generation.
"""

from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from pathlib import Path
import sys
import time

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.run_kvzap_software_loop import iter_native_frames, load_research
from tools.run_kvzap_gather_baseline import environment, summarize


PATHS = ("full", "boolean", "index", "tensor_concat", "paged")
EXECUTION_MODE = "isolated_candidate_v1"
BATCH_PATHS = ("full", "index", "paged", "batch_paged")
BATCH_EXECUTION_MODE = "native_batch_lifecycle_v1"
CONTIGUOUS_PATHS = ("contiguous_torch", "contiguous_helper")
HELPER_PATHS = ("full", "index", "batch_paged", "contiguous_helper")
HELPER_EXECUTION_MODE = "native_contiguous_helper_v1"


class DenseSource:
    """A private, fixed-capacity source; append never copies old records."""

    def __init__(self, keys, values, max_append, *, measure=None):
        run = measure if measure is not None else lambda label, function: function()
        self.heads, self.tokens, self.dim = keys.shape[1:]
        self.capacity = self.tokens + max_append
        shape = (self.heads, self.capacity, 1, self.dim)

        def allocate():
            self.keys = torch.empty(shape, device=keys.device, dtype=keys.dtype)
            self.values = torch.empty_like(self.keys)

        def copy_initial():
            self.keys[:, :self.tokens, 0].copy_(keys[0])
            self.values[:, :self.tokens, 0].copy_(values[0])

        run("init_allocate", allocate)
        run("init_source_copy", copy_initial)
        self.lengths_cuda = run("init_length_upload", lambda: torch.full(
            (self.heads,), self.tokens, device=keys.device, dtype=torch.int32))
        self.mask = None
        self.copy_bytes = {"source_initial": keys.numel() * keys.element_size() * 2,
                           "source_append": 0, "gather": 0}

    def append(self, keys, values, positions):
        rows = keys.shape[2]
        if tuple(positions) != tuple(range(self.tokens, self.tokens + rows)):
            raise ValueError("source append must preserve contiguous original record identities")
        if self.tokens + rows > self.capacity:
            raise ValueError("dense source exceeds declared append capacity")
        self.keys[:, self.tokens:self.tokens + rows, 0].copy_(keys[0])
        self.values[:, self.tokens:self.tokens + rows, 0].copy_(values[0])
        self.tokens += rows
        self.lengths_cuda.fill_(self.tokens)
        self.copy_bytes["source_append"] += keys.numel() * keys.element_size() * 2

    def selected_mask(self, selected_cpu):
        if selected_cpu.shape != (self.heads, self.tokens) or selected_cpu.dtype != torch.bool:
            raise ValueError("selection differs from the current dense source domain")
        if self.mask is None:
            self.mask = torch.empty((self.heads, self.capacity), device=self.keys.device, dtype=torch.bool)
        # Capacity gaps between heads are explicitly false, never interpreted as
        # records. Mask allocation, clearing and upload belong to this candidate.
        self.mask.zero_()
        self.mask[:, :self.tokens].copy_(selected_cpu.to(self.keys.device))
        return self.mask

    def gather(self, selected_cpu, path, ops):
        mask = self.selected_mask(selected_cpu)
        rows_k = self.keys.view(-1, self.dim)
        rows_v = self.values.view_as(rows_k)
        if path == "boolean":
            packed = ops.boolean_gather(rows_k, rows_v, mask.flatten())
        else:
            packed = ops.index_gather(rows_k, rows_v, ops.selection_indices(mask.flatten()))
        self.copy_bytes["gather"] += packed[0].numel() * packed[0].element_size() * 2
        return packed, ops.prepare_attention_metadata(mask)

    def materialize(self):
        # Oracle/readback only. Full-KV Attention reads the capacity backing
        # directly via with_kvcache, without this active-prefix copy.
        return tuple(x[:, :self.tokens, 0].reshape(-1, self.dim).unsqueeze(1)
                     for x in (self.keys, self.values))

    def accounting(self):
        pair_bytes = self.dim * self.keys.element_size() * 2
        return {"capacity_tokens_per_head": self.capacity, "live_tokens_per_head": self.tokens,
                "kv_pool_bytes": self.keys.numel() * self.keys.element_size() * 2,
                "live_kv_payload_bytes": self.heads * self.tokens * pair_bytes,
                "unused_kv_slots": self.heads * (self.capacity - self.tokens),
                "metadata_bytes": self.lengths_cuda.numel() * self.lengths_cuda.element_size() +
                                  (0 if self.mask is None else self.mask.numel()),
                "logical_kv_write_bytes": dict(self.copy_bytes)}


def consumer_probe():
    """Synthetic API probe; raw random vectors stand for already-rotated Q/K."""
    attention = load_research("sparse_kv_attention")
    torch.manual_seed(20261117)
    heads, groups, dim, page = 8, 4, 128, 256
    lengths = (1, 127, 128, 129, 255, 256, 257, 513)
    tokens = max(lengths)
    query = (torch.randn(1, heads * groups, 1, dim) * 0.25).to("cuda", torch.bfloat16)
    keys = (torch.randn(1, heads, tokens, dim) * 0.25).to("cuda", torch.bfloat16)
    values = torch.randn_like(keys)
    mask = torch.arange(tokens).unsqueeze(0) < torch.tensor(lengths).unsqueeze(1)
    per_head_pages = (tokens + page - 1) // page
    # One unused column ensures the actual table handed to FA is row-strided.
    table_cpu = torch.randperm(heads * (per_head_pages + 1)).reshape(heads, per_head_pages + 1)
    table = table_cpu.to("cuda", torch.int32)
    pools = [torch.full((table.numel(), page, 1, dim), float("nan"), device="cuda", dtype=keys.dtype)
             for _ in range(2)]
    for head, length in enumerate(lengths):
        for rank in range((length + page - 1) // page):
            start, end = rank * page, min(length, (rank + 1) * page)
            for source, pool in zip((keys, values), pools):
                pool[int(table_cpu[head, rank]), :end - start, 0].copy_(source[0, head, start:end])
    before = [pool.clone() for pool in pools]
    packed = tuple(torch.cat([source[0, h, :length] for h, length in enumerate(lengths)]).unsqueeze(1)
                   for source in (keys, values))
    lengths_cuda = torch.tensor(lengths, dtype=torch.int32, device="cuda")
    results = {}
    for consumer in ("varlen", "kvcache"):
        output = attention.flash_paged_attention(query, *pools, table, lengths_cuda, dim ** -0.5,
                                                 consumer=consumer)
        results["paged_" + consumer] = attention.validate_attention(
            query, keys, values, mask, *packed, lengths, dim ** -0.5, actual_output=output)
        # Equal NaNs mark unused slots. Compare representations so modifications
        # to either valid rows or poisoned padding are visible.
        if not all(torch.equal(a.view(torch.int16), b.view(torch.int16)) for a, b in zip(pools, before)):
            raise AssertionError("readonly paged Consumer modified K/V storage")
    dense = tuple(source[0].unsqueeze(2).contiguous() for source in (keys, values))
    output = attention.flash_dense_cache_attention(query, *dense, lengths_cuda, dim ** -0.5)
    results["dense_kvcache"] = attention.validate_attention(
        query, keys, values, mask, *packed, lengths, dim ** -0.5, actual_output=output)
    results["dense_varlen"] = attention.validate_attention(
        query, keys, values, mask, *packed, lengths, dim ** -0.5)
    return {"status": "PASS", "source": "synthetic component probe, not model evidence",
            "lengths": lengths, "page_size": page, "random_page_ids": True,
            "unused_slots_poisoned": True, "readonly_storage_exact": True, "results": results}


def _check_positions(actual, selected):
    expected = tuple(torch.where(row)[0] for row in selected)
    if len(actual) != len(expected) or not all(torch.equal(a, b) for a, b in zip(actual, expected)):
        raise AssertionError("candidate record identities/original positions differ from raw selection")


def check_layer(evidence, layer_id, steps, consumer):
    ref = load_research("sparse_kv")
    ops = load_research("sparse_kv_gather")
    attention = load_research("sparse_kv_attention")
    persistent = load_research("sparse_kv_persistent")
    paged = load_research("sparse_kv_paged")
    iterator = iter_native_frames(evidence, layer_id)
    first = next(iterator)
    heads = first["keys"].shape[1]
    adapter = ref.NativeKVzapAdapter(evidence["sequence_instance"], layer_id, heads)
    adapter.observe_attention(total_tokens=first["keys"].shape[2], new_positions=first["new_positions"],
                              masked_indices=first["masked_before"])
    post = adapter.observe_post_hook(**first["post_hook"])
    initial_k, initial_v = (first[name].to("cuda").contiguous() for name in ("keys", "values"))
    sources = {name: DenseSource(initial_k, initial_v, steps) for name in ("full", "boolean", "index")}
    packed = persistent.pack_initial(initial_k, initial_v, post.selected, position_mode="tensor")
    packed_copies = dict(packed.copy_bytes)
    pages = paged.PagedKV.create(initial_k, initial_v, post.selected, post.protected,
                                max_append=steps, page_size=256)
    initial_paged = pages.materialize()
    _check_positions(pages.positions, post.selected)
    if not torch.equal(initial_paged[0], packed.keys) or not torch.equal(initial_paged[1], packed.values):
        raise AssertionError("initial paged K/V differ from post-prefill selection")
    del initial_paged, initial_k, initial_v
    page_pointers = pages.keys.data_ptr(), pages.values.data_ptr()
    results = []
    for frame in iterator:
        call = frame["call_index"]
        if call > steps:
            break
        tokens = frame["keys"].shape[2]
        current = adapter.observe_attention(total_tokens=tokens, new_positions=frame["new_positions"],
                                             masked_indices=frame["masked_before"])
        selected, protected = current.selected, current.protected
        if not torch.equal(selected, frame["selected"]) or not torch.equal(protected, frame["protected"]):
            raise AssertionError("canonical current snapshot differs from raw native input")
        new_positions = tuple(frame["new_positions"].reshape(-1).tolist())
        new_k, new_v = (frame[name][:, :, -len(new_positions):].to("cuda").contiguous()
                        for name in ("keys", "values"))
        query = frame["query"].to("cuda")
        scale = frame["scale"]
        for source in sources.values():
            source.append(new_k, new_v, new_positions)
        selectors = persistent.transition_selection(packed.positions, selected, new_positions)
        packed = persistent.update_packed(packed, selectors, new_k, new_v, new_positions)
        for key, value in packed.copy_bytes.items():
            packed_copies[key] = packed_copies.get(key, 0) + value
        _check_positions(packed.positions, selected)
        old_cold = []
        # Correctness witnesses, excluded from any future performance window.
        for head, count in enumerate(pages.cold_pages):
            ids = pages.block_table[head, :count].long()
            old_cold.append((ids, pages.keys.index_select(0, ids).clone(),
                             pages.values.index_select(0, ids).clone()))
        pages.update(selected, protected, new_k, new_v, new_positions)
        if page_pointers != (pages.keys.data_ptr(), pages.values.data_ptr()):
            raise AssertionError("paged pool changed allocation during bounded append")
        for ids, old_k, old_v in old_cold:
            if not torch.equal(pages.keys.index_select(0, ids), old_k) or not torch.equal(pages.values.index_select(0, ids), old_v):
                raise AssertionError("previously sealed cold page was modified")
        _check_positions(pages.positions, selected)
        paged_k, paged_v = pages.materialize()
        if not torch.equal(paged_k, packed.keys) or not torch.equal(paged_v, packed.values):
            raise AssertionError("paged data differ from persistent same-set control")
        # Raw dense source is staged only for this numerical oracle. Runtime
        # candidates never receive historical records from it after initialize.
        raw_k, raw_v = (frame[name].to("cuda").contiguous() for name in ("keys", "values"))
        checks = {}
        full_mask = torch.ones_like(selected)
        full_k, full_v = sources["full"].materialize()
        output = attention.flash_dense_cache_attention(query, sources["full"].keys, sources["full"].values,
                                                        sources["full"].lengths_cuda, scale)
        checks["full"] = attention.validate_attention(query, raw_k, raw_v, full_mask, full_k, full_v,
                                                       (tokens,) * heads, scale, actual_output=output)
        for name in ("boolean", "index"):
            (k, v), metadata = sources[name].gather(selected, name, ops)
            output = ops.flash_attention_prepared(query, k, v, *metadata, scale)
            checks[name] = attention.validate_attention(query, raw_k, raw_v, selected, k, v,
                                                         tuple(map(int, selected.sum(1))), scale,
                                                         actual_output=output)
        packed_mask = selected.to("cuda")
        metadata = ops.prepare_attention_metadata(packed_mask)
        output = ops.flash_attention_prepared(query, packed.keys, packed.values, *metadata, scale)
        checks["tensor_concat"] = attention.validate_attention(query, raw_k, raw_v, selected,
            packed.keys, packed.values, packed.lengths, scale, actual_output=output)
        output = attention.flash_paged_attention(query, pages.keys, pages.values, pages.block_table,
                                                  pages.lengths_cuda, scale, consumer=consumer)
        checks["paged"] = attention.validate_attention(query, raw_k, raw_v, selected, paged_k, paged_v,
                                                        pages.lengths_cpu, scale, actual_output=output)
        again = attention.flash_paged_attention(query, pages.keys, pages.values, pages.block_table,
                                                 pages.lengths_cuda, scale, consumer=consumer)
        if not torch.equal(output, again):
            raise AssertionError("two reads of unchanged paged cache produced different outputs")
        post = adapter.observe_post_hook(**frame["post_hook"])
        if not torch.equal(post.selected, frame["post_selected"]) or not torch.equal(post.protected, frame["post_protected"]):
            raise AssertionError("post-hook commit differs from native selection")
        # No physical update at post-hook: next current input must inherit this
        # exact state; no speculative cleanup for a nonexistent N+1 is charged.
        results.append({"call_index": call, "query_position": frame["query_position"],
                        "snapshot_version": current.version, "supersedes": current.supersedes,
                        "protected_counts": protected.sum(1).tolist(),
                        "post_protected_counts": post.protected.sum(1).tolist(),
                        "lengths": list(pages.lengths_cpu), "sealed_pages": list(pages.last_sealed_pages),
                        "cold_immutable": True, "positions_exact": True, "paged_two_reads_exact": True,
                        "checks": checks})
        del raw_k, raw_v, paged_k, paged_v, full_k, full_v, old_cold
        if call in {4, 128, 129, 130, 256, 257}:
            print(json.dumps({"checkpoint": "PASS", "layer": layer_id, "call": call}), flush=True)
    if len(results) != steps:
        raise ValueError("input does not cover the complete requested trajectory")
    torch.cuda.synchronize()
    events = ref.audit_native_lifecycle_events(evidence, layer_id, steps=steps, target_births=128)
    return {"layer": layer_id, "decode_steps": steps, "results": results, "events": events,
            "dense_sources": {name: source.accounting() for name, source in sources.items()},
            "tensor_concat_copy_bytes": packed_copies, "paged_accounting": pages.accounting(),
            "paged_seal_events": pages.seal_events}


def candidate_modules():
    return {name: load_research(module) for name, module in (
        ("attention", "sparse_kv_attention"), ("ops", "sparse_kv_gather"),
        ("persistent", "sparse_kv_persistent"), ("paged", "sparse_kv_paged"))}


def prepare_layer(evidence, layer_id, steps, device="cuda", *, native_post_events=False):
    """Stage only common initial K/V and actual Q/new-KV deltas, never backings.

    Canonical frontend/Adapter checks and input H2D are common, untimed work.
    Each candidate's own masks, indices and metadata uploads stay in its step.
    """
    ref = load_research("sparse_kv")
    frames = iter_native_frames(evidence, layer_id)
    first = next(frames)
    heads = first["keys"].shape[1]
    adapter = ref.NativeKVzapAdapter(evidence["sequence_instance"], layer_id, heads)
    adapter.observe_attention(total_tokens=first["keys"].shape[2], new_positions=first["new_positions"],
                              masked_indices=first["masked_before"])
    post = adapter.observe_post_hook(**first["post_hook"])
    initial = {"keys": first["keys"].to(device).contiguous(),
               "values": first["values"].to(device).contiguous(),
               "selected": post.selected, "protected": post.protected, "post_version": post.version}
    if initial["keys"].dtype != torch.bfloat16 or initial["values"].dtype != torch.bfloat16:
        raise ValueError("this execution protocol requires the original BF16 K/V")
    rows = []
    for frame in frames:
        call = frame["call_index"]
        if call > steps:
            break
        current = adapter.observe_attention(total_tokens=frame["keys"].shape[2],
                                             new_positions=frame["new_positions"],
                                             masked_indices=frame["masked_before"])
        post = adapter.observe_post_hook(**frame["post_hook"])
        if (not torch.equal(current.selected, frame["selected"]) or
                not torch.equal(current.protected, frame["protected"]) or
                not torch.equal(post.selected, frame["post_selected"])):
            raise AssertionError("common input differs from the native snapshot chain")
        positions = tuple(frame["new_positions"].reshape(-1).tolist())
        rows.append({"call_index": call, "query": frame["query"].to(device),
                     "new_keys": frame["keys"][:, :, -len(positions):].to(device).contiguous(),
                     "new_values": frame["values"][:, :, -len(positions):].to(device).contiguous(),
                     "new_positions": positions, "selected_cpu": current.selected,
                     "protected_cpu": current.protected, "post_selected_cpu": post.selected,
                     "post_version": post.version, "scale": frame["scale"]})
        if native_post_events:
            # Retain the recorded output by reference only. Candidate-specific
            # checking/conversion/stack/upload belongs to measured initialization.
            rows[-1]["native_post_hook"] = frame["post_hook"]
    if len(rows) != steps:
        raise ValueError("input does not cover the requested complete execution")
    return {"layer": layer_id, "initial": initial, "steps": rows, "max_append": steps,
            "consumer": "varlen"}


def initialize_candidate(layer, path, modules):
    initial = layer["initial"]
    if path in {"full", "boolean", "index"}:
        state = DenseSource(initial["keys"], initial["values"], layer["max_append"])
        copied = state.copy_bytes
    elif path == "tensor_concat":
        state = modules["persistent"].pack_initial(initial["keys"], initial["values"],
                                                   initial["selected"], position_mode="tensor")
        copied = dict(state.copy_bytes)
    elif path == "paged":
        state = modules["paged"].PagedKV.create(initial["keys"], initial["values"],
            initial["selected"], initial["protected"], max_append=layer["max_append"], page_size=256)
        copied = state.total_copy_bytes
    else:
        raise ValueError("unknown candidate path")
    return {"path": path, "state": state, "copy_bytes": copied,
            "consumer": layer["consumer"], "post_version": initial.get("post_version"),
            "post_selected_cpu": initial["selected"]}


def candidate_step(runtime, step, modules, observe=None):
    """Exactly one candidate; only the optional untimed observer sees readback.

    Gather K/V and metadata are local, so they are not retained into the next
    step. Cache lifetimes follow the same CUDA stream as their Attention reads.
    """
    path, state = runtime["path"], runtime["state"]
    attention, ops = modules["attention"], modules["ops"]
    selected, prepared = step["selected_cpu"], None
    if path in {"full", "boolean", "index"}:
        state.append(step["new_keys"], step["new_values"], step["new_positions"])
        if path == "full":
            output = attention.flash_dense_cache_attention(step["query"], state.keys, state.values,
                                                            state.lengths_cuda, step["scale"])
        else:
            prepared, metadata = state.gather(selected, path, ops)
            output = ops.flash_attention_prepared(step["query"], *prepared, *metadata, step["scale"])
    elif path == "tensor_concat":
        persistent = modules["persistent"]
        selectors = persistent.transition_selection(state.positions, selected, step["new_positions"])
        runtime["state"] = persistent.update_packed(state, selectors, step["new_keys"], step["new_values"],
                                                     step["new_positions"])
        # Do not keep the old packed backing alive throughout the next FA call.
        del state
        state = runtime["state"]
        for name, count in state.copy_bytes.items():
            runtime["copy_bytes"][name] = runtime["copy_bytes"].get(name, 0) + count
        metadata = ops.prepare_attention_metadata(selected.to(state.keys.device))
        output = ops.flash_attention_prepared(step["query"], state.keys, state.values, *metadata, step["scale"])
    else:
        state.update(selected, step["protected_cpu"], step["new_keys"], step["new_values"], step["new_positions"])
        output = attention.flash_paged_attention(step["query"], state.keys, state.values, state.block_table,
            state.lengths_cuda, step["scale"], consumer=runtime["consumer"])
    runtime["post_version"] = step["post_version"]
    runtime["post_selected_cpu"] = step["post_selected_cpu"]
    if observe is not None:
        observe(runtime, step, output, prepared)
    return output


def run_candidate_sequence(layer, path, n, modules, checkpoint=None, observe=None):
    if n < 0 or n > len(layer["steps"]):
        raise ValueError("execution prefix exceeds the prepared real inputs")
    runtime = initialize_candidate(layer, path, modules)
    if checkpoint is not None:
        checkpoint(0)
    output = None
    for number, step in enumerate(layer["steps"][:n], 1):
        output = None
        output = candidate_step(runtime, step, modules, observe)
        if checkpoint is not None:
            checkpoint(number)
    return {"runtime": runtime, "output": output}


def candidate_accounting(runtime):
    state = runtime["state"]
    if runtime["path"] == "tensor_concat" or runtime["path"] in CONTIGUOUS_PATHS:
        data = {"kv_pool_bytes": state.keys.numel() * state.keys.element_size() * 2,
                "cpu_position_bytes": sum(row.numel() * row.element_size() for row in state.positions),
                "lengths": list(state.lengths)}
        if runtime["path"] in CONTIGUOUS_PATHS:
            data.update(gpu_metadata_bytes=sum(x.numel() * x.element_size() for x in
                                               (runtime["cu_q"], runtime["cu_k"])),
                        cumulative_upload_payload_bytes=dict(runtime["upload_bytes"]))
    else:
        data = state.accounting()
    canonical = runtime["post_selected_cpu"].sum(1).tolist()
    return {**data, "cumulative_logical_kv_write_bytes": dict(runtime["copy_bytes"]),
            "last_committed_post_version": runtime["post_version"],
            "canonical_sparse_post_selected_counts": canonical,
            "logical_post_selected_counts": ([state.tokens] * state.heads if runtime["path"] == "full" else canonical),
            "boundary": "physical cache is last current-Attention set; logical post committed; no N+1 compaction"}


def validate_isolated_layer(evidence, layer, modules, *, paths=None, runner=None, cold_witness=False):
    """Validate the actual measured functions, one candidate at a time."""
    attention = modules["attention"]
    output = {"layer": layer["layer"], "paths": {}}
    paths = PATHS if paths is None else paths
    run = run_candidate_sequence if runner is None else runner
    for path in paths:
        frames = iter_native_frames(evidence, layer["layer"])
        next(frames)
        checks = []
        witnesses = []
        previous_post = [layer["initial"]["post_version"]]

        def observe(runtime, step, actual, prepared):
            raw = next(frames)
            if raw["call_index"] != step["call_index"]:
                raise AssertionError("validation oracle is not at the executed native boundary")
            keys, values = (raw[name].to(actual.device).contiguous() for name in ("keys", "values"))
            state = runtime["state"]
            selected = step["selected_cpu"]
            if path == "full":
                selected = torch.ones_like(selected)
                packed = state.materialize()
                lengths = (state.tokens,) * state.heads
            elif path in {"boolean", "index"}:
                packed = prepared
                lengths = tuple(int(row.sum()) for row in selected)
            elif path == "tensor_concat" or path in CONTIGUOUS_PATHS:
                _check_positions(state.positions, selected)
                packed, lengths = (state.keys, state.values), state.lengths
                if path in CONTIGUOUS_PATHS:
                    expected_cu = [0]
                    for count in lengths:
                        expected_cu.append(expected_cu[-1] + count)
                    if (runtime["cu_k"].cpu().tolist() != expected_cu or
                            runtime["cu_q"].cpu().tolist() != list(range(len(lengths) + 1))):
                        raise AssertionError("continuous Attention offsets differ from physical records")
            else:
                _check_positions(state.positions, selected)
                packed, lengths = state.materialize(), state.lengths_cpu
            if cold_witness and path in {"paged", "batch_paged", "local_paged"}:
                for start, count, old_k, old_v in witnesses:
                    if (not torch.equal(state.keys[start:start + count], old_k) or
                            not torch.equal(state.values[start:start + count], old_v)):
                        raise AssertionError("sealed cold pages changed during update")
                witnesses.clear()
                witnesses.extend((start, count, state.keys[start:start + count].clone(),
                                  state.values[start:start + count].clone())
                                 for start, count in zip(state.page_starts, state.cold_pages))
            if path in {"batch_paged", "local_paged"} or path in CONTIGUOUS_PATHS:
                task = runtime["last_task"]
                expected_mature = (None if step["call_index"] == 1 else
                                   layer["initial"]["keys"].shape[2] + step["call_index"] - 130)
                if (task["mature_position"] != expected_mature or
                        task["predecessor_post_version"] != previous_post[0]):
                    raise AssertionError("batch task does not follow its predecessor post boundary")
                if expected_mature is not None and not torch.equal(task["keep_cpu"], selected[:, expected_mature]):
                    raise AssertionError("batch task changed the actual native retention decision")
            previous_post[0] = step["post_version"]
            stats = attention.validate_attention(step["query"], keys, values, selected, *packed,
                                                  lengths, step["scale"], actual_output=actual)
            checks.append({"call_index": step["call_index"], **stats})

        result = run(layer, path, len(layer["steps"]), modules, observe=observe)
        torch.cuda.synchronize()
        output["paths"][path] = {"status": "PASS", "checks": checks,
                                  "accounting": batch_accounting(result["runtime"]) if path in {"batch_paged", "local_paged"} else candidate_accounting(result["runtime"])}
        del result
        gc.collect()
        torch.cuda.empty_cache()
    output["events"] = load_research("sparse_kv").audit_native_lifecycle_events(
        evidence, layer["layer"], steps=len(layer["steps"]), target_births=128)
    return output


def balanced_orders(names, trials):
    names = tuple(names)
    if len(names) < 2 or len(set(names)) != len(names):
        raise ValueError("comparison requires distinct candidate paths")
    cycle = [names[i:] + names[:i] for i in range(len(names))]
    cycle += [order[::-1] for order in cycle]
    return [cycle[i % len(cycle)] for i in range(trials)]


def measure_sequences(layer, prefixes, modules, warmup, trials, *, paths=None, runner=None, orders=None, accounting=None):
    """Cold allocator per sample, fresh state, common cumulative barriers."""
    paths = PATHS if paths is None else tuple(paths)
    run = run_candidate_sequence if runner is None else runner
    account = candidate_accounting if accounting is None else accounting
    orders = balanced_orders(paths, trials) if orders is None else orders
    if len(orders) != trials:
        raise ValueError("measurement orders must cover every trial")
    for _ in range(warmup):
        for path in paths:
            result = run(layer, path, max(prefixes), modules)
            del result
    torch.cuda.synchronize()
    events = {(trial, path): [torch.cuda.Event(enable_timing=True) for _ in range(len(prefixes) + 2)]
              for trial in range(trials) for path in paths}
    for group in events.values():
        for event in group:
            event.record()
    torch.cuda.synchronize()
    groups = []
    samples = {path: {n: [] for n in prefixes} for path in paths}
    initialization = {path: [] for path in paths}
    for trial, order in enumerate(orders):
        group = {"trial_index": trial, "order": list(order), "samples": []}
        for path in order:
            gc.collect()
            torch.cuda.synchronize()
            torch.cuda.empty_cache()
            group_events = events[trial, path]
            group_events[0].record()
            utc_start = time.time_ns()
            before = time.perf_counter_ns()
            rows = []
            init = []

            def checkpoint(number):
                if number != 0 and number not in prefixes:
                    return
                event = group_events[1 if number == 0 else prefixes.index(number) + 2]
                event.record()
                event.synchronize()
                elapsed_ns = time.perf_counter_ns() - before
                row = {"decode_calls": number, "utc_start_ns": utc_start, "utc_end_ns": time.time_ns(),
                       "wall_elapsed_ns": elapsed_ns, "synchronized_wall_us": elapsed_ns / 1000,
                       "cuda_interval_us": group_events[0].elapsed_time(event) * 1000}
                if number == 0:
                    init.append(row)
                    initialization[path].append(row)
                else:
                    rows.append(row)
                    samples[path][number].append(row)

            result = run(layer, path, max(prefixes), modules, checkpoint)
            if len(init) != 1 or [row["decode_calls"] for row in rows] != prefixes:
                raise AssertionError("candidate did not produce every requested real checkpoint")
            # Every checkpoint has synchronized. Stats do not enter later
            # cumulative intervals, and no output/cache is stored in the report.
            stats = account(result["runtime"])
            group["samples"].append({"path": path, "initialization": init[0], "prefixes": rows,
                                      "accounting": stats})
            del result
        groups.append(group)
    summaries = {path: [{"decode_calls": n,
                         "synchronized_wall_us": summarize([x["synchronized_wall_us"] for x in rows]),
                         "cuda_interval_us": summarize([x["cuda_interval_us"] for x in rows]),
                         "average_wall_us_per_decode": summarize([x["synchronized_wall_us"] / n for x in rows])}
                        for n, rows in data.items()] for path, data in samples.items()}
    initial = {path: {key: summarize([row[key] for row in rows])
                     for key in ("synchronized_wall_us", "cuda_interval_us")}
               for path, rows in initialization.items()}
    return summaries, groups, initial


def memory_sequence(layer, path, n, modules, *, runner=None, accounting=None):
    run = run_candidate_sequence if runner is None else runner
    account = candidate_accounting if accounting is None else accounting
    gc.collect()
    torch.cuda.synchronize()
    torch.cuda.empty_cache()
    baseline = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    torch.cuda.reset_peak_memory_stats()
    result = run(layer, path, n, modules)
    torch.cuda.synchronize()
    peak = {"allocated": torch.cuda.max_memory_allocated(), "reserved": torch.cuda.max_memory_reserved()}
    end = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    stats = account(result["runtime"])
    del result
    gc.collect()
    torch.cuda.synchronize()
    released = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    return {"decode_calls": n, "baseline_bytes": baseline, "peak_bytes": peak,
            "peak_increment_bytes": {key: peak[key] - baseline[key] for key in baseline},
            "end_with_cache_and_last_output_bytes": end, "released_bytes": released,
            "accounting": stats,
            "scope": "one fresh candidate, fixed declared capacity, common GPU inputs resident; no oracle; allocated/reserved are not model VRAM savings"}


def benchmark_layer(layer, prefixes, modules, warmup, trials):
    gc.collect()
    torch.cuda.synchronize()
    torch.cuda.empty_cache()
    inputs = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    timing, groups, initial = measure_sequences(layer, prefixes, modules, warmup, trials)
    memory = {path: [memory_sequence(layer, path, n, modules) for n in prefixes] for path in PATHS}
    return {"layer": layer["layer"], "declared_max_append": layer["max_append"],
            "common_input_baseline_bytes": inputs, "timing": timing, "trial_groups": groups,
            "initialization_timing": initial, "memory": memory}


def validate_benchmark_proof(proof, expected, *, action="validate", execution_mode=EXECUTION_MODE):
    if (proof.get("status") != "PASS" or proof.get("action") != action or
            proof.get("execution_mode") != execution_mode):
        raise ValueError("benchmark requires a PASS from the isolated execution validator")
    for key in ("input", "input_bytes", "input_mtime_ns", "profile", "environment", "consumer",
                "declared_max_append", "paths", "page_size"):
        if proof.get(key) != expected.get(key):
            raise ValueError(f"correctness proof differs in {key}")
    if proof.get("steps") != expected.get("steps") or not set(expected["layers"]).issubset(proof["layers"]):
        raise ValueError("correctness proof does not cover this trajectory/capacity/layers")


PAGED_CPU_STAGES = {
    "cpu_init_plan", "cpu_init_head", "cpu_init_commit", "cpu_validate", "cpu_plan",
    "cpu_head_commit", "cpu_commit", "cpu_post_commit", "cpu_consumer_layout", "cpu_consumer_output",
}
PAGED_GPU_STAGES = {
    "init_allocate", "init_index_upload", "init_gather", "init_table_upload", "init_length_upload",
    "index_upload", "tail_gather", "tail_concat", "tail_write", "length_upload",
    "consumer_length_sync", "consumer_query_layout", "consumer_metadata", "attention",
}


def paged_recorder(layer):
    from tools.run_kvzap_persistent_baseline import StageRecorder

    heads = layer["initial"]["keys"].shape[1]
    capacity = 2 * heads + 8 + len(layer["steps"]) * (4 * heads + 8)
    return StageRecorder(capacity, cpu_stages=PAGED_CPU_STAGES, gpu_stages=PAGED_GPU_STAGES)


def run_paged_profile_sequence(layer, modules, measure, observe=None):
    """Same Paged operations with non-nested diagnostic scopes; no step fences."""
    initial = layer["initial"]
    state = modules["paged"].PagedKV.create(initial["keys"], initial["values"],
        initial["selected"], initial["protected"], max_append=layer["max_append"], page_size=256,
        measure=measure)
    runtime = {"path": "paged", "state": state, "copy_bytes": state.total_copy_bytes,
               "consumer": layer["consumer"], "post_version": initial["post_version"],
               "post_selected_cpu": initial["selected"]}
    output = None
    for number, step in enumerate(layer["steps"], 1):
        if hasattr(measure, "step"):
            measure.step = number
        output = None
        state.update(step["selected_cpu"], step["protected_cpu"], step["new_keys"],
                     step["new_values"], step["new_positions"], measure=measure)
        output = modules["attention"].flash_paged_attention(step["query"], state.keys, state.values,
            state.block_table, state.lengths_cuda, step["scale"], consumer=layer["consumer"], measure=measure)

        def commit():
            runtime["post_version"] = step["post_version"]
            runtime["post_selected_cpu"] = step["post_selected_cpu"]

        measure("cpu_post_commit", commit)
        if observe is not None:
            observe(runtime, step, output)
    return {"runtime": runtime, "output": output}


def validate_paged_profile(evidence, layer, modules, previous_proof, reference_modules=None):
    """Check real event hooks against ordinary execution and independent raw KV."""
    plain_modules = modules if reference_modules is None else reference_modules
    plain = initialize_candidate(layer, "paged", plain_modules)
    recorder = paged_recorder(layer)
    frames = iter_native_frames(evidence, layer["layer"])
    next(frames)
    checks = []

    def observe(runtime, step, actual):
        expected = candidate_step(plain, step, plain_modules)
        a, b = runtime["state"], plain["state"]
        _check_positions(a.positions, step["selected_cpu"])
        if (a.lengths_cpu != b.lengths_cpu or a.accounting() != b.accounting() or
                not all(torch.equal(x, y) for x, y in zip(a.positions, b.positions))):
            raise AssertionError("profile hook changed positions, lengths, page or copy accounting")
        packed = a.materialize()
        if not all(torch.equal(x, y) for x, y in zip(packed, b.materialize())):
            raise AssertionError("profile hook changed actual K/V")
        if not torch.equal(actual, expected):
            raise AssertionError("profile hook changed ordinary Attention output")
        raw = next(frames)
        if raw["call_index"] != step["call_index"]:
            raise AssertionError("profile oracle is at a different native boundary")
        raw_k, raw_v = (raw[name].to(actual.device).contiguous() for name in ("keys", "values"))
        stats = modules["attention"].validate_attention(step["query"], raw_k, raw_v,
            step["selected_cpu"], *packed, a.lengths_cpu, step["scale"], actual_output=actual)
        checks.append({"decode_call": step["call_index"], "hook_vs_plain_kv_exact": True,
                       "hook_vs_plain_attention_exact": True, "accounting_exact": True, **stats})

    result = run_paged_profile_sequence(layer, modules, recorder, observe)
    torch.cuda.synchronize()
    accounting = candidate_accounting(result["runtime"])
    if accounting != previous_proof["paths"]["paged"]["accounting"]:
        raise AssertionError("profile trajectory differs from the preserved baseline accounting")
    del result, plain, recorder
    gc.collect()
    torch.cuda.empty_cache()
    return {"status": "PASS", "checks": checks, "preserved_baseline_accounting_exact": True}


def paged_profile_trial(layer, modules, mode):
    from tools.run_kvzap_persistent_baseline import profile_stage_totals

    recorder = paged_recorder(layer) if mode == "instrumented" else None
    start, end = (torch.cuda.Event(enable_timing=True) for _ in range(2))
    start.record()
    end.record()
    torch.cuda.synchronize()
    gc.collect()
    torch.cuda.empty_cache()
    start.record()
    utc_start = time.time_ns()
    before = time.perf_counter_ns()
    result = (run_candidate_sequence(layer, "paged", len(layer["steps"]), modules) if recorder is None else
              run_paged_profile_sequence(layer, modules, recorder))
    end.record()
    before_sync = time.perf_counter_ns()
    end.synchronize()
    after = time.perf_counter_ns()
    row = {"path": mode, "utc_start_ns": utc_start, "utc_end_ns": time.time_ns(),
           "whole_wall_us": (after - before) / 1000,
           "whole_cuda_interval_us": start.elapsed_time(end) * 1000,
           "ending_sync_host_us": (after - before_sync) / 1000,
           "accounting": candidate_accounting(result["runtime"])}
    if recorder is not None:
        row["stage_rows"] = recorder.resolve()
        row["stage_totals"] = profile_stage_totals(row["stage_rows"])
        row["pure_cpu_host_us"] = sum(v["host_wall_us"] for k, v in row["stage_totals"].items()
                                      if k in PAGED_CPU_STAGES)
        row["unassigned_host_us"] = row["whole_wall_us"] - sum(
            v["host_wall_us"] for v in row["stage_totals"].values())
    del result
    return row


def paged_torch_profiler(layer, modules, n, trace_path, *, runner=None):
    from tools.run_kvzap_persistent_baseline import profiler_operation_rows, profiler_trace_device_activities

    diagnostic = {**layer, "steps": layer["steps"][:n]}
    try:
        def measure(label, function):
            with torch.profiler.record_function("kvzap_paged::" + label):
                return function()

        gc.collect()
        torch.cuda.synchronize()
        torch.cuda.empty_cache()
        with torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU,
                                               torch.profiler.ProfilerActivity.CUDA],
                                    record_shapes=False, profile_memory=False, with_stack=False) as profiler:
            run = run_paged_profile_sequence if runner is None else runner
            result = run(diagnostic, modules, measure)
            torch.cuda.synchronize()
        profiler.export_chrome_trace(str(trace_path))
        del result
        operations = profiler_operation_rows(profiler.key_averages())
        cpu = [x for x in operations if x["device_type"].lower().endswith("cpu")]
        device = profiler_trace_device_activities(json.loads(trace_path.read_text()))
        return {"status": "Verified" if device["device_leaf_activity_count"] else "Unknown",
                "decode_calls": n, "declared_max_append": layer["max_append"], "trace": str(trace_path),
                "scoped_operations": [x for x in cpu if x["name"].startswith("kvzap_paged::")],
                "top_cpu_operations": sorted(cpu, key=lambda x: x["cpu_self_us"], reverse=True)[:20],
                "top_device_operations": sorted(cpu, key=lambda x: x["device_total_us"] or 0, reverse=True)[:20],
                **device, "scope": "diagnostic only; CPU scoped device totals include children; only kernel/gpu_memcpy/gpu_memset are actual device activities; annotations excluded; no normal-latency or HBM claim"}
    except Exception as error:
        return {"status": "Unknown", "decode_calls": n, "error": repr(error),
                "scope": "Profiler unavailable; manual measurements retained, no actual-device attribution claimed"}


def profile_paged_layer(evidence, layer, modules, proof, warmup, trials, profiler_steps, trace_path):
    previous = next(x for x in proof["results"] if x["layer"] == layer["layer"])
    correctness = validate_paged_profile(evidence, layer, modules, previous)
    for _ in range(warmup):
        result = run_candidate_sequence(layer, "paged", len(layer["steps"]), modules)
        del result
        result = run_paged_profile_sequence(layer, modules, lambda label, function: function())
        del result
    torch.cuda.synchronize()
    groups = []
    for trial in range(trials):
        order = ["control", "instrumented"] if trial % 2 == 0 else ["instrumented", "control"]
        rows = [paged_profile_trial(layer, modules, mode) for mode in order]
        if rows[0]["accounting"] != rows[1]["accounting"]:
            raise AssertionError("paired profile trajectories differ in page/copy/post state")
        groups.append({"trial_index": trial, "order": order, "samples": rows})
    summary = {}
    for mode in ("control", "instrumented"):
        rows = [next(x for x in group["samples"] if x["path"] == mode) for group in groups]
        item = {key: summarize([x[key] for x in rows]) for key in
                ("whole_wall_us", "whole_cuda_interval_us", "ending_sync_host_us")}
        if mode == "instrumented":
            item.update({key: summarize([x[key] for x in rows]) for key in
                         ("pure_cpu_host_us", "unassigned_host_us")})
            item["stages"] = {}
            for label in sorted({label for x in rows for label in x["stage_totals"]}):
                totals = [x["stage_totals"].get(label, {"calls": 0, "host_wall_us": 0., "cuda_interval_us": None})
                          for x in rows]
                item["stages"][label] = {"calls_per_trial": [x["calls"] for x in totals],
                    "host_wall_us": summarize([x["host_wall_us"] for x in totals]),
                    "cuda_interval_us": None if label in PAGED_CPU_STAGES else
                        summarize([x["cuda_interval_us"] or 0. for x in totals])}
        summary[mode] = item
    output = {"layer": layer["layer"], "decode_calls": len(layer["steps"]),
              "declared_max_append": layer["max_append"], "correctness": correctness,
              "summary": summary, "paired_trials": groups,
              "instrumentation_overhead_wall_us": summarize([
                  next(x for x in g["samples"] if x["path"] == "instrumented")["whole_wall_us"] -
                  next(x for x in g["samples"] if x["path"] == "control")["whole_wall_us"] for g in groups])}
    if profiler_steps:
        output["torch_profiler"] = paged_torch_profiler(layer, modules, min(profiler_steps, len(layer["steps"])), trace_path)
    return output


CPU_COMPARE_PATHS = ("reference", "cpu_optimized")


def load_reference_paged(modules, path):
    """Load the frozen class independently; share Attention, not global state."""
    spec = importlib.util.spec_from_file_location("kvzap_cpu_reference_paged", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {**modules, "paged": module}


def compare_cpu_layer(evidence, layer, modules, reference_modules, proof, prefixes, warmup, trials,
                      diagnostic_trials):
    previous = next(x for x in proof["results"] if x["layer"] == layer["layer"])
    correctness = validate_paged_profile(evidence, layer, modules, previous, reference_modules)
    variants = dict(zip(CPU_COMPARE_PATHS, (reference_modules, modules)))

    def run(prepared, path, n, unused_modules, checkpoint=None):
        return run_candidate_sequence(prepared, "paged", n, variants[path], checkpoint)

    orders = [list(CPU_COMPARE_PATHS if i % 2 == 0 else CPU_COMPARE_PATHS[::-1]) for i in range(trials)]
    gc.collect()
    torch.cuda.synchronize()
    torch.cuda.empty_cache()
    baseline = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
    timing, groups, initialization = measure_sequences(layer, prefixes, modules, warmup, trials,
        paths=CPU_COMPARE_PATHS, runner=run, orders=orders)
    for group in groups:
        if group["samples"][0]["accounting"] != group["samples"][1]["accounting"]:
            raise AssertionError("CPU variants differ in page/copy/post accounting")
    memory = {name: memory_sequence(layer, "paged", len(layer["steps"]), variant)
              for name, variant in variants.items()}
    diagnostics = []
    for trial in range(diagnostic_trials):
        order = list(CPU_COMPARE_PATHS if trial % 2 == 0 else CPU_COMPARE_PATHS[::-1])
        rows = []
        for name in order:
            row = paged_profile_trial(layer, variants[name], "instrumented")
            row.update(path=name, measurement_mode="instrumented")
            rows.append(row)
        if rows[0]["accounting"] != rows[1]["accounting"]:
            raise AssertionError("diagnostic variants differ in page/copy/post accounting")
        diagnostics.append({"trial_index": trial, "order": order, "samples": rows})
    diagnostic_summary = {}
    for name in CPU_COMPARE_PATHS:
        rows = [next(x for x in group["samples"] if x["path"] == name) for group in diagnostics]
        if rows:
            item = {key: summarize([x[key] for x in rows]) for key in
                    ("whole_wall_us", "whole_cuda_interval_us", "pure_cpu_host_us", "unassigned_host_us",
                     "ending_sync_host_us")}
            item["cpu_stages"] = {label: summarize([x["stage_totals"].get(label, {}).get("host_wall_us", 0.)
                                                     for x in rows]) for label in
                                   ("cpu_validate", "cpu_plan", "cpu_head_commit", "cpu_commit")}
            diagnostic_summary[name] = item
    return {"layer": layer["layer"], "declared_max_append": layer["max_append"], "correctness": correctness,
            "common_input_baseline_bytes": baseline, "timing": timing, "trial_groups": groups,
            "initialization_timing": initialization, "memory_at_end": memory,
            "diagnostic_paired_trials": diagnostics, "diagnostic_summary": diagnostic_summary}


def compile_native_batch_task(runtime, step):
    """Compile only this ready boundary; never precompute future tasks.

    selected_cpu is the common canonical NativeKVzapAdapter output. This API
    cannot express arbitrary cold KEEP revocation or resurrect a dropped row.
    """
    state = runtime["state"]
    if step["call_index"] != state.appended + 1 or tuple(step["new_positions"]) != (state.total_tokens,):
        raise ValueError("batch task must follow the current extent and call")
    selected = step["selected_cpu"]
    if selected.dtype != torch.bool or selected.device.type != "cpu" or selected.shape != (state.heads, state.total_tokens + 1):
        raise ValueError("batch compiler requires the current canonical CPU snapshot")
    mature = None if state.appended == 0 else state.total_tokens - 129
    keep = torch.ones(state.heads, dtype=torch.bool) if mature is None else selected[:, mature].contiguous()
    return {"call_index": step["call_index"], "source_extent": state.total_tokens,
            "predecessor_post_version": runtime["post_version"], "mature_position": mature,
            "new_position": state.total_tokens, "keep_cpu": keep}


def batch_accounting(runtime):
    if runtime["path"] in {"batch_paged", "local_paged"}:
        runtime["copy_bytes"] = runtime["state"].total_copy_bytes
    return candidate_accounting(runtime)


def batch_candidate_step(runtime, step, modules, observe=None):
    path, state = runtime["path"], runtime["state"]
    if path == "index":
        return candidate_step(runtime, step, modules, observe)
    if path == "full":
        state.append(step["new_keys"], step["new_values"], step["new_positions"])
    elif path == "paged":
        state.update(step["selected_cpu"], step["protected_cpu"], step["new_keys"],
                     step["new_values"], step["new_positions"])
    else:
        task = compile_native_batch_task(runtime, step)
        state.update_native(task["keep_cpu"], step["new_keys"], step["new_values"], task["new_position"],
                            call_index=task["call_index"], mature_position=task["mature_position"])
        runtime["last_task"] = task
    output = modules["attention"].flash_capacity_cache_attention(
        step["query"], state.keys, state.values, state.lengths_cuda, step["scale"],
        block_table=None if path == "full" else state.block_table)
    runtime["post_version"] = step["post_version"]
    runtime["post_selected_cpu"] = step["post_selected_cpu"]
    if observe is not None:
        observe(runtime, step, output, None)
    return output


def run_batch_sequence(layer, path, n, modules, checkpoint=None, observe=None):
    if path not in BATCH_PATHS or not 1 <= n <= len(layer["steps"]):
        raise ValueError("invalid batch comparison path or prefix")
    if path == "batch_paged":
        initial = layer["initial"]
        state = modules["paged"].NativeBatchPagedKV.create(
            initial["keys"], initial["values"], initial["selected"], initial["protected"],
            max_append=layer["max_append"])
        runtime = {"path": path, "state": state, "copy_bytes": state.total_copy_bytes,
                   "consumer": "capacity_kvcache", "post_version": initial["post_version"],
                   "post_selected_cpu": initial["selected"]}
    else:
        runtime = initialize_candidate(layer, path, modules)
    if checkpoint is not None:
        checkpoint(0)
    output = None
    for number, step in enumerate(layer["steps"][:n], 1):
        output = None
        output = batch_candidate_step(runtime, step, modules, observe)
        if checkpoint is not None:
            checkpoint(number)
    return {"runtime": runtime, "output": output}


def run_local_sequence(layer, path, n, modules, checkpoint=None, observe=None):
    """Local Triton update with the existing task compiler and paged reader."""
    if path != "local_paged" or not 1 <= n <= len(layer["steps"]):
        raise ValueError("invalid local update path or prefix")
    initial = layer["initial"]
    state = modules["paged"].NativeLocalPagedKV.create(
        initial["keys"], initial["values"], initial["selected"], initial["protected"], max_append=layer["max_append"])
    runtime = {"path": path, "state": state, "copy_bytes": state.total_copy_bytes,
               "consumer": "capacity_kvcache", "post_version": initial["post_version"],
               "post_selected_cpu": initial["selected"]}
    if checkpoint is not None:
        checkpoint(0)
    output = None
    for number, step in enumerate(layer["steps"][:n], 1):
        output = None
        output = batch_candidate_step(runtime, step, modules, observe)
        if checkpoint is not None:
            checkpoint(number)
    return {"runtime": runtime, "output": output}


def run_local_validation(args):
    """Functional real-input validation only; no new timing entry or fallback."""
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-native-local-triton-1", "action": args.action, "status": "RUNNING",
              "paths": ["local_paged"], "consumer": "capacity_kvcache", "results": [],
              "scope": "three-kernel functionality and raw same-set FA checks only; no performance claim"}
    try:
        import triton

        with torch.cuda.device(0), torch.cuda.stream(torch.cuda.default_stream(0)), torch.inference_mode():
            report.update(environment=environment(), triton=triton.__version__)
            evidence = torch.load(args.input, map_location="cpu", weights_only=True)
            if (evidence.get("schema") != "kvzap-native-software-loop-delta-input-1" or
                    evidence.get("profile") != "kvzap_native_post_hook" or evidence["window"] != 128 or
                    not 1 <= args.steps <= evidence["decode_steps"]):
                raise ValueError("local validation requires the saved native W128 delta input")
            layers = evidence["layers"] if args.layers is None else args.layers
            if not layers or len(set(layers)) != len(layers) or not set(layers).issubset(evidence["layers"]):
                raise ValueError("local validation layers must exist and be unique")
            report.update(input=str(args.input.resolve()), input_bytes=args.input.stat().st_size,
                          input_mtime_ns=args.input.stat().st_mtime_ns, steps=args.steps, layers=layers,
                          request_id=evidence["request_id"], context_tokens=evidence["context_tokens"])
            modules = candidate_modules()
            for layer_id in layers:
                prepared = prepare_layer(evidence, layer_id, args.steps)
                result = validate_isolated_layer(
                    evidence, prepared, modules, paths=("local_paged",), runner=run_local_sequence, cold_witness=True)
                # Exercise the real update -> Consumer path without per-step
                # oracle readbacks/witnesses/checkpoint fences. The remaining
                # blocking KEEP upload is part of execution, not removed here.
                plain = run_local_sequence(prepared, "local_paged", args.steps, modules)
                torch.cuda.synchronize()
                state = plain["runtime"]["state"]
                raw = next(frame for frame in iter_native_frames(evidence, layer_id)
                           if frame["call_index"] == args.steps)
                _check_positions(state.positions, raw["selected"])
                packed = state.materialize()
                stats = modules["attention"].validate_attention(
                    prepared["steps"][-1]["query"], raw["keys"].to(state.keys.device),
                    raw["values"].to(state.keys.device), raw["selected"], *packed,
                    state.lengths_cpu, raw["scale"], actual_output=plain["output"])
                if batch_accounting(plain["runtime"]) != result["paths"]["local_paged"]["accounting"]:
                    raise AssertionError("unobserved execution changed final state/copy/post accounting")
                result["unobserved_execution"] = {
                    "status": "PASS", "steps": args.steps, "final_check": stats,
                    "final_accounting_matches": True,
                    "scope": "no per-step validation readbacks or checkpoint fences; KEEP upload unchanged; final raw check only"}
                report["results"].append(result)
                del plain, state, packed, raw
                del prepared
                gc.collect()
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
                print(json.dumps({args.action: "LAYER_DONE", "layer": layer_id}), flush=True)
        report["status"] = "PASS"
    except Exception as error:
        report.update(status="FAIL", error=repr(error))
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({args.action: "PASS", "output": str(args.output)}), flush=True)


def run_batch_experiment(args):
    """Four-path B protocol, separate from all preserved benchmark results."""
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-native-batch-comparison-1", "action": args.action, "status": "RUNNING",
              "execution_mode": BATCH_EXECUTION_MODE, "paths": list(BATCH_PATHS), "page_size": 256,
              "consumer": "capacity_kvcache", "environment": environment(), "results": []}
    try:
        with torch.inference_mode():
            evidence = torch.load(args.input, map_location="cpu", weights_only=True)
            if (evidence.get("schema") != "kvzap-native-software-loop-delta-input-1" or
                    evidence.get("profile") != "kvzap_native_post_hook" or evidence["window"] != 128 or
                    evidence["context_tokens"] < 128 or not 1 <= args.steps <= evidence["decode_steps"]):
                raise ValueError("B requires the saved native W128 single-record delta input")
            layers = evidence["layers"] if args.layers is None else args.layers
            if not layers or len(set(layers)) != len(layers) or not set(layers).issubset(evidence["layers"]):
                raise ValueError("B layers must exist and be unique")
            prefixes = sorted(set(args.prefixes))
            report.update(input=str(args.input.resolve()), input_bytes=args.input.stat().st_size,
                          input_mtime_ns=args.input.stat().st_mtime_ns, steps=args.steps, layers=layers,
                          profile=evidence["profile"], request_id=evidence["request_id"], context_tokens=evidence["context_tokens"],
                          declared_max_append=args.steps, settings={"warmup": args.warmup, "trials": args.trials}, prefixes=prefixes)
            if args.action == "batch-bench":
                proof = json.loads(args.validated.read_text())
                validate_benchmark_proof(proof, report, action="batch-validate", execution_mode=BATCH_EXECUTION_MODE)
                report["validated"] = str(args.validated.resolve())
            modules = candidate_modules()
            for layer_id in layers:
                prepared = prepare_layer(evidence, layer_id, args.steps)
                if (prepared["initial"]["keys"].shape[1], prepared["initial"]["keys"].shape[-1]) != (8, 128):
                    raise ValueError("B measurement requires eight KV heads and D128")
                if args.action == "batch-validate":
                    result = validate_isolated_layer(evidence, prepared, modules, paths=BATCH_PATHS,
                                                     runner=run_batch_sequence, cold_witness=True)
                else:
                    gc.collect()
                    torch.cuda.synchronize()
                    torch.cuda.empty_cache()
                    common = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
                    timing, groups, initialization = measure_sequences(
                        prepared, prefixes, modules, args.warmup, args.trials,
                        paths=BATCH_PATHS, runner=run_batch_sequence, accounting=batch_accounting)
                    memory = {p: [memory_sequence(prepared, p, n, modules, runner=run_batch_sequence,
                                                 accounting=batch_accounting) for n in prefixes] for p in BATCH_PATHS}
                    result = {"layer": layer_id, "declared_max_append": args.steps, "common_input_baseline_bytes": common,
                              "timing": timing, "trial_groups": groups, "initialization_timing": initialization, "memory": memory}
                    if layer_id == args.profiler_layer and args.profiler_steps:
                        def trace_runner(diagnostic, loaded, measure):
                            return measure("batch_sequence", lambda: run_batch_sequence(
                                diagnostic, "batch_paged", len(diagnostic["steps"]), loaded))
                        result["profiler"] = paged_torch_profiler(
                            prepared, modules, min(args.profiler_steps, args.steps),
                            args.output / f"layer_{layer_id}_batch_trace.json", runner=trace_runner)
                report["results"].append(result)
                del prepared
                gc.collect()
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
                print(json.dumps({args.action: "LAYER_DONE", "layer": layer_id}), flush=True)
            report["measurement_contract"] = {
                "start": "before private backing creation; initial packing, GPU sidecar, capacities and all scratch allocation charged",
                "common": "same canonical Adapter checks and initial KV/Q/new-KV staging excluded for all paths; CPU S/P remains input; no future tasks or indices staged",
                "batch_task": "current call/extent/predecessor and final keep[8] compiled from this canonical snapshot inside the step, uploaded and executed; first U1 appends only; later m=old_extent-129",
                "safety": "new API is legal single-maturity native task, not an unchecked arbitrary snapshot API; old Paged retains bare-S/P revalidation; independent full snapshot/KV/position/cold oracle outside timed windows",
                "consumer": "Full and both Paged share capacity-bound readonly kvcache; full reserved page table, actual GPU lengths, no max.item; Index retains varlen and own mask/index/metadata costs; internal scheduling may differ from A",
                "time": "fresh isolated candidate, cold allocator, fixed declared capacity for all prefixes; warmup outside; four-path 8n rotation/reversal; cumulative synchronized wall/event at init and prefixes, events include CPU submission gaps",
                "memory": "separate single-candidate peak/end/released windows; includes device positions, counts and actual temporary tensors; no model VRAM or HBM transaction claim",
                "scope": "one finite existing-PyTorch batch implementation; 8-bit blocking upload and one dynamic nonzero sync remain charged; not a fused GPU lower bound, optimal system or hardware result",
            }
        report["status"] = "PASS"
    except Exception as error:
        report.update(status="FAIL", error=repr(error))
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({args.action: "PASS", "output": str(args.output)}), flush=True)


def compile_native_contiguous_task(runtime, step):
    """Same W128 predecessor rule as B, using the contiguous runtime's extent.

    Keep B's existing measured task compiler unchanged. Canonical snapshots
    have already passed the shared Adapter; no future task is precomputed.
    """
    heads, extent, appended = len(runtime["state"].lengths), runtime["total_tokens"], runtime["appended"]
    if step["call_index"] != appended + 1 or tuple(step["new_positions"]) != (extent,):
        raise ValueError("continuous task must follow the current extent and call")
    selected = step["selected_cpu"]
    if selected.dtype != torch.bool or selected.device.type != "cpu" or selected.shape != (heads, extent + 1):
        raise ValueError("continuous compiler requires the current canonical CPU snapshot")
    mature = None if appended == 0 else extent - 129
    keep = torch.ones(heads, dtype=torch.bool) if mature is None else selected[:, mature].contiguous()
    return {"call_index": step["call_index"], "source_extent": extent,
            "predecessor_post_version": runtime["post_version"], "mature_position": mature,
            "new_position": extent, "keep_cpu": keep}


def run_helper_sequence(layer, path, n, modules, checkpoint=None, observe=None):
    """Independent continuous candidate or unchanged Full/Index/Batch control."""
    if path in {"full", "index", "batch_paged"}:
        return run_batch_sequence(layer, path, n, modules, checkpoint, observe)
    if path not in CONTIGUOUS_PATHS or not 1 <= n <= len(layer["steps"]):
        raise ValueError("invalid continuous comparison path or prefix")
    initial, persistent = layer["initial"], modules["persistent"]
    state = persistent.pack_initial(initial["keys"], initial["values"], initial["selected"], position_mode="tensor")
    device, heads = state.keys.device, len(state.lengths)
    cu_q = torch.arange(heads + 1, dtype=torch.int32, device=device)
    cu_k = torch.tensor((0, *state.lengths), dtype=torch.int32).cumsum(0, dtype=torch.int32).to(device)
    runtime = {"path": path, "state": state, "copy_bytes": dict(state.copy_bytes),
               "total_tokens": initial["keys"].shape[2], "appended": 0,
               "consumer": "varlen", "post_version": initial["post_version"],
               "post_selected_cpu": initial["selected"], "cu_q": cu_q, "cu_k": cu_k,
               "upload_bytes": {"initial_mask": initial["selected"].numel() * initial["selected"].element_size(),
                                "index": 0, "lengths_offsets": (heads + 1) * 4}}
    # The runtime is the sole persistent owner; do not pin the initial backing
    # through later updates or leave old metadata alive in local variables.
    del state, cu_q, cu_k
    if checkpoint is not None:
        checkpoint(0)
    output = None
    for number, step in enumerate(layer["steps"][:n], 1):
        output = None
        task = compile_native_contiguous_task(runtime, step)
        packed, offsets, uploads = persistent.update_native_packed(
            runtime["state"], task["keep_cpu"], step["new_keys"], step["new_values"], task["new_position"],
            mature_position=task["mature_position"],
            append_backend="helper" if path == "contiguous_helper" else "torch")
        runtime["state"], runtime["cu_k"] = packed, offsets
        runtime["last_task"] = task
        for name, count in packed.copy_bytes.items():
            runtime["copy_bytes"][name] = runtime["copy_bytes"].get(name, 0) + count
        for name, count in uploads.items():
            runtime["upload_bytes"][name] += count
        runtime["appended"] += 1
        runtime["total_tokens"] += 1
        output = modules["ops"].flash_attention_prepared(
            step["query"], packed.keys, packed.values, runtime["cu_q"], offsets, max(packed.lengths), step["scale"])
        runtime["post_version"] = step["post_version"]
        runtime["post_selected_cpu"] = step["post_selected_cpu"]
        # All reads/writes and allocations use the same stream; release Python
        # references without a new device-wide fence between update and FA.
        del packed, offsets
        if observe is not None:
            observe(runtime, step, output, None)
        if checkpoint is not None:
            checkpoint(number)
    return {"runtime": runtime, "output": output}


def validate_helper_proof(proof, expected):
    validate_benchmark_proof(proof, expected, action="helper-validate", execution_mode=HELPER_EXECUTION_MODE)
    for key in ("helper_extension", "helper_comparison", "stream"):
        if proof.get(key) != expected.get(key):
            raise ValueError(f"helper correctness proof differs in {key}")


def run_helper_experiment(args):
    """Explicitly opt-in existing CUDA helper; never install/compile/fallback."""
    paths = HELPER_PATHS if args.helper_comparison == "system" else CONTIGUOUS_PATHS
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-native-helper-comparison-1", "action": args.action, "status": "RUNNING",
              "execution_mode": HELPER_EXECUTION_MODE, "paths": list(paths), "page_size": 256,
              "consumer": {p: "capacity_kvcache" if p in {"full", "batch_paged"} else "varlen" for p in paths},
              "helper_comparison": args.helper_comparison, "stream": "cuda:0/default", "results": []}
    try:
        import tiny_api_cuda

        binary = Path(tiny_api_cuda.__file__).resolve()
        if not callable(getattr(tiny_api_cuda, "update_flatten_view", None)):
            raise RuntimeError("installed tiny_api_cuda has no callable update_flatten_view")
        report["helper_extension"] = {"path": str(binary), "bytes": binary.stat().st_size,
                                       "mtime_ns": binary.stat().st_mtime_ns,
                                       "torch_cxx11_abi": bool(torch._C._GLIBCXX_USE_CXX11_ABI)}
        # An explicit default-stream scope covers the helper, FA, all controls,
        # allocation/free ordering AND event recording. No per-step added fence.
        with torch.cuda.device(0), torch.cuda.stream(torch.cuda.default_stream(0)), torch.inference_mode():
            report["environment"] = environment()
            evidence = torch.load(args.input, map_location="cpu", weights_only=True)
            if (evidence.get("schema") != "kvzap-native-software-loop-delta-input-1" or
                    evidence.get("profile") != "kvzap_native_post_hook" or evidence["window"] != 128 or
                    evidence["context_tokens"] < 128 or not 1 <= args.steps <= evidence["decode_steps"]):
                raise ValueError("helper comparison requires the saved native W128 single-record delta input")
            layers = evidence["layers"] if args.layers is None else args.layers
            if not layers or len(set(layers)) != len(layers) or not set(layers).issubset(evidence["layers"]):
                raise ValueError("helper comparison layers must exist and be unique")
            prefixes = sorted(set(args.prefixes))
            report.update(input=str(args.input.resolve()), input_bytes=args.input.stat().st_size,
                          input_mtime_ns=args.input.stat().st_mtime_ns, steps=args.steps, layers=layers,
                          profile=evidence["profile"], request_id=evidence["request_id"], context_tokens=evidence["context_tokens"],
                          declared_max_append=args.steps, settings={"warmup": args.warmup, "trials": args.trials}, prefixes=prefixes)
            if args.action == "helper-bench":
                validate_helper_proof(json.loads(args.validated.read_text()), report)
                report["validated"] = str(args.validated.resolve())
            modules = candidate_modules()
            for layer_id in layers:
                prepared = prepare_layer(evidence, layer_id, args.steps)
                if (prepared["initial"]["keys"].shape[1], prepared["initial"]["keys"].shape[-1]) != (8, 128):
                    raise ValueError("helper comparison requires eight KV heads and D128")
                if not bool((prepared["initial"]["protected"].sum(1) == 128).all()):
                    raise ValueError("helper comparison requires a complete initial W128 protected suffix")
                if any(step["query"].shape != (1, 32, 1, 128) for step in prepared["steps"]):
                    raise ValueError("helper comparison requires single-query Hq32 GQA")
                if args.action == "helper-validate":
                    result = validate_isolated_layer(evidence, prepared, modules, paths=paths,
                                                     runner=run_helper_sequence, cold_witness=True)
                else:
                    gc.collect()
                    torch.cuda.synchronize()
                    torch.cuda.empty_cache()
                    common = {"allocated": torch.cuda.memory_allocated(), "reserved": torch.cuda.memory_reserved()}
                    timing, groups, initialization = measure_sequences(
                        prepared, prefixes, modules, args.warmup, args.trials,
                        paths=paths, runner=run_helper_sequence, accounting=batch_accounting)
                    memory = {p: [memory_sequence(prepared, p, n, modules, runner=run_helper_sequence,
                                                 accounting=batch_accounting) for n in prefixes] for p in paths}
                    result = {"layer": layer_id, "declared_max_append": args.steps, "common_input_baseline_bytes": common,
                              "timing": timing, "trial_groups": groups, "initialization_timing": initialization, "memory": memory}
                report["results"].append(result)
                del prepared
                gc.collect()
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
                print(json.dumps({args.action: "LAYER_DONE", "layer": layer_id}), flush=True)
            report["measurement_contract"] = {
                "start": "before private backing, initial packing, CPU positions and metadata creation; all charged",
                "common": "same canonical Adapter and initial KV/Q/new-KV staging excluded; only current native task compiled in step",
                "update": "U1 append only; later mature original position old_extent-129, full-head rank Lold-129; shared global CPU row indices/H2D/filter; helper K/V use same pre-append lengths",
                "append_control": "same new continuous runtime, filter, positions and metadata; only cat/flatten versus helper append changes; not original tensor_concat or Direct comparison",
                "consumer": report["consumer"],
                "time": "fresh candidates, cold allocator, fixed capacity, rotation/reversal; cumulative synchronized wall/event including initialization, tasks, positions, uploads, filter, allocations/copies, FA and post commit; events may include Host gaps",
                "memory": "private peak/end/released windows with common inputs resident; old/filtered/new KV and device metadata charged; CPU position bytes reported separately; final teardown untimed",
                "stream": "all candidates and timing on same device/default stream; helper never launched on nondefault stream; no added per-step device fence",
                "stop": "after N Attention and post commit, cache/last output retained; no N+1 compaction",
                "limits": "saved native single-request three-layer replay; no native Cache takeover, independent Full generation, model quality, measured HBM or hardware benefit claim",
            }
        report["status"] = "PASS"
    except Exception as error:
        report.update(status="FAIL", error=repr(error))
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({args.action: "PASS", "output": str(args.output)}), flush=True)


def consumer_sample_calls(steps):
    """Fixed event-based points, chosen before seeing any new timing."""
    points = (1, 2, 4) if steps <= 4 else (1, 128, 129, 130, 140, 141, 142, 153, 248, 257)
    return sorted({n for n in (*points, steps) if 1 <= n <= steps})


def ready_consumer_calls(step, runtimes, packed, modules, *, compare_kvcache=False):
    """Existing wrappers versus their FA entrypoints with all metadata ready.

    Preparation here is deliberately outside this *local* diagnosis. Online
    updates still pay for it. No future indices/tasks or new kernels are built.
    """
    from flash_attn import flash_attn_varlen_func, flash_attn_with_kvcache

    attention, ops = modules["attention"], modules["ops"]
    full, index, paged = (runtimes[p]["state"] for p in ("full", "index", "paged"))
    query, scale = step["query"], step["scale"]
    heads, dim = paged.heads, paged.dim
    groups = query.shape[1] // heads
    q = query[0, :, 0].reshape(heads, groups, dim).contiguous()
    q_dense = q.unsqueeze(1)
    index_metadata = ops.prepare_attention_metadata(index.mask)
    cu_q = torch.arange(heads + 1, dtype=torch.int32, device=query.device)
    cu_k = torch.cat((paged.lengths_cuda.new_zeros(1), paged.lengths_cuda.cumsum(0, dtype=torch.int32)))
    max_length = max(paged.lengths_cpu)
    active_table = paged.block_table[:, :(max_length + paged.page_size - 1) // paged.page_size]

    def index_wrapper():
        metadata = ops.prepare_attention_metadata(index.mask)
        return ops.flash_attention_prepared(query, *packed, *metadata, scale)

    def full_prepared():
        return flash_attn_with_kvcache(
            q_dense, full.keys, full.values, k=None, v=None,
            rotary_cos=None, rotary_sin=None, cache_seqlens=full.lengths_cuda,
            softmax_scale=scale, causal=True, window_size=(-1, -1)).reshape_as(query)

    def index_prepared():
        return flash_attn_varlen_func(
            q, *packed, cu_seqlens_q=index_metadata[0], cu_seqlens_k=index_metadata[1],
            max_seqlen_q=1, max_seqlen_k=index_metadata[2], dropout_p=0.0,
            softmax_scale=scale, causal=True, window_size=(-1, -1)).reshape_as(query)

    def paged_prepared():
        return flash_attn_varlen_func(
            q, paged.keys, paged.values, cu_seqlens_q=cu_q, cu_seqlens_k=cu_k,
            max_seqlen_q=1, max_seqlen_k=max_length, dropout_p=0.0,
            softmax_scale=scale, causal=True, window_size=(-1, -1),
            block_table=active_table).reshape_as(query)

    if compare_kvcache:
        def paged_kvcache_prepared():
            return flash_attn_with_kvcache(
                q_dense, paged.keys, paged.values, k=None, v=None,
                rotary_cos=None, rotary_sin=None, cache_seqlens=paged.lengths_cuda,
                block_table=active_table, softmax_scale=scale, causal=True,
                window_size=(-1, -1)).reshape_as(query)

        return {
            "full:wrapper": lambda: attention.flash_dense_cache_attention(
                query, full.keys, full.values, full.lengths_cuda, scale),
            "paged:wrapper": lambda: attention.flash_paged_attention(
                query, paged.keys, paged.values, paged.block_table, paged.lengths_cuda, scale, consumer="varlen"),
            "paged_kvcache:wrapper": lambda: attention.flash_paged_attention(
                query, paged.keys, paged.values, paged.block_table, paged.lengths_cuda, scale, consumer="kvcache"),
            "full:prepared": full_prepared,
            "paged:prepared": paged_prepared,
            "paged_kvcache:prepared": paged_kvcache_prepared,
        }

    return {
        "full:wrapper": lambda: attention.flash_dense_cache_attention(
            query, full.keys, full.values, full.lengths_cuda, scale),
        "index:wrapper": index_wrapper,
        "paged:wrapper": lambda: attention.flash_paged_attention(
            query, paged.keys, paged.values, paged.block_table, paged.lengths_cuda, scale, consumer="varlen"),
        "full:prepared": full_prepared,
        "index:prepared": index_prepared,
        "paged:prepared": paged_prepared,
    }


def measure_ready_consumers(calls, warmup, trials, repeats):
    """Paired warm-input call blocks. Event intervals can contain dispatch gaps."""
    names = tuple(calls)
    events = {name: (torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True))
              for name in names}
    for name in names:
        for event in events[name]:
            event.record()
        for _ in range(warmup):
            output = calls[name]()
    output = None
    torch.cuda.synchronize()
    groups = []
    for trial, order in enumerate(balanced_orders(names, trials)):
        samples = {}
        for name in order:
            torch.cuda.synchronize()  # Input-ready boundary, outside each block.
            begin, end = events[name]
            utc_start = time.time_ns()
            begin.record()
            before = time.perf_counter_ns()
            for _ in range(repeats):
                output = calls[name]()
            end.record()
            end.synchronize()
            elapsed = (time.perf_counter_ns() - before) / 1000
            samples[name] = {"wall_us_per_call": elapsed / repeats,
                             "cuda_interval_us_per_call": begin.elapsed_time(end) * 1000 / repeats,
                             "utc_start_ns": utc_start, "utc_end_ns": time.time_ns()}
            output = None
        groups.append({"trial_index": trial, "order": list(order), "samples": samples})
    timing = {name: {metric: summarize([g["samples"][name][metric] for g in groups])
                     for metric in ("wall_us_per_call", "cuda_interval_us_per_call")}
              for name in names}
    # Signed same-group differences, not differences of independent medians.
    differences = {}
    for mode in ("wrapper", "prepared"):
        paths = [name.split(":")[0] for name in names if name.endswith(":" + mode) and not name.startswith("full:")]
        pairs = [(f"full_minus_{path}:{mode}", f"full:{mode}", f"{path}:{mode}") for path in paths]
        if "paged_kvcache:" + mode in names:
            pairs.append((f"paged_varlen_minus_kvcache:{mode}", f"paged:{mode}", f"paged_kvcache:{mode}"))
        for key, left, right in pairs:
            differences[key] = {metric: summarize([
                g["samples"][left][metric] - g["samples"][right][metric]
                for g in groups]) for metric in ("wall_us_per_call", "cuda_interval_us_per_call")}
    return {"timing": timing, "paired_consumer_difference_us": differences, "trial_groups": groups}


def diagnose_consumers(evidence, layer, modules, proof, calls, warmup, trials, repeats, *, compare_kvcache=False):
    """Replay only to construct truthful current inputs; never time updates here."""
    attention = modules["attention"]
    runtimes = {p: initialize_candidate(layer, p, modules) for p in ("full", "index", "paged")}
    frames = iter_native_frames(evidence, layer["layer"])
    next(frames)
    event_proof = next(r for r in proof["results"] if r["layer"] == layer["layer"])["events"]
    results, workload = [], []
    for step in layer["steps"]:
        raw = next(frames)
        if raw["call_index"] != step["call_index"]:
            raise AssertionError("Consumer diagnosis is not at the native Attention boundary")
        paged = runtimes["paged"]["state"]
        old_tail = [len(row) for row in paged.tail_positions]
        packed = []

        def remember(runtime, item, actual, prepared):
            if runtime["path"] == "index":
                packed.extend(prepared)

        for runtime in runtimes.values():
            output = candidate_step(runtime, step, modules, observe=remember)
        output = None
        paged = runtimes["paged"]["state"]
        workload.append({"call_index": step["call_index"], "old_tail_lengths": old_tail,
                         "tail_lengths": [len(row) for row in paged.tail_positions],
                         "current_lengths": list(paged.lengths_cpu),
                         "sealed_pages": list(paged.last_sealed_pages),
                         "copy_bytes": dict(paged.last_copy_bytes)})
        if step["call_index"] not in calls:
            continue
        functions = ready_consumer_calls(step, runtimes, tuple(packed), modules, compare_kvcache=compare_kvcache)
        keys, values = (raw[name].to(step["query"].device).contiguous() for name in ("keys", "values"))
        selected = step["selected_cpu"]
        paged_positions = paged.positions
        _check_positions(paged_positions, selected)
        current_packed = {"full": runtimes["full"]["state"].materialize(),
                          "index": tuple(packed), "paged": paged.materialize()}
        # Include the first correctness invocation in the readonly witness.
        tensors = [runtimes["full"]["state"].keys, runtimes["full"]["state"].values,
                   runtimes["full"]["state"].lengths_cuda, *packed,
                   runtimes["index"]["state"].mask,
                   paged.keys, paged.values, paged.block_table, paged.lengths_cuda]
        before_bits = [x.clone() for x in tensors]
        checks = {}
        for name, function in functions.items():
            path = name.split(":")[0]
            if path == "paged_kvcache":
                path = "paged"
            mask = torch.ones_like(selected) if path == "full" else selected
            lengths = tuple(int(n) for n in mask.sum(1).tolist())
            checks[name] = attention.validate_attention(
                step["query"], keys, values, mask, *current_packed[path], lengths,
                step["scale"], actual_output=function())
        del keys, values, current_packed
        if not all(torch.equal(a.view(torch.uint8), b.view(torch.uint8)) for a, b in zip(tensors, before_bits)):
            raise AssertionError("correctness invocation changed readonly K/V or metadata")
        # Readback and every oracle call remain outside the timed diagnosis.
        measured = measure_ready_consumers(functions, warmup, trials, repeats)
        if not all(torch.equal(a.view(torch.uint8), b.view(torch.uint8)) for a, b in zip(tensors, before_bits)):
            raise AssertionError("readonly Consumer changed K/V or metadata")
        consumed = [r for r in event_proof["records"] if r["first_consumed"] == step["call_index"]]
        results.append({"call_index": step["call_index"], "query_position": raw["query_position"],
                        "full_lengths": [runtimes["full"]["state"].tokens] * paged.heads,
                        "sparse_lengths": list(paged.lengths_cpu),
                        "newborn_keep_consumed": sum(r["keep"] for r in consumed),
                        "newborn_drop_consumed": sum(not r["keep"] for r in consumed),
                        "sealed_pages": list(paged.last_sealed_pages),
                        "correctness": checks, "readonly_storage_exact": True, **measured})
        del functions, tensors, before_bits
        print(json.dumps({"consumer": "CASE_DONE", "layer": layer["layer"],
                          "call": step["call_index"]}), flush=True)
    if [r["call_index"] for r in results] != calls:
        raise AssertionError("missing requested Consumer calls")
    final = {p: candidate_accounting(r) for p, r in runtimes.items()}
    prior = next(r for r in proof["results"] if r["layer"] == layer["layer"])["paths"]
    if any(final[p] != prior[p]["accounting"] for p in final):
        raise AssertionError("Consumer diagnosis changed preserved lifecycle accounting")
    return {"layer": layer["layer"], "calls": results, "paged_workload": workload,
            "lifecycle_coverage": {k: event_proof[k] for k in ("chain_status", "per_head")},
            "final_accounting": final}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("probe", "check", "validate", "bench", "profile", "compare-cpu", "consumer", "batch-validate", "batch-bench", "helper-validate", "helper-bench", "local-validate"))
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--steps", type=int, default=257)
    parser.add_argument("--layers", type=int, nargs="+")
    parser.add_argument("--consumer", choices=("varlen", "kvcache"), default="varlen")
    parser.add_argument("--prefixes", type=int, nargs="+", default=[4, 128, 130, 257])
    parser.add_argument("--validated", type=Path)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--trials", type=int)
    parser.add_argument("--repeats", type=int, default=16)
    parser.add_argument("--calls", type=int, nargs="+")
    parser.add_argument("--compare-kvcache", action="store_true",
                        help="consumer only: compare Full kvcache, Paged varlen and Paged kvcache in the same six-condition protocol")
    parser.add_argument("--profiler-steps", type=int, default=8)
    parser.add_argument("--profiler-layer", type=int, default=17)
    parser.add_argument("--reference-paged", type=Path)
    parser.add_argument("--diagnostic-trials", type=int, default=4)
    parser.add_argument("--helper-comparison", choices=("system", "append"), default="system",
                        help="Helper actions: Full/Index/Batch/helper or shared continuous Torch/helper append control")
    args = parser.parse_args()
    if args.trials is None:
        args.trials = 12 if args.action == "consumer" else 8 if args.action.startswith(("batch-", "helper-")) else 10
    if args.steps < 1 or (args.action != "probe" and args.input is None):
        parser.error("execution requires an input and positive Decode step count")
    prefixes = sorted(set(args.prefixes))
    if args.action == "local-validate":
        return run_local_validation(args)
    if args.action.startswith("helper-"):
        group_size = 2 * len(HELPER_PATHS if args.helper_comparison == "system" else CONTIGUOUS_PATHS)
        if (args.compare_kvcache or args.consumer != "varlen" or args.warmup < 0 or
                args.trials < group_size or args.trials % group_size or
                (args.action == "helper-bench" and (args.validated is None or not prefixes or
                                                  prefixes[0] < 1 or prefixes[-1] != args.steps))):
            parser.error("helper needs balanced groups, nonnegative warmup and its own complete-prefix proof for bench")
        return run_helper_experiment(args)
    if args.action.startswith("batch-"):
        if (args.compare_kvcache or args.warmup < 0 or args.trials < 8 or args.trials % 8 or
                args.profiler_steps < 0 or (args.action == "batch-bench" and
                (args.validated is None or not prefixes or prefixes[0] < 1 or prefixes[-1] != args.steps))):
            parser.error("B needs 8n groups, nonnegative warmup/profiler steps and a matching proof with complete positive prefixes for bench")
        return run_batch_experiment(args)
    if args.action == "bench":
        if not prefixes or prefixes[0] < 1 or prefixes[-1] > args.steps or args.validated is None:
            parser.error("bench needs a correctness proof and positive prefixes within declared steps")
        if args.warmup < 0 or args.trials < 10 or args.trials % (2 * len(PATHS)):
            parser.error("bench trials must be a positive multiple of 10 and warmup nonnegative")
    if args.action == "profile" and (args.validated is None or args.trials < 2 or args.trials % 2 or
                                     args.warmup < 0 or args.profiler_steps < 0):
        parser.error("profile needs a correctness proof, a positive even trial count, and nonnegative warmup/profiler steps")
    if args.action == "compare-cpu":
        if (args.reference_paged is None or not args.reference_paged.is_file() or args.validated is None or
                args.trials != 10 or args.warmup < 0 or args.diagnostic_trials < 0 or args.diagnostic_trials % 2 or
                prefixes[0] < 1 or prefixes[-1] != args.steps):
            parser.error("compare-cpu needs a frozen reference, proof, 10 trials, complete positive prefixes, and nonnegative even diagnostic trials")
    calls = consumer_sample_calls(args.steps) if args.calls is None else sorted(set(args.calls))
    if args.action == "consumer":
        if (args.validated is None or args.consumer != "varlen" or args.trials < 12 or args.trials % 12 or
                args.warmup < 1 or args.repeats < 1 or not calls or calls[0] < 1 or calls[-1] > args.steps):
            parser.error("consumer needs a matching proof, varlen, positive warmup/repeats, 12n groups and calls within the trajectory")
    elif args.compare_kvcache:
        parser.error("--compare-kvcache is only supported by consumer diagnosis")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-incremental-reference-1", "action": args.action, "status": "RUNNING",
              "environment": environment(), "consumer": args.consumer, "results": [],
              "scope": "functional correctness only; five runtime backings coexist with raw oracle scratch; no latency/peak-memory benchmark, original Cache takeover or model-quality claim"}
    if args.action in {"validate", "bench", "profile", "compare-cpu", "consumer"}:
        report.update(schema="kvzap-incremental-measurement-1", execution_mode=EXECUTION_MODE,
                      paths=list(PATHS), page_size=256,
                      scope="isolated candidate lifecycle on saved native inputs; common initial KV/Q/new-KV resident; no original Cache takeover, independent Full-KV generation, model VRAM or hardware claim")
    try:
        with torch.inference_mode():
            if args.action == "probe":
                report["probe"] = consumer_probe()
            else:
                evidence = torch.load(args.input, map_location="cpu", weights_only=True)
                if (evidence.get("schema") != "kvzap-native-software-loop-delta-input-1" or
                        evidence.get("profile") != "kvzap_native_post_hook"):
                    raise ValueError("unified Full-KV control requires compact creation-time native K/V")
                if evidence["window"] != 128 or args.steps > evidence["decode_steps"]:
                    raise ValueError("requested native window/steps differ from the available input")
                layers = evidence["layers"] if args.layers is None else args.layers
                if not layers or len(set(layers)) != len(layers) or not set(layers).issubset(evidence["layers"]):
                    raise ValueError("layers must be unique existing capture layers")
                report.update(input=str(args.input.resolve()), steps=args.steps, layers=layers,
                              profile=evidence["profile"], request_id=evidence["request_id"],
                              context_tokens=evidence["context_tokens"], declared_max_append=args.steps,
                              input_bytes=args.input.stat().st_size, input_mtime_ns=args.input.stat().st_mtime_ns)
                if args.action in {"bench", "profile", "compare-cpu", "consumer"}:
                    proof = json.loads(args.validated.read_text())
                    validate_benchmark_proof(proof, report)
                    report.update(validated=str(args.validated.resolve()), prefixes=prefixes,
                                  settings={"warmup": args.warmup, "trials": args.trials})
                if args.action == "profile":
                    report.update(schema="kvzap-paged-profile-1", measured_paths=["paged"],
                                  settings={"warmup": args.warmup, "trials": args.trials,
                                            "profiler_steps": args.profiler_steps, "profiler_layer": args.profiler_layer})
                    report.pop("prefixes", None)
                if args.action == "compare-cpu":
                    report.update(schema="kvzap-paged-cpu-comparison-1", paths=list(CPU_COMPARE_PATHS),
                                  reference_paged=str(args.reference_paged.resolve()),
                                  settings={"warmup": args.warmup, "trials": args.trials,
                                            "diagnostic_trials": args.diagnostic_trials},
                                  scope="frozen/current Paged CPU implementation comparison; shared Attention and native masks; not five-path or model latency")
                modules = candidate_modules() if args.action in {"validate", "bench", "profile", "compare-cpu", "consumer"} else None
                reference_modules = load_reference_paged(modules, args.reference_paged) if args.action == "compare-cpu" else None
                for layer in layers:
                    if args.action == "check":
                        result = check_layer(evidence, layer, args.steps, args.consumer)
                    else:
                        prepared = prepare_layer(evidence, layer, args.steps)
                        prepared["consumer"] = args.consumer
                        if args.action == "validate":
                            result = validate_isolated_layer(evidence, prepared, modules)
                        elif args.action == "bench":
                            result = benchmark_layer(prepared, prefixes, modules, args.warmup, args.trials)
                        elif args.action == "compare-cpu":
                            result = compare_cpu_layer(evidence, prepared, modules, reference_modules, proof, prefixes,
                                                       args.warmup, args.trials, args.diagnostic_trials)
                        elif args.action == "consumer":
                            result = diagnose_consumers(evidence, prepared, modules, proof, calls,
                                                        args.warmup, args.trials, args.repeats,
                                                        compare_kvcache=args.compare_kvcache)
                        else:
                            result = profile_paged_layer(evidence, prepared, modules, proof, args.warmup, args.trials,
                                args.profiler_steps if layer == args.profiler_layer else 0,
                                args.output / f"layer_{layer}_profiler_trace.json")
                        del prepared
                    report["results"].append(result)
                    gc.collect()
                    torch.cuda.synchronize()
                    torch.cuda.empty_cache()
                    print(json.dumps({args.action: "LAYER_DONE", "layer": layer}), flush=True)
                if args.action == "consumer":
                    report.update(schema="kvzap-consumer-diagnosis-1", execution_mode="ready_consumer_v1",
                                  paths=(["full", "paged", "paged_kvcache"] if args.compare_kvcache else ["full", "index", "paged"]), calls=calls,
                                  settings={"warmup": args.warmup, "trials": args.trials, "repeats": args.repeats},
                                  scope="input-ready warm repeated Consumer calls; not lifecycle latency, GPU kernel time, peak memory or hardware benefit")
                    report.pop("prefixes", None)
                    report["measurement_contract"] = {
                        "wrapper": "K/V backing and selection/length inputs ready; existing full/index/paged preparation and FA inside call; index includes prepare_attention_metadata on its real capacity mask",
                        "prepared": "Q, active block table, device lengths/cu_seqlens and host maximum length ready; same existing native FA entrypoint; no new kernel or Consumer",
                        "excluded": "all candidate initialization, source append, selection/Adapter, mask upload, gather/compaction, page update, current-input preparation and independent oracle/readback; prepared additionally excludes Consumer metadata preparation",
                        "timing": "input-ready sync outside each block; warm repeated inputs; six conditions rotate/reverse over 12n paired groups; synchronized wall and CUDA interval per call including dispatch gaps; not pure kernel time",
                        "correctness": "each measured wrapper and prepared entry independently checked against raw same-set FP32/BF16 gate before timing; exact identity and readonly storage checks outside timing; Full uses all records, not sparse-output equality",
                        "limits": "three diagnostic backings coexist, warm caches/repeats; selected true calls only, no extrapolated 257-step total or memory claim; signed full-minus-sparse call differences are local observations, not a strict lower bound or complete engine budget",
                    }
                    if args.compare_kvcache:
                        report["consumer_comparison"] = "same_kvcache_with_paged_varlen_control"
                        report["measurement_contract"].update(
                            wrapper="K/V and selection/length inputs ready; Full kvcache, Paged varlen and Paged kvcache existing wrappers retain their own preparation",
                            attribution="Full/Paged same kvcache entry isolates the previous entry confound; same Paged backing varlen-minus-kvcache measured within each group; still includes API/dispatch and physical-layout differences",
                            backings="same Full/Index/Paged lifecycle replay and residency as original diagnosis; Index is not timed in this comparison; original consumer mode and all previous outputs preserved")
                if args.action in {"validate", "bench", "profile", "compare-cpu"}:
                    report["measurement_contract"] = {
                        "start": "post-prefill raw KV and canonical S/P ready, before the candidate creates its own backing; initialization and capacity allocation charged",
                        "steps": "real Q/new KV/current S/P; private source append, selection/index uploads, allocations, metadata, copies, FA and logical post commit; no phantom N+1 compaction",
                        "end": "N Attention readers completed and their post-hook state logically committed; current physical backing plus last output kept for end memory",
                        "common_inputs": "initial raw K/V plus Q/new-KV deltas resident on GPU; canonical current/post S/P on CPU; no future full dense GPU snapshots",
                        "excluded": "model/predictor/capture, input H2D, common frontend normalization/Adapter validation, independent oracle and readback",
                        "capacity": "fixed declared max_append for every prefix and path, using initial selection plus worst-case new records; no future mask capacity oracle",
                        "correctness": "validate runs the same initialize/candidate_step/sequence as bench; oracle observer exists only in validate; bench requires matching input/size/mtime/environment/consumer/capacity/paths PASS",
                        "timing": "fresh state and empty CUDA allocator before every sample; kernel warmup outside timing; pre-exercised CUDA events; synchronized cumulative wall/event at init0 and requested prefixes; later prefixes include earlier barriers",
                        "cuda_interval": "submission-inclusive interval, including CPU dispatch gaps; not isolated kernel time or a GPU-busy claim",
                        "order": "five-path cyclic rotations and reversals; 10 groups put each path in each position twice",
                        "memory": "separate untimed single-candidate windows; gc/sync/empty_cache then baseline/resetpeak; reports allocated/reserved, end with cache+last output, and released bytes; accounting after completed end",
                        "accounting": "all stats after synchronized trajectory; no positions/materialize/cold witness/oracle in bench; native logical copy counters remain included and are not HBM transactions",
                        "limits": "one saved native sparse-model trajectory, CPU canonical descriptors, single stream and fixed capacity; head-as-pseudo-batch Full-KV is an execution control, not an optimized full-model system",
                    }
                if args.action == "compare-cpu":
                    report["measurement_contract"].update(
                        correctness="current real event hooks versus frozen reference plus independent raw gate and preserved proof accounting",
                        order="10 reference/cpu_optimized groups, alternating order; each variant first five times",
                        memory="separate single-variant windows at the complete trajectory endpoint only; baseline/peak/end/released retained")
                    report["comparison_contract"] = {
                        "scope": "CPU snapshot/plan comparison only; shared Attention, unchanged native mask/effective boundary, page layout and GPU tail operations",
                        "reference": "independently loaded frozen Paged library; original result roots remain untouched",
                        "primary_timing": "cold allocator and fixed capacity; initialization and requested cumulative prefixes synchronized; no per-stage fences; CPU work stays inside timing",
                        "diagnostics": "separate old/new instrumented trajectories with only terminal recorder fence; original blocking uploads/item synchronization retained; do not replace primary timings or mix clocks",
                        "limits": "diagnostic perturbation and dynamic frequency are not isolated; no raw oracle in timed windows; not an optimal GPU or end-to-end claim",
                    }
                if args.action == "profile":
                    report["measurement_contract"].update(
                        timing="fresh cold allocator; paired whole-trajectory control/instrumented, no prefix/stage fences; only final event synchronized",
                        order="control/instrumented alternation, each mode first in half the trials",
                        memory="no new peak-memory benchmark; existing common inputs and native object/copy accounting only; validation oracle outside all timed windows",
                        correctness="stepwise real event-hook versus plain, independent raw same-set numeric gate, matching preserved proof and final accounting")
                    report["profile_contract"] = {
                        "baseline": "preserved five-path baseline untouched; fresh Paged control versus instrumented diagnostic, alternating order",
                        "timing": "fresh cold allocator, initialized and exercised events outside timing; no prefix or stage fences; only whole-trajectory end event synchronized; init included",
                        "stages": "non-nested pure CPU spans plus host submission spans and CUDA intervals; CPU and GPU overlap, do not add clocks or inclusive profiler children",
                        "synchronization": "consumer_length_sync contains actual max.item and may wait on preceding work; ending_sync is only terminal wait; blocking uploads can synchronize too",
                        "perturbation": "paired control quantifies observer/event overhead; hooks add Python function boundaries even when disabled; these diagnostics do not replace the frozen baseline or its prefix-barrier timings",
                        "correctness": "event-hook path compared stepwise against plain K/V/positions/counters/FA, independent raw same-set numerical gate, and preserved final accounting before timing",
                        "scope": "backend diagnosis on existing inputs only; raw oracle/readback outside timing; no policy/environment change or applied optimization",
                    }
        report["status"] = "PASS"
    except Exception as error:
        report["status"], report["error"] = "FAIL", repr(error)
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({args.action: "PASS", "output": str(args.output)}), flush=True)


if __name__ == "__main__":
    main()
