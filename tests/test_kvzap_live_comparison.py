"""Live paired execution and accounting contracts, without a model benchmark.

GPU tests run actual update kernels/Graph with a deterministic reader stub.
The synthetic producer mutates native dropped K rows like the fake-key path,
so Full validation must preserve independent creation-time values.
"""
from contextlib import contextmanager, nullcontext
from collections import Counter
import copy
import sys
from types import SimpleNamespace

import pytest
import torch

from tests.test_sparse_kv_live import current_reader, produce_current
from tests.test_sparse_kv_paged_triton import pytestmark as requires_cuda
from tools import run_kvzap_live_comparison as comparison


class UntimedRecorder:
    """Exercise measured callbacks without collecting or asserting latency."""

    details = True

    def __init__(self):
        self.rows, self.labels, self.waits = [], [], []

    def call(self, layer, call, path, stage, function):
        self.rows.append((layer, call, path, stage))
        return function()

    def detail(self, label, function):
        self.labels.append(label)
        return function()

    def ready(self, layer, call, boundary):
        self.waits.append((layer, call, boundary))


@requires_cuda
@pytest.mark.parametrize("validate,steps", [(False, 4), (False, 130), (True, 130)])
@pytest.mark.parametrize("fused_supply,compare_supply,execution_paths", [
    (False, False, None), (True, False, None), (False, True, None),
    (True, False, ("full",)), (True, False, ("sparse",))])
