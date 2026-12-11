"""Phase A: correctness-only A1--A4 consumers of the frozen r9 snapshot.

This does not load a model or measure performance. Full uses the complete raw
history; the three sparse consumers use the identical retained records. The
source request remains CONTROL_UNMATCHED regardless of this local result.
"""
from __future__ import annotations

import argparse
import gc
import importlib.metadata
import json
import sys
import time
import traceback
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.run_kvzap_software_loop import load_research

ATTENTION = load_research("sparse_kv_attention")
LAYERS = {0: (182, 182, "ready"), 17: (182, 181, "await_post"), 35: (181, 181, "ready")}
FULL_CAPACITY = 4096 + 257
VARIANTS = ("A1", "A2", "A3", "A4")
SCALE = 128 ** -.5
CURRENT_CALLS = (1, 130, 257)
CURRENT_CAPTURE_SCHEMA = "kvzap-attention-layout-current-capture-1"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def bits_equal(left, right):
    """Padding may contain NaNs; preserve and compare its bits, not its value."""
    return (left.shape == right.shape and left.dtype == right.dtype and
            torch.equal(left.detach().cpu().contiguous().view(torch.uint8),
                        right.detach().cpu().contiguous().view(torch.uint8)))


def tensor_info(tensor):
    return dict(shape=list(tensor.shape), dtype=str(tensor.dtype), stride=list(tensor.stride()),
                storage_offset=tensor.storage_offset(), data_ptr=tensor.data_ptr(),
                storage_ptr=tensor.untyped_storage().data_ptr(),
                storage_bytes=tensor.untyped_storage().nbytes(),
                logical_bytes=tensor.numel() * tensor.element_size())


def normalize_uuid(value):
    return str(value).removeprefix("GPU-").lower()


def validate_metadata(metadata):
    require(metadata.get("schema") == "kvzap-triggered-capture-diagnostic-1", "wrong capture schema")
    require(metadata.get("diagnostic_only") is True and metadata.get("capture_complete") is True,
            "incomplete or non-diagnostic source")
    require(metadata.get("trigger_status") == "TRIGGERED" and metadata.get("snapshot_error") is None
            and metadata.get("cleanup_error") is None, "capture or cleanup failed")
    trigger = metadata["trigger"]
    require((trigger["call"], trigger["layer"], trigger["phase"]) ==
            (182, 17, "after_attention_validation_before_o_proj_and_post"), "wrong r9 capture point")
    require(metadata.get("generation_mode") == "natural_free_generation" and
            metadata.get("runner_action") == "validate", "wrong source execution contract")
    require(set(metadata["states"]["selected"]) == {str(layer) for layer in LAYERS}, "wrong selected layers")
    for layer, (call, post, phase) in LAYERS.items():
        state = metadata["states"]["selected"][str(layer)]
        for field in ("attention_call", "producer_current_call", "context_call", "expected_attention_call"):
            require(state[field] == call, f"layer {layer}: wrong {field}")
        for field in ("producer_post_call", "context_published_call", "frontend_post_call", "expected_post_call"):
            require(state[field] == post, f"layer {layer}: wrong {field}")
        require(state["context_phase"] == phase, f"layer {layer}: wrong phase")
        require(state["current_qkv_position"] == 4096 + call - 1 and
                state["raw_history_rows"] == 4096 + call, f"layer {layer}: wrong logical position")
        require(state["qkv_and_backend_output_valid"] is True and not state["not_yet_produced"],
                f"layer {layer}: missing current QKV/output")


