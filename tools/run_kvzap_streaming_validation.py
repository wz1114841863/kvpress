#!/usr/bin/env python3
"""Correctness-only streaming KV entry over saved native KVzap inputs.

The feeder owns the saved trajectory; the streaming context never receives
it. This functional feeder extracts the current predecessor KEEP on CPU and
uploads it. It is not an online predictor or the frozen device-tape timing
contract. No benchmark, timing, or performance claims are produced here.
"""
from __future__ import annotations

import argparse
import gc
import itertools
import json
from pathlib import Path
import sys

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_kvzap_graph_comparison as frozen

base = frozen.base
PATHS = ("full_slot_graph", "sparse_slot_graph", "full_stream_graph", "sparse_stream_graph")


def run_stream(layer, path, n, modules, checkpoint=None, observe=None):
    streaming = base.load_research("sparse_kv_streaming")
    initial = layer["initial"]
    full = path.startswith("full_")
    budget = layer["max_append"]
    state = (base.DenseSource(initial["keys"], initial["values"], budget) if full else
             modules["paged"].NativeLocalPagedKV.create(initial["keys"], initial["values"],
                 initial["selected"], initial["protected"], max_append=budget))
    spec = layer["steps"][0]  # Static model specification, never passed as a frame.
    context = streaming.StreamingKVExecution(state, mode=path, q_heads=spec["query"].shape[1],
        scale=spec["scale"], capacity_budget=budget, initial_post_version=initial["post_version"])
    runtime = {"path": "full" if full else "local_paged", "state": state, "resident": context,
               "post_version": initial["post_version"], "post_selected_cpu": initial["selected"],
               "copy_bytes": state.copy_bytes if full else state.total_copy_bytes}
    feeder = {"current_keep_extractions": 0, "keep_h2d_payload_bytes": 0,
              "initial_full_decision_tape_bytes": 0}
    if checkpoint:
        checkpoint(0)
    output = None
    for call, step in enumerate(itertools.islice(iter(layer["steps"]), n), 1):
        # This is the preceding post's final decision, not a newly rescored
        # token or a decision from the current Attention's post-hook.
        mature = None if call == 1 else initial["keys"].shape[2] + call - 130
        keep = None
        if not full and mature is not None:
            keep_cpu = runtime["post_selected_cpu"][:, mature].contiguous()
            keep = keep_cpu.to(state.keys.device)
            feeder["current_keep_extractions"] += 1
            feeder["keep_h2d_payload_bytes"] += keep_cpu.numel()
        output = context.execute(call, runtime["post_version"], step["query"], step["new_keys"],
            step["new_values"], keep_cuda=keep, mature_position=None if full else mature)
        context.commit_post(call, step["post_version"])
        runtime["post_version"] = step["post_version"]
        runtime["post_selected_cpu"] = step["post_selected_cpu"]
        if observe is not None:
            if not full:
                runtime["last_task"] = context.inspection_task()
            if int(context.position_cuda.item()) != initial["keys"].shape[2] + call:
                raise AssertionError("streaming device position did not advance exactly once")
            observe(runtime, step, output, None)
        if checkpoint:
            checkpoint(call)
    if observe is not None:
        frozen.account(runtime)
    return {"runtime": runtime, "output": output, "feeder": feeder}