def test_live_pair_current_inputs_and_fake_native_history(monkeypatch, validate, steps, fused_supply,
                                                          compare_supply, execution_paths, sparse_takeover=False):
    monkeypatch.setitem(sys.modules, "flash_attn", SimpleNamespace(flash_attn_with_kvcache=current_reader))
    with torch.cuda.stream(torch.cuda.Stream()), torch.inference_mode():
        tokens, capacity = 192, 160
        recorder = UntimedRecorder()
        pair = comparison.LivePair(layer=17, initial_tokens=tokens, capacity=capacity,
                                   round_index=0, validate=validate, recorder=None if sparse_takeover else recorder,
                                   fused_supply=fused_supply, compare_supply=compare_supply,
                                   execution_paths=execution_paths, sparse_takeover=sparse_takeover)
        paths = execution_paths or (comparison.COMPARE_PATHS if compare_supply else comparison.PATHS)
        is_fused = {path: path.startswith("fused_") if compare_supply else fused_supply for path in paths}
        generator = torch.Generator(device="cuda").manual_seed(41)
        pristine = [torch.randn((1, 8, tokens, 128), generator=generator, device="cuda",
                                dtype=torch.bfloat16) / 16 for _ in range(2)]
        native = [tensor.clone() for tensor in pristine]
        selected = torch.ones((8, tokens), dtype=torch.bool)
        numeric_checks = []

        def strict_reference(query, keys, values, mask, packed_keys, packed_values, lengths, scale, *, actual_output):
            assert torch.equal(keys, pristine[0]) and torch.equal(values, pristine[1])
            expected = query.float().reshape(8, 1, 4, 128)
            for raw, packed, divisor in ((keys, packed_keys, 8), (values, packed_values, 16)):
                rows = [raw[0, h, mask[h].to(raw.device)] for h in range(8)]
                assert torch.equal(packed, torch.cat(rows).unsqueeze(1))
                assert [len(row) for row in rows] == list(lengths)
                expected = expected + torch.stack([row.float().sum(0) for row in rows])[:, None, None] / divisor
            torch.testing.assert_close(actual_output.reshape_as(expected), expected, rtol=0, atol=2e-4)
            numeric_checks.append(pair.call)
            return {"finite": True, "copied_kv_exact": True, "max_abs_error": 0.0,
                    "allowed_max_abs_error": 0.0, "lengths": list(lengths)}

        if validate:
            monkeypatch.setattr(pair.attention, "validate_attention", strict_reference)
        else:
            assert pair.adapter is None and pair.attention is None and pair.ref is None
        query = torch.zeros((1, 32, tokens, 128), device="cuda", dtype=torch.bfloat16)
        pair.before_attention(query, *native, 128 ** -0.5, cache_positions=torch.arange(tokens, device="cuda"))
        prefix = torch.arange(tokens - 128, device="cuda")
        heads = torch.arange(8, device="cuda")
        initial_drop = ((heads[:, None] + prefix[None, :]) % 3 == 0)[None]
        selected[:, :-128] = ~((torch.arange(8)[:, None] + torch.arange(tokens - 128)[None, :]) % 3 == 0)
        masked = [tensor.cuda() for tensor in torch.where((~selected)[None])]
        pair.post({"cache_len": tokens, "prefilling": True, "q_len": tokens,
                   "matured_start": 0, "matured_drop_mask": initial_drop, "score_buffer_length": 128},
                  None if sparse_takeover else masked)
        assert pair.initial is None
        if not validate:
            assert pair.raw is None and not pair.checks and not pair.posts

        @contextmanager
        def no_readback_context():
            with monkeypatch.context() as guard:
                for name in ("cpu", "item", "tolist", "nonzero"):
                    original = getattr(torch.Tensor, name)

                    def no_readback(tensor, *args, _original=original, **kwargs):
                        if tensor.is_cuda:
                            raise AssertionError("non-validating live pair read back a device tensor")
                        return _original(tensor, *args, **kwargs)

                    guard.setattr(torch.Tensor, name, no_readback)
                yield

        for call in range(1, steps + 1):
            query, key, value, drop = produce_current(call)
            pristine = [torch.cat((old, new), dim=2) for old, new in zip(pristine, (key, value))]
            native = [torch.cat((old, new), dim=2) for old, new in zip(native, (key, value))]
            visible = torch.cat((selected, torch.ones(8, 1, dtype=torch.bool)), dim=1)
            with nullcontext() if validate else no_readback_context():
                returned = pair.before_attention(query, *native, 128 ** -0.5,
                                      None if sparse_takeover else masked,
                                      cache_positions=torch.tensor([tokens + call - 1], device="cuda"))
                if sparse_takeover:
                    assert returned is pair.contexts["sparse"].graph_output
            # Actual native Attention would now replace historical dropped K.
            if not sparse_takeover:
                native[0][tuple(masked)] = -10000
            selected = visible.clone()
            mature = tokens + call - 129
            selected[:, mature] = (torch.arange(8) + call) % 3 != 0
            masked = [tensor.cuda() for tensor in torch.where((~selected)[None])]
            with nullcontext() if validate else no_readback_context():
                pair.post({"cache_len": tokens + call, "prefilling": False, "q_len": 1,
                           "matured_start": mature, "matured_drop_mask": drop,
                           "score_buffer_length": 128}, None if sparse_takeover else masked)
        result = pair.finish()
        for path in paths:
            context = pair.contexts[path]
            mask = torch.ones_like(visible) if path.endswith("full") else visible
            packed = (context.state.materialize() if path.endswith("full") else
                      comparison.inspect_reuse_state(context.state, mask)[0])
            for actual, raw in zip(packed, pristine):
                expected = torch.cat([raw[0, h, mask[h].cuda()] for h in range(8)]).unsqueeze(1)
                assert torch.equal(actual, expected)
            assert result["terminal"][path]["phase"] == "closed"
            assert result["terminal"][path]["post_version"] == 2 * steps + 1
            account = result["terminal"][path]["accounting"]
            assert account["registered_future_input_views"] == account["decision_tape_bytes"] == 0
            assert account["current_row_materialization_payload_bytes"] == (0 if is_fused[path] else steps * 4096)
            if is_fused[path]:
                assert account["fused_supply_kernel_count"] == steps
                assert account["external_input_copy_submissions"] == 0
                assert account["keep_publication_kernel_count"] == 0
        assert bool((native[0] == -10000).any()) is not sparse_takeover
        assert not bool((pristine[0] == -10000).any())
        if validate:
            assert len(numeric_checks) == len(paths) * steps and len(result["posts"]) == steps + 1
        else:
            assert pair.raw is None and not result["checks"] and not result["posts"]
        if sparse_takeover:
            assert result["takeover_validation"] == {
                "native_backing_exact_checks": steps, "mask_disabled_posts": steps + 1}
            return
        staged_paths = [path for path in paths if not is_fused[path]]
        fused_paths = [path for path in paths if is_fused[path]]
        staged_sparse = sum(path.endswith("sparse") for path in staged_paths)
        fused_sparse = sum(path.endswith("sparse") for path in fused_paths)
        assert recorder.labels.count("keep_gpu_publish") == staged_sparse * steps
        assert recorder.labels.count("current_row_adaptation") == len(staged_paths) * steps
        assert recorder.labels.count("input_qkv_staging") == len(staged_paths) * steps
        assert recorder.labels.count("keep_device_handoff") == staged_sparse * steps
        assert recorder.labels.count("fused_current_supply") == len(fused_paths) * steps
        assert recorder.labels.count("keep_device_borrow") == fused_sparse * steps
        for call in range(1, steps + 1):
            for boundary in ("step", "post"):
                assert [path for _, n, path, stage in recorder.rows if n == call and stage == boundary] == list(
                    comparison.arm_order(0, 17, call, paths))
        for boundary, call in (("initialize", 0), ("finish", steps)):
            assert [path for _, n, path, stage in recorder.rows if n == call and stage == boundary] == list(
                comparison.arm_order(0, 17, call, paths))


