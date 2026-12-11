"""Phase C: capture current 36-layer fixed Sparse consumers at shared calls.

The model runs the existing validation path with its explicit finite-numerical-
difference ledger. Capture adds blocking CPU copies and file writes and is not
ordinary request timing. A later A1--A4 validation retains its strict gate.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import gc
import json
from pathlib import Path
import sys
import time
import traceback

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import run_kvzap_attention_layout_validation as layouts
from tools import run_kvzap_single_path as single

SCHEMA = "kvzap-attention-layout-current-capture-1"
SNAPSHOT_SCHEMA = "kvzap-attention-layout-current-snapshot-1"
CALLS = (1, 130, 257)
LAYERS = tuple(range(36))
STEPS = 257


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def math_flags():
    return dict(allow_tf32=torch.backends.cuda.matmul.allow_tf32,
        allow_bf16_reduced_precision_reduction=torch.backends.cuda.matmul.allow_bf16_reduced_precision_reduction,
        deterministic_algorithms=torch.are_deterministic_algorithms_enabled(),
        cudnn_deterministic=torch.backends.cudnn.deterministic,
        cudnn_benchmark=torch.backends.cudnn.benchmark)


def request_args(options):
    """Keep the frozen real producer, selection and backend contracts intact."""
    if options.context_tokens not in (4096, 16384) or tuple(options.calls) != CALLS:
        raise ValueError("Phase C requires 4K/16K and common calls 1,130,257")
    return single.build_parser().parse_args([
        "validate", "--model", str(options.model), "--predictor", str(options.predictor),
        "--input-jsonl", str(options.input_jsonl), "--request-id", options.request_id,
        "--context-tokens", str(options.context_tokens), "--steps", str(STEPS),
        "--capacity", str(STEPS), "--layers", *map(str, LAYERS), "--threshold", "-4",
        "--seed", "42", "--device", "cuda:0", "--selected-cache", "backend",
        "--output-views", "original", "--score-execution", "post", "--path", "sparse",
        "--selection-dispatch", "fixed", "--numerical-policy", "record",
        "--output", str(options.output / "model"),
    ])


class Capture:
    def __init__(self, directory, context_tokens, calls=CALLS, layers=LAYERS):
        self.directory, self.context_tokens = directory, context_tokens
        self.calls, self.layers = tuple(calls), tuple(layers)
        self.rows, self.seen = [], set()

    def snapshot(self, pair):
        call, layer = pair.call, pair.layer
        if call not in self.calls or layer not in self.layers:
            return
        if (call, layer) in self.seen:
            raise AssertionError("duplicate capture point")
        self.seen.add((call, layer))
        start = time.perf_counter_ns()
        context, producer = pair.contexts["sparse"], pair.producer
        state = context.state
        if (pair.initial_tokens != self.context_tokens or not pair.validate
                or context.phase != "await_post" or context.call != call
                or context.published_call != call - 1 or producer.current_call != call
                or context.post_version != 2 * call - 1 or producer.post_call != call - 1 or pair.raw is None):
            raise AssertionError("capture is not after current Attention and before current post")
        producer.owner_check()
        snapshot_id = f"u{call:03d}_layer_{layer:02d}"
        relative = Path("snapshots") / snapshot_id
        folder = self.directory / relative
        folder.mkdir(parents=True, exist_ok=False)
        source = {f"raw_history/{name}": tensor for name, tensor in zip(("keys", "values"), pair.raw)}
        source.update({f"producer/{name}": tensor
                       for name, tensor in zip(("query", "key", "value"), producer.qkv)})
        source["producer/drop"] = producer.drop
        for name in ("graph_output", "query_slot", "key_slot", "value_slot", "position_cuda"):
            source[f"backend/{name}"] = getattr(context, name)
        for name in ("keys", "values", "position_pool", "lengths_cuda", "block_table",
                     "row_bases_cuda", "keep_cuda", "recent_slots_cuda"):
            source[f"state/{name}"] = getattr(state, name)
        if any(not isinstance(tensor, torch.Tensor) for tensor in source.values()):
            raise AssertionError("missing current source tensor")
        # Synchronous copies on the live owner stream complete before its next
        # producer/post can overwrite the graph output or KV pool. No GPU clone
        # is retained across layers or calls.
        cpu = {name: tensor.detach().to(device="cpu", copy=True).contiguous()
               for name, tensor in source.items()}
        copied = time.perf_counter_ns()
        capture_state = dict(attention_call=call, expected_attention_call=call,
            producer_current_call=producer.current_call, producer_post_call=producer.post_call,
            context_call=context.call, context_published_call=context.published_call,
            context_post_version=context.post_version,
            expected_post_call=call - 1, context_phase=context.phase,
            current_qkv_position=self.context_tokens + call - 1,
            raw_history_rows=pair.raw[0].shape[2], qkv_and_backend_output_valid=True,
            not_yet_produced=[], boundary="after_attention_validation_before_o_proj_and_post",
            backend_position_scope="Next-write cursor after current KV update/Attention.")
        meta = dict(schema=SNAPSHOT_SCHEMA, status="CAPTURED_NOT_IDENTITY_CHECKED",
            diagnostic_only=True, snapshot_id=snapshot_id, layer=layer, call=call,
            context_tokens=self.context_tokens, full_capacity=self.context_tokens + STEPS,
            state=capture_state,
            tensors={name: dict(shape=list(tensor.shape), dtype=str(tensor.dtype),
                bytes=tensor.numel() * tensor.element_size(), stride=list(tensor.stride()),
                source_stride=list(source[name].stride())) for name, tensor in cpu.items()},
            tensor_bytes=sum(t.numel() * t.element_size() for t in cpu.values()),
            capture_timing=dict(start_perf_ns=start, d2h_and_cpu_snapshot_us=(copied - start) / 1000),
            source_attention_check=dict(pair.checks[-1]),
            scope="One current consumer; raw history is validation-only, never a future QKV/KEEP source.")
        # Save the independent inputs before the identity gate so any rejection
        # remains reproducible. A failed/partial root cannot feed Phase A/B.
        torch.save(cpu, folder / "source_inputs.pt")
        saved = time.perf_counter_ns()
        meta["capture_timing"]["source_serialization_us"] = (saved - copied) / 1000
        write_json(folder / "metadata.json", meta)
        try:
            identity = layouts.validate_layer(cpu, capture_state, full_capacity=self.context_tokens + STEPS)
            if pair.visible_selected is None or not torch.equal(identity["selected"], pair.visible_selected.cpu()):
                raise AssertionError("captured live positions differ from the independent selection oracle")
        except BaseException as error:
            meta.update(status="ERROR", error=repr(error))
            write_json(folder / "metadata.json", meta)
            raise
        ended = time.perf_counter_ns()
        meta.update(status="PASS", identity=dict(lengths=identity["lengths"], capacities=identity["capacities"],
            boundaries=identity["boundaries"], full_rows=identity["full_rows"],
            max_seqlen_k=identity["max_seqlen_k"], selected_exact=True))
        meta["capture_timing"].update(identity_and_metadata_us=(ended - saved) / 1000,
                                     end_perf_ns=ended, wall_us=(ended - start) / 1000)
        write_json(folder / "metadata.json", meta)
        row = dict(snapshot_id=snapshot_id, layer=layer, call=call, path=str(relative),
            metadata=str(relative / "metadata.json"), source_inputs=str(relative / "source_inputs.pt"),
            tensor_bytes=meta["tensor_bytes"], capture_timing=meta["capture_timing"])
        self.rows.append(row)
        with (self.directory / "snapshots.jsonl").open("a") as stream:
            stream.write(json.dumps(row) + "\n")
        print(json.dumps(dict(event="SNAPSHOT_COMPLETE", snapshot_id=snapshot_id,
                              context_tokens=self.context_tokens, tensor_bytes=meta["tensor_bytes"])), flush=True)

    def check_complete(self):
        expected = {(call, layer) for call in self.calls for layer in self.layers}
        actual = {(row["call"], row["layer"]) for row in self.rows}
        if actual != expected or len(self.rows) != len(expected):
            raise AssertionError("incomplete common-call/all-layer snapshot coverage")


@contextmanager
def install_capture(capture):
    """Only this diagnostic process wraps the existing class method."""
    original = single.SingleSparse.before_attention

    def observed(pair, *args, **kwargs):
        output = original(pair, *args, **kwargs)
        capture.snapshot(pair)
        return output

    single.SingleSparse.before_attention = observed
    try:
        yield
    finally:
        single.SingleSparse.before_attention = original


def run(options):
    args = request_args(options)
    options.output.mkdir(parents=True, exist_ok=False)
    start = time.perf_counter_ns()
    capture = Capture(options.output, options.context_tokens)
    summary = dict(schema=SCHEMA, status="RUNNING", capture_complete=False,
        diagnostic_only=True, model_loaded=True, performance_experiment=False,
        generation_mode="natural_free_generation", runner_action="validate",
        context_tokens=options.context_tokens, steps=STEPS, full_capacity=options.context_tokens + STEPS,
        calls=list(CALLS), layers=list(LAYERS), snapshots=capture.rows, snapshot_count=0,
        model_summary="model/summary.json", math_flags=math_flags(),
        numeric_policy="Model finite differences recorded under original thresholds; local A1--A4 remains strict.",
        sampling_reason={"1": "First Decode consumer, including first backend Graph preparation.",
                         "130": "First Attention that may consume Decode score s1 matured at post129.",
                         "257": "Last actual Decode Attention before final post and Finish."},
        charging="Model summary retains Setup/Prefill/Decode/Finish, first Graph, model load, terminal checks. "
                 "Capture copy/identity/file work is nested inside that diagnostic request. "
                 "Wrapper wall and launcher process wall cover cleanup/serialization/import separately; do not add nested bills.",
        scope="Current 36-layer all-Sparse free-generation snapshots. Blocking copies and validation perturb the model; "
              "these are not ordinary O timings or full-model A1--A4 performance measurements.")
    write_json(options.output / "summary.json", summary)
    try:
        summary["device_identity"] = layouts.check_device("cuda:0", options.expected_device_uuid)
        write_json(options.output / "summary.json", summary)
        before_model = time.perf_counter_ns()
        with install_capture(capture):
            model = single.run(args)
        after_model = time.perf_counter_ns()
        single.check_gate(model, model["contract"], STEPS, allow_numerical_differences=True)
        capture.check_complete()
        if summary["math_flags"] != math_flags():
            raise AssertionError("model changed the captured math flags")
        summary.update(contract=model["contract"], model_status=model["status"],
            numerical_validation=model["numerical_validation"],
            status=model["status"], capture_complete=True, snapshot_count=len(capture.rows),
            tensor_bytes=sum(row["tensor_bytes"] for row in capture.rows),
            model_runner_wall_us=(after_model - before_model) / 1000)
        before_cleanup = time.perf_counter_ns()
        gc.collect()
        torch.cuda.synchronize()
        torch.cuda.empty_cache()
        summary["cleanup_wall_us"] = (time.perf_counter_ns() - before_cleanup) / 1000
    except BaseException as error:
        summary.update(status="ERROR", capture_complete=False, error=repr(error), snapshot_count=len(capture.rows))
        (options.output / "error.txt").write_text(traceback.format_exc())
        raise
    finally:
        summary["run_wall_us"] = (time.perf_counter_ns() - start) / 1000
        write_json(options.output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "predictor", "input-jsonl", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--context-tokens", type=int, choices=(4096, 16384), required=True)
    parser.add_argument("--calls", type=int, nargs="+", default=list(CALLS))
    parser.add_argument("--request-id", default="cached_book__row000000")
    parser.add_argument("--expected-device-uuid", required=True)
    summary = run(parser.parse_args())
    print(json.dumps(dict(status=summary["status"], snapshots=summary["snapshot_count"],
                          capture_complete=summary["capture_complete"])), flush=True)


if __name__ == "__main__":
    main()
