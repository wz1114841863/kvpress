#!/usr/bin/env python3
"""Capture native KVzap inputs or check the untimed sparse-KV software loop.

Capture is read-only instrumentation of a bounded real-model request. Validation
replays those saved inputs; it does not replace the model's cache or benchmark.
"""

from __future__ import annotations

import argparse
import importlib.util
from itertools import chain
import json
from pathlib import Path
import sys
from types import ModuleType

import torch


ROOT = Path(__file__).resolve().parents[1]


def load_research(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "kvpress" / "research" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def select_capture_request(path, request_id=None):
    """Read the first saved request, or select one by its existing identity."""
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            request = json.loads(line)
            if request_id is None or request["request_id"] == request_id:
                return request
    raise ValueError(f"capture request {request_id!r} not found in {path}")


def capture_prefix(tokenizer, request, context_tokens):
    """Take an exact-length real prefix; never repeat, pad, or silently shorten."""
    if context_tokens <= 0:
        raise ValueError("context_tokens must be positive")
    text = request["context"] + "\n" + request["question"]
    source_ids = tokenizer(text, return_tensors="pt").input_ids
    source_total_tokens = source_ids.shape[1]
    if source_total_tokens < context_tokens:
        raise ValueError(
            f"request {request['request_id']!r} has {source_total_tokens} tokens, "
            f"fewer than the requested {context_tokens}"
        )
    return source_ids[:, :context_tokens], source_total_tokens


def iter_native_frames(evidence, layer):
    """Yield full CPU frames, reconstructing opt-in new-KV-only captures.

    The compact artifact retains the initial full prefill source and then only
    K/V observed at their creation. Reconstructing it preserves old rows before
    native fake-key mutation. This is the sparse model's observed trajectory,
    not a separate Full-KV model execution. Iterate rather than retaining all
    yielded dense frames for long trajectories.
    """
    frames = (frame for frame in evidence["frames"] if frame["layer"] == layer)
    if evidence["schema"] != "kvzap-native-software-loop-delta-input-1":
        yield from frames
        return
    ref = sys.modules.get("sparse_kv") or load_research("sparse_kv")
    keys = values = None
    previous_tokens = previous_buffer = 0
    for call_index, frame in enumerate(frames):
        total_tokens = frame["total_tokens"]
        positions = frame["new_positions"].reshape(-1).tolist()
        if frame["call_index"] != call_index or positions != list(range(previous_tokens, total_tokens)):
            raise ValueError("compact capture requires consecutive calls and contiguous new positions")
        if not positions or frame["query_position"] != total_tokens - 1:
            raise ValueError("compact capture requires nonempty append and the latest query")
        if keys is None:
            keys, values = frame["keys"], frame["values"]
            if keys.shape != values.shape or keys.shape[2] != total_tokens:
                raise ValueError("compact prefill K/V do not match the complete initial source")
        else:
            new_keys, new_values = frame["new_keys"], frame["new_values"]
            expected_shape = (1, keys.shape[1], len(positions), keys.shape[-1])
            if new_keys.shape != expected_shape or new_values.shape != expected_shape:
                raise ValueError("compact new K/V do not match the newly created records")
            keys = torch.cat((keys, new_keys), dim=2)
            values = torch.cat((values, new_values), dim=2)
        selected = ref.native_selected(frame["masked_before"], keys.shape[1], total_tokens)
        protected = torch.zeros_like(selected)
        protected[:, previous_tokens - previous_buffer:] = True
        post_selected = ref.native_selected(frame["post_hook"]["masked_indices"], keys.shape[1], total_tokens)
        post_protected = torch.zeros_like(selected)
        buffer_length = frame["post_hook"]["score_buffer_length"]
        if buffer_length:
            post_protected[:, -buffer_length:] = True
        yield {**frame, "keys": keys, "values": values, "selected": selected, "protected": protected,
               "post_selected": post_selected, "post_protected": post_protected}
        previous_tokens, previous_buffer = total_tokens, buffer_length


def native_modules():
    # Load the original native press modules without the unrelated optional press
    # catalogue. This permits an existing FA environment; nothing is installed.
    for name, directory in (("kvpress", ROOT / "kvpress"), ("kvpress.presses", ROOT / "kvpress" / "presses")):
        if name not in sys.modules:
            package = ModuleType(name)
            package.__path__ = [str(directory)]
            sys.modules[name] = package
    from kvpress.presses.dms_press import DMSPress
    from kvpress.presses.kvzap_press import KVzapPress
    from kvpress.attention_patch import patch_attention_functions

    patch_attention_functions()
    return DMSPress, KVzapPress


def capture(args):
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS

    DMSPress, KVzapPress = native_modules()
    ref = load_research("sparse_kv")
    args.output.mkdir(parents=True, exist_ok=False)
    torch.manual_seed(args.seed)
    device = torch.device(args.device)
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    request = select_capture_request(args.input_jsonl, args.request_id)
    sequence_instance = f"{request['request_id']}::{args.output.resolve()}"
    ids, source_total_tokens = capture_prefix(tokenizer, request, args.context_tokens)
    if ids.shape[1] <= args.window:
        raise ValueError("capture must include mature records beyond the protection window")
    model = AutoModelForCausalLM.from_pretrained(
        args.model, torch_dtype=torch.bfloat16, attn_implementation="sdpa",
        local_files_only=True, low_cpu_mem_usage=True,
    ).to(args.device).eval()
    adapters = {layer: ref.NativeKVzapAdapter(sequence_instance, layer, model.config.num_key_value_heads)
                for layer in args.layers}
    modules = {layer: model.model.layers[layer].self_attn for layer in args.layers}
    positions, pending, frames = {}, {}, []

    def before_module(module, inputs, kwargs):
        positions[module.layer_idx] = kwargs["cache_position"].detach().cpu().clone()

    def observer(original):
        def observed(module, query, key, value, attention_mask, dropout=0.0, **kwargs):
            layer = module.layer_idx
            frame = None
            if layer in adapters:
                initial = adapters[layer].current is None
                masked = None if initial else getattr(module, "masked_key_indices", None)
                state = adapters[layer].observe_attention(
                    total_tokens=key.shape[2], new_positions=positions[layer], masked_indices=masked,
                )
                frame = {
                    "layer": layer, "call_index": state.call_index,
                    "query_position": key.shape[2] - 1, "new_positions": positions[layer],
                    "query": query[:, :, -1:].detach().cpu().clone(),
                    "masked_before": None if masked is None else [x.detach().cpu().clone() for x in masked],
                    "scale": float(kwargs.get("scaling", module.scaling)),
                }
                if args.compact_decode:
                    frame["total_tokens"] = key.shape[2]
                    if initial:
                        frame.update(keys=key.detach().cpu().clone(), values=value.detach().cpu().clone())
                    else:
                        start = int(positions[layer][0])
                        frame.update(new_keys=key[:, :, start:].detach().cpu().clone(),
                                     new_values=value[:, :, start:].detach().cpu().clone())
                else:
                    frame.update(keys=key.detach().cpu().clone(), values=value.detach().cpu().clone(),
                                 selected=state.selected.clone(), protected=state.protected.clone())
                pending[layer] = frame
                frames.append(frame)
            result = original(module, query, key, value, attention_mask, dropout, **kwargs)
            if frame is not None:
                # Transformer SDPA returns [batch, query tokens, query heads, D].
                frame["native_output"] = result[0][:, -1:].transpose(1, 2).detach().cpu().clone()
            return result
        return observed

    def post_hook(**event):
        layer = event["layer_idx"]
        if layer not in adapters:
            return
        masked = getattr(modules[layer], "masked_key_indices", None)
        kwargs = {
            "matured_start": event["matured_start"],
            "matured_drop_mask": None if event["matured_drop_mask"] is None else event["matured_drop_mask"].detach().cpu().clone(),
            "score_buffer_length": int(event["score_buffer_length"]),
            "masked_indices": None if masked is None else [x.detach().cpu().clone() for x in masked],
        }
        state = adapters[layer].observe_post_hook(**kwargs)
        pending[layer]["post_hook"] = kwargs
        if not args.compact_decode:
            pending[layer]["post_selected"] = state.selected.clone()
            pending[layer]["post_protected"] = state.protected.clone()

    handles = [module.register_forward_pre_hook(before_module, with_kwargs=True) for module in modules.values()]
    originals = dict(ALL_ATTENTION_FUNCTIONS.items())
    for name, original in originals.items():
        ALL_ATTENTION_FUNCTIONS[name] = observer(original)
    predictor = KVzapPress(model_type="mlp", predictor_repo_id_override=str(args.predictor))
    press = DMSPress(press=predictor, threshold=args.threshold, sliding_window_size=args.window,
                     decoding=True, trace_callback=post_hook)
    consumed_ids = ids.clone()
    eos_token_id = tokenizer.eos_token_id
    eos_ids = set(eos_token_id if isinstance(eos_token_id, list) else [eos_token_id])
    first_eos_decode_step = None
    try:
        with torch.inference_mode(), press(model):
            # Greedy continuation consumes only the last position's logits.
            # Cropping the LM-head output leaves native Attention, predictor,
            # protection and post-hook KV selection boundaries unchanged.
            output = model(input_ids=ids.to(args.device), use_cache=True, logits_to_keep=1)
            for step in range(1, args.decode_steps + 1):
                token = output.logits[:, -1].argmax(-1, keepdim=True)
                token_cpu = token.cpu()
                if first_eos_decode_step is None and int(token_cpu[0, 0]) in eos_ids:
                    first_eos_decode_step = step
                consumed_ids = torch.cat((consumed_ids, token_cpu), dim=1)
                output = model(input_ids=token, past_key_values=output.past_key_values,
                               use_cache=True, logits_to_keep=1)
                if step == 1 or step % 256 == 0 or step == args.decode_steps:
                    print(json.dumps({"capture_decode_step": step, "requested_steps": args.decode_steps,
                                      "frames": len(frames), "first_eos_decode_step": first_eos_decode_step}),
                          flush=True)
    finally:
        for handle in handles:
            handle.remove()
        for name, original in originals.items():
            ALL_ATTENTION_FUNCTIONS[name] = original
    evidence = {
        "schema": ("kvzap-native-software-loop-delta-input-1" if args.compact_decode else
                   "kvzap-native-software-loop-input-1"), "profile": ref.NativeKVzapAdapter.profile,
        "sequence_instance": sequence_instance, "request_id": request["request_id"], "request_source": str(args.input_jsonl),
        "request_source_metadata": request.get("source"),
        "model": str(args.model), "predictor": str(args.predictor), "threshold": args.threshold,
        "window": args.window, "seed": args.seed, "context_tokens": ids.shape[1],
        "requested_context_tokens": args.context_tokens, "source_total_tokens": source_total_tokens,
        "request_selection": "first record" if args.request_id is None else "request_id",
        "logits_to_keep": 1,
        "decode_steps": args.decode_steps, "layers": args.layers, "token_ids": consumed_ids,
        "eos_token_id": eos_token_id, "first_eos_decode_step": first_eos_decode_step,
        "decode_length_policy": "Fixed-length greedy continuation; EOS does not stop capture; prefix lengths are executed calls, not natural answer lengths.",
        "input_selection": "Exact-length tokenized prefix of selected saved request context plus question; no repetition or padding; bounded greedy decode calls, not an answer-quality evaluation.",
        "torch": str(torch.__version__),
        "frames": frames,
        "source_note": "Q/K/V directly observed before native fake-key wrapper. Old DROP K rows may already be fake; selected K/V remain valid. No retained choice recomputed.",
        "prefill_note": "Only the last prefill query is validated against its original all-visible prefill set; terminal sparse selection is never applied retroactively.",
    }
    if args.compact_decode:
        evidence["source_note"] = (
            "Initial prefill full K/V and each subsequent new K/V observed before native fake-key wrapper; "
            "old original-position rows reconstruct from creation-time values without fake-key mutation. "
            "Raw native masks and post-hook events retained; no retained choice recomputed. "
            "This is the sparse model trajectory, not an independent Full-KV model trajectory."
        )
        evidence["storage"] = "initial full prefill K/V plus appended K/V deltas; dense S/P reconstructed from raw native indices"
    if device.type == "cuda":
        torch.cuda.synchronize(device)
        evidence["capture_cuda_memory"] = {
            "peak_allocated_bytes": torch.cuda.max_memory_allocated(device),
            "peak_reserved_bytes": torch.cuda.max_memory_reserved(device),
            "allocated_end_bytes": torch.cuda.memory_allocated(device),
            "reserved_end_bytes": torch.cuda.memory_reserved(device),
            "scope": "whole model/predictor load and native capture; not the backend replay private peak",
        }
    torch.save(evidence, args.output / "attention_inputs.pt")
    summary = {k: v for k, v in evidence.items() if k not in {"frames", "token_ids"}}
    summary["frame_count"] = len(frames)
    (args.output / "capture.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({"capture": "PASS", "frames": len(frames), "output": str(args.output)}), flush=True)


def validate(args):
    ref, attention = load_research("sparse_kv"), load_research("sparse_kv_attention")
    evidence = torch.load(args.input, map_location="cpu", weights_only=True)
    if evidence.get("profile") != "kvzap_native_post_hook":
        raise ValueError("this validator accepts only the declared native post-hook profile")
    args.output.mkdir(parents=True, exist_ok=False)
    results = []
    # The immutable capture file is the execution namespace, including for the
    # first saved capture whose source label was the dataset request ID alone.
    sequence_instance = f"{evidence['sequence_instance']}::{args.input.resolve()}"
    for layer in evidence["layers"]:
        frames = iter_native_frames(evidence, layer)
        first_frame = next(frames)
        adapter = ref.NativeKVzapAdapter(sequence_instance, layer, first_frame["keys"].shape[1])
        runtime = ref.SoftwareReference()
        previous_plan = None
        previous_reader = None
        previous_tokens, previous_buffer = 0, 0
        for frame in chain((first_frame,), frames):
            state = adapter.observe_attention(total_tokens=frame["keys"].shape[2],
                                              new_positions=frame["new_positions"], masked_indices=frame["masked_before"])
            # Choice oracle is the original native indices, independent of the
            # adapter and of the candidate's packed rows.
            native_keep = torch.ones_like(frame["selected"])
            if frame["masked_before"] is not None:
                _, head, position = frame["masked_before"]
                native_keep[head.long(), position.long()] = False
            native_p = torch.zeros_like(native_keep)
            native_p[:, previous_tokens - previous_buffer:] = True
            assert torch.equal(state.selected, native_keep)
            assert torch.equal(state.protected, native_p)
            q, k, v = (frame[name].to(args.device) for name in ("query", "keys", "values"))
            source = runtime.bind_source(state, k, v)
            task = runtime.prepare(state, source)
            completion = runtime.execute(task)
            runtime.make_visible(completion)
            plan = runtime.publish(state, completion, query_position=frame["query_position"], call_index=frame["call_index"])
            runtime.reclaim(source)
            if previous_plan is not None:
                try:
                    runtime.reclaim(previous_plan.backing)
                except ValueError:
                    pass
                else:
                    raise AssertionError("an active old reader did not pin its backing")
                runtime.end_read(previous_plan, previous_reader)
                runtime.reclaim(previous_plan.backing)
            reader = runtime.begin_read(plan)
            for head, length in enumerate(plan.backing.lengths):
                rows = torch.where(state.selected[head])[0].tolist()
                assert plan.backing.positions[head] == tuple(state.original_positions[i] for i in rows)
                assert plan.backing.serials[head] == tuple(x[-1] for x in state.record_ids(head))
            # Repeated reads of the same persistent packed destination, no re-pack.
            checks = [attention.validate_attention(q, k, v, native_keep, plan.backing.keys,
                      plan.backing.values, plan.backing.lengths, frame["scale"]) for _ in range(2)]
            row = {"layer": layer, "call_index": frame["call_index"], "query_position": frame["query_position"],
                   "snapshot_version": state.version, "supersedes": state.supersedes,
                   "protected_counts": state.protected.sum(1).tolist(), "attention": checks,
                   "packing_records": sum(plan.backing.lengths), "source_reclaimed": source.reclaimed}
            previous_plan, previous_reader = plan, reader
            post = adapter.observe_post_hook(**frame["post_hook"])
            native_after = torch.ones_like(native_keep)
            if frame["post_hook"]["masked_indices"] is not None:
                _, head, position = frame["post_hook"]["masked_indices"]
                native_after[head.long(), position.long()] = False
            assert torch.equal(post.selected, native_after)
            native_post_p = torch.zeros_like(native_after)
            buffer_length = frame["post_hook"]["score_buffer_length"]
            if buffer_length:
                native_post_p[:, -buffer_length:] = True
            assert torch.equal(post.protected, native_post_p)
            row["post_protected_counts"] = post.protected.sum(1).tolist()
            previous_tokens = native_keep.shape[1]
            previous_buffer = frame["post_hook"]["score_buffer_length"]
            results.append(row)
        runtime.end_read(previous_plan, previous_reader)
        runtime.retire_current()
        runtime.reclaim(previous_plan.backing)
        assert all(x.reclaimed for x in runtime.views.values())
    report = {"schema": "kvzap-software-loop-result-1", "status": "PASS", "profile": evidence["profile"],
              "sequence_instance": sequence_instance,
              "input": str(args.input), "device": str(args.device), "torch": torch.__version__,
              "frame_count": len(results), "reads_per_packed_destination": 2, "results": results,
              "scope": "Saved real native inputs; reference-owned out-of-place packing and GPU-domain visibility/lifetime only. No model cache replacement, performance benchmark, or cross-algorithm claim."}
    (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"validation": "PASS", "frames": len(results), "output": str(args.output)}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    cap = commands.add_parser("capture")
    cap.add_argument("--model", type=Path, required=True)
    cap.add_argument("--predictor", type=Path, required=True)
    cap.add_argument("--input-jsonl", type=Path, required=True)
    cap.add_argument("--request-id", help="Existing request identity; default uses the first saved record")
    cap.add_argument("--layers", type=int, nargs="+", default=[0, 17, 35])
    cap.add_argument("--context-tokens", type=int, default=192)
    cap.add_argument("--decode-steps", type=int, default=4)
    cap.add_argument("--compact-decode", action="store_true",
                     help="Save initial full prefill K/V and only new K/V on subsequent calls")
    cap.add_argument("--threshold", type=float, default=-4.0)
    cap.add_argument("--window", type=int, default=128)
    cap.add_argument("--seed", type=int, default=42)
    cap.add_argument("--output", type=Path, required=True)
    cap.add_argument("--device", default="cuda")
    val = commands.add_parser("validate")
    val.add_argument("--input", type=Path, required=True)
    val.add_argument("--output", type=Path, required=True)
    val.add_argument("--device", default="cuda")
    args = parser.parse_args()
    capture(args) if args.command == "capture" else validate(args)


if __name__ == "__main__":
    main()