def test_orders_reverse_each_round_at_every_boundary():
    for layer in (0, 17, 35):
        for call in (0, 1, 2, 128, 130):
            a, b = comparison.arm_order(0, layer, call), comparison.arm_order(1, layer, call)
            assert set(a) == set(comparison.PATHS) and b == a[::-1]


@requires_cuda
def test_takeover_pair_uses_current_drop_without_native_mask(monkeypatch):
    test_live_pair_current_inputs_and_fake_native_history(monkeypatch, True, 130, True, False, None,
                                                        sparse_takeover=True)


def test_four_path_orders_balance_position_and_directed_neighbors():
    paths = comparison.COMPARE_PATHS
    for layer in (0, 17, 35):
        for call in (0, 1, 2, 128, 130, 257):
            orders = [comparison.arm_order(round_index, layer, call, paths) for round_index in range(4)]
            assert all(set(order) == set(paths) for order in orders)
            for position in range(4):
                assert {order[position] for order in orders} == set(paths)
            neighbors = Counter((left, right) for order in orders for left, right in zip(order, order[1:]))
            assert neighbors == Counter({(left, right): 1 for left in paths for right in paths if left != right})


def test_service_clock_source_ready_and_nested_details_are_separate(monkeypatch):
    class Clock:
        ns = 0

        def advance(self, us):
            self.ns += us * 1000

    clock, calls = Clock(), []

    class Owner:
        def synchronize(self):
            calls.append("owner_wait")
            clock.advance(10)

    owner = Owner()

    class Event:
        def __init__(self, **kwargs):
            assert kwargs == {"enable_timing": True}

        def record(self, stream):
            assert stream is owner
            self.timestamp = clock.ns
            calls.append("record")
            clock.advance(1)

        def synchronize(self):
            calls.append("end_wait")
            clock.advance(5)

        def elapsed_time(self, end):
            return (end.timestamp - self.timestamp) / 1_000_000

    monkeypatch.setattr(comparison.time, "perf_counter_ns", lambda: clock.ns)
    monkeypatch.setattr(torch.cuda, "Event", Event)
    monkeypatch.setattr(torch.profiler, "record_function", lambda _: nullcontext())
    recorder = comparison.ServiceRecorder(owner, details=True)
    assert recorder.setup_wall_us == 22
    recorder.ready(17, 1, "current_qkv_ready")
    assert recorder.waits[0]["host_wait_us"] == 10 and not recorder.rows
    recorder.begin(17, 1, "sparse", "step")
    with pytest.raises(ValueError, match="must not overlap"):
        recorder.begin(17, 1, "full", "step")
    recorder.detail("copy", lambda: clock.advance(7))
    row = recorder.end()
    assert row["synchronized_wall_us"] == 14
    assert row["host_submit_us"] == 9 and row["host_end_wait_us"] == 5
    assert row["cuda_interval_us"] == 8
    assert row["details"] == [{"stage": "copy", "depth": 0, "host_us": 7}]
    assert calls.count("owner_wait") == 2 and calls.count("end_wait") == 1
    with pytest.raises(ValueError, match="no service"):
        recorder.end()
    summary = comparison.summarize_rows([{"round": 0, **row} for row in recorder.rows])
    assert summary == {"round0/layer17/sparse": {"step": {"windows": 1, "synchronized_wall_us": 14.0,
                                                          "cuda_interval_us": 8.0}}}


def proof_example(paths=comparison.PATHS):
    contract = {"layers": [17], "capacity_budget": 160, "paths": list(paths)}
    n = 4
    result = {"round": 0, "layer": 17, "completed_calls": n,
              "checks": [{"path": path, "call": call, "finite": True, "copied_kv_exact": True,
                          "max_abs_error": 0.1, "allowed_max_abs_error": 0.2}
                         for call in range(1, n + 1) for path in paths],
              "initial_checks": [{"path": path, "lengths": [192] * 8, "exact_kv": True}
                                 for path in paths],
              "posts": [{"call": call, "post_version": 2 * call + 1} for call in range(n + 1)],
              "terminal": {path: {"phase": "closed", "call": n, "post_version": 2 * n + 1,
                                  "accounting": {"executed_calls": n, "registered_future_input_views": 0,
                                                 "decision_tape_bytes": 0, "capacity_budget": 160,
                                                 "captured_graph_count": 1, "graph_replay_count": n}}
                           for path in paths}}
    return contract, {"schema": comparison.SCHEMA, "status": "PASS", "action": "validate",
                      "contract": copy.deepcopy(contract), "completed_calls": n, "rounds": 1,
                      "results": [result]}


