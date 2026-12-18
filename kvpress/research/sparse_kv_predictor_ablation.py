"""Fixed-trajectory score/maturity counterfactual; never changes KV writes.

Only this diagnostic owns future score/DROP tables; P4_graph lends a DROP view
to its consumer Graph. Production fixed execution
has no table. All per-step CPU copies below are restricted to untimed validation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time
import weakref

import torch

SCHEMA = "kvzap-predictor-ablation-2"
LAYERS = tuple(range(36))
STEPS, CONTEXT, HEADS = 257, 16384, 8
SCORE_BYTES = len(LAYERS) * STEPS * HEADS * 2
DROP_BYTES = len(LAYERS) * STEPS * HEADS
COMMON_KEYS = ("model", "predictor", "request", "request_id", "prefill_token_ids", "layers",
               "context_tokens", "capacity", "threshold", "window", "seed", "torch",
               "transformers", "flash_attn", "triton", "gpu", "dtype", "selected_cache_ownership")


def math_flags():
    return dict(allow_tf32=torch.backends.cuda.matmul.allow_tf32,
                allow_bf16_reduced_precision_reduction=torch.backends.cuda.matmul.allow_bf16_reduced_precision_reduction,
                deterministic_algorithms=torch.are_deterministic_algorithms_enabled(),
                cudnn_deterministic=torch.backends.cudnn.deterministic,
                cudnn_benchmark=torch.backends.cudnn.benchmark)


def cpu(tensor):
    return tensor.detach().to(device="cpu", copy=True).contiguous()


def content_fingerprint(tensor):
    """Read all valid bytes only in validation; no full Prefill KV is retained."""
    value = cpu(tensor)
    digest = hashlib.sha256(memoryview(value.view(torch.uint8).reshape(-1).numpy())).hexdigest()
    return dict(dtype=str(value.dtype), shape=list(value.shape),
                bytes=value.numel() * value.element_size(), sha256=digest)


def tape_identity(tape):
    """Bind a proof to the actual small oracle payload, not just its filename."""
    digest = hashlib.sha256(json.dumps(dict(source_contract=tape["source_contract"],
        device_identity=tape["device_identity"], math_flags=tape["math_flags"]), sort_keys=True).encode())
    digest.update(tape["tokens"].numpy().tobytes())
    digest.update(tape["scores"].view(torch.int16).numpy().tobytes())
    digest.update(tape["drops"].numpy().tobytes())
    return digest.hexdigest()


def validate_tape(tape):
    if tape.get("schema") != SCHEMA or tape.get("status") != "CAPTURED":
        raise ValueError("not a captured Predictor score tape")
    tokens, scores, drops = tape.get("tokens"), tape.get("scores"), tape.get("drops")
    if (not isinstance(tokens, torch.Tensor) or tokens.device.type != "cpu"
            or tokens.dtype != torch.int64 or tuple(tokens.shape) != (STEPS,)
            or not tokens.is_contiguous() or bool((tokens < 0).any())
            or not isinstance(scores, torch.Tensor) or scores.device.type != "cpu"
            or scores.dtype != torch.bfloat16 or tuple(scores.shape) != (36, STEPS, HEADS)
            or not scores.is_contiguous() or not bool(torch.isfinite(scores).all())
            or not isinstance(drops, torch.Tensor) or drops.device.type != "cpu"
            or drops.dtype != torch.bool or tuple(drops.shape) != (36, STEPS, HEADS)
            or not drops.is_contiguous()):
        raise ValueError("invalid token/score shape, dtype, device or finite payload")
    if (tape.get("score_bytes") != SCORE_BYTES or tape.get("drop_bytes") != DROP_BYTES
            or tape.get("identity") != tape_identity(tape)):
        raise ValueError("score tape bytes or frozen payload identity changed")


def validate_report(summary, contract, steps):
    """Extra proof gate; existing model/KV/numerical gates still run separately."""
    spec = contract.get("predictor_diagnostic")
    if spec is None:
        return
    report = summary.get("predictor_diagnostic", {})
    variant = spec["variant"]
    if spec.get("numerical_contract") != ("full_record_finite_v1" if variant == "full" else "strict_causal_v1"):
        raise ValueError("Predictor diagnostic numerical contract differs")
    count = 0 if variant == "full" else 36 * steps
    mature_count = 0 if variant in {"P4", "P4_graph", "full"} else count
    observed = summary.get("action") == "validate"
    recorded = variant in {"P1", "P2", "P3"}
    recorded_drop = variant in {"P3", "P4", "P4_graph"}
    if (spec.get("maturity_execution") != ("prefill_only" if variant in {"P4", "P4_graph"} else "none" if variant == "full" else "live")
            or spec.get("drop_source") != ("graph_fill_current_outlet_v1" if variant == "P4_graph" else "preloaded_copy_to_fixed_outlet" if recorded_drop else "none" if variant == "full" else "live")):
        raise ValueError("maturity execution/decision supply contract differs")
    expected = dict(schema=SCHEMA, variant=variant, expected_steps=steps,
        token_calls=steps, score_calls=mature_count,
        live_score_calls=count if variant in {"P0", "P1"} else 0,
        recorded_score_reads=mature_count if recorded else 0,
        mature_launches=mature_count, decision_posts=count,
        recorded_drop_reads=count if recorded_drop else 0,
        decision_copy_submissions=count if recorded_drop and variant != "P4_graph" else 0,
        decision_copy_bytes=count * HEADS if recorded_drop and variant != "P4_graph" else 0,
        future_drop_table_bytes=DROP_BYTES if recorded_drop else 0,
        prefill_checks=36 if observed and variant != "full" else 0,
        decode_checks=count if observed else 0,
        future_score_table_bytes=SCORE_BYTES if recorded else 0,
        coverage_complete=True, source_identity=spec.get("source_identity"),
        generation_mode=spec["generation_mode"])
    if any(report.get(k) != v for k, v in expected.items()):
        raise ValueError("incomplete Predictor diagnostic coverage or changed score source")
    if report.get("supply_copy_kernels") != 0 or report.get("supply_graph_nodes") != 0:
        raise ValueError("unexpected score supply Kernel/Graph")
    if observed and variant != "full" and report.get("strict_state_equivalence") != "PASS":
        raise ValueError("Predictor diagnostic state equivalence was not verified")
    if variant == "P4_graph":
        if len(summary.get("results", [])) != len(LAYERS):
            raise ValueError("missing graph DROP consumer coverage")
        for row in summary.get("results", []):
            accounting = row["terminal"]["sparse"]["accounting"]
            expected_backend = dict(decision_tape_bytes=STEPS * HEADS,
                diagnostic_drop_supply="graph_fill_current_outlet_v1",
                graph_drop_staging_calls=steps, graph_drop_staging_bytes=steps * HEADS,
                graph_setup_drop_staging_calls=4, graph_drop_extra_nodes=0,
                graph_drop_snapshot_bytes=HEADS)
            if any(accounting.get(k) != v for k, v in expected_backend.items()):
                raise ValueError("missing captured DROP supply or Graph restore accounting")


class PredictorDiagnostic:
    def __init__(self, variant, action, output, tape_path=None, record=False):
        if action not in {"validate", "check", "first_jit", "bench"}:
            raise ValueError("unsupported Predictor diagnostic action")
        if variant not in {"P0", "P1", "P2", "P3", "P4", "P4_graph", "full"}:
            raise ValueError("unknown Predictor diagnostic variant")
        if record and (variant != "P0" or action != "validate" or tape_path is not None):
            raise ValueError("recording requires P0 validation without an input tape")
        if not record and tape_path is None:
            raise ValueError("fixed trajectory requires a score tape")
        self.variant, self.action, self.output = variant, action, Path(output)
        self.record, self.observe = record, action == "validate"
        self.execute_predictor = variant in {"P0", "P1"}
        self.execute_mature = variant not in {"P4", "P4_graph", "full"}
        self.tape_path = None if tape_path is None else Path(tape_path).resolve()
        self.expected_steps = STEPS
        self.tokens_seen, self.score_seen = [], {layer: 0 for layer in LAYERS}
        self.live_seen, self.supply_seen = {layer: 0 for layer in LAYERS}, {layer: 0 for layer in LAYERS}
        self.mature_seen, self.decision_seen = {layer: 0 for layer in LAYERS}, {layer: 0 for layer in LAYERS}
        self.drop_supply_seen = {layer: 0 for layer in LAYERS}
        self.graph_bound_layers = set()
        self.prefill_seen, self.post_seen = set(), {layer: 0 for layer in LAYERS}
        self.audit, self.previous = {}, {}
        self.token_gpu = self.score_gpu = self.drop_gpu = None
        self.token_views, self.score_views, self.drop_views = (), {}, {}
        self.supply_weakrefs = []
        self.prepare_host_us = self.finalize_host_us = self.tape_load_host_us = 0.0
        self.observation_host_us = 0.0
        self.coverage_complete = False
        self.source_identity = self.captured_tape_identity = None
        self.fixed_token_ids = ()
        self.configured = self.prepared = False
        self.source_contract = self.device_identity = None
        self.flags = math_flags()
        self.tape = self.reference_audit = None
        if record:
            self.scores = torch.empty((36, STEPS, HEADS), dtype=torch.bfloat16)
            self.drops = torch.empty((36, STEPS, HEADS), dtype=torch.bool)
        else:
            start = time.perf_counter_ns()
            self.tape = torch.load(self.tape_path, map_location="cpu", weights_only=True)
            validate_tape(self.tape)
            source_summary = json.loads((self.tape_path.parent / "summary.json").read_text())
            spec = source_summary.get("contract", {}).get("predictor_diagnostic", {})
            if (source_summary.get("status") != "PASS" or source_summary.get("action") != "validate"
                    or spec.get("generation_mode") != "natural_reference_capture"
                    or spec.get("variant") != "P0"
                    or source_summary.get("token_ids") != [self.tape["tokens"].tolist()]
                    or source_summary.get("predictor_diagnostic", {}).get("captured_tape_identity") != self.tape["identity"]):
                raise ValueError("score tape needs its completed PASS capture summary")
            # A PASS label alone cannot replace the original numerical, KV,
            # model-output and lifecycle gates. This import is intentionally
            # local: the existing runner also loads this diagnostic module.
            from tools.run_kvzap_single_path import check_gate
            check_gate(source_summary, source_summary["contract"], STEPS)
            if {k: source_summary["contract"].get(k) for k in COMMON_KEYS} != self.tape["source_contract"]:
                raise ValueError("capture summary and tape source contract differ")
            self.source_identity = self.tape["identity"]
            self.scores = self.tape["scores"]
            self.drops = self.tape["drops"]
            self.fixed_token_ids = tuple(self.tape["tokens"].tolist())
            if self.observe and variant != "full":
                self.reference_audit = torch.load(self.tape_path.parent / "audit.pt",
                                                 map_location="cpu", weights_only=True)
                if (self.reference_audit.get("schema") != SCHEMA
                        or self.reference_audit.get("source_identity") != self.source_identity
                        or set(self.reference_audit.get("layers", {})) != set(map(str, LAYERS))):
                    raise ValueError("missing or mismatched per-layer source audit")
            self.tape_load_host_us = (time.perf_counter_ns() - start) / 1000

    def validate_args(self, args):
        steps = 1 if self.action == "first_jit" else STEPS
        if (args.action != self.action or args.context_tokens != CONTEXT or args.steps != steps
                or args.capacity != STEPS or tuple(args.layers) != LAYERS
                or args.selected_cache != "backend" or args.threshold != -4
                or args.path != ("full" if self.variant == "full" else "sparse")
                or args.selection_dispatch != ("generic" if self.variant == "full" else "fixed")
                or args.score_execution != "post" or args.output_views != "original"
                or args.numerical_policy != ("record" if self.variant == "full" and self.action != "first_jit" else "strict")
                or any(getattr(args, key, False) for key in ("request_trace", "score_diagnostics",
                    "outer_diagnostics", "boundary_diagnostics", "capture_attention_failure",
                    "expansion_measurement"))
                or getattr(args, "launch_observation", "none") != "none"
                or getattr(args, "selection_reference", None) is not None
                or getattr(args, "reviewed_attention_exception", None) is not None):
            raise ValueError("Predictor diagnostic requires frozen 36-layer/16K/257 fixed post contract")
        self.expected_steps = steps

    def configure(self, base_contract, device_identity, args):
        self.validate_args(args)
        self.source_contract = {k: base_contract.get(k) for k in COMMON_KEYS}
        self.device_identity = dict(device_identity)
        if not self.record and (self.source_contract != self.tape["source_contract"]
                or self.device_identity != self.tape["device_identity"] or self.flags != self.tape["math_flags"]):
            raise ValueError("score tape source input, software, GPU or math flags differ")
        self.configured = True
        return dict(schema=SCHEMA, variant=self.variant,
            numerical_contract="full_record_finite_v1" if self.variant == "full" else "strict_causal_v1",
            generation_mode="natural_reference_capture" if self.record else "fixed_token_trajectory",
            source_identity=self.source_identity, source_tape=None if self.record else str(self.tape_path),
            full_trajectory_steps=STEPS, score_payload_bytes=SCORE_BYTES,
            score_source="preloaded_gpu_alias" if self.variant in {"P1", "P2", "P3"} else "live" if self.variant == "P0" else "none",
            source_is_oracle=self.variant in {"P1", "P2", "P3", "P4", "P4_graph"},
            maturity_execution="prefill_only" if self.variant in {"P4", "P4_graph"} else "none" if self.variant == "full" else "live",
            drop_source="graph_fill_current_outlet_v1" if self.variant == "P4_graph" else "preloaded_copy_to_fixed_outlet" if self.variant in {"P3", "P4", "P4_graph"} else "none" if self.variant == "full" else "live",
            drop_payload_bytes=DROP_BYTES,
            predictor_weights_retained=self.variant != "full", prefill_unchanged=True,
            token_argmax_retained=True, math_flags=self.flags)

    def prepare(self, device):
        if not self.configured or self.prepared:
            raise ValueError("diagnostic prepare requires one configured fresh request")
        start = time.perf_counter_ns()
        if not self.record:
            self.token_gpu = self.tape["tokens"].to(device=device, copy=True)
            self.token_views = tuple(self.token_gpu[i:i+1].view(1, 1) for i in range(STEPS))
            if self.variant in {"P1", "P2", "P3"}:
                self.score_gpu = self.scores.to(device=device, copy=True)
                self.score_views = {layer: tuple(self.score_gpu[layer, call].view(1, HEADS, 1)
                                                for call in range(STEPS)) for layer in LAYERS}
            if self.variant in {"P3", "P4", "P4_graph"}:
                self.drop_gpu = self.drops.to(device=device, copy=True)
                self.drop_views = {layer: tuple(self.drop_gpu[layer, call].view(1, HEADS, 1)
                                              for call in range(STEPS)) for layer in LAYERS}
        self.prepare_host_us = (time.perf_counter_ns() - start) / 1000
        self.supply_weakrefs = [(f"diagnostic/{name}", weakref.ref(getattr(self, name)))
                               for name in ("token_gpu", "score_gpu", "drop_gpu")
                               if getattr(self, name) is not None]
        self.prepared = True

    def bind_frontend(self, frontend):
        if self.variant != "P4_graph":
            return
        layer = frontend.pair.layer
        if not self.prepared or layer in self.graph_bound_layers or frontend.pair.call != 0:
            raise ValueError("graph DROP supply must bind once after Prefill")
        table = self.drop_gpu[layer]
        frontend.consumer.bind_diagnostic_drop_tape(table)
        self.supply_weakrefs.append((f"diagnostic/drop_layer_{layer}", weakref.ref(table)))
        self.graph_bound_layers.add(layer)

    def token(self, call, proposed):
        if not self.prepared or call != len(self.tokens_seen) + 1 or call > self.expected_steps:
            raise ValueError("fixed token supply requires the next actual Decode call")
        if self.record:
            value = cpu(proposed)
            if value.dtype != torch.int64 or tuple(value.shape) != (1, 1):
                raise ValueError("token capture needs one int64 token")
            self.tokens_seen.append(int(value[0, 0]))
            return proposed
        self.tokens_seen.append(self.fixed_token_ids[call - 1])
        return self.token_views[call - 1]

    def score(self, frontend, live_scores):
        layer, call = frontend.pair.layer, frontend.pair.call
        if (not self.prepared or not self.execute_mature or layer not in self.score_seen
                or call != self.score_seen[layer] + 1 or call > self.expected_steps
                or call != len(self.tokens_seen)):
            raise ValueError("score supply is not at the next post for the current token")
        if self.execute_predictor != (live_scores is not None):
            raise ValueError("Predictor execution does not match diagnostic variant")
        if self.observe and live_scores is not None:
            if live_scores.dtype != torch.bfloat16 or tuple(live_scores.shape) != (1, HEADS, 1):
                raise ValueError("live score layout differs")
        # The diagnostic count update is identical in P1/P2; do not introduce
        # a P1-only per-step metadata inspection into the measured difference.
        self.live_seen[layer] += int(self.execute_predictor)
        value = live_scores if self.variant == "P0" else self.score_views[layer][call - 1]
        if self.observe:
            observation_start = time.perf_counter_ns()
            actual = cpu(value)
            if not bool(torch.isfinite(actual).all()):
                self._fail(layer, call, "nonfinite_score", actual, None)
            if self.record:
                self.scores[layer, call - 1].copy_(actual.reshape(HEADS))
            else:
                reference = self.scores[layer, call - 1].view(1, HEADS, 1)
                self._equal(layer, call, "supplied_score", actual, reference)
                if live_scores is not None:
                    self._equal(layer, call, "live_score", cpu(live_scores), reference)
            self.observation_host_us += (time.perf_counter_ns() - observation_start) / 1000
        self.score_seen[layer] = call
        if self.variant in {"P1", "P2", "P3"}:
            self.supply_seen[layer] += 1
        return value

    def publish_drop(self, frontend):
        """After current Attention read, before original post publication.

        Graph reads a fixed producer.drop address. Both P3/P4 pay the same
        8-byte D2D copy. P4_graph staged current DROP inside the existing fill
        after latching the predecessor, and only publishes here. No pointer
        replacement, extra Graph node or early logical post.
        """
        layer, call = frontend.pair.layer, frontend.pair.call
        if (not self.prepared or self.variant == "full" or layer not in self.decision_seen
                or call != self.decision_seen[layer] + 1 or call > self.expected_steps
                or call != len(self.tokens_seen)
                or self.score_seen[layer] != (call if self.execute_mature else 0)
                or self.mature_seen[layer] != (call if self.execute_mature else 0)
                or frontend.drop is not frontend.producer.drop):
            raise ValueError("decision supply requires the current post and original fixed DROP outlet")
        if self.variant in {"P3", "P4", "P4_graph"}:
            if self.observe and self.execute_mature:
                self._equal(layer, call, "live_drop", cpu(frontend.drop), self.drops[layer, call-1].view(1, HEADS, 1))
            if self.variant == "P4_graph":
                if layer not in self.graph_bound_layers:
                    raise ValueError("graph DROP source was not bound")
            else:
                frontend.drop.copy_(self.drop_views[layer][call-1])
            self.drop_supply_seen[layer] += 1
        self.decision_seen[layer] = call

    def _fail(self, layer, call, field, actual, expected):
        self.output.mkdir(parents=True, exist_ok=True)
        directory = self.output / "diagnostic_failure"
        directory.mkdir(exist_ok=True)
        torch.save(dict(actual=actual, expected=expected), directory / "mismatch.pt")
        (directory / "mismatch.json").write_text(json.dumps(dict(variant=self.variant,
            layer=layer, call=call, field=field, status="FUNCTIONAL_MISMATCH"), indent=2) + "\n")
        raise AssertionError(f"Predictor diagnostic mismatch at layer {layer} call {call}: {field}")

    def _equal(self, layer, call, field, actual, expected):
        if isinstance(actual, torch.Tensor):
            same = isinstance(expected, torch.Tensor) and actual.dtype == expected.dtype and actual.shape == expected.shape and torch.equal(actual, expected)
        else:
            same = actual == expected
        if not same:
            self._fail(layer, call, field, actual, expected)

    def after_post(self, frontend, scores):
        if not self.observe:
            raise ValueError("per-step state observation is forbidden in ordinary timing")
        observation_start = time.perf_counter_ns()
        pair, layer, call = frontend.pair, frontend.pair.layer, frontend.pair.call
        c, state = frontend.consumer, frontend.consumer.state
        expected_version = 1 if call == 0 else 2 * call + 1
        if (not pair.validate or c.phase != "ready" or c.call != call
                or c.published_call != call or c.post_version != expected_version
                or frontend.post_call != call or frontend.producer.post_call != call
                or frontend.cursor != call % 128 or layer not in self.score_seen
                or call > self.expected_steps):
            self._fail(layer, call, "post_boundary", dict(phase=c.phase, call=c.call,
                published_call=c.published_call, version=c.post_version, frontend_post=frontend.post_call,
                producer_post=frontend.producer.post_call, cursor=frontend.cursor),
                dict(phase="ready", call=call, published_call=call, version=expected_version,
                     frontend_post=call, producer_post=call, cursor=call % 128))
        row = dict(call=call, cursor=frontend.cursor, post_call=frontend.post_call,
            version=c.post_version, ring=cpu(frontend.window), lengths=cpu(state.lengths_cuda),
            recent=cpu(state.recent_slots_cuda))
        positions, bases = cpu(state.position_pool), cpu(state.row_bases_cuda)
        if call == 0:
            if layer in self.prefill_seen or self.post_seen[layer] != 0:
                raise AssertionError("duplicate Prefill diagnostic")
            if not pair.initial_checks or not all(x.get("exact_kv") for x in pair.initial_checks):
                raise AssertionError("Prefill independent KV oracle missing")
            row.update(positions=positions.clone(), bases=bases, block_table=cpu(state.block_table),
                initial_kv_fingerprints=tuple(content_fingerprint(t) for t in state.materialize()))
            self.prefill_seen.add(layer)
            self.audit[str(layer)] = []
        else:
            if (layer not in self.prefill_seen or call != self.post_seen[layer] + 1
                    or self.score_seen[layer] != (call if self.execute_mature else 0)
                    or self.mature_seen[layer] != (call if self.execute_mature else 0)
                    or self.decision_seen[layer] != call or not pair.checks
                    or pair.checks[-1]["call"] != call):
                raise AssertionError("missing score, previous post or independent KV/Attention oracle")
            previous = self.previous[layer]
            keep = cpu(state.keep_cuda)
            expected_keep = torch.ones(HEADS, dtype=torch.bool) if call == 1 else ~previous["drop"].reshape(HEADS)
            self._equal(layer, call, "consumed_keep", keep, expected_keep)
            ring_index = (call + 127) % 129
            written_slots = torch.where(keep, previous["lengths"].to(torch.int64), previous["recent"][:, ring_index])
            expected_recent = previous["recent"].clone()
            expected_recent[:, ring_index] = written_slots
            self._equal(layer, call, "recent_slots", row["recent"], expected_recent)
            self._equal(layer, call, "lengths", row["lengths"], previous["lengths"] + keep.to(previous["lengths"].dtype))
            expected_positions = previous["positions"].clone()
            physical = bases + written_slots
            expected_positions[physical] = pair.initial_tokens + call - 1
            self._equal(layer, call, "physical_position_transition", positions, expected_positions)
            drop = cpu(frontend.drop)
            if self.execute_mature:
                mature = cpu(frontend.mature_score)
                old = previous["ring"][:, :, (call - 1) % 128:(call - 1) % 128 + 1]
                self._equal(layer, call, "mature_score", mature, old)
                self._equal(layer, call, "drop", drop, old.float() < -4)
                expected_ring = previous["ring"].clone()
                expected_ring[:, :, (call - 1) % 128:(call - 1) % 128 + 1] = cpu(scores)
                self._equal(layer, call, "score_ring_transition", row["ring"], expected_ring)
                row.update(mature=mature, score=cpu(scores))
            else:
                # P4 has no Decode ring/score computation. Preserve its real
                # Prefill ring, never substitute a reference ring into state.
                self._equal(layer, call, "frozen_prefill_ring", row["ring"], previous["ring"])
                del row["ring"]
            if self.record:
                self.drops[layer, call-1].copy_(drop.reshape(HEADS))
            else:
                self._equal(layer, call, "published_drop", drop, self.drops[layer, call-1].view(1, HEADS, 1))
                if self.variant == "P4_graph" and call == self.expected_steps:
                    self._equal(layer, call, "immutable_drop_source", cpu(c.diagnostic_drop_tape), self.drops[layer])
            row.update(keep=keep, written_slots=written_slots, drop=drop, query=cpu(pair.producer.qkv[0]),
                key=cpu(pair.producer.qkv[1]), value=cpu(pair.producer.qkv[2]), attention=cpu(c.graph_output))
            self.post_seen[layer] = call
        if not self.record:
            expected_rows = self.reference_audit["layers"].get(str(layer), [])
            if call >= len(expected_rows):
                self._fail(layer, call, "missing_reference_post", row, None)
            reference = expected_rows[call]
            if self.variant in {"P4", "P4_graph"} and call:
                reference = {k: v for k, v in reference.items() if k not in {"ring", "mature", "score"}}
            self._equal(layer, call, "state_fields", sorted(row), sorted(reference))
            for name, actual in row.items():
                self._equal(layer, call, name, actual, reference[name])
        else:
            self.audit[str(layer)].append(row)
        # Keep only the prior metadata snapshot needed for independent transition
        # validation, never a second full KV pool or GPU Tensor reference.
        self.previous[layer] = dict(positions=positions, lengths=row["lengths"], recent=row["recent"],
            ring=row.get("ring", self.previous.get(layer, {}).get("ring")), drop=row.get("drop"))
        self.observation_host_us += (time.perf_counter_ns() - observation_start) / 1000

    def report_for_layer(self, layer):
        return dict(predictor_diagnostic_variant=self.variant,
            predictor_decode_calls=self.live_seen[layer], diagnostic_score_calls=self.score_seen[layer],
            recorded_score_reads=self.supply_seen[layer],
            future_score_table_bytes=STEPS * HEADS * 2 if self.variant in {"P1", "P2", "P3"} else 0,
            future_drop_table_bytes=STEPS * HEADS if self.variant in {"P3", "P4", "P4_graph"} else 0,
            fused_maturity_launches=self.mature_seen[layer], decision_posts=self.decision_seen[layer],
            recorded_drop_reads=self.drop_supply_seen[layer], decision_copy_submissions=0 if self.variant == "P4_graph" else self.drop_supply_seen[layer],
            decision_copy_bytes=0 if self.variant == "P4_graph" else self.drop_supply_seen[layer] * HEADS,
            score_ring_mode="frozen_prefill" if self.variant in {"P4", "P4_graph"} else "live",
            diagnostic_prefill_checks=int(layer in self.prefill_seen), diagnostic_post_checks=self.post_seen[layer],
            score_source="preloaded_gpu_alias" if self.variant in {"P1", "P2", "P3"} else "live" if self.variant == "P0" else "none")

    def report(self):
        return dict(schema=SCHEMA, variant=self.variant, expected_steps=self.expected_steps,
            generation_mode="natural_reference_capture" if self.record else "fixed_token_trajectory",
            source_identity=self.source_identity, captured_tape_identity=self.captured_tape_identity,
            token_calls=len(self.tokens_seen),
            score_calls=sum(self.score_seen.values()), live_score_calls=sum(self.live_seen.values()),
            mature_launches=sum(self.mature_seen.values()), decision_posts=sum(self.decision_seen.values()),
            recorded_drop_reads=sum(self.drop_supply_seen.values()),
            decision_copy_submissions=0 if self.variant == "P4_graph" else sum(self.drop_supply_seen.values()),
            decision_copy_bytes=0 if self.variant == "P4_graph" else sum(self.drop_supply_seen.values()) * HEADS,
            future_drop_table_bytes=DROP_BYTES if self.variant in {"P3", "P4", "P4_graph"} else 0,
            recorded_score_reads=sum(self.supply_seen.values()), prefill_checks=len(self.prefill_seen),
            decode_checks=sum(self.post_seen.values()), coverage_complete=self.coverage_complete,
            future_score_table_bytes=SCORE_BYTES if self.variant in {"P1", "P2", "P3"} else 0,
            token_table_bytes=STEPS * 8 if not self.record else 0,
            source_score_payload_bytes=SCORE_BYTES, supply_copy_kernels=0, supply_graph_nodes=0,
            supply_copy_scope="Score aliases only; decision D2D copy submissions counted separately, device dispatch unprofiled.",
            initial_kv_identity="valid KV dtype/shape/raw-byte SHA256; per-step new QKV exact and physical-map transitions",
            prepare_host_us=self.prepare_host_us, tape_load_host_us=self.tape_load_host_us,
            finalize_host_us=self.finalize_host_us, observation_host_us=self.observation_host_us,
            strict_state_equivalence=("NOT_APPLICABLE_FULL" if self.variant == "full" else
                "PASS" if self.observe and self.coverage_complete else "NOT_OBSERVED"),
            equivalence_scope="P4: exact consumer KV/selection/QKV/Attention, ring fixed at Prefill; no Decode score/mature/ring computation"
                if self.variant in {"P4", "P4_graph"} else "Exact live score/ring and consumer state; Full uses its own numerical policy",
            scope="Fixed-trajectory oracle diagnostic; no deployable gain or independent Kernel timing claim.")

    def finalize(self, summary):
        start = time.perf_counter_ns()
        if (not self.prepared or len(self.tokens_seen) != self.expected_steps
                or summary.get("token_ids") != [self.tokens_seen]):
            raise AssertionError("incomplete fixed token trajectory")
        if self.variant != "full":
            if any(n != (self.expected_steps if self.execute_mature else 0) for n in self.score_seen.values()):
                raise AssertionError("missing per-layer Predictor score coverage")
            if (any(n != (self.expected_steps if self.execute_mature else 0) for n in self.mature_seen.values())
                    or any(n != self.expected_steps for n in self.decision_seen.values())
                    or any(n != (self.expected_steps if self.variant in {"P3", "P4", "P4_graph"} else 0)
                           for n in self.drop_supply_seen.values())):
                raise AssertionError("missing real maturity/decision publication coverage")
            if self.observe and (self.prefill_seen != set(LAYERS)
                    or any(n != self.expected_steps for n in self.post_seen.values())):
                raise AssertionError("missing initial or per-step state equivalence")
        if self.variant == "P4_graph" and self.graph_bound_layers != set(LAYERS):
            raise AssertionError("missing graph DROP source bindings")
        self.coverage_complete = True
        if self.record:
            tape = dict(schema=SCHEMA, status="CAPTURED", source_contract=self.source_contract,
                device_identity=self.device_identity, math_flags=self.flags,
                tokens=torch.tensor(self.tokens_seen, dtype=torch.int64), scores=self.scores, drops=self.drops,
                score_bytes=SCORE_BYTES, drop_bytes=DROP_BYTES)
            tape["identity"] = tape_identity(tape)
            validate_tape(tape)
            self.captured_tape_identity = tape["identity"]
            torch.save(tape, self.output / "score_tape.pt")
            torch.save(dict(schema=SCHEMA, source_identity=tape["identity"], layers=self.audit),
                       self.output / "audit.pt")
        self.finalize_host_us = (time.perf_counter_ns() - start) / 1000
        return self.report()

    def close(self):
        self.token_views, self.score_views, self.drop_views = (), {}, {}
        self.token_gpu = self.score_gpu = self.drop_gpu = None
