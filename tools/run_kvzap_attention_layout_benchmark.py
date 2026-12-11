"""Phase B: fixed-r9 Attention and packing mechanism measurements.

All primary operations replay single-stream CUDA Graphs. O is an ordinary
synchronized batch wall measurement without timing Events. E is a separate
CUDA-event span measurement, not a sum of kernel busy times. No model is loaded.
"""
from __future__ import annotations

import argparse
import gc
import importlib.metadata
import json
import math
from pathlib import Path
import random
import statistics
import sys
import time
import traceback

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import run_kvzap_attention_layout_validation as phase_a

OPERATIONS = (*phase_a.VARIANTS, "A2_pack", "A2_pack_attention")
CONDITIONS = ("warm", "cache_sweep")
BLOCKS = 6
ITERATIONS = 128
SEED = 20261211
SWEEP_BYTES = 128 * 1024**2
ATTENTION_OPERATIONS = (*phase_a.VARIANTS, "A2_pack_attention")


def validate_proof(directory, capture, expected_uuid):
    proof = json.loads((directory / "summary.json").read_text())
    phase_a.require(proof.get("schema") == "kvzap-attention-layout-phase-a-1" and
                    proof.get("status") == "PASS" and proof.get("phase_a_pass") is True,
                    "Phase A did not pass")
    phase_a.require(Path(proof["source_capture"]).resolve() == capture.resolve(), "Phase A used another source")
    phase_a.require(proof["device"]["name"] == "NVIDIA A100-PCIE-40GB" and
                    phase_a.normalize_uuid(proof["device"]["uuid"]) == phase_a.normalize_uuid(expected_uuid),
                    "Phase A and Phase B must use the selected same GPU")
    current = proof.get("source_kind") == "current_36_layer"
    if current:
        manifest = json.loads((capture / "summary.json").read_text())
        phase_a.validate_current_manifest(manifest)
        expected_keys = {row["snapshot_id"] for row in manifest["snapshots"]}
    else:
        expected_keys = {str(layer) for layer in phase_a.LAYERS}
    phase_a.require(proof["completed_variants"] == len(expected_keys) * 4 and
                    proof["output_checks"] == len(expected_keys) * 24 and
                    set(proof["layers"]) == expected_keys, "Phase A is incomplete")
    for layer, report in proof["layers"].items():
        phase_a.require(report["status"] == "PASS" and set(report["variants"]) == set(phase_a.VARIANTS),
                        "Phase A layer incomplete")
        layer_directory = phase_a.snapshot_directory(directory, layer if current else int(layer))
        if current:
            reference = json.loads((layer_directory / "source_reference.json").read_text())
            expected = capture / "snapshots" / layer / "source_inputs.pt"
            phase_a.require(Path(reference["source_inputs"]).resolve() == expected.resolve(), "Phase A source reference differs")
            source_path = Path(reference["source_inputs"])
        else:
            source_path = layer_directory / "source_inputs.pt"
        phase_a.require(source_path.is_file() and source_path.stat().st_size > 0, "Phase A source evidence missing")
        for name, variant in report["variants"].items():
            phase_a.require(variant["status"] == "PASS" and variant["input_readonly"] and
                            variant["graph_reads_latest"] and variant["padding_isolation"] and
                            len(variant["outputs"]) == 6, "Phase A variant incomplete")
            for row in variant["outputs"]:
                path = layer_directory / name / row["artifact"]
                phase_a.require(row["numerical_pass"] and row["finite"] and path.is_file() and path.stat().st_size > 0,
                                "Phase A numerical evidence incomplete")
    return proof


def balanced_orders(seed):
    """Six within-process blocks; each operation occupies every position once."""
    order = list(OPERATIONS)
    random.Random(seed).shuffle(order)
    return [order[offset:] + order[:offset] for offset in range(BLOCKS)]