def test_proof_requires_matching_pair_schema_environment_and_coverage():
    contract, proof = proof_example()
    comparison.check_proof(proof, contract, action="validate", coverage=4)
    with pytest.raises(ValueError):
        comparison.check_proof(proof, contract, action="validate", coverage=130)
    for key, value in (("schema", "kvzap-live-producer-same-stream-1"), ("status", "FAIL"),
                       ("action", "first_jit"), ("contract", {**contract, "capacity_budget": 257})):
        bad = copy.deepcopy(proof)
        bad[key] = value
        with pytest.raises(ValueError):
            comparison.check_proof(bad, contract, action="validate", coverage=4)
    bad = copy.deepcopy(proof)
    bad["results"][0]["checks"].pop()
    with pytest.raises(ValueError):
        comparison.check_proof(bad, contract, action="validate", coverage=4)


def test_fused_supply_cannot_reuse_staged_proof():
    contract, staged = proof_example()
    fused_contract = {**contract, "input_supply": "current_qkv_fused_with_borrowed_predecessor_drop_v1"}
    with pytest.raises(ValueError):
        comparison.check_proof(staged, fused_contract, action="validate", coverage=4)
    fused = copy.deepcopy(staged)
    fused["contract"] = fused_contract
    comparison.check_proof(fused, fused_contract, action="validate", coverage=4)
    with pytest.raises(ValueError):
        comparison.check_proof(fused, contract, action="validate", coverage=4)


def test_four_path_proof_requires_every_path_and_rejects_two_path_control():
    contract, proof = proof_example(comparison.COMPARE_PATHS)
    comparison.check_proof(proof, contract, action="validate", coverage=4)
    _, pair = proof_example()
    with pytest.raises(ValueError):
        comparison.check_proof(pair, contract, action="validate", coverage=4)
    for path in comparison.COMPARE_PATHS:
        for missing in ("checks", "initial_checks", "terminal"):
            bad = copy.deepcopy(proof)
            result = bad["results"][0]
            if missing == "terminal":
                del result[missing][path]
            else:
                result[missing] = [row for row in result[missing] if row["path"] != path]
            with pytest.raises(ValueError):
                comparison.check_proof(bad, contract, action="validate", coverage=4)


def test_proof_rejects_incomplete_pair_or_unverified_numerics_even_when_marked_pass():
    contract, proof = proof_example()
    for damage in ("duplicate_check", "nonfinite", "excess_error", "open_reader", "future_table"):
        bad = copy.deepcopy(proof)
        result = bad["results"][0]
        if damage == "duplicate_check":
            result["checks"][0] = copy.deepcopy(result["checks"][1])
        elif damage == "nonfinite":
            result["checks"][0]["finite"] = False
        elif damage == "excess_error":
            result["checks"][0]["max_abs_error"] = 0.3
        elif damage == "open_reader":
            result["terminal"]["full"]["phase"] = "await_post"
        else:
            result["terminal"]["sparse"]["accounting"]["decision_tape_bytes"] = 32
        with pytest.raises(ValueError):
            comparison.check_proof(bad, contract, action="validate", coverage=4)


def test_sums_do_not_bill_native_producer_to_full_or_add_overlapping_details():
    rows = [
        {"round": 0, "layer": 17, "path": "full", "stage": "step", "synchronized_wall_us": 10, "cuda_interval_us": 6,
         "details": [{"host_us": 999}]},
        {"round": 0, "layer": 17, "path": "full", "stage": "step", "synchronized_wall_us": 12, "cuda_interval_us": 7},
        {"round": 0, "layer": 17, "path": "sparse", "stage": "step", "synchronized_wall_us": 8, "cuda_interval_us": 4},
        {"round": 0, "layer": 17, "path": "native_producer", "stage": "producer", "synchronized_wall_us": 5, "cuda_interval_us": 2},
        {"round": 1, "layer": 17, "path": "full", "stage": "step", "synchronized_wall_us": 11, "cuda_interval_us": 7},
    ]
    sums = comparison.summarize_rows(rows)
    assert sums["round0/layer17/full"]["step"] == {"windows": 2, "synchronized_wall_us": 22.0, "cuda_interval_us": 13.0}
    assert sums["round0/layer17/sparse"]["step"]["synchronized_wall_us"] == 8
    assert sums["round0/layer17/native_producer"]["producer"]["synchronized_wall_us"] == 5
    assert sums["round1/layer17/full"]["step"]["synchronized_wall_us"] == 11


def test_fixed_proof_requires_current_production_and_control_evidence():
    contract, proof = proof_example()
    contract["input_supply"] = "fixed_current_producer_single_graph_v1"
    proof["contract"] = copy.deepcopy(contract)
    with pytest.raises(ValueError, match="exact current production"):
        comparison.check_proof(proof, contract, action="validate", coverage=4)
    proof["producer_control_checked"] = True
    proof["producer_outlets"] = [{"layer": layer, "qkv_exact_checks": 4, "drop_exact_checks": 5,
                                  "current_call": 4, "post_call": 4} for layer in contract["layers"]]
    comparison.check_proof(proof, contract, action="validate", coverage=4)
    proof["producer_outlets"][0]["drop_exact_checks"] = 4
    with pytest.raises(ValueError, match="exact current production"):
        comparison.check_proof(proof, contract, action="validate", coverage=4)


