#!/usr/bin/env python3
"""Explicit stages for the 36-layer/16K/257-step Predictor attribution pilot.

The Predictor study uses P0/P1/P2/Full; the maturity study uses P2/P3/P4/Full.
Both keep fixed tokens and real KV management. P3/P4 publish recorded DROP
into the original outlet; P4 skips Decode maturity but retains consumer safety.
The drop_supply study compares P4/P4_graph/Full without Trace. P4_graph stages
the same current DROP in captured fill, then publishes at the original post.
No action starts another stage or a remote process.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import itertools
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_kvzap_single_path as single

SCHEMA = "kvzap-predictor-ablation-pilot-2"
VARIANTS = ("P0", "P1", "P2", "full")
STUDIES = {"predictor": VARIANTS, "mature": ("P2", "P3", "P4", "full"),
           "drop_supply": ("P4", "P4_graph", "full")}
LAYERS, CONTEXT, STEPS = tuple(range(36)), 16384, 257
SCORE_BYTES = 36 * STEPS * 8 * 2
BLOCKS = 4
# Williams square: each path occupies each position and each distinct ordered
# adjacent pair occurs once over four rows. Reverse repeats balance mean rank.
ORDERS = (
    ("P0", "P1", "full", "P2"),
    ("P1", "P2", "P0", "full"),
    ("P2", "full", "P1", "P0"),
    ("full", "P0", "P2", "P1"),
)
RESET_ORDER = (*VARIANTS, *reversed(VARIANTS))
T95_DF3 = 3.182446305284263
PLAN = dict(schema=SCHEMA, layers=list(LAYERS), context_tokens=CONTEXT, steps=STEPS,
            blocks=BLOCKS, ordinary_requests=32, warmup_requests=16,
            numerical_policy=dict(full="record_finite_v1", P0="strict", P1="strict", P2="strict"),
            equivalence_percent_of_p0_decode=1.0,
            purpose="Pilot variance and conditional effects only; no automatic formal extension.")


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value, *, new=False):
    with Path(path).open("x" if new else "w") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")


def study_name(options):
    return getattr(options, "study", "predictor")


def study_variants(options):
    return STUDIES[study_name(options)]


def study_blocks(study):
    return 6 if study == "drop_supply" else BLOCKS


def study_plan(options):
    variants = study_variants(options)
    result = dict(PLAN, study=study_name(options), variants=list(variants),
        numerical_policy={v: "record_finite_v1" if v == "full" else "strict" for v in variants},
        equivalence_baseline=variants[0], equivalence_percent_of_baseline_decode=1.0)
    if study_name(options) == "mature":
        result.pop("equivalence_percent_of_p0_decode")
        result.update(decision_supply="8 bool D2D bytes per layer/post into original captured DROP outlet",
                      p4_ring="Prefill storage retained, no Decode update; consumer KV/output exact")
    if study_name(options) == "drop_supply":
        result.pop("equivalence_percent_of_p0_decode")
        result.update(blocks=6, ordinary_requests=36, warmup_requests=18,
            primary_contrast="p4_graph_minus_p4", decision_supply="Same recorded DROP and original outlet; "
                "P4 copies at post; P4_graph stages current DROP in captured fill after latching predecessor.",
            selection_boundary="Original post(t) publishes D(t), consumed only at U(t+1); final post is not consumed.",
            practical_rule="Decode CI wholly below -1% of current P4 mean: material improvement; "
                "wholly inside +/-1%: equivalent; wholly above +1%: worse; otherwise inconclusive. "
                "Report request and U2..257 separately; no automatic extension.",
            planning_sd_ms=41.5345393, planning_ci95_halfwidth_ms=2.570581835636305 * 41.5345393 / math.sqrt(6),
            planning_scope="r41 supply contrast variance is a planning estimate, not this candidate's known variance.")
    return result


def schedule(block=None, study="predictor"):
    variants = STUDIES[study]
    if block is None:
        return [("check", variant) for variant in (*variants, *reversed(variants))]
    if block not in range(study_blocks(study)):
        raise ValueError("block is outside the frozen independent-block schedule")
    order = (tuple(itertools.permutations(variants))[block] if study == "drop_supply"
             else tuple(dict(zip(VARIANTS, variants))[v] for v in ORDERS[block]))
    return ([("warmup", variant) for variant in order]
            + [("ordinary", variant) for variant in (*order, *reversed(order))])


def proof_path(options, variant):
    return options.root / f"{variant}_validate" / "summary.json"


def tape_path(options):
    return options.root / "capture" / "score_tape.pt"


def request_args(options, variant, action, output):
    if variant not in {"P0", "P1", "P2", "P3", "P4", "P4_graph", "full"}:
        raise ValueError("unknown Predictor diagnostic variant")
    args = single.build_parser().parse_args([
        action, "--model", str(options.model), "--predictor", str(options.predictor),
        "--input-jsonl", str(options.input_jsonl), "--request-id", options.request_id,
        "--context-tokens", str(CONTEXT), "--steps", "1" if action == "first_jit" else str(STEPS),
        "--capacity", str(STEPS), "--layers", *map(str, LAYERS), "--threshold", "-4",
        "--seed", "42", "--device", options.device, "--selected-cache", "backend",
        "--output-views", "original", "--score-execution", "post",
        "--path", "full" if variant == "full" else "sparse",
        "--selection-dispatch", "generic" if variant == "full" else "fixed",
        "--numerical-policy", "record" if variant == "full" and action != "first_jit" else "strict",
        "--output", str(output),
    ])
    if action in {"check", "bench"}:
        args.proof = proof_path(options, variant)
    if action == "bench":
        args.jit_proof = options.root / f"{variant}_first_jit" / "summary.json"
    return args


def diagnostic_gate(summary, variant, *, observed, steps=STEPS):
    single.load_research("sparse_kv_predictor_ablation").validate_report(
        summary, summary.get("contract", {}), steps)
    d = summary["predictor_diagnostic"]
    sparse = variant != "full"
    expected = dict(variant=variant, expected_steps=steps, token_calls=steps,
                    score_calls=36 * steps if sparse and variant not in {"P4", "P4_graph"} else 0,
                    live_score_calls=36 * steps if variant in {"P0", "P1"} else 0,
                    recorded_score_reads=36 * steps if variant in {"P1", "P2", "P3"} else 0,
                    future_score_table_bytes=SCORE_BYTES if variant in {"P1", "P2", "P3"} else 0,
                    coverage_complete=True)
    if any(d.get(key) != value for key, value in expected.items()):
        raise AssertionError("incomplete or changed Predictor diagnostic execution")
    if not observed and (d.get("prefill_checks") or d.get("decode_checks")):
        raise AssertionError("ordinary/check request contains stepwise diagnostic observations")
    for name in ("prepare_host_us", "tape_load_host_us"):
        if not isinstance(d.get(name), (float, int)) or not math.isfinite(d[name]) or d[name] < 0:
            raise AssertionError("missing diagnostic preparation accounting")


def numerical_gate(summary, variant, *, directory=None):
    """Separate accepted completion from the unchanged original numerical gate.

    Full may record finite reference deviations. Sparse causal equivalence,
    structural state, fixed tokens and resource/lifetime gates remain strict.
    This runs after request timing; it does not add per-step O observations.
    """
    rows = summary.get("numerical_differences", [])
    if variant != "full" or summary["action"] == "first_jit":
        if summary.get("status") != "PASS" or rows or summary.get("numerical_policy", "strict") != "strict":
            raise AssertionError("strict numerical gate did not pass")
        return
    expected = "COMPLETED_WITH_NUMERICAL_DIFFERENCES" if rows else "PASS"
    if (summary.get("status") != expected or summary.get("numerical_policy") != "record"
            or summary.get("numerical_validation") != dict(status=expected,
                original_gate_pass=not bool(rows), difference_count=len(rows))):
        raise AssertionError("Full numerical outcome or original-gate record is inconsistent")
    for row in rows:
        if summary["action"] == "validate":
            if row.get("kind") != "attention" or row.get("layer") not in LAYERS or row.get("call") not in range(1, STEPS + 1):
                raise AssertionError("Full validation waiver is limited to Attention reference differences")
            stats = row["stats"]
            if (stats.get("finite") is not True or stats.get("copied_kv_exact") is not True
                    or not all(math.isfinite(stats[k]) and stats[k] >= 0 for k in
                               ("max_abs_error", "allowed_max_abs_error", "pytorch_max_abs_error"))
                    or stats["allowed_max_abs_error"] != 2 * stats["pytorch_max_abs_error"]
                    or stats["max_abs_error"] <= stats["allowed_max_abs_error"]):
                raise AssertionError("Full difference is nonfinite, structural, or changes the original threshold")
        elif row.get("kind") != "own_terminal" or not row.get("differences"):
            raise AssertionError("Full fixed tokens and non-terminal checks must remain strict")
        else:
            for difference in row["differences"]:
                field = difference.get("field", "").split("/")[1:]
                floating_field = field == ["logits"] or (len(field) == 2
                    and field[0] in set(map(str, LAYERS)) and field[1] in {"keys", "values", "attention"})
                if (not floating_field or not 0 < difference.get("differing_elements", 0) <= difference.get("elements", 0)
                        or not math.isfinite(difference.get("max_abs", math.nan)) or difference["max_abs"] <= 0):
                    raise AssertionError("Full recorded terminal difference is not finite floating state")
    if directory is not None:
        ledger = read(directory / "numerical_differences.json")
        if ledger.get("policy") != "record" or ledger.get("differences") != rows:
            raise AssertionError("Full numerical ledger is missing or differs from the summary")
        attention_rows = [r for r in rows if r["kind"] == "attention"]
        if attention_rows:
            persisted = [json.loads(line) for line in (directory / "numerical_differences.jsonl").read_text().splitlines()]
            if persisted != attention_rows:
                raise AssertionError("Full Attention occurrence log is incomplete")
        for row in attention_rows:
            relative = Path(row["artifact"])
            if relative != Path("numerical_attention") / f"layer_{row['layer']}_first.pt" or not (directory / relative).is_file():
                raise AssertionError("Full failed operand capture is missing")


def resource_receipt_gate(receipt, *, after=None, since=None):
    if receipt.get("status") != "NO_SAMPLED_CONFLICT":
        raise AssertionError("resource gate did not pass")
    if after is not None and (receipt.get("after_perf_ns") != after or
                             receipt.get("since_perf_ns") != since or
                             receipt.get("last_sample_start_perf_ns", -1) < after):
        raise AssertionError("resource gate lacks a fresh sample after the request")


def normalized_gpu_uuid(value):
    """Compare Torch/NVML UUID spelling without changing recorded identities."""
    return str(value).removeprefix("GPU-")


def driver_receipts(summary):
    driver = summary.get("ablation_driver", {})
    if driver.get("status") != "PASS":
        raise AssertionError("request lacks completed driver/resource acceptance")
    start, end = driver["wrapper_start_perf_ns"], driver["wrapper_end_perf_ns"]
    if not 0 <= start < end:
        raise AssertionError("invalid monitored request interval")
    resource_receipt_gate(driver["resource_gates"]["before"])
    resource_receipt_gate(driver["resource_gates"]["after"], after=end, since=start)
    if any(normalized_gpu_uuid(r.get("gpu_uuid")) != normalized_gpu_uuid(summary["device_identity"]["uuid"])
           for r in driver["resource_gates"].values()):
        raise AssertionError("resource receipts concern another GPU")


def verify_device(device, gpu_uuid):
    """Reject a wrong CUDA_VISIBLE_DEVICES binding before loading any model."""
    import torch
    properties = torch.cuda.get_device_properties(device)
    if (normalized_gpu_uuid(getattr(properties, "uuid", "Unknown")) != normalized_gpu_uuid(gpu_uuid)
            or properties.name != "NVIDIA A100-PCIE-40GB"):
        raise ValueError("selected device is not the monitored A100 PCIe 40GB")


def load_monitor(options):
    path = options.monitor_script or options.root / "resource_monitor.py"
    spec = importlib.util.spec_from_file_location("kvzap_existing_resource_monitor", path)
    if spec is None or spec.loader is None:
        raise ValueError("provide the existing resource_monitor.py, without changing its limits")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "gate", None)):
        raise ValueError("existing resource monitor gate is unavailable")
    return module


def resource_gate(options, monitor, *, after=None, since=None):
    receipt = monitor.gate(options.resource_root or options.root, options.gpu_uuid,
                           after_perf_ns=after, since_perf_ns=since)
    resource_receipt_gate(receipt, after=after, since=since)
    return receipt


def validation_reference(options, variant):
    proof = read(proof_path(options, variant))
    single.check_gate(proof, proof["contract"], STEPS, allow_numerical_differences=variant == "full")
    numerical_gate(proof, variant, directory=proof_path(options, variant).parent)
    diagnostic_gate(proof, variant, observed=True)
    driver = proof.get("ablation_driver", {})
    if driver.get("status") != "PASS" or driver.get("stage") != "validate":
        raise AssertionError("validation lacks completed driver/resource acceptance")
    driver_receipts(proof)
    if variant != "full" and driver.get("cross_path_equivalence", {}).get("status") != "PASS":
        raise AssertionError("Sparse validation lacks exact source/P0 terminal comparison")
    if variant in {"P4", "P4_graph"} and driver["cross_path_equivalence"].get("p4_ring_scope") != "frozen_prefill_checked_each_step":
        raise AssertionError("P4 lacks its explicit frozen-ring versus exact-consumer contract")
    if not (proof_path(options, variant).parent / "terminal.pt").is_file():
        raise AssertionError("validation terminal tensors are missing")
    return proof


def first_jit_reference(options, variant, proof):
    result = read(options.root / f"{variant}_first_jit" / "summary.json")
    numerical_gate(result, variant)
    if (result.get("status") != "PASS" or result["action"] != "first_jit" or result["steps"] != 1
            or result["contract"] != proof["contract"] or result["jit_entries_before"] != 0
            or not result["jit_entries_after"] or result.get("ablation_driver", {}).get("status") != "PASS"):
        raise AssertionError("missing matching cold first-JIT bill")
    diagnostic_gate(result, variant, observed=False, steps=1)
    driver_receipts(result)
    return result


def ordinary_gate(summary, variant, proof, *, action, jit_entries, reused):
    numerical_gate(summary, variant)
    terminal_status = ("RECORDED_NUMERICAL_DIFFERENCES" if summary.get("numerical_differences") else "PASS")
    if (summary["action"] != action or summary["steps"] != STEPS
            or summary["contract"] != proof["contract"] or summary["token_ids"] != proof["token_ids"]
            or summary.get("generation_checks") or summary.get("diagnostics")
            or any(summary.get(key) is not None for key in
                   ("request_trace", "launch_observation", "outer_diagnostics", "score_diagnostics", "memory"))
            or summary["jit_entries_before"] != jit_entries or summary["jit_entries_after"] != jit_entries
            or summary.get("terminal_equivalence", {}).get("status") != terminal_status):
        raise AssertionError("ordinary trajectory/JIT/terminal/observation contract differs")
    diagnostic_gate(summary, variant, observed=False)
    if (summary.get("resident_request") is not True or summary["resident_model_reused"] != reused
            or (reused and summary["model_tokenizer_setup_us"] != 0)):
        raise AssertionError("model residency changed inside the paired sequence")
    for key in ("cache_state", "cache_handoff", "selector_posts", "device_identity"):
        if summary[key] != proof[key]:
            raise AssertionError("ordinary request changed " + key)
    path = "full" if variant == "full" else "sparse"
    for key in ("results", "adapters"):
        if len(summary[key]) != 36 or {r["layer"] for r in summary[key]} != set(LAYERS):
            raise AssertionError("missing/duplicate model layer")
    for row in summary["results"]:
        terminal = row["terminal"][path]
        if (row["checks"] or row["completed_calls"] != STEPS or terminal["phase"] != "closed"
                or terminal["call"] != STEPS or terminal["post_version"] != 2 * STEPS + 1
                or terminal["accounting"]["registered_future_input_views"]
                or terminal["accounting"]["decision_tape_bytes"] != (STEPS * 8 if variant == "P4_graph" else 0)):
            raise AssertionError("backend lifecycle changed or uses future QKV/decisions")
    for row in summary["adapters"]:
        if (row["backend_calls"] != STEPS or row["native_decode"] or row["native_prefill"] != 1
                or row["readers"] != 1 or row["qkv_exact"] or row["projection_exact"]):
            raise AssertionError("backend ownership or validation work changed")
    fronts = summary["frontends"]
    if (len(fronts) != (0 if variant == "full" else 36)
            or variant != "full" and {r["layer"] for r in fronts} != set(LAYERS)):
        raise AssertionError("selection frontend count changed")
    if any(r["validation_oracle"] or r["score_exact_checks"] or r["window_exact_checks"]
           or r["post_call"] != STEPS or r["cursor"] != STEPS % 128
           or r["decode_posts"] != STEPS or r["fused_maturity_launches"] != (0 if variant in {"P4", "P4_graph"} else STEPS) for r in fronts):
        raise AssertionError("real Mature, original post or no-stepwise-oracle boundary changed")
    if any(r["future_score_table_bytes"] != (STEPS * 8 * 2 if variant in {"P1", "P2", "P3"} else 0)
           for r in fronts):
        raise AssertionError("frontend oracle score bytes were hidden or double counted")
    if variant in {"P3", "P4", "P4_graph"} and any(
            r.get("future_drop_table_bytes") != STEPS * 8 or r.get("decision_copy_bytes") != (0 if variant == "P4_graph" else STEPS * 8)
            or r.get("decision_copy_submissions") != (0 if variant == "P4_graph" else STEPS) or r.get("recorded_drop_reads") != STEPS
            or r.get("decision_posts") != STEPS
            or r.get("score_ring_mode") != ("frozen_prefill" if variant in {"P4", "P4_graph"} else "live") for r in fronts):
        raise AssertionError("maturity counterfactual omitted decision supply/accounting")
    clock = summary["request_clock"]
    if not math.isclose((clock["end_perf_ns"] - clock["start_perf_ns"]) / 1000,
                        summary["request_wall_us"], rel_tol=0, abs_tol=1e-6):
        raise AssertionError("request wall and clock differ")
    last = clock["start_perf_ns"]
    for phase in ("setup", "prefill", "decode", "finish"):
        row = summary["timing"][phase]
        if (any(not math.isfinite(row[k]) or row[k] < 0 for k in ("wall_us", "event_us"))
                or not last <= row["start_perf_ns"] <= row["end_perf_ns"] <= clock["end_perf_ns"]
                or not math.isclose((row["end_perf_ns"] - row["start_perf_ns"]) / 1000,
                                    row["wall_us"], rel_tol=0, abs_tol=1e-6)):
            raise AssertionError("phase timing/accounting is incomplete")
        last = row["end_perf_ns"]
    partition = summary["timing"]["decode_partition"]
    if partition.get("extra_event_records") != 1 or any(
            not math.isfinite(partition[k]) or partition[k] < 0
            for k in ("first_forward_event_us", "remaining_forwards_event_us", "readout_host_us")):
        raise AssertionError("symmetric Decode event partition is missing")
    reset = summary["resident_reset"]
    if reset.get("status") != "PASS" or not reset["tracked_objects"] or reset["dead_objects"] != reset["tracked_objects"]:
        raise AssertionError("request objects survived reset")
    if not math.isclose(summary["request_plus_reset_wall_us"], summary["request_wall_us"]
                        + summary["resident_reset_host_us"] + reset["cleanup_wall_us"], abs_tol=1e-6):
        raise AssertionError("reset cost was not charged")


def cleanup(summary, resident):
    import torch
    if summary.get("resident_reset", {}).get("status") != "BINDINGS_RESTORED":
        raise AssertionError("single-path bindings were not restored")
    started = time.perf_counter_ns()
    collected = gc.collect()
    torch.cuda.current_stream().synchronize()
    refs = resident.pop("_request_refs")
    alive = [name for name, ref in refs if ref() is not None]
    if not refs or alive:
        raise AssertionError(f"request state survived collection: {alive}")
    elapsed = (time.perf_counter_ns() - started) / 1000
    summary["resident_reset"].update(status="PASS", dead_objects=len(refs), tracked_objects=len(refs),
                                     cleanup_wall_us=elapsed, collected_objects=collected)
    summary["request_plus_reset_wall_us"] = (summary["request_wall_us"]
        + summary["resident_reset_host_us"] + elapsed)
    summary["diagnostic_load_host_us"] = summary["predictor_diagnostic"]["tape_load_host_us"]
    summary["controller_finalize_host_us"] = summary["predictor_diagnostic"]["finalize_host_us"]
    summary["request_plus_validation_and_reset_wall_us"] = (
        summary["request_plus_reset_wall_us"] + summary["post_request_validation_us"]
        + summary["controller_finalize_host_us"])


def invoke(options, monitor, variant, action, output, *, resident=None, record=False):
    if output.exists():
        raise FileExistsError(f"refusing to overwrite {output}")
    before = None
    started = time.perf_counter_ns()
    try:
        before = resource_gate(options, monitor)
        verify_device(options.device, options.gpu_uuid)
        started = time.perf_counter_ns()
        cls = single.load_research("sparse_kv_predictor_ablation").PredictorDiagnostic
        diagnostic = cls(variant, action, output, None if record else tape_path(options), record=record)
        summary = single.run(request_args(options, variant, action, output), resident=resident,
                             predictor_diagnostic=diagnostic)
        # Do not retain the controller, including its tape views, across requests.
        diagnostic.close()
        del diagnostic
        if resident is not None:
            cleanup(summary, resident)
        ended = time.perf_counter_ns()
        after = resource_gate(options, monitor, after=ended, since=started)
        if normalized_gpu_uuid(summary["device_identity"]["uuid"]) != normalized_gpu_uuid(options.gpu_uuid):
            raise AssertionError("request GPU differs from resource monitor")
        summary["ablation_driver"] = dict(status="REQUEST_COMPLETED", stage=options.action,
            wrapper_start_perf_ns=started, wrapper_end_perf_ns=ended,
            wrapper_wall_us=(ended - started) / 1000, resource_gates=dict(before=before, after=after))
        return summary
    except BaseException as error:
        output.mkdir(parents=True, exist_ok=True)
        write(output / "driver_failure.json", dict(status="FAILED", variant=variant, action=action,
            error_type=type(error).__name__, error=str(error), traceback=traceback.format_exc(),
            before_resource_gate=before, start_perf_ns=started, failure_perf_ns=time.perf_counter_ns()), new=True)
        raise


def capture_reference(options):
    result = read(options.root / "capture" / "summary.json")
    single.check_gate(result, result["contract"], STEPS)
    diagnostic_gate(result, "P0", observed=True)
    if result.get("ablation_driver", {}).get("status") != "PASS":
        raise AssertionError("score source capture lacks completed resource acceptance")
    driver_receipts(result)
    if not tape_path(options).is_file() or not (options.root / "capture" / "audit.pt").is_file():
        raise AssertionError("score source tensors are missing")
    return result


def select_cache(options, name, *, create):
    cache = options.root / name
    if create:
        cache.mkdir(exist_ok=False)
    elif not cache.is_dir():
        raise ValueError(f"missing task-private compiler cache {cache}")
    os.environ["TRITON_CACHE_DIR"] = str(cache.resolve())
    return cache


def compare_cross_path_terminal(actual, expected, variant):
    if variant == "P4":
        # Only the deliberately removed score-ring evolution differs. Its real
        # Prefill contents are independently checked at every validation post;
        # own reset/O terminal comparisons still include that unchanged ring.
        actual, expected = dict(actual), dict(expected)
        for layer in LAYERS:
            actual[str(layer)], expected[str(layer)] = dict(actual[str(layer)]), dict(expected[str(layer)])
            del actual[str(layer)]["score_ring"], expected[str(layer)]["score_ring"]
    single.compare_terminal(actual, expected, "fixed-trajectory cross-path")


def run_single_stage(options, monitor):
    import torch
    variant = "P0" if options.action == "capture" else options.variant
    folder = options.root / ("capture" if options.action == "capture" else f"{variant}_{options.action}")
    if folder.exists():
        raise FileExistsError(folder)
    if options.action != "capture":
        capture_reference(options)
    if options.action == "first_jit":
        proof = validation_reference(options, variant)
        select_cache(options, f"triton_{variant}", create=True)
        action = "first_jit"
    else:
        if options.action == "validate" and variant != "full" and variant != study_variants(options)[0]:
            validation_reference(options, study_variants(options)[0])
        select_cache(options, "triton_capture" if options.action == "capture"
                     else f"triton_validation_{variant}", create=True)
        action = "validate"
    result = invoke(options, monitor, variant, action, folder, record=options.action == "capture")
    try:
        diagnostic_gate(result, variant, observed=action == "validate", steps=1 if action == "first_jit" else STEPS)
        numerical_gate(result, variant, directory=folder)
        if action == "validate":
            single.check_gate(result, result["contract"], STEPS, allow_numerical_differences=variant == "full")
            if options.action == "validate" and variant != "full":
                baseline = study_variants(options)[0]
                reference = options.root / ("capture" if variant == baseline else f"{baseline}_validate") / "terminal.pt"
                compare_cross_path_terminal(torch.load(folder / "terminal.pt", map_location="cpu", weights_only=True),
                                        torch.load(reference, map_location="cpu", weights_only=True),
                                        variant)
                result["ablation_driver"]["cross_path_equivalence"] = dict(status="PASS", reference=str(reference),
                    p4_ring_scope="frozen_prefill_checked_each_step" if variant in {"P4", "P4_graph"} else "exact_ring")
        elif (result["contract"] != proof["contract"] or result["jit_entries_before"] != 0
              or not result["jit_entries_after"]):
            raise AssertionError("first-JIT contract or cold-cache bill differs")
        result["ablation_driver"]["status"] = "PASS"
        write(folder / "summary.json", result)
        return result
    except BaseException as error:
        result["ablation_driver"].update(status="FAILED", error_type=type(error).__name__, error=str(error))
        write(folder / "summary.json", result)
        write(folder / "stage_failure.json", dict(status="FAILED", stage=options.action, variant=variant,
            error_type=type(error).__name__, error=str(error), traceback=traceback.format_exc()), new=True)
        raise


def reset_reference(options, proofs):
    folder = options.root / "reset_check"
    report = read(folder / "sequence_summary.json")
    if (report.get("status") != "PASS" or report.get("schedule") != [
            dict(role=r, variant=v) for r, v in schedule(study=study_name(options))]
            or len(report["rows"]) != 2 * len(study_variants(options))):
        raise AssertionError("complete two-round reset proof is required")
    for index, ((role, variant), row) in enumerate(zip(schedule(study=study_name(options)), report["rows"])):
        sample = read(folder / row["directory"] / "summary.json")
        numerical_gate(sample, variant, directory=folder / row["directory"])
        ordinary_gate(sample, variant, proofs[variant], action="check",
                      jit_entries=report["jit_entries"][variant], reused=index > 0)
        if sample.get("ablation_driver", {}).get("status") != "PASS":
            raise AssertionError("reset request lacks resource acceptance")
        driver_receipts(sample)
    return report


def run_sequence(options, monitor):
    variants = study_variants(options)
    proofs = {v: validation_reference(options, v) for v in variants}
    jit = {v: first_jit_reference(options, v, proofs[v]) for v in variants}
    is_reset = options.action == "reset"
    frozen = ({v: jit[v]["jit_entries_after"] for v in variants} if is_reset
              else reset_reference(options, proofs)["jit_entries"])
    plan = schedule(None if is_reset else options.block, study=study_name(options))
    directory = options.root / ("reset_check" if is_reset else f"block_{options.block}")
    directory.mkdir(exist_ok=False)
    report = dict(schema=SCHEMA, status="RUNNING", block=None if is_reset else options.block,
                  schedule=[dict(role=r, variant=v) for r, v in plan], rows=[], jit_entries=frozen,
                  process_identity=dict(pid=os.getpid(), start_ticks=monitor.process_info(
                      Path("/proc/self/stat").read_text())["start_ticks"]), started_perf_ns=time.perf_counter_ns())
    write(directory / "sequence_summary.json", report, new=True)
    resident = {}
    try:
        for index, (role, variant) in enumerate(plan):
            select_cache(options, f"triton_{variant}", create=False)
            folder = directory / f"{index:02d}_{role}_{variant}"
            result = invoke(options, monitor, variant, "check" if is_reset else "bench", folder, resident=resident)
            ordinary_gate(result, variant, proofs[variant], action="check" if is_reset else "bench",
                          jit_entries=frozen[variant], reused=index > 0)
            numerical_gate(result, variant, directory=folder)
            result["ablation_driver"]["status"] = "PASS"
            write(folder / "summary.json", result)
            report["rows"].append(dict(index=index, role=role, variant=variant, directory=folder.name,
                numerical_status=result["status"], numerical_difference_count=len(result.get("numerical_differences", []))))
            write(directory / "sequence_summary.json", report)
            print(json.dumps(dict(stage=options.action, index=index, role=role, variant=variant,
                acceptance="PASS", numerical_status=result["status"])), flush=True)
        report.update(status="PASS", sequence_wall_us=(time.perf_counter_ns() - report["started_perf_ns"]) / 1000,
                      ordinary_requests=sum(role == "ordinary" for role, _ in plan),
                      warmup_requests=sum(role == "warmup" for role, _ in plan))
        write(directory / "sequence_summary.json", report)
        return report
    except BaseException as error:
        report.update(status="FAILED", error_type=type(error).__name__, error=str(error), traceback=traceback.format_exc(),
                      failed_perf_ns=time.perf_counter_ns())
        write(directory / "sequence_summary.json", report)
        raise


def paired_statistics(values, *, blocks=BLOCKS):
    if blocks not in {4, 6} or len(values) != blocks or not all(math.isfinite(x) for x in values):
        raise ValueError("pilot requires all registered independent block differences")
    mean = statistics.mean(values)
    deviation = statistics.stdev(values)
    critical = T95_DF3 if blocks == 4 else 2.570581835636305
    half = critical * deviation / math.sqrt(blocks)
    return dict(block_differences_ms=values, mean_ms=mean, median_ms=statistics.median(values),
                stdev_ms=deviation, ci95_ms=[mean - half, mean + half], n_independent_blocks=blocks,
                interval=f"Paired Student t, df={blocks-1}; exploratory pilot, normal independent differences assumed.")


def metric_value(sample, metric):
    if metric in {"setup", "prefill", "decode", "finish"}:
        value = sample["timing"][metric]["wall_us"]
    elif metric == "decode_finish":
        # Continuous interval includes the event readout and any Host gap
        # between phases; adding their nested wall durations would omit it.
        value = (sample["timing"]["finish"]["end_perf_ns"]
                 - sample["timing"]["decode"]["start_perf_ns"]) / 1000
    elif metric in {"first_forward_event", "remaining_forwards_event"}:
        value = sample["timing"]["decode_partition"][metric + "_us"]
    elif metric == "graph_setup_host":
        value = sum(row["terminal"][sample["contract"]["path"]]["graph_setup_host_us"]["total"] for row in sample["results"])
    elif metric in {"tape_load_host", "controller_finalize_host"}:
        value = sample["predictor_diagnostic"]["tape_load_host_us" if metric == "tape_load_host" else "finalize_host_us"]
    else:
        value = sample[metric + "_wall_us"]
    return value / 1000


def analyze(options):
    variants, current_plan = study_variants(options), study_plan(options)
    blocks = study_blocks(study_name(options))
    proofs = {v: validation_reference(options, v) for v in variants}
    reset = reset_reference(options, proofs)
    first_jit = {v: first_jit_reference(options, v, proofs[v]) for v in variants}
    samples, bills, process_ids, numerical_outcomes = [], [], [], []
    for block in range(blocks):
        folder = options.root / f"block_{block}"
        report = read(folder / "sequence_summary.json")
        plan = schedule(block, study=study_name(options))
        if (report.get("status") != "PASS" or report.get("block") != block
                or report["schedule"] != [dict(role=r, variant=v) for r, v in plan]
                or len(report["rows"]) != len(plan) or report.get("ordinary_requests") != 2 * len(variants)
                or report.get("warmup_requests") != len(variants)):
            raise AssertionError("incomplete or altered paired block")
        process_ids.append((report["process_identity"]["pid"], report["process_identity"]["start_ticks"]))
        measured = {v: [] for v in variants}
        warmup_bills = []
        for index, ((role, variant), row) in enumerate(zip(plan, report["rows"])):
            if (row["index"], row["role"], row["variant"]) != (index, role, variant):
                raise AssertionError("request order changed")
            sample = read(folder / row["directory"] / "summary.json")
            numerical_gate(sample, variant, directory=folder / row["directory"])
            ordinary_gate(sample, variant, proofs[variant], action="bench",
                          jit_entries=reset["jit_entries"][variant], reused=index > 0)
            driver_receipts(sample)
            numerical_outcomes.append(dict(block=block, role=role, variant=variant, directory=row["directory"],
                numerical_status=sample["status"], difference_count=len(sample.get("numerical_differences", []))))
            if role == "ordinary":
                measured[variant].append(sample)
            else:
                warmup_bills.append(dict(variant=variant, request_wall_us=sample["request_wall_us"],
                    model_tokenizer_setup_us=sample["model_tokenizer_setup_us"],
                    request_plus_validation_and_reset_wall_us=sample["request_plus_validation_and_reset_wall_us"]))
        if any(len(rows) != 2 for rows in measured.values()):
            raise AssertionError("each path needs two retained requests per block")
        samples.append(measured)
        bills.append(dict(block=block, sequence_wall_us=report["sequence_wall_us"], warmups=warmup_bills))
    # A CLI block runs once per process. PID plus process start distinguishes
    # genuine separate processes even if the OS later reuses a PID.
    if len(set(process_ids)) != blocks:
        raise AssertionError("blocks were not run in independent processes")
    metrics = {}
    for name in ("setup", "prefill", "decode", "finish", "decode_finish", "request",
                 "request_plus_reset", "request_plus_validation_and_reset", "first_forward_event",
                 "remaining_forwards_event", "graph_setup_host", "tape_load_host", "controller_finalize_host"):
        means = [{v: statistics.mean(metric_value(s, name) for s in block[v]) for v in variants}
                 for block in samples]
        if study_name(options) == "drop_supply":
            baseline, candidate, full = variants
            pairs = ((candidate, baseline), (candidate, full), (baseline, full))
        else:
            baseline, bridge, removed, full = variants
            pairs = ((bridge, baseline), (bridge, removed), (baseline, full), (removed, full))
        metrics[name] = dict(block_means_ms=means, means_ms={v: statistics.mean(b[v] for b in means) for v in variants})
        metrics[name].update({f"{a.lower()}_minus_{b.lower()}": paired_statistics([m[a] - m[b] for m in means], blocks=blocks) for a, b in pairs})
    epsilon = metrics["decode"]["means_ms"][variants[0]] * current_plan["equivalence_percent_of_baseline_decode"] / 100
    conclusions = {}
    names = (("p4_graph_minus_p4",) if study_name(options) == "drop_supply" else
             (f"{variants[1].lower()}_minus_{variants[0].lower()}", f"{variants[1].lower()}_minus_{variants[2].lower()}"))
    for name in names:
        low, high = metrics["decode"][name]["ci95_ms"]
        conclusions[name] = dict(equivalence_bound_ms=epsilon,
            practically_equivalent=low >= -epsilon and high <= epsilon,
            classification=("WITHIN_REGISTERED_EQUIVALENCE_BOUND" if low >= -epsilon and high <= epsilon
                            else "OUTSIDE_EQUIVALENCE_BOUND" if low > epsilon or high < -epsilon else "UNKNOWN_PRECISION"))
    result = dict(**current_plan, status="PILOT_COMPLETE", metrics=metrics, equivalence=conclusions,
                  first_jit_bills=first_jit, sequence_bills=bills,
                  numerical_outcomes=dict(validation={v: dict(status=p["status"],
                      difference_count=len(p.get("numerical_differences", []))) for v, p in proofs.items()},
                      reset=reset["rows"], paired_requests=numerical_outcomes,
                      scope="Full finite differences are recorded, not numerical PASS or proven library errors. "
                            "Sparse consumer equivalence and all structural/lifetime checks remain strict; P4 ring stays at Prefill."),
                  meaning="Bridge minus removed is conditional net system response, not isolated Kernel time or deployable benefit. "
                          "Fixed-trajectory Full shares token supply but not Sparse hidden/QKV. "
                          "No automatic expansion, no ratio to historical free-generation timings, no outlier removal.")
    if study_name(options) == "drop_supply":
        low, high = metrics["decode"]["p4_graph_minus_p4"]["ci95_ms"]
        result["meaning"] = ("P4_graph minus P4 is the conditional net effect of fusing recorded DROP supply "
            "into existing fill, including device order and Host changes. It is not pure CPU wait, "
            "isolated Kernel time, or an online algorithm result. Full shares the fixed token trajectory. "
            "No Trace, outlier removal, historical timing mixture, or automatic extension.")
        result["supply_decision"] = dict(
            classification=("MATERIAL_DECODE_IMPROVEMENT" if high < -epsilon else
                "MATERIAL_DECODE_REGRESSION" if low > epsilon else
                "WITHIN_REGISTERED_EQUIVALENCE_BOUND" if low >= -epsilon and high <= epsilon else "INCONCLUSIVE"),
            bound_ms=epsilon, contrast="P4_graph minus P4", interval_ms=[low, high],
            scope="Conditional supply-organization effect; not isolated CPU wait or online deployable benefit. "
                  "Request/Setup and remaining Decode are separately retained; no automatic follow-up.")
    write(options.root / "paired_analysis.json", result, new=True)
    return result


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("capture", "validate", "first_jit", "reset", "block", "analyze"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--study", choices=tuple(STUDIES), default="predictor")
    parser.add_argument("--variant", choices=("P0", "P1", "P2", "P3", "P4", "P4_graph", "full"))
    parser.add_argument("--block", type=int)
    for name in ("model", "predictor", "input-jsonl"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--request-id", default="cached_book__row000000")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--gpu-uuid")
    parser.add_argument("--monitor-script", type=Path)
    parser.add_argument("--resource-root", type=Path)
    return parser


def main():
    options = build_parser().parse_args()
    if ((options.action in {"validate", "first_jit"}) != (options.variant is not None)
            or (options.action == "block") != (options.block is not None)):
        raise ValueError("only validate/first_jit take --variant; only block takes --block")
    if options.variant is not None and options.variant not in study_variants(options):
        raise ValueError("variant is outside the selected study")
    if options.action != "analyze" and (not options.gpu_uuid or any(
            getattr(options, name) is None for name in ("model", "predictor", "input_jsonl"))):
        raise ValueError("execution requires frozen model/input paths and monitored GPU UUID")
    options.root.mkdir(parents=True, exist_ok=True)
    plan_path = options.root / "experiment_plan.json"
    if options.action == "capture":
        write(plan_path, study_plan(options), new=True)
    elif read(plan_path) != study_plan(options):
        raise ValueError("experiment plan differs from this pilot")
    if options.action == "analyze":
        analyze(options)
        return
    monitor = load_monitor(options)
    if options.action in {"capture", "validate", "first_jit"}:
        run_single_stage(options, monitor)
    else:
        run_sequence(options, monitor)


if __name__ == "__main__":
    main()