def make_operations(layouts, identity):
    consumers = {name: phase_a.make_consumer(name, layouts[name], identity["max_seqlen_k"])
                 for name in phase_a.VARIANTS}
    starts, lengths = identity["boundaries"][:-1], identity["lengths"]
    key_views = tuple(layouts["A4"]["k"][start:start + length] for start, length in zip(starts, lengths))
    value_views = tuple(layouts["A4"]["v"][start:start + length] for start, length in zip(starts, lengths))
    output_k, output_v = layouts["A2"]["k"], layouts["A2"]["v"]

    def pack():
        torch.cat(key_views, dim=0, out=output_k)
        torch.cat(value_views, dim=0, out=output_v)
        return output_k, output_v

    def pack_attention():
        pack()
        return consumers["A2"]()

    return dict(consumers, A2_pack=pack, A2_pack_attention=pack_attention)


def verify_packed(layouts, identity):
    for kind in ("k", "v"):
        expected = torch.cat([layouts["A4"][kind][start:start + length]
                              for start, length in zip(identity["boundaries"], identity["lengths"])])
        phase_a.require(phase_a.bits_equal(layouts["A2"][kind], expected), "Packing differs from live physical records")


def capture_operation(operation):
    """First observed call, side-stream warmup and capture are separate bills."""
    torch.cuda.synchronize()
    before = time.perf_counter_ns()
    first_output = operation()
    torch.cuda.synchronize()
    first_wall_us = (time.perf_counter_ns() - before) / 1000
    del first_output
    owner = torch.cuda.current_stream()
    stream = torch.cuda.Stream()
    before = time.perf_counter_ns()
    stream.wait_stream(owner)
    with torch.cuda.stream(stream):
        for _ in range(3):
            operation()
    stream.synchronize()
    warmup_wall_us = (time.perf_counter_ns() - before) / 1000
    before = time.perf_counter_ns()
    graph = torch.cuda.CUDAGraph()
    with torch.cuda.graph(graph, stream=stream):
        output = operation()
    owner.wait_stream(stream)
    graph.replay()
    torch.cuda.synchronize()
    return dict(graph=graph, output=output), dict(
        first_operation_call_after_layout_setup_wall_us=first_wall_us, side_stream_warmup_calls=3,
        side_stream_warmup_wall_us=warmup_wall_us,
        capture_and_first_replay_wall_us=(time.perf_counter_ns() - before) / 1000,
        scope="Process encounter after layout setup, with dispatch/loading/execution; not isolated cold/JIT or pure compilation. FlashAttention is precompiled; CUDA/driver caches are not cleared, and Packing primitives already ran during construction.")


def make_event_bank(iterations):
    events = [(torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True))
              for _ in range(iterations)]
    # CUDA Events initialize lazily; creation/initialization is outside all batches.
    for begin, end in events:
        begin.record()
        end.record()
    torch.cuda.synchronize()
    return events


def measure_batch(graph, *, mode, condition, iterations, sweep, event_bank=None):
    phase_a.require(mode in ("O", "E") and condition in CONDITIONS and iterations > 0, "invalid measurement cell")
    preparation_start = time.perf_counter_ns()
    for _ in range(5):
        graph.replay()
    torch.cuda.synchronize()
    preparation_wall_us = (time.perf_counter_ns() - preparation_start) / 1000
    start_ns = time.perf_counter_ns()
    if mode == "O":
        # Deliberately no CUDA timing Events in the ordinary wall path.
        for _ in range(iterations):
            if condition == "cache_sweep":
                sweep()
            graph.replay()
        torch.cuda.synchronize()
        end_ns = time.perf_counter_ns()
        duration = (end_ns - start_ns) / 1000
        return dict(start_perf_ns=start_ns, end_perf_ns=end_ns, wall_us=duration,
                    per_call_wall_us=duration / iterations, preparation_wall_us=preparation_wall_us,
                    timing_events=False, sweep_in_wall=condition == "cache_sweep")
    phase_a.require(event_bank is not None and len(event_bank) >= iterations, "missing initialized Event bank")
    if condition == "warm":
        begin, end = event_bank[0]
        begin.record()
        for _ in range(iterations):
            graph.replay()
        end.record()
        torch.cuda.synchronize()
        durations = [begin.elapsed_time(end) * 1000]
    else:
        # No per-iteration CPU synchronization; sweep precedes each start Event.
        for begin, end in event_bank[:iterations]:
            sweep()
            begin.record()
            graph.replay()
            end.record()
        torch.cuda.synchronize()
        durations = [begin.elapsed_time(end) * 1000 for begin, end in event_bank[:iterations]]
    end_ns = time.perf_counter_ns()
    phase_a.require(all(math.isfinite(value) and value > 0 for value in durations), "invalid CUDA event interval")
    duration = sum(durations)
    return dict(start_perf_ns=start_ns, end_perf_ns=end_ns, cuda_span_us=duration,
                per_call_cuda_span_us=duration / iterations, event_intervals_us=durations,
                preparation_wall_us=preparation_wall_us, timing_events=True, sweep_in_event_span=False,
                instrumented_host_wall_us=(end_ns - start_ns) / 1000,
                event_scope="Replay device intervals include all consumer nodes/main/combine and possible submission gaps; not kernel busy time")