def test_prepared_frontend_proof_requires_score_and_window_evidence():
    contract, proof = proof_example()
    contract["selection_frontend"] = "prepared_same_stream_w128_v1"
    proof["contract"] = copy.deepcopy(contract)
    with pytest.raises(ValueError, match="original-score"):
        comparison.check_proof(proof, contract, action="validate", coverage=4)
    proof["selection_frontends"] = [dict(layer=layer,post_call=4,cursor=4,validation_oracle=True,
        score_exact_checks=5,window_exact_checks=5,score_window_bytes=2048,mature_score_bytes=16,
        future_score_table_bytes=0) for layer in contract["layers"]]
    comparison.check_proof(proof, contract, action="validate", coverage=4)
    proof["selection_frontends"][0]["window_exact_checks"] = 4
    with pytest.raises(ValueError, match="original-score"):
        comparison.check_proof(proof, contract, action="validate", coverage=4)


def test_producer_cost_windows_are_disjoint_and_cache_wrapper_is_restored():
    producer = comparison.load_research("sparse_kv_producer")
    class Recorder:
        active = None
        def __init__(self):
            self.spans = []
        def ready(self, *args):
            assert self.active is None
        def begin(self, layer, call, path, stage):
            assert self.active is None
            self.active = stage
            self.spans.append((layer, call, path, stage))
        def end(self):
            assert self.active is not None
            self.active = None
    class DynamicCache:
        def update(self, value):
            return value
    cache, recorder = DynamicCache(), Recorder()
    a = producer.Qwen3ProducerAdapter.__new__(producer.Qwen3ProducerAdapter)
    a.module = SimpleNamespace(layer_idx=17)
    a.pair = SimpleNamespace(call=0, recorder=recorder)
    a.slots, a.output_window = None, False
    def original(**kwargs):
        value = kwargs["past_key_values"].update(kwargs["hidden_states"])
        return a.native_attention(lambda: value)
    a.original = original
    hidden = torch.zeros(1, 1, 4096)
    assert a.forward(hidden, None, None, cache, None) is hidden
    assert "update" not in cache.__dict__ and recorder.active is None
    assert [span[-1] for span in recorder.spans] == ["qkv", "cache_update", "attention", "output_projection"]
    assert recorder.spans[0][2] == "qkv_producer"
    assert all(row[2] == "native_shadow" for row in recorder.spans[1:])


def test_single_memory_run_uses_complete_pair_proof_without_mutating_declared_paths():
    contract, proof = proof_example()
    memory = dict(contract, paths=["sparse"])
    assert comparison.measurement_proof_contract(memory, "memory") == contract
    assert memory["paths"] == ["sparse"]
    comparison.check_proof(proof, comparison.measurement_proof_contract(memory, "memory"),
                           action="validate", coverage=4)
    for n in range(4):
        assert comparison.arm_order(n, 17, n, ("sparse",)) == ("sparse",)
        assert comparison.arm_order(n, 0, n, ("full",)) == ("full",)


def test_frontend_activity_uses_launch_correlation_and_keeps_missing_work():
    def event(cat, name, ts, dur, args=None, pid=1, tid=2):
        return dict(ph="X", cat=cat, name=name, ts=ts, dur=dur, args=args or {}, pid=pid, tid=tid)
    events = [event("user_annotation", "kvzap_frontend/mlp", 10, 20),
              event("cuda_runtime", "cudaLaunchKernel", 15, 1, {"correlation": 7}),
              # GPU execution is later than the CPU MLP range.
              event("kernel", "gemm", 100, 4, {"correlation": 7}, 0, 9),
              event("user_annotation", "kvzap_frontend/maturity", 40, 10),
              event("cpu_op", "aten::lt", 42, 2, {"External id": 8}),
              event("kernel", "compare", 110, 2, {"External id": 8}, 0, 9),
              event("kernel", "unlinked", 120, 3, {}, 0, 9)]
    activity = comparison.frontend_trace_activity(events)
    assert activity["mlp"]["kernel:gemm"] == {"count": 1, "duration_us": 4}
    assert activity["maturity"]["kernel:compare"]["duration_us"] == 2
    assert activity["unattributed"]["kernel:unlinked"]["duration_us"] == 3