def validate_layer(evidence, registered, steps, modules):
    # The frozen control still registers B saved inputs as originally defined.
    # The oracle and streaming driver execute only the actual N-step prefix.
    layer = {**registered, "steps": registered["steps"][:steps]}
    result = {"layer": layer["layer"], "actual_steps": steps, "capacity_budget": layer["max_append"],
              "paths": {}, "without_observer": {}, "feeder": {}}
    for variant in PATHS:
        canonical = "full" if variant.startswith("full_") else "local_paged"

        def runner(prepared, unused, n, loaded, checkpoint=None, observe=None):
            if "_stream_" in variant:
                return run_stream(prepared, variant, n, loaded, checkpoint, observe)
            return frozen.run_sequence(registered, variant, n, loaded, checkpoint, observe)

        plain = base.validate_isolated_layer(evidence, layer, modules, paths=(canonical,),
                                            runner=runner, cold_witness=True)
        expected = plain["paths"][canonical]
        result["paths"][variant] = expected
        final = runner(layer, canonical, steps, modules)
        runtime, state = final["runtime"], final["runtime"]["state"]
        context = runtime["resident"]
        step = layer["steps"][-1]
        raw = next(itertools.islice(base.iter_native_frames(evidence, layer["layer"]), steps, None))
        selected = torch.ones_like(step["selected_cpu"]) if canonical == "full" else step["selected_cpu"]
        if canonical != "full":
            base._check_positions(state.positions, selected)
        if int(context.position_cuda.item()) != layer["initial"]["keys"].shape[2] + steps:
            raise AssertionError("unobserved streaming/frozen device position differs")
        lengths = (state.tokens,) * state.heads if canonical == "full" else state.lengths_cpu
        stats = modules["attention"].validate_attention(step["query"],
            raw["keys"].to(state.keys.device).contiguous(), raw["values"].to(state.keys.device).contiguous(),
            selected, *state.materialize(), lengths, step["scale"], actual_output=final["output"])
        actual = frozen.account(runtime)
        if any(actual.get(k) != v for k, v in expected["accounting"].items()):
            raise AssertionError(f"{variant}: observer changed lifecycle or storage accounting")
        result["without_observer"][variant] = stats
        result.setdefault("execution_accounting", {})[variant] = actual
        if "_stream_" in variant:
            result["feeder"][variant] = final["feeder"]
            context.finish()
            if context.phase != "closed":
                raise AssertionError("streaming finish did not close after draining")
        del final, runtime, state, context, raw
        gc.collect()
    for prefix in ("full", "sparse"):
        old, new = (result["paths"][f"{prefix}_{suffix}_graph"] for suffix in ("slot", "stream"))
        if old != new:
            raise AssertionError(f"{prefix}: frozen and streaming canonical results differ")
    births = steps - int(evidence["window"]) - 1
    if births > 0:
        events = base.load_research("sparse_kv").audit_native_lifecycle_events(
            evidence, layer["layer"], steps=steps, target_births=births)
        if events["chain_status"] != "PASS" or events["consumed_records"] != events["expected_target_records"]:
            raise AssertionError("complete newborn maturity chains did not close")
        result["events"] = events
    else:
        result["events"] = {"chain_status": "NOT_YET_REACHED", "complete_births_per_head": 0,
                            "reason": "prefix has no Decode-born maturity consumed by a later Attention"}
    result["frozen_equivalence"] = "PASS"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--steps", type=int, default=4)
    parser.add_argument("--capacity-budget", type=int, default=257)
    parser.add_argument("--layers", type=int, nargs="+", default=[0, 17, 35])
    args = parser.parse_args()
    if not 1 <= args.steps <= args.capacity_budget:
        parser.error("requires 1 <= actual steps <= capacity budget")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "kvzap-streaming-validation-1", "status": "RUNNING", "action": "validate",
              "paths": list(PATHS), "actual_steps": args.steps, "capacity_budget": args.capacity_budget,
              "input": str(args.input.resolve()), "layers": args.layers, "results": []}
    try:
        with torch.cuda.device(0), torch.cuda.stream(torch.cuda.default_stream(0)), torch.inference_mode():
            report["environment"] = base.environment()
            evidence = torch.load(args.input, map_location="cpu", weights_only=True)
            if (evidence.get("schema") != "kvzap-native-software-loop-delta-input-1" or
                    evidence.get("profile") != "kvzap_native_post_hook" or evidence.get("window") != 128 or
                    evidence.get("context_tokens") != 4096 or not set(args.layers).issubset(evidence["layers"])):
                raise ValueError("requires unchanged real 4k/native W128 trace")
            modules = base.candidate_modules()
            for layer_id in args.layers:
                # B rows are solely for the unchanged frozen registration
                # control. They are never passed to the streaming context.
                layer = base.prepare_layer(evidence, layer_id, args.capacity_budget)
                layer["consumer"] = "capacity_kvcache"
                report["results"].append(validate_layer(evidence, layer, args.steps, modules))
                (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
                print(json.dumps({"layer": layer_id, "actual_steps": args.steps,
                                  "capacity_budget": args.capacity_budget, "status": "LAYER_PASS"}), flush=True)
                del layer
                gc.collect()
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
        report["status"] = "PASS"
        report["scope"] = {
            "purpose": "correctness only; no latency, peak-memory benchmark, or online producer claim",
            "feeder": "saved native trace; current predecessor KEEP CPU extraction/H2D explicitly counted; not frozen device-tape performance contract",
            "runtime": "only initial state/specification/budget and current inputs; no future frames or decision tape",
            "preserved": "KVzap choices, post boundary, page layout, three kernels and Attention Consumer",
            "termination": "N actual Attention calls and post commits; no N+1 compaction; streaming finish drains owner stream"}
    except Exception as exc:
        report.update(status="FAIL", error=repr(exc))
        raise
    finally:
        (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