def summarize_samples(samples):
    results = []
    paired = []
    for section, modes in (("primary", ("O", "E")), ("confirmation", ("O",))):
        for condition in CONDITIONS:
            for mode in modes:
                field = "per_call_wall_us" if mode == "O" else "per_call_cuda_span_us"
                cells = [row for row in samples if (row["section"], row["condition"], row["mode"]) ==
                         (section, condition, mode)]
                phase_a.require(len(cells) == BLOCKS * len(OPERATIONS), "incomplete performance cell")
                by_op = {}
                for operation in OPERATIONS:
                    entries = sorted((row for row in cells if row["operation"] == operation), key=lambda row: row["block"])
                    phase_a.require([row["block"] for row in entries] == list(range(BLOCKS)), "duplicate/missing paired block")
                    values = [row[field] for row in entries]
                    phase_a.require(all(math.isfinite(value) and value > 0 for value in values), "nonfinite/nonpositive timing")
                    by_op[operation] = values
                    results.append(dict(section=section, condition=condition, mode=mode, operation=operation,
                        metric=field, block_values=values, mean=statistics.mean(values), median=statistics.median(values),
                        min=min(values), max=max(values), blocks=BLOCKS))
                for candidate, reference in (("A2", "A1"), ("A3", "A1"), ("A4", "A1"),
                                             ("A2", "A3"), ("A4", "A3"), ("A2", "A4"), ("A2_pack_attention", "A3")):
                    differences = [value - baseline for value, baseline in zip(by_op[candidate], by_op[reference])]
                    paired.append(dict(section=section, condition=condition, mode=mode, metric=field,
                        candidate=candidate, reference=reference, candidate_minus_reference_us=differences,
                        mean_difference_us=statistics.mean(differences), median_difference_us=statistics.median(differences),
                        candidate_faster_blocks=sum(value < 0 for value in differences), blocks=BLOCKS))
    return dict(cells=results, paired=paired,
        scope="Six balanced blocks in one process, not independent processes; 128 replays are not 128 independent samples. No confidence/significance claim. Sweep O includes conditioning; no flush subtraction or isolated pack+Attention time addition.")


def check_outputs(label, graphs, layouts, identity, raw_k, raw_v, directory, checks, persist, *, replay=False):
    for name in ATTENTION_OPERATIONS:
        graph = graphs[name]
        if replay:
            graph["graph"].replay()
        selected = torch.ones_like(identity["selected"]) if name == "A1" else identity["selected"]
        stats, _ = phase_a.check_output(layouts["A1"]["q"], raw_k, raw_v, selected,
                                       graph["output"], directory, f"{label}_{name}")
        stats.update(operation=name, checkpoint=label, artifact=f"checks/{stats['artifact']}",
                     output_origin="fresh_correctness_replay" if replay else "last_measured_graph_replay",
                     replayed_before_check=replay)
        checks.append(stats)
        persist()
        phase_a.require(stats["numerical_pass"] and stats["finite"], "Phase B numerical gate failed")