def test_final_commit_host_timer_preserves_order_and_does_not_add_gpu_wait(monkeypatch):
    p = comparison.LivePair.__new__(comparison.LivePair)
    p.layer, p.call, p.initial_tokens, p.round_index = 0, 1, 192, 0
    p.paths, p.kinds = comparison.PATHS, {x: x for x in comparison.PATHS}
    p.recorder, p.validate, p.frontend_attribution, p.commit_rows = None, False, True, []
    order = []
    p.contexts = {x: SimpleNamespace(publish_post=lambda *a, path=x, **kw: order.append(path)) for x in p.paths}
    p._service = lambda path, stage, function: function()
    p.producer = SimpleNamespace(commit_post=lambda call: order.append(("commit", call)))
    ticks = iter([1000, 7000])
    monkeypatch.setattr(comparison.time, "perf_counter_ns", lambda: next(ticks))
    monkeypatch.setattr(torch.cuda, "synchronize", lambda *a: pytest.fail("commit timer must not synchronize"))
    p.post(dict(cache_len=193, prefilling=False, q_len=1, matured_start=64,
                matured_drop_mask=object(), score_buffer_length=128))
    assert order == [*comparison.arm_order(0, 0, 1), ("commit", 1)]
    assert len(p.commit_rows) == 1 and p.commit_rows[0]["host_call_us"] == 6


@requires_cuda
def test_frontend_profiler_observes_mlp_without_changing_output_and_removes_hooks(tmp_path):
    torch.manual_seed(42)
    module = torch.nn.Sequential(torch.nn.Linear(16, 32), torch.nn.GELU(), torch.nn.Linear(32, 8)).cuda().eval()
    hidden = torch.randn(1, 1, 16, device="cuda")
    with torch.inference_mode():
        expected = module(hidden)
        owner = torch.cuda.current_stream()
        p = SimpleNamespace(call=1, profile_calls={1}, round_index=0, layer=0)
        diag = comparison.FrontendAttribution(p, module, owner, tmp_path)
        try:
            diag.begin()
            for stage in ("setup", "predictor", "maturity", "native_mask_maintenance", "native_ratio"):
                diag.stage(stage, "begin")
                if stage == "predictor":
                    result = module.to(hidden.device).eval()(hidden).transpose(1, 2)
                elif stage == "maturity":
                    drop = result < 0
                elif stage == "native_mask_maintenance":
                    torch.where(drop)
                diag.stage(stage, "end")
            diag.end()
        finally:
            diag.close()
    assert torch.equal(result, expected.transpose(1, 2))
    row, = diag.rows
    assert row["mlp_calls"] == 1 and row["mlp_kernel_active_us"] > 0
    assert {"predictor_prepare", "mlp", "predictor_finalize", "maturity"} <= row["host_ranges_us"].keys()
    assert row["device_activity"].get("maturity")
    assert not module._forward_pre_hooks and not module._forward_hooks


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("projection_failure", [False, True])
def test_sparse_graph_output_reaches_real_output_projection_without_native_attention(monkeypatch, cached, projection_failure):
    producer = comparison.load_research("sparse_kv_producer")
    adapter = producer.Qwen3ProducerAdapter.__new__(producer.Qwen3ProducerAdapter)
    hidden = torch.arange(4096, dtype=torch.float32).reshape(1, 1, 4096) / 4096
    q = hidden.view(1, 1, 32, 128).transpose(1, 2)
    k = hidden[..., :1024].view(1, 1, 8, 128).transpose(1, 2)
    graph_output = torch.arange(4096, dtype=torch.float32).reshape(1, 32, 1, 128).flip(-1) / 8192
    seen = []
    projection = torch.nn.Linear(4096, 8, bias=False)
    handle = projection.register_forward_pre_hook(lambda module, args: seen.append(args[0].clone()))
    module = SimpleNamespace(layer_idx=17, head_dim=128, masked_key_indices=None, scaling=128 ** -0.5,
        config=SimpleNamespace(_attn_implementation="sdpa"), sliding_window=None,
        q_proj=lambda x: x, k_proj=lambda x: x[..., :1024], v_proj=lambda x: x[..., :1024],
        q_norm=lambda x: x, k_norm=lambda x: x, o_proj=projection)
    class DynamicCache:
        def update(self, keys, values, *args):
            return keys, values
    cache = DynamicCache()
    adapter.module, adapter.validate, adapter.sparse_takeover = module, True, True
    adapter.pair = SimpleNamespace(call=0, recorder=None,
        contexts={"sparse": SimpleNamespace(graph_output=graph_output, phase="await_post")})
    adapter.slots = SimpleNamespace(qkv=(q, k, k), begin_current=lambda call: None,
                                   publish_current=lambda call: None, owner_check=lambda: None)
    adapter.output_window, adapter.takeover_output = False, None
    adapter.cache_output_views = cached
    adapter.backend_takeover = "sparse"
    adapter.bound_context = adapter.bound_output = None
    adapter.output_view = adapter.projection_view = None
    adapter.view_binding_host_us = 0.0
    context = adapter.pair.contexts["sparse"]
    context.graph, context.producer = None, adapter.slots
    adapter.qkv_exact_checks = adapter.sparse_attention_calls = adapter.native_prefill_calls = 0
    adapter.native_decode_calls = adapter.projection_input_exact_checks = 0
    def attention(*args, **kwargs):
        if cached and context.graph is None:
            context.graph = object()
            context.output_view_binding()
        return adapter.sparse_attention(graph_output)
    adapter.globals = {"rotate_half": None, "apply_rotary_pos_emb": lambda q, k, *pos: (q, k),
        "ALL_ATTENTION_FUNCTIONS": {"sdpa": attention}}
    monkeypatch.setattr(producer, "project_fixed", lambda *args: (q, k, k))
    if projection_failure:
        def fail_projection(*args):
            raise RuntimeError("projection failed")
        failure_handle = projection.register_forward_pre_hook(fail_projection)
        with torch.inference_mode(), pytest.raises(RuntimeError, match="projection failed"):
            adapter.forward(hidden, (None, None), None, cache, torch.tensor([192]))
        assert "update" not in cache.__dict__ and adapter.takeover_output is graph_output
        adapter.had_forward, adapter.original_attr = True, lambda: None
        adapter.slots.close = lambda: None
        adapter.close()
        if cached:
            assert adapter.projection_view is adapter.bound_output is adapter.takeover_output is None
        failure_handle.remove()
        handle.remove()
        return
    with torch.inference_mode():
        output, weights = adapter.forward(hidden, (None, None), None, cache, torch.tensor([192]))
        expected = graph_output.transpose(1, 2).reshape(1, 1, 4096)
        assert len(seen) == 1 and torch.equal(seen[0], expected)
        assert torch.equal(output, torch.nn.functional.linear(expected, projection.weight))
        assert not torch.equal(output, torch.nn.functional.linear(hidden, projection.weight))
    handle.remove()
    assert weights is None and adapter.takeover_output is None and "update" not in cache.__dict__
    assert adapter.sparse_attention_calls == adapter.projection_input_exact_checks == adapter.qkv_exact_checks == 1
    assert adapter.native_decode_calls == adapter.native_prefill_calls == 0
    with pytest.raises(AssertionError, match="native fake-key"):
        adapter.native_attention(lambda: pytest.fail("native Decode must not run"))


