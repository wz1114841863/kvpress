#!/usr/bin/env python3
"""Same-stream live Qwen/KVzap producer -> C-layout shadow consumer validation.

No saved trajectory, future KEEP table or QKV address registration is accepted.
The native model remains the autoregressive source; the candidate output is
checked, not substituted into logits. CPU oracles/readbacks are deliberate
validation work. This entry point does not measure performance.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.run_kvzap_software_loop import capture_prefix, load_research, native_modules, select_capture_request
from tools.run_kvzap_streaming_comparison import inspect_reuse_state


def run(args):
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
    import flash_attn

    if not 0 <= args.decode_limit <= args.capacity_budget or args.context_tokens <= 128:
        raise ValueError("require context > W128 and 0 <= driver limit <= capacity")
    if len(set(args.layers)) != len(args.layers):
        raise ValueError("layers must be distinct")
    DMSPress, KVzapPress = native_modules()
    ref, attention = load_research("sparse_kv"), load_research("sparse_kv_attention")
    # Use the live module's own shared class, avoiding duplicate import identities.
    live = load_research("sparse_kv_live")
    args.output.mkdir(parents=True, exist_ok=False)
    torch.manual_seed(args.seed)
    torch.cuda.set_device(args.device)
    owner = torch.cuda.current_stream()
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    request = select_capture_request(args.input_jsonl, args.request_id)
    ids, source_total_tokens = capture_prefix(tokenizer, request, args.context_tokens)
    model = AutoModelForCausalLM.from_pretrained(
        args.model, torch_dtype=torch.bfloat16, attn_implementation="sdpa",
        local_files_only=True, low_cpu_mem_usage=True,
    ).to(args.device).eval()
    if (model.config.num_key_value_heads, model.config.head_dim) != (8, 128):
        raise ValueError("current C backend requires Qwen Hkv8/D128")
    if not args.layers or any(layer < 0 or layer >= model.config.num_hidden_layers for layer in args.layers):
        raise ValueError("observed layers must be valid model layer indices")
    adapters = {layer: ref.NativeKVzapAdapter(
        f"{request['request_id']}::{args.output.resolve()}", layer, 8) for layer in args.layers}
    modules = {layer: model.model.layers[layer].self_attn for layer in args.layers}
    contexts, prefill, previous_positions, positions, calls = {}, {}, {}, {}, {}
    checks, initial_checks, posts = [], [], []

    def same_stream():
        if torch.cuda.current_stream() != owner:
            raise ValueError("live model producer and shadow consumer must share the owning stream")

    def before_module(module, inputs, kwargs):
        same_stream()
        # Oracle only. Never passed to the live execution or used to form KEEP.
        positions[module.layer_idx] = kwargs["cache_position"].detach().cpu().clone()

    def observer(original):
        def observed(module, query, key, value, attention_mask, dropout=0.0, **kwargs):
            layer = module.layer_idx
            if layer not in adapters:
                return original(module, query, key, value, attention_mask, dropout, **kwargs)
            same_stream()
            call = calls.get(layer, -1) + 1
            calls[layer] = call
            scale = float(kwargs.get("scaling", module.scaling))
            masked = None if call == 0 else getattr(module, "masked_key_indices", None)
            # The CPU snapshot is an independent checker of native indices.
            # It supplies the one-time Prefill selection, never Decode KEEP.
            oracle = adapters[layer].observe_attention(
                total_tokens=key.shape[2], new_positions=positions[layer], masked_indices=masked)
            if oracle.call_index != call:
                raise AssertionError("native oracle and live producer call identity disagree")
            if call == 0:
                prefill[layer] = (key.detach().clone(), value.detach().clone(), query.shape[1], scale)
            else:
                context = contexts[layer]
                actual = context.execute(call, query, key[:, :, -1:], value[:, :, -1:])
                # All readers/oracles below finish before the next slot overwrite.
                packed, lengths, pos = inspect_reuse_state(context.state, oracle.selected,
                                                           previous_positions[layer])
                previous_positions[layer] = pos
                stats = attention.validate_attention(query, key, value, oracle.selected,
                                                     *packed, lengths, scale, actual_output=actual)
                task = context.inspection_task()
                mature = None if call == 1 else args.context_tokens + call - 130
                expected_keep = (torch.ones(8, dtype=torch.bool) if call == 1 else
                                 oracle.selected[:, mature])
                if (task["mature_position"] != mature or
                        task["predecessor_post_version"] != 2 * call - 1 or
                        not torch.equal(task["keep_cpu"], expected_keep)):
                    raise AssertionError("live GPU decision differs from native effective selection")
                for staged, source in ((context.query_slot, query),
                                       (context.key_slot, key[:, :, -1:]),
                                       (context.value_slot, value[:, :, -1:])):
                    if not torch.equal(staged, source):
                        raise AssertionError("current live Q/K/V was not staged exactly")
                checks.append({"layer": layer, "call": call, "mature_position": mature,
                               "predecessor_post_version": task["predecessor_post_version"],
                               "keep_heads": int(expected_keep.sum()), **stats})
            # Native fake-key wrapper and original model computation stay intact.
            return original(module, query, key, value, attention_mask, dropout, **kwargs)
        return observed

    def post_hook(**event):
        layer = event["layer_idx"]
        if layer not in adapters:
            return
        same_stream()
        call = calls[layer]
        if event["cache_len"] != args.context_tokens + call or bool(event["prefilling"]) != (call == 0):
            raise AssertionError("unexpected native model cache boundary")
        if call:
            # Publish the actual CUDA DROP tensor before any decision readback.
            # No CPU Snapshot, future row or score re-evaluation drives this path.
            contexts[layer].publish_post(
                call, matured_start=event["matured_start"],
                matured_drop_mask=event["matured_drop_mask"],
                score_buffer_length=event["score_buffer_length"])
        oracle = adapters[layer].observe_post_hook(
            matured_start=event["matured_start"], matured_drop_mask=event["matured_drop_mask"],
            score_buffer_length=event["score_buffer_length"],
            masked_indices=getattr(modules[layer], "masked_key_indices", None))
        if call == 0:
            keys, values, q_heads, scale = prefill.pop(layer)
            state = live.SlotReusePagedKV.create(keys, values, oracle.selected, oracle.protected,
                                               max_append=args.capacity_budget)
            context = live.LiveKVExecution(state, mode=args.mode, q_heads=q_heads,
                                          scale=scale, capacity_budget=args.capacity_budget)
            contexts[layer] = context
            packed, lengths, pos = inspect_reuse_state(state, oracle.selected)
            previous_positions[layer] = pos
            for actual, raw in zip(packed, (keys, values)):
                expected = torch.cat([raw[0, h, oracle.selected[h].to(raw.device)] for h in range(8)]).unsqueeze(1)
                if not torch.equal(actual, expected):
                    raise AssertionError("initial packed K/V differs from native Prefill post selection")
            initial_checks.append({"layer": layer, "selected_counts": list(lengths),
                                   "protected_counts": oracle.protected.sum(1).tolist(),
                                   "exact_kv": True, "post_version": oracle.version})
        posts.append({"layer": layer, "call": call, "matured_start": event["matured_start"],
                      "score_buffer_length": event["score_buffer_length"],
                      "drop_heads_or_records": int(event["matured_drop_mask"].sum().item()),
                      "post_version": oracle.version})

    handles = [module.register_forward_pre_hook(before_module, with_kwargs=True) for module in modules.values()]
    originals = dict(ALL_ATTENTION_FUNCTIONS.items())
    for name, original in originals.items():
        ALL_ATTENTION_FUNCTIONS[name] = observer(original)
    press = DMSPress(press=KVzapPress(model_type="mlp", predictor_repo_id_override=str(args.predictor)),
                     threshold=args.threshold, sliding_window_size=128, decoding=True, trace_callback=post_hook)
    token_ids, first_eos, completed = [], None, 0
    eos = tokenizer.eos_token_id
    eos_ids = set(eos if isinstance(eos, list) else [eos])
    try:
        with torch.inference_mode(), press(model):
            output = model(input_ids=ids.to(args.device), use_cache=True, logits_to_keep=1)
            for call in range(1, args.decode_limit + 1):
                token = output.logits[:, -1].argmax(-1, keepdim=True)
                # Driver/oracle log only: GPU token feeds the next model call.
                token_id = int(token.item())
                token_ids.append(token_id)
                if token_id in eos_ids and first_eos is None:
                    first_eos = call
                output = model(input_ids=token, past_key_values=output.past_key_values,
                               use_cache=True, logits_to_keep=1)
                completed = call
                if call == 1 or call % 32 == 0 or call == args.decode_limit:
                    print(json.dumps({"live_decode_step": call, "checked_layers": args.layers}), flush=True)
                if args.stop_on_eos and token_id in eos_ids:
                    break
            for context in contexts.values():
                context.finish()
    finally:
        for handle in handles:
            handle.remove()
        for name, original in originals.items():
            ALL_ATTENTION_FUNCTIONS[name] = original
    if (len(contexts) != len(args.layers) or len(initial_checks) != len(args.layers) or
            len(checks) != completed * len(args.layers) or len(posts) != (completed + 1) * len(args.layers)):
        raise AssertionError("missing Attention or post checks")
    summary = {
        "status": "PASS", "schema": "kvzap-live-producer-same-stream-1", "mode": args.mode,
        "model": str(args.model), "predictor": str(args.predictor), "request_id": request["request_id"],
        "request_source": str(args.input_jsonl), "source_total_tokens": source_total_tokens,
        "threshold": args.threshold, "window": 128, "context_tokens": args.context_tokens,
        "capacity_budget": args.capacity_budget, "driver_decode_limit": args.decode_limit,
        "completed_decode_calls": completed, "first_eos_decode_step": first_eos, "stop_on_eos": args.stop_on_eos,
        "layers": args.layers, "token_ids": token_ids, "torch": str(torch.__version__),
        "flash_attn": flash_attn.__version__, "gpu": torch.cuda.get_device_name(),
        "initial_checks": initial_checks, "attention_checks": checks, "native_posts": posts,
        "terminal": {str(layer): {"phase": c.phase, "call": c.call, "post_version": c.post_version,
                                  "accounting": c.refresh_accounting()} for layer, c in contexts.items()},
        "boundary": "Native Prefill -> post packing; U1 all KEEP; Ut consumes post(t-1); terminal post has no invented next update.",
        "scope": "Live GPU model/predictor, shadow Sparse Attention; native Cache/logits remain authoritative. No benchmark or model-quality claim.",
        "validation_costs": "CPU snapshots, readbacks and dense references retained only as checkers. Native trace callback also reads scalar metadata. These are not a no-sync online runtime.",
        "handoff": "Current CUDA QKV staged into fixed slots; current native CUDA DROP inverted into one reusable KEEP slot on owner stream. No future tape/address table. Existing replay A fill is not reused.",
        "initialization": "One-time Prefill CPU selection/metadata and initial Packing retained; capacity reserved independently of actual stop. No dynamic pages.",
        "stream_scope": "Same-stream producer/handoff/consumer; existing Graph setup uses synchronized auxiliary capture stream. Cross-stream producer publication unsupported.",
    }
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({"live_producer": "PASS", "checks": len(checks), "output": str(args.output)}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "predictor", "input-jsonl", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--request-id")
    parser.add_argument("--layers", nargs="+", type=int, default=[0, 17, 35])
    parser.add_argument("--context-tokens", type=int, default=192)
    parser.add_argument("--capacity-budget", type=int, default=160)
    parser.add_argument("--decode-limit", type=int, default=130)
    parser.add_argument("--mode", choices=("sparse_stream_eager", "sparse_stream_graph"), default="sparse_stream_graph")
    parser.add_argument("--stop-on-eos", action="store_true")
    parser.add_argument("--threshold", type=float, default=-4.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="cuda:0")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