def check_packing_replay(graphs, layouts, identity, raw_k, raw_v, directory, checks, persist, *, save_large_inputs=True):
    """Poison destinations, then prove the joint graph consumes a new source row."""
    layouts["A2"]["k"].fill_(float("nan"))
    layouts["A2"]["v"].fill_(float("nan"))
    graphs["A2_pack"]["graph"].replay()
    verify_packed(layouts, identity)
    graphs["A2_pack_attention"]["graph"].replay()
    baseline = graphs["A2_pack_attention"]["output"].detach().cpu().clone()
    baseline_reference = phase_a.references(layouts["A2"]["q"], raw_k, raw_v, identity["selected"])["reference_bf16"].cpu()
    position, physical_index, target = phase_a.mutation_target("A3", layouts["A3"], identity, raw_k)
    previous = target.clone()
    changed_values = raw_v.clone()
    try:
        target.copy_(target.float().add(128).to(target.dtype))
        changed_values[0, 0, position].copy_(target)
        graphs["A2_pack"]["graph"].replay()
        verify_packed(layouts, identity)
        # The joint graph must refill its own destination, not reuse the result
        # from the independently tested pack graph.
        layouts["A2"]["k"].fill_(float("nan"))
        layouts["A2"]["v"].fill_(float("nan"))
        mutation_evidence = dict(original_position=position, physical_row=physical_index,
            modified_row=target.cpu(), kv_head=0, value_add_before_bf16_rounding=128, previous_output=baseline)
        if save_large_inputs:
            mutation_evidence["changed_values"] = changed_values.cpu()
        else:
            mutation_evidence["source_reference"] = identity["source_reference"]
        torch.save(mutation_evidence, directory / "packing_mutation_inputs.pt")
        graphs["A2_pack_attention"]["graph"].replay()
        verify_packed(layouts, identity)
        stats, evidence = phase_a.check_output(layouts["A2"]["q"], raw_k, changed_values, identity["selected"],
            graphs["A2_pack_attention"]["output"], directory, "packing_mutated_source")
        stats.update(operation="A2_pack_attention", checkpoint="packing_mutated_source", artifact=f"checks/{stats['artifact']}")
        checks.append(stats)
        persist()
        phase_a.require(stats["numerical_pass"] and stats["finite"], "mutated joint-chain numerical gate failed")
        phase_a.require(not phase_a.bits_equal(baseline, evidence["output"]), "joint chain ignored changed source KV")
        phase_a.require(not phase_a.bits_equal(baseline_reference, evidence["reference_bf16"]), "source mutation invisible to reference")
    finally:
        target.copy_(previous)
        graphs["A2_pack"]["graph"].replay()
    graphs["A2_pack_attention"]["graph"].replay()
    verify_packed(layouts, identity)
    stats, evidence = phase_a.check_output(layouts["A2"]["q"], raw_k, raw_v, identity["selected"],
        graphs["A2_pack_attention"]["output"], directory, "packing_restored_source")
    stats.update(operation="A2_pack_attention", checkpoint="packing_restored_source", artifact=f"checks/{stats['artifact']}")
    checks.append(stats)
    persist()
    phase_a.require(stats["numerical_pass"] and stats["finite"] and phase_a.bits_equal(baseline, evidence["output"]),
                    "joint chain did not restore its output")
    return dict(status="PASS", poisoned_destination_refilled=True, source_mutation_visible=True,
                standalone_pack_reads_latest=True, joint_refills_poisoned_destination=True,
                source_mutation_reference_visible=True, restored=True, original_position=position, physical_row=physical_index,
                metadata_scope="Per-head views, lengths and destinations fixed for this one snapshot; no ongoing Decode allocation/metadata savings claimed")


def allocator_state():
    return dict(allocated_bytes=torch.cuda.memory_allocated(), reserved_bytes=torch.cuda.memory_reserved())