def test_takeover_proof_requires_output_routing_and_does_not_certify_shadow():
    contract, proof = proof_example()
    contract.update(input_supply="fixed_current_producer_single_graph_v1",
                    selection_frontend="prepared_same_stream_w128_v1", attention_driver="selected_sparse_decode_v1")
    proof["contract"] = copy.deepcopy(contract)
    proof["takeover"] = {"shadow_control_checked": True,
        "generation_checks": [{"call": i, "logits_finite": True} for i in range(5)]}
    proof["producer_outlets"] = [dict(layer=17, qkv_exact_checks=4, drop_exact_checks=5,
        current_call=4, post_call=4, sparse_attention_calls=4, native_prefill_calls=1,
        native_decode_calls=0, projection_input_exact_checks=4)]
    proof["selection_frontends"] = [dict(layer=17,post_call=4,cursor=4,validation_oracle=True,
        score_exact_checks=5,window_exact_checks=5,score_window_bytes=2048,mature_score_bytes=16,
        future_score_table_bytes=0)]
    proof["results"][0]["takeover_validation"] = dict(native_backing_exact_checks=4,mask_disabled_posts=5)
    comparison.check_proof(proof, contract, action="validate", coverage=4)
    for key, value in (("sparse_attention_calls", 0), ("native_decode_calls", 4),
                       ("projection_input_exact_checks", 0)):
        bad = copy.deepcopy(proof)
        bad["producer_outlets"][0][key] = value
        with pytest.raises(ValueError, match="output routing"):
            comparison.check_proof(bad, contract, action="validate", coverage=4)
    shadow = dict(contract)
    del shadow["attention_driver"]
    with pytest.raises(ValueError):
        comparison.check_proof(proof, shadow, action="validate", coverage=4)


def test_takeover_free_trajectory_difference_is_explicit_not_a_same_hidden_claim():
    old = {"token_ids": [[[1, 2, 3]]], "results": [{"layer": 17, "posts": [{"call": 0}, {"call": 1}]}]}
    result = comparison.compare_takeover_trajectory(old, [[[1, 4, 3]]],
        [{"layer": 17, "posts": [{"call": 0}, {"call": 1, "drop_count": 3}]}])
    assert result["token_ids_equal"] is False and result["first_different_token_1based"] == 2
    assert result["posts"] == [{"layer": 17, "different_posts": 1, "first_different_post": 1}]