def validate_layer(tensors, state, *, full_capacity=FULL_CAPACITY):
    """CPU identity gate, independent of every candidate's CUDA output."""
    require(all(t.device.type == "cpu" for t in tensors.values()), "identity gate requires CPU inputs")
    q, raw_k, raw_v = (tensors[key] for key in ("producer/query", "raw_history/keys", "raw_history/values"))
    pool_k, pool_v = tensors["state/keys"], tensors["state/values"]
    require(q.shape == (1, 32, 1, 128) and q.dtype == torch.bfloat16, "wrong Q/GQA profile")
    require(raw_k.ndim == 4 and raw_k.shape[:2] == (1, 8) and raw_k.shape[-1] == 128
            and raw_v.shape == raw_k.shape, "wrong raw history shape")
    rows = raw_k.shape[2]
    require(rows == state["raw_history_rows"] and rows - 1 == state["current_qkv_position"]
            and 0 < rows <= full_capacity, "raw history/current Q/capacity mismatch")
    require(pool_k.ndim == 4 and pool_k.shape[1:] == (256, 1, 128) and pool_v.shape == pool_k.shape,
            "wrong paged pool shape")
    require(all(t.dtype == torch.bfloat16 for t in (raw_k, raw_v, pool_k, pool_v)), "wrong KV dtype")
    require(pool_k.is_contiguous() and pool_v.is_contiguous() and q.is_contiguous(), "noncontiguous source storage")
    require(all(bool(torch.isfinite(t).all()) for t in (q, raw_k, raw_v)), "nonfinite live raw input")
    require(bits_equal(q, tensors["backend/query_slot"]), "query differs from backend slot")
    for kind, raw in (("key", raw_k), ("value", raw_v)):
        require(bits_equal(tensors[f"producer/{kind}"], raw[:, :, -1:]) and
                bits_equal(tensors[f"backend/{kind}_slot"], raw[:, :, -1:]), "current KV outlet differs from raw")
    require(tensors["backend/position_cuda"].numel() == 1 and
            int(tensors["backend/position_cuda"]) == rows, "next-write cursor mismatch")
    lengths, bases = tensors["state/lengths_cuda"], tensors["state/row_bases_cuda"]
    table, positions = tensors["state/block_table"], tensors["state/position_pool"]
    total = pool_k.shape[0] * 256
    require(lengths.shape == bases.shape == (8,) and lengths.dtype == torch.int32 and bases.dtype == torch.int64
            and lengths.is_contiguous() and bases.is_contiguous(),
            "wrong length/base metadata")
    require(table.ndim == 2 and table.shape[0] == 8 and table.dtype == torch.int32 and table.is_contiguous(),
            "wrong block table")
    require(positions.shape == (total,) and positions.dtype == torch.int64, "wrong position pool")
    boundaries = [int(v) for v in bases] + [total]
    require(boundaries[0] == 0 and all(a < b and a % 256 == 0 and b % 256 == 0
            for a, b in zip(boundaries, boundaries[1:])), "non-partitioned physical capacity")
    selected = torch.zeros((8, rows), dtype=torch.bool)
    physical_positions, capacities = [], []
    for head, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        length, capacity = int(lengths[head]), end - start
        require(0 < length <= capacity <= table.shape[1] * 256, "invalid effective length/capacity")
        count = capacity // 256
        require(torch.equal(table[head, :count], torch.arange(start // 256, end // 256, dtype=torch.int32)),
                "block table differs from physical segment")
        require(bool((table[head, count:] == 0).all()), "unexpected reserved table padding")
        pos = positions[start:start + length]
        require(bool(((pos >= 0) & (pos < rows)).all()) and pos.unique().numel() == length,
                "duplicate or invalid live position")
        require(bool((pos == rows - 1).any()), "current KV missing from live records")
        for pool, raw in ((pool_k, raw_k), (pool_v, raw_v)):
            live = pool.view(total, 1, 128)[start:start + length, 0]
            require(bits_equal(live, raw[0, head, pos]), "live KV identity differs from raw history")
        selected[head, pos] = True
        physical_positions.append(pos.clone())
        capacities.append(capacity)
    require(tensors["backend/graph_output"].shape == q.shape and
            bool(torch.isfinite(tensors["backend/graph_output"]).all()), "invalid saved historical output")
    return dict(lengths=lengths.tolist(), boundaries=boundaries, capacities=capacities,
                physical_positions=physical_positions, selected=selected, full_rows=rows,
                max_seqlen_k=table.shape[1] * 256, full_capacity=full_capacity)


def load_capture(directory):
    if (directory / "summary.json").is_file():
        current = json.loads((directory / "summary.json").read_text())
        if current.get("schema") == CURRENT_CAPTURE_SCHEMA:
            return load_current_capture(directory, current)
    metadata = json.loads((directory / "diagnostic.json").read_text())
    validate_metadata(metadata)
    source_failure = json.loads((directory / "model/failure.json").read_text())
    identity = source_failure["device_identity"]
    require(identity["name"] == "NVIDIA A100-PCIE-40GB" and bool(identity["uuid"]), "wrong source GPU identity")
    require(source_failure["status"] == "FAIL" and source_failure["action"] == "validate", "source failure provenance missing")
    saved = torch.load(directory / "diagnostic_snapshots.pt", map_location="cpu", weights_only=True)
    require(saved.get("diagnostic_only") is True and isinstance(saved.get("tensors"), dict), "wrong snapshot payload")
    tensors = saved["tensors"]
    require(set(tensors) == set(metadata["snapshots"]), "snapshot tensor inventory differs")
    nbytes = 0
    for name, tensor in tensors.items():
        info = metadata["snapshots"][name]
        require(isinstance(tensor, torch.Tensor) and list(tensor.shape) == info["shape"] and
                str(tensor.dtype) == info["dtype"] and tensor.numel() * tensor.element_size() == info["bytes"],
                f"snapshot descriptor differs: {name}")
        nbytes += info["bytes"]
    require(nbytes == metadata["snapshot_bytes"], "snapshot byte inventory differs")
    layers = {}
    for layer in LAYERS:
        stem = f"selected/layer{layer}/"
        source = {key[len(stem):]: value for key, value in tensors.items() if key.startswith(stem)}
        layout = validate_layer(source, metadata["states"]["selected"][str(layer)])
        layers[layer] = (source, layout)
    return metadata, identity, layers


def validate_current_manifest(metadata):
    """The sampled model request is diagnostic; local consumers keep strict gates."""
    require(metadata.get("schema") == CURRENT_CAPTURE_SCHEMA, "wrong current capture schema")
    require(metadata.get("diagnostic_only") is True, "current capture must remain diagnostic")
    require(metadata.get("capture_complete") is True and metadata.get("status") in
            {"PASS", "COMPLETED_WITH_NUMERICAL_DIFFERENCES"}, "current model capture incomplete")
    require(metadata.get("context_tokens") in (4096, 16384) and
            metadata.get("calls") == list(CURRENT_CALLS) and metadata.get("layers") == list(range(36)),
            "wrong Phase C layer/context/call coverage")
    expected = {(layer, call) for call in CURRENT_CALLS for layer in range(36)}
    entries = metadata.get("snapshots", [])
    require(metadata.get("snapshot_count") == 108 and len(entries) == 108 and
            {(entry["layer"], entry["call"]) for entry in entries} == expected,
            "missing or duplicate current snapshots")
    require(len({entry["snapshot_id"] for entry in entries}) == 108, "duplicate snapshot ID")
    for entry in entries:
        require(entry["snapshot_id"] == f"u{entry['call']:03d}_layer_{entry['layer']:02d}",
                "snapshot ID does not identify call and layer")
        for field, filename in (("metadata", "metadata.json"), ("source_inputs", "source_inputs.pt")):
            require(entry[field] == f"snapshots/{entry['snapshot_id']}/{filename}", "wrong snapshot artifact path")
    require(metadata.get("generation_mode") == "natural_free_generation" and
            metadata.get("runner_action") == "validate", "wrong current generation contract")
    contract = metadata["contract"]
    expected_contract = dict(path="sparse", layers=list(range(36)), context_tokens=metadata["context_tokens"],
        capacity=257, threshold=-4, window=128, dtype="bf16", input_supply="real_current_only",
        native_cache_retained=False, selected_cache_ownership="backend_after_prefill",
        selection_dispatch="fixed_single_fused_w128_v1")
    require(all(contract.get(key) == value for key, value in expected_contract.items()) and
            "score_execution" not in contract and "output_views" not in contract and metadata.get("steps") == 257,
            "current capture differs from frozen fixed-post contract")
    device = metadata["device_identity"]
    require(device["name"] == "NVIDIA A100-PCIE-40GB" and bool(device["uuid"]), "wrong source GPU identity")


class CurrentSnapshots:
    """Load and verify one CPU snapshot at a time, never 108 full KV histories."""
    def __init__(self, directory, metadata):
        self.directory, self.metadata = directory, metadata

    def items(self):
        for entry in self.metadata["snapshots"]:
            state_record = json.loads((self.directory / entry["metadata"]).read_text())
            require(state_record.get("schema") == "kvzap-attention-layout-current-snapshot-1" and
                    state_record.get("diagnostic_only") is True and state_record.get("status") == "PASS" and
                    state_record.get("identity", {}).get("selected_exact") is True, "invalid current snapshot metadata")
            for field in ("snapshot_id", "layer", "call"):
                require(state_record[field] == entry[field], "snapshot identity differs from manifest")
            context, call = self.metadata["context_tokens"], entry["call"]
            require(state_record["context_tokens"] == context and state_record["full_capacity"] == context + 257,
                    "snapshot capacity differs from request")
            state = state_record["state"]
            for field in ("attention_call", "producer_current_call", "context_call"):
                require(state[field] == call, "snapshot is not at its stated consumer call")
            for field in ("producer_post_call", "context_published_call"):
                require(state[field] == call - 1, "snapshot applied a future post")
            require(state["context_post_version"] == 2 * call - 1 and
                    state["context_phase"] == "await_post" and state["raw_history_rows"] == context + call and
                    state["current_qkv_position"] == context + call - 1, "snapshot lifecycle boundary differs")
            source_path = self.directory / entry["source_inputs"]
            source = torch.load(source_path, map_location="cpu", weights_only=True)
            require(set(source) == set(state_record["tensors"]), "current tensor inventory differs")
            payload = 0
            for key, value in source.items():
                descriptor = state_record["tensors"][key]
                require(isinstance(value, torch.Tensor) and list(value.shape) == descriptor["shape"] and
                        str(value.dtype) == descriptor["dtype"] and
                        value.numel() * value.element_size() == descriptor["bytes"], "current tensor descriptor differs")
                payload += descriptor["bytes"]
            require(payload == state_record["tensor_bytes"], "current tensor payload differs")
            identity = validate_layer(source, state, full_capacity=context + 257)
            for key in ("lengths", "capacities", "boundaries", "full_rows", "max_seqlen_k"):
                require(identity[key] == state_record["identity"][key], "reloaded snapshot identity differs from capture")
            identity.update(source_reference=str(source_path.resolve()), source_metadata=str((self.directory / entry["metadata"]).resolve()),
                            source_layer=entry["layer"], source_call=call, context_tokens=context, source_state=state,
                            source_attention_check=state_record.get("source_attention_check"))
            yield entry["snapshot_id"], (source, identity)
            del source, identity


def load_current_capture(directory, metadata):
    validate_current_manifest(metadata)
    metadata = dict(metadata, states={"math_flags": metadata["math_flags"]})
    return metadata, metadata["device_identity"], CurrentSnapshots(directory, metadata)


def snapshot_directory(output, key):
    return output / (f"layer_{key}" if isinstance(key, int) else key)


def construct_layouts(source, identity, device):
    """A2 is a copy in original physical order; A4 aliases A3's entire pool."""
    query = source["producer/query"].to(device=device, copy=True)
    paged_k = source["state/keys"].to(device=device, copy=True)
    paged_v = source["state/values"].to(device=device, copy=True)
    total = paged_k.shape[0] * 256
    flat_k, flat_v = paged_k.view(total, 1, 128), paged_v.view(total, 1, 128)
    starts, lengths = identity["boundaries"][:-1], identity["lengths"]
    compact_k = torch.cat([flat_k[start:start + length] for start, length in zip(starts, lengths)])
    compact_v = torch.cat([flat_v[start:start + length] for start, length in zip(starts, lengths)])
    full_k = torch.zeros((8, identity["full_capacity"], 1, 128), dtype=query.dtype, device=device)
    full_v = torch.zeros_like(full_k)
    for target, raw in ((full_k, source["raw_history/keys"]), (full_v, source["raw_history/values"])):
        target[:, :identity["full_rows"], 0].copy_(raw[0])
    length_tensor = source["state/lengths_cuda"].to(device=device, copy=True)
    common = dict(q=query, lengths=length_tensor)
    cu_q = torch.arange(9, dtype=torch.int32, device=device)
    compact_bounds = [0]
    for length in lengths:
        compact_bounds.append(compact_bounds[-1] + length)
    layouts = {
        "A1": dict(q=query, k=full_k, v=full_v,
                   lengths=torch.full((8,), identity["full_rows"], dtype=torch.int32, device=device)),
        "A2": dict(common, k=compact_k, v=compact_v, cu_q=cu_q,
                   cu_k=torch.tensor(compact_bounds, dtype=torch.int32, device=device)),
        "A3": dict(common, k=paged_k, v=paged_v,
                   table=source["state/block_table"].to(device=device, copy=True)),
        "A4": dict(common, k=flat_k, v=flat_v, cu_q=cu_q,
                   cu_k=torch.tensor(identity["boundaries"], dtype=torch.int32, device=device)),
    }
    require(bits_equal(query, source["producer/query"]), "Q transfer changed input")
    require(bits_equal(length_tensor, source["state/lengths_cuda"]), "length transfer changed metadata")
    require(bits_equal(layouts["A3"]["table"], source["state/block_table"]), "table transfer changed metadata")
    require(cu_q.cpu().tolist() == list(range(9)) and
            layouts["A2"]["cu_k"].cpu().tolist() == compact_bounds and
            layouts["A4"]["cu_k"].cpu().tolist() == identity["boundaries"], "CUDA cumulative boundaries differ")
    require(layouts["A1"]["lengths"].cpu().tolist() == [identity["full_rows"]] * 8,
            "Full CUDA lengths differ")
    for kind in ("k", "v"):
        source_kind = "keys" if kind == "k" else "values"
        require(bits_equal(layouts["A3"][kind], source[f"state/{source_kind}"]), "paged KV transfer changed input")
        require(bits_equal(layouts["A1"][kind][:, :identity["full_rows"], 0], source[f"raw_history/{source_kind}"][0]),
                "Full KV transfer changed input")
        require(layouts["A4"][kind].untyped_storage().data_ptr() == layouts["A3"][kind].untyped_storage().data_ptr()
                and layouts["A4"][kind].data_ptr() == layouts["A3"][kind].data_ptr(), "A4 KV is not a storage alias")
        require(layouts["A2"][kind].untyped_storage().data_ptr() != layouts["A3"][kind].untyped_storage().data_ptr(),
                "A2 unexpectedly aliases its source")
        require(bits_equal(layouts["A2"][kind], torch.cat([
            layouts["A4"][kind][start:start + length] for start, length in zip(starts, lengths)])),
            "A2 packing changed physical record order")
        require(layouts["A4"][kind].stride(-1) == 1, "A4 would require interface contiguity copy")
    return layouts


def make_consumer(name, layout, max_seqlen_k):
    from flash_attn import flash_attn_with_kvcache
    from flash_attn.flash_attn_interface import _flash_attn_varlen_forward

    q = layout["q"]
    if name in ("A1", "A3"):
        q_view = q[0, :, 0].reshape(8, 1, 4, 128)

        def run():
            return flash_attn_with_kvcache(q_view, layout["k"], layout["v"], k=None, v=None,
                rotary_cos=None, rotary_sin=None, cache_seqlens=layout["lengths"],
                block_table=layout.get("table"), softmax_scale=SCALE, causal=True,
                window_size=(-1, -1), num_splits=0).reshape_as(q)
    else:
        q_view = q[0, :, 0].reshape(8, 4, 128)

        def run():
            return _flash_attn_varlen_forward(q_view, layout["k"], layout["v"],
                layout["cu_q"], layout["cu_k"], 1, max_seqlen_k, 0.0, SCALE, True,
                window_size_left=-1, window_size_right=-1, softcap=0.0,
                alibi_slopes=None, return_softmax=False, block_table=None,
                leftpad_k=None, seqused_k=layout["lengths"], zero_tensors=False)[0].reshape_as(q)
    require(q_view.untyped_storage().data_ptr() == q.untyped_storage().data_ptr(), "Q preparation copied storage")
    return run


def references(query, raw_k, raw_v, selected):
    fp32 = ATTENTION.dense_reference(query.float(), raw_k.float(), raw_v.float(), selected, SCALE)
    baseline = ATTENTION.dense_reference(query, raw_k, raw_v, selected, SCALE, upcast=False, reorder_ops=True)
    return dict(reference_fp32=fp32, reference_bf16=fp32.to(query.dtype), pytorch_baseline=baseline)


def check_output(query, raw_k, raw_v, selected, output, directory, label):
    """Keep the production numerical gate, including its zero-error boundary.

    The validator's materialized check uses canonical raw order. Consumer inputs
    retain physical order and are checked separately by validate_layer. Neither
    candidate packing nor candidate output is used to produce the references.
    """
    canonical_k = torch.cat([raw_k[0, h, selected[h].to(raw_k.device)] for h in range(8)]).unsqueeze(1)
    canonical_v = torch.cat([raw_v[0, h, selected[h].to(raw_v.device)] for h in range(8)]).unsqueeze(1)
    lengths = tuple(int(value) for value in selected.sum(dim=1))
    refs = references(query, raw_k, raw_v, selected)
    evidence = dict(output=output.detach().cpu().clone(),
                    **{key: value.detach().cpu() for key, value in refs.items()})
    torch.save(evidence, directory / f"{label}.pt")
    try:
        stats = ATTENTION.validate_attention(query, raw_k, raw_v, selected, canonical_k, canonical_v,
            lengths, SCALE, actual_output=output)
    except ATTENTION.AttentionValidationError as error:
        torch.save({key: value.detach().cpu() for key, value in error.tensors.items()},
                   directory / f"{label}_failure.pt")
        (directory / f"{label}_failure.json").write_text(json.dumps(error.stats, indent=2) + "\n")
        if not error.stats["finite"]:
            raise
        stats = dict(error.stats, numerical_pass=False)
    else:
        stats = dict(stats, numerical_pass=True)
    # validate_attention owns the unchanged gate and recomputes its references.
    # Do not silently claim the independently saved reference run is identical:
    # verify its complete reported error metrics against that actual gate.
    fa_error = (output.float() - refs["reference_bf16"].float()).abs()
    pt_error = (refs["pytorch_baseline"].float() - refs["reference_bf16"].float()).abs()
    require(float(fa_error.max()) == stats["max_abs_error"] and float(fa_error.mean()) == stats["mean_abs_error"]
            and float(pt_error.max()) == stats["pytorch_max_abs_error"] and
            float((output.float() - refs["reference_fp32"]).abs().max()) == stats["fa_vs_fp32_max_abs_error"],
            "saved reference run differs from gate metrics")
    for head, row in enumerate(stats["per_kv_head"]):
        require(float(fa_error[:, head * 4:(head + 1) * 4].max()) == row["max_abs_error"] and
                float(fa_error[:, head * 4:(head + 1) * 4].mean()) == row["mean_abs_error"] and
                float(pt_error[:, head * 4:(head + 1) * 4].max()) == row["pytorch_max_abs_error"],
                "saved per-head reference metrics differ from gate")
    stats["saved_reference_metrics_match_gate"] = True
    stats.update(label=label, artifact=f"{label}.pt")
    return stats, evidence


def snapshot_inputs(layout):
    return {key: value.detach().cpu().clone() for key, value in layout.items()}


def assert_readonly(layout, saved):
    for key, before in saved.items():
        require(bits_equal(layout[key], before), f"consumer mutated input: {key}")


def padding_slices(name, layout, identity):
    if name == "A2":
        return []
    if name == "A1":
        return [(layout[kind][:, identity["full_rows"]:], kind) for kind in ("k", "v")]
    return [(layout[kind].view(-1, 1, 128)[start + length:end], kind)
            for kind in ("k", "v")
            for start, end, length in zip(identity["boundaries"], identity["boundaries"][1:], identity["lengths"])]


def mutation_target(name, layout, identity, raw_k):
    positions = (torch.arange(identity["full_rows"]) if name == "A1" else identity["physical_positions"][0])
    keys = raw_k[0, 0, positions.to(raw_k.device)].float()
    query = layout["q"][0, 0, 0].float()
    physical_index = int(torch.mv(keys, query).argmax())
    position = int(positions[physical_index])
    if name == "A1":
        target = layout["v"][0, position, 0]
    else:
        target = layout["v"].view(-1, 1, 128)[physical_index, 0]
    return position, physical_index, target


def validate_variant(name, layout, identity, raw_k, raw_v, directory, *, save_large_inputs=True):
    directory.mkdir()
    records = []
    report = dict(status="RUNNING", inputs={key: tensor_info(value) for key, value in layout.items()},
                  outputs=records, same_set="full" if name == "A1" else "sparse",
                  max_seqlen_k=identity["full_capacity"] if name == "A1" else identity["max_seqlen_k"],
                  padding_isolation_applicable=name != "A2", no_performance_timing=True)
    report["kv_storage"] = dict(
        representation={"A1": "full-contiguous", "A2": "sparse-compact",
                        "A3": "sparse-paged", "A4": "sparse-segmented-alias"}[name],
        shares_A3_storage=name == "A4", zero_kv_copy_from_A3=name == "A4",
        packing_copy_bytes=(layout["k"].numel() + layout["v"].numel()) * layout["k"].element_size() if name == "A2" else 0,
        scope="A4 alias construction only; excludes source H2D, metadata, output/LSE/library workspace; no HBM claim")
    def write_report():
        (directory / "validation.json").write_text(json.dumps(report, indent=2) + "\n")
    write_report()
    selected = torch.ones_like(identity["selected"]) if name == "A1" else identity["selected"]
    def observe(label, output, values=raw_v):
        stats, tensors = check_output(layout["q"], raw_k, values, selected, output, directory, label)
        records.append(stats)
        write_report()
        return tensors
    try:
        original = snapshot_inputs(layout)
        if save_large_inputs:
            torch.save(original, directory / "consumer_inputs.pt")
        else:
            report["input_evidence"] = dict(source_reference=identity["source_reference"],
                construction="construct_layouts; same physical row order; no saved duplicate KV representation")
        consumer = make_consumer(name, layout, identity["max_seqlen_k"])
        observe("eager", consumer())
        assert_readonly(layout, original)
        owner = torch.cuda.current_stream(layout["q"].device)
        stream = torch.cuda.Stream(device=layout["q"].device)
        stream.wait_stream(owner)
        with torch.cuda.stream(stream):
            for _ in range(3):
                consumer()
        stream.synchronize()
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph, stream=stream):
            graph_output = consumer()
        owner.wait_stream(stream)
        graph.replay()
        baseline = observe("graph_replay_0", graph_output)
        assert_readonly(layout, original)
        graph.replay()
        repeated = observe("graph_replay_1", graph_output)
        require(bits_equal(baseline["output"], repeated["output"]), "identical Graph replay changed output")
        assert_readonly(layout, original)

        padding = padding_slices(name, layout, identity)
        saved_padding = [tensor.clone() for tensor, _ in padding]
        try:
            for tensor, kind in padding:
                tensor.fill_(255 if kind == "k" else -255)
            perturbed = snapshot_inputs(layout)
            graph.replay()
            result = observe("padding_replay", graph_output)
            assert_readonly(layout, perturbed)
            require(bits_equal(baseline["output"], result["output"]), "unused padding changed legal output")
        finally:
            for (tensor, _), saved in zip(padding, saved_padding):
                tensor.copy_(saved)
        assert_readonly(layout, original)

        position, physical_index, target = mutation_target(name, layout, identity, raw_k)
        before = target.clone()
        changed_values = raw_v.clone()
        try:
            target.copy_(target.float().add(128).to(target.dtype))
            changed_values[0, 0, position].copy_(target)
            changed = snapshot_inputs(layout)
            report["mutation"] = dict(kv_head=0, physical_row=physical_index, original_position=position,
                                      value_add_before_bf16_rounding=128)
            mutation_evidence = dict(modified_row=target.cpu(), original_position=position,
                                     physical_row=physical_index, kv_head=0, value_add_before_bf16_rounding=128)
            if save_large_inputs:
                mutation_evidence["values"] = changed_values.cpu()
            else:
                mutation_evidence["source_reference"] = identity["source_reference"]
            torch.save(mutation_evidence, directory / "mutation_inputs.pt")
            graph.replay()
            result = observe("valid_row_mutation", graph_output, changed_values)
            assert_readonly(layout, changed)
            require(not bits_equal(baseline["reference_bf16"], result["reference_bf16"]), "mutation invisible to reference")
            require(not bits_equal(baseline["output"], result["output"]), "Graph replay did not observe live KV change")
        finally:
            target.copy_(before)
        graph.replay()
        result = observe("restored_replay", graph_output)
        assert_readonly(layout, original)
        require(bits_equal(baseline["output"], result["output"]), "restored input did not restore Graph output")
        report.update(status="PASS" if all(row["numerical_pass"] for row in records) else "NUMERICAL_FAILURE",
                      input_readonly=True, graph_reads_latest=True, padding_isolation=True,
                      graph_replay_count=5, warmup_calls=3, eager_calls=1)
    except BaseException as error:
        report.update(status="ERROR", error=repr(error))
        write_report()
        raise
    write_report()
    return report


def check_device(device, expected_uuid):
    require(device == "cuda:0" and torch.cuda.device_count() == 1, "require exactly one visible CUDA device at cuda:0")
    torch.cuda.set_device(0)
    props = torch.cuda.get_device_properties(0)
    require(props.name == "NVIDIA A100-PCIE-40GB", "require the frozen A100 PCIe 40GB model")
    require(normalize_uuid(props.uuid) == normalize_uuid(expected_uuid), "execution GPU UUID differs from launch binding")
    require(39 * 1024**3 < props.total_memory < 41 * 1024**3, "unexpected GPU memory capacity")
    return dict(name=props.name, uuid=str(props.uuid), total_memory=props.total_memory, logical_device=device)


@torch.inference_mode()
def run(args):
    run_started = time.perf_counter_ns()
    args.output.mkdir(parents=True, exist_ok=False)
    summary = dict(schema="kvzap-attention-layout-phase-a-1", status="RUNNING", phase_a_pass=False,
                   source_capture=str(args.capture.resolve()), source_request_status="CONTROL_UNMATCHED",
                   numerical_contract="e_FA <= 2 * e_PT; no epsilon; finite failures do not pass Phase A",
                   model_loaded=False, performance_experiment=False, layers={}, ledger=[])
    current, directory, current_key = False, None, None
    def write_summary(*, full=False):
        if current and directory is not None and current_key in summary["layers"]:
            (directory / "summary.json").write_text(json.dumps(summary["layers"][current_key], indent=2) + "\n")
        if full or not current or directory is None:
            (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    def bill(stage, started, **extra):
        ended = time.perf_counter_ns()
        summary["ledger"].append(dict(stage=stage, start_perf_ns=started, end_perf_ns=ended,
                                      wall_us=(ended - started) / 1000, **extra))
    write_summary()
    try:
        metadata, source_device, layers = load_capture(args.capture)
        current = metadata.get("schema") == CURRENT_CAPTURE_SCHEMA
        summary.update(source_kind="current_36_layer" if current else "historical_r9",
                       source_request_status=metadata["status"] if current else "CONTROL_UNMATCHED")
        bill("source_manifest_or_legacy_source_validation", run_started)
        summary["source_device"] = source_device
        summary["device"] = check_device(args.device, args.expected_gpu_uuid)
        summary["cross_device_source"] = normalize_uuid(source_device["uuid"]) != normalize_uuid(summary["device"]["uuid"])
        summary["versions"] = {key: importlib.metadata.version(key) for key in ("torch", "flash-attn")}
        require(summary["versions"]["flash-attn"] == "2.8.3.post1", "unreviewed FlashAttention private interface version")
        flags = metadata["states"]["math_flags"]
        torch.backends.cuda.matmul.allow_tf32 = flags["allow_tf32"]
        torch.backends.cuda.matmul.allow_bf16_reduced_precision_reduction = flags["allow_bf16_reduced_precision_reduction"]
        torch.backends.cudnn.deterministic = flags["cudnn_deterministic"]
        torch.backends.cudnn.benchmark = flags["cudnn_benchmark"]
        torch.use_deterministic_algorithms(flags["deterministic_algorithms"])
        summary["math_flags"] = flags
        write_summary()
        before = time.perf_counter_ns()
        for layer, (source, identity) in layers.items():
            bill("snapshot_cpu_load_and_identity", before, snapshot_id=str(layer))
            layer_started = time.perf_counter_ns()
            current_key = str(layer)
            directory = snapshot_directory(args.output, layer)
            directory.mkdir()
            if current:
                (directory / "source_reference.json").write_text(json.dumps(dict(
                    source_inputs=identity["source_reference"], metadata=identity["source_metadata"]), indent=2) + "\n")
                state = identity["source_state"]
            else:
                torch.save(dict(tensors=source, identity=identity), directory / "source_inputs.pt")
                state = metadata["states"]["selected"][str(layer)]
            report = dict(status="RUNNING", source_state={key: value for key, value in state.items()
                          if key not in ("checks", "initial_checks", "posts")},
                          effective_lengths=identity["lengths"], physical_boundaries=identity["boundaries"],
                          capacities=identity["capacities"], variants={})
            report.update(source_layer=identity.get("source_layer", layer), source_call=state["attention_call"],
                          context_tokens=identity.get("context_tokens", 4096))
            summary["layers"][str(layer)] = report
            write_summary()
            layouts = construct_layouts(source, identity, args.device)
            raw_k = source["raw_history/keys"].to(args.device)
            raw_v = source["raw_history/values"].to(args.device)
            for name in VARIANTS:
                report["variants"][name] = validate_variant(name, layouts[name], identity, raw_k, raw_v,
                    directory / name, save_large_inputs=not current)
                write_summary()
            previous = source["backend/graph_output"]
            replayed_output = torch.load(directory / "A3/eager.pt", map_location="cpu", weights_only=True)["output"]
            report["historical_output_comparison"] = dict(
                same_bits=bits_equal(previous, replayed_output), max_abs=float((previous.float() - replayed_output.float()).abs().max()),
                gate=False, source_request_status=summary["source_request_status"],
                source_numerical_check=(identity.get("source_attention_check") if current else
                    next((row for row in reversed(state.get("checks", []))
                    if row.get("call") == state["attention_call"] and row.get("path") == "sparse"), None)),
                scope="Same saved Q/KV, source and execution GPU identities recorded separately; no full-request PASS claim")
            report["status"] = "PASS" if all(value["status"] == "PASS" for value in report["variants"].values()) else "NUMERICAL_FAILURE"
            torch.cuda.synchronize()
            del layouts, raw_k, raw_v, source, identity
            gc.collect()
            torch.cuda.synchronize()
            bill("snapshot_layouts_validation_evidence_and_release", layer_started, snapshot_id=str(layer))
            write_summary(full=True)
            if current and report["status"] != "PASS":
                summary["stopped_after_snapshot"] = str(layer)
                break
            before = time.perf_counter_ns()
        summary["phase_a_pass"] = all(row["status"] == "PASS" for row in summary["layers"].values())
        summary["status"] = "PASS" if summary["phase_a_pass"] else "NUMERICAL_FAILURE"
        summary["completed_variants"] = sum(len(row["variants"]) for row in summary["layers"].values())
        summary["output_checks"] = sum(len(variant["outputs"]) for row in summary["layers"].values() for variant in row["variants"].values())
        summary["run_wall_us"] = (time.perf_counter_ns() - run_started) / 1000
        summary["run_wall_scope"] = "run entry through final summary preparation; launcher child interval includes import, final serialization and process exit; ledger stages are not a replacement for total wall."
    except BaseException as error:
        summary.update(status="ERROR", phase_a_pass=False, error=repr(error), run_wall_us=(time.perf_counter_ns() - run_started) / 1000)
        (args.output / "error.txt").write_text(traceback.format_exc())
        write_summary(full=True)
        raise
    write_summary(full=True)
    return 0 if summary["phase_a_pass"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", choices=("cuda:0",), default="cuda:0")
    parser.add_argument("--expected-gpu-uuid", required=True)
    return run(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