@torch.inference_mode()
def run(args, dispatch_collector=None):
    run_started = time.perf_counter_ns()
    args.output.mkdir(parents=True, exist_ok=False)
    summary = dict(schema="kvzap-attention-layout-phase-b-1", status="RUNNING", phase_b_pass=False,
                   source_capture=str(args.capture.resolve()), phase_a_proof=str(args.phase_a_proof.resolve()),
                   source_request_status="CONTROL_UNMATCHED", model_loaded=False, full_model_experiment=False,
                   operations=list(OPERATIONS), blocks=BLOCKS, iterations=ITERATIONS, seed=SEED,
                   cache_sweep_bytes=SWEEP_BYTES, layers={}, ledger=[],
                   run_wall_scope="run() entry through final summary preparation, excluding Python startup/import and final write/exit. Launcher child_exits provides the full process interval. Nested stage/sub-bills are not additive.")
    layouts = None
    current_directory = None
    current, current_key = False, None
    def persist(*, full=False):
        if current and current_directory is not None and current_key in summary["layers"]:
            (current_directory / "summary.json").write_text(json.dumps(summary["layers"][current_key], indent=2) + "\n")
        if full or not current or current_directory is None:
            (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    def bill(name, started, **details):
        if current and "layer" in details:
            details["snapshot_id"] = str(details["layer"])
        row = dict(stage=name, start_perf_ns=started, end_perf_ns=time.perf_counter_ns(), **details)
        row["wall_us"] = (row["end_perf_ns"] - started) / 1000
        summary["ledger"].append(row)
        persist()
    persist()
    try:
        before = time.perf_counter_ns()
        proof = validate_proof(args.phase_a_proof, args.capture, args.expected_gpu_uuid)
        metadata, source_device, layers = phase_a.load_capture(args.capture)
        current = metadata.get("schema") == phase_a.CURRENT_CAPTURE_SCHEMA
        summary.update(source_kind="current_36_layer" if current else "historical_r9",
                       source_request_status=metadata["status"] if current else "CONTROL_UNMATCHED")
        bill("proof_and_cpu_source_load_validation", before)
        before = time.perf_counter_ns()
        device = phase_a.check_device(args.device, args.expected_gpu_uuid)
        summary.update(source_device=source_device, device=device,
                       cross_device_source=phase_a.normalize_uuid(source_device["uuid"]) != phase_a.normalize_uuid(device["uuid"]),
                       versions={name: importlib.metadata.version(name) for name in ("torch", "flash-attn")})
        phase_a.require(summary["versions"]["flash-attn"] == "2.8.3.post1", "unreviewed FlashAttention interface")
        flags = metadata["states"]["math_flags"]
        phase_a.require(flags == proof["math_flags"], "math flags differ from Phase A")
        torch.backends.cuda.matmul.allow_tf32 = flags["allow_tf32"]
        torch.backends.cuda.matmul.allow_bf16_reduced_precision_reduction = flags["allow_bf16_reduced_precision_reduction"]
        torch.backends.cudnn.deterministic = flags["cudnn_deterministic"]
        torch.backends.cudnn.benchmark = flags["cudnn_benchmark"]
        torch.use_deterministic_algorithms(flags["deterministic_algorithms"])
        summary["math_flags"] = flags
        torch.cuda.synchronize()
        bill("cuda_context_and_math_contract", before)
        before = time.perf_counter_ns()
        for layer, (source, identity) in layers.items():
            if current:
                bill("snapshot_cpu_load_and_identity", before, snapshot_id=str(layer))
            current_key = str(layer)
            current_directory = phase_a.snapshot_directory(args.output, layer)
            current_directory.mkdir()
            check_directory = current_directory / "checks"
            check_directory.mkdir()
            source_layer = identity.get("source_layer", layer)
            source_call = identity["source_call"] if current else phase_a.LAYERS[layer][0]
            report = dict(status="RUNNING", source_layer=source_layer, source_call=source_call,
                context_tokens=identity.get("context_tokens", 4096),
                effective_lengths=identity["lengths"], physical_boundaries=identity["boundaries"], capacities=identity["capacities"],
                length_min=min(identity["lengths"]), length_max=max(identity["lengths"]),
                length_mean=statistics.mean(identity["lengths"]), length_population_variance=statistics.pvariance(identity["lengths"]),
                max_seqlen_k=identity["max_seqlen_k"], full_capacity=identity["full_capacity"],
                num_splits_kvcache=0, samples=[], checks=[], graph_setup={}, allocator={})
            summary["layers"][str(layer)] = report
            if current:
                (current_directory / "source_reference.json").write_text(json.dumps(dict(
                    source_inputs=identity["source_reference"], metadata=identity["source_metadata"]), indent=2) + "\n")
            before = time.perf_counter_ns()
            report["allocator"]["before_layouts"] = allocator_state()
            layouts = phase_a.construct_layouts(source, identity, args.device)
            raw_k = source["raw_history/keys"].to(args.device)
            raw_v = source["raw_history/values"].to(args.device)
            operations = make_operations(layouts, identity)
            originals = {name: phase_a.snapshot_inputs(layout) for name, layout in layouts.items()}
            report["inputs"] = {name: {key: phase_a.tensor_info(tensor) for key, tensor in layout.items()}
                                for name, layout in layouts.items()}
            payload = sum(identity["lengths"]) * 128 * 2 * 2
            report["packing"] = dict(payload_copy_bytes=payload, logical_read_plus_write_bytes=2 * payload,
                allocation_in_timed_operation=False, copies_per_call=2,
                scope="Two preallocated cat-out operations over frozen physical-order prefixes; bytes are logical K/V payload, not DRAM counters. Allocation/views/lengths are prepared and billed separately.")
            torch.cuda.synchronize()
            report["allocator"]["after_layouts_and_references"] = allocator_state()
            bill("layout_upload_allocation_views_metadata_and_identity", before, layer=layer)
            before = time.perf_counter_ns()
            graphs = {}
            for name in OPERATIONS:
                graphs[name], report["graph_setup"][name] = capture_operation(operations[name])
                persist()
            report["allocator"]["after_graph_capture"] = allocator_state()
            bill("first_calls_warmup_and_capture", before, layer=layer,
                 detail="Per-operation sub-bills are nested, not additive with this envelope")
            before = time.perf_counter_ns()
            check_outputs("before", graphs, layouts, identity, raw_k, raw_v, check_directory, report["checks"], persist, replay=True)
            report["packing_validation"] = check_packing_replay(graphs, layouts, identity, raw_k, raw_v,
                check_directory, report["checks"], persist, save_large_inputs=not current)
            for name in phase_a.VARIANTS:
                phase_a.assert_readonly(layouts[name], originals[name])
            bill("pre_measurement_correctness", before, layer=layer)
            before = time.perf_counter_ns()
            sweep_buffer = torch.empty(SWEEP_BYTES, dtype=torch.uint8, device=args.device)
            sweep_buffer.zero_()
            event_bank = make_event_bank(ITERATIONS)
            report["allocator"]["after_sweep_and_events"] = allocator_state()
            bill("conditioning_buffer_and_timing_event_preparation", before, layer=layer)
            orders = balanced_orders(SEED + source_layer + (source_call * 36 if current else 0))
            report["balanced_orders"] = orders
            def measure(section, include_events):
                section_start = time.perf_counter_ns()
                for block, order in enumerate(orders):
                    conditions = CONDITIONS if block % 2 == 0 else tuple(reversed(CONDITIONS))
                    modes = (("O", "E") if block % 2 == 0 else ("E", "O")) if include_events else ("O",)
                    for condition in conditions:
                        for mode in modes:
                            for position, name in enumerate(order):
                                row = measure_batch(graphs[name]["graph"], mode=mode, condition=condition,
                                    iterations=ITERATIONS, sweep=sweep_buffer.zero_, event_bank=event_bank)
                                row.update(section=section, block=block, order_position=position,
                                           condition=condition, mode=mode, operation=name, iterations=ITERATIONS)
                                report["samples"].append(row)
                                with (current_directory / "samples.jsonl").open("a") as stream:
                                    stream.write(json.dumps(row) + "\n")
                    persist()
                bill(f"{section}_measurements_with_untimed_batch_preparation", section_start, layer=layer)
            measure("primary", True)
            before = time.perf_counter_ns()
            check_outputs("after_primary", graphs, layouts, identity, raw_k, raw_v, check_directory, report["checks"], persist)
            verify_packed(layouts, identity)
            for name in phase_a.VARIANTS:
                phase_a.assert_readonly(layouts[name], originals[name])
            bill("post_primary_correctness", before, layer=layer)
            before = time.perf_counter_ns()
            report["dispatch"] = (dispatch_collector(layer=source_layer, operations=operations, graphs=graphs,
                                                    output_dir=current_directory / "dispatch")
                                  if dispatch_collector is not None else
                                  dict(status="NOT_COLLECTED", actual_kernel_family="Unknown", main_combine_times="Unknown"))
            report["dispatch_artifact_directory"] = "dispatch" if dispatch_collector is not None else None
            bill("separate_dispatch_diagnostics", before, layer=layer)
            measure("confirmation", False)
            before = time.perf_counter_ns()
            check_outputs("after_confirmation", graphs, layouts, identity, raw_k, raw_v, check_directory, report["checks"], persist)
            verify_packed(layouts, identity)
            for name in phase_a.VARIANTS:
                phase_a.assert_readonly(layouts[name], originals[name])
            report["paired_summary"] = summarize_samples(report["samples"])
            report["input_readonly"] = True
            report["allocator"]["end_before_release"] = allocator_state()
            report["status"] = "PASS"
            bill("final_correctness_and_summary", before, layer=layer)
            before = time.perf_counter_ns()
            torch.cuda.synchronize()
            del graphs, operations, raw_k, raw_v, originals, sweep_buffer, event_bank, source, identity
            layouts = None
            gc.collect()
            torch.cuda.synchronize()
            report["allocator"]["after_release"] = allocator_state()
            bill("layer_drain_and_reference_release", before, layer=layer)
            persist(full=True)
            before = time.perf_counter_ns()
        before = time.perf_counter_ns()
        torch.cuda.synchronize()
        bill("final_drain", before)
        summary.update(status="PASS", phase_b_pass=True, completed_layers=len(summary["layers"]),
            sample_count=sum(len(row["samples"]) for row in summary["layers"].values()),
            output_checks=sum(len(row["checks"]) for row in summary["layers"].values()),
            run_wall_us=(time.perf_counter_ns() - run_started) / 1000,
            scope=("Current 36-layer sampled consumers only; isolated per-snapshot times are not complete Decode latency. " if current else
                   "Historical three-snapshot mechanism experiment only. No extrapolation to 36-layer Decode. ") +
                  "Warm/sweep are controlled conditions, not proven L2 residency or HBM measurements.")
    except BaseException as error:
        summary.update(status="ERROR", phase_b_pass=False, error=repr(error),
                       run_wall_us=(time.perf_counter_ns() - run_started) / 1000)
        (args.output / "error.txt").write_text(traceback.format_exc())
        if current_directory is not None and layouts is not None:
            try:
                torch.save({name: phase_a.snapshot_inputs(layout) for name, layout in layouts.items()},
                           current_directory / "failure_inputs.pt")
            except Exception as capture_error:
                summary["failure_capture_error"] = repr(capture_error)
        persist(full=True)
        raise
    persist(full=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--phase-a-proof", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", choices=("cuda:0",), default="cuda:0")
    parser.add_argument("--expected-gpu-uuid", required=True)
    parser.add_argument("--dispatch-diagnostics", action="store_true")
    args = parser.parse_args()
    collector = None
    if args.dispatch_diagnostics:
        from tools.analyze_kvzap_attention_layout_dispatch import collect_dispatch
        collector = collect_dispatch
    return run(args, dispatch_collector=collector)


if __name__ == "__main__":
    raise SystemExit(main())