def cached_view_adapter(raw):
    producer = comparison.load_research('sparse_kv_producer')
    a = producer.Qwen3ProducerAdapter.__new__(producer.Qwen3ProducerAdapter)
    c = SimpleNamespace(graph_output=raw, phase='await_post', graph=object())
    a.cache_output_views, a.backend_takeover, a.sparse_takeover = True, 'full', False
    a.bound_context, a.bound_output = c, None
    a.output_view = a.projection_view = a.takeover_output = None
    a.view_binding_host_us, a.call = 0., 1
    a.pair = SimpleNamespace(contexts={'full': c})
    a.slots = SimpleNamespace(qkv=(raw,), owner_check=lambda: None, close=lambda: None)
    a.module = SimpleNamespace(masked_key_indices=None, forward=lambda: None)
    a.had_forward, a.original_attr = True, a.module.forward
    return a


def test_cached_views_live_alias_and_dynamic_guards():
    raw = torch.zeros(1, 32, 1, 128)
    a = cached_view_adapter(raw)
    a.bind_output_views()
    view = a.projection_view
    for value in (1., 7., -3.):
        raw.fill_(value)  # CPU alias proof, NOT a CUDA replay claim.
        out, _ = a.backend_attention(raw)
        assert out is a.output_view
        assert view.untyped_storage().data_ptr() == raw.untyped_storage().data_ptr()
        assert torch.equal(view, raw.transpose(1, 2).reshape(1, 1, 4096))
        with pytest.raises(AssertionError):
            a.backend_attention(raw)  # Outstanding borrow is still rejected.
        a.takeover_output = None
    a.bound_context.phase = 'ready'
    with pytest.raises(AssertionError):
        a.backend_attention(raw)
    a.bound_context.phase = 'await_post'
    a.module.masked_key_indices = ([],)
    with pytest.raises(AssertionError):
        a.backend_attention(raw)
    a.module.masked_key_indices = None
    with pytest.raises(AssertionError):
        a.backend_attention(raw.clone())
    def wrong_owner():
        raise ValueError('wrong owner')
    a.slots.owner_check = wrong_owner
    with pytest.raises(ValueError, match='wrong owner'):
        a.backend_attention(raw)
    c = a.bound_context
    a.close()
    assert c.output_view_binding is None
    assert a.bound_output is a.projection_view is a.takeover_output is None


def test_cached_views_refuse_copy_and_drain_before_release():
    raw = torch.empty(1, 32, 1, 256)[..., ::2]
    a = cached_view_adapter(raw)
    with pytest.raises(ValueError, match='without copying'):
        a.bind_output_views()
    assert a.bound_output is None
    a = cached_view_adapter(torch.zeros(1, 32, 1, 128))
    a.bind_output_views()
    def failed_drain():
        raise RuntimeError('drain failed')
    a.slots.close = failed_drain
    with pytest.raises(RuntimeError, match='drain failed'):
        a.close()
    assert a.bound_output is not None  # Do not release while readers may be live.


@requires_cuda
def test_cached_views_follow_real_cuda_graph_replays():
    device = torch.device('cuda')
    with torch.inference_mode():
        source = torch.zeros(1, 32, 1, 128, device=device)
        raw = torch.empty_like(source)
        warm = torch.cuda.Stream()
        warm.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(warm):
            raw.copy_(source)
        warm.synchronize()
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph, stream=warm):
            raw.copy_(source)
        a = cached_view_adapter(raw)
        a.bind_output_views()
        for value in (1., 7., -3.):
            source.fill_(value)
            graph.replay()
            assert torch.equal(a.projection_view, torch.full_like(a.projection_view, value))


@pytest.mark.parametrize('binding_failure', [False, True])
def test_output_view_binding_runs_before_first_replay_only(binding_failure):
    live = comparison.load_research('sparse_kv_live')
    c = live._FixedProducerConsumer()
    events = []
    c._owner_check = lambda: None
    c.producer = SimpleNamespace(current_call=1, post_call=0)
    c.phase, c.call, c.capacity, c.published_call, c.post_version = 'ready', 0, 2, 0, 1
    c.graph, c.graph_output, c.full = None, torch.zeros(1, 32, 1, 128), True
    c.state = SimpleNamespace(tokens=192)
    def build():
        events.append('build')
        c.graph = SimpleNamespace(replay=lambda: events.append('replay'))
    def bind():
        events.append('bind')
        if binding_failure:
            raise RuntimeError('binding failed')
    c._build_graph, c.output_view_binding = build, bind
    if binding_failure:
        with pytest.raises(RuntimeError, match='binding failed'):
            c.execute_fixed(1)
        assert events == ['build', 'bind'] and c.call == 0 and c.state.tokens == 192
    else:
        c.execute_fixed(1)
        c.phase, c.published_call = 'ready', 1
        c.producer.current_call, c.producer.post_call = 2, 1
        c.execute_fixed(2)
        assert events == ['build', 'bind', 'replay', 'replay']
        assert c.call == 2 and c.state.tokens == 194 and c.phase == 'await_post'
