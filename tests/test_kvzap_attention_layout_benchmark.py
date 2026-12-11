"""CPU checks for Phase B measurement/packing contracts, not CUDA evidence."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

from tools import run_kvzap_attention_layout_benchmark as bench
from tests.test_kvzap_attention_layout_validation import sample, current_manifest


def test_balanced_orders_are_deterministic_and_position_balanced():
    orders = bench.balanced_orders(917)
    assert orders == bench.balanced_orders(917)
    assert len(orders) == 6
    assert all(set(row) == set(bench.OPERATIONS) for row in orders)
    for position in range(6):
        assert {row[position] for row in orders} == set(bench.OPERATIONS)
    assert bench.balanced_orders(918) != orders


def cpu_operations(sample, monkeypatch):
    source, state = sample
    identity = bench.phase_a.validate_layer(source, state, full_capacity=9)
    layouts = bench.phase_a.construct_layouts(source, identity, "cpu")
    observed = []
    def consumer(name, layout, max_length):
        def call():
            observed.append(name)
            assert torch.isfinite(layout["v"].reshape(-1, 128)[:3]).all()
            return layout["v"].reshape(-1, 128)[0].clone()
        return call
    monkeypatch.setattr(bench.phase_a, "make_consumer", consumer)
    return identity, layouts, bench.make_operations(layouts, identity), observed


def test_preallocated_pack_preserves_storage_and_physical_order(sample, monkeypatch):
    identity, layouts, operations, observed = cpu_operations(sample, monkeypatch)
    addresses = {kind: layouts["A2"][kind].data_ptr() for kind in ("k", "v")}
    for kind in ("k", "v"):
        layouts["A2"][kind].fill_(float("nan"))
    operations["A2_pack"]()
    bench.verify_packed(layouts, identity)
    assert not observed
    assert all(layouts["A2"][kind].data_ptr() == addresses[kind] for kind in ("k", "v"))
    # The fixture's live physical positions are [5, 1, 3], not chronological order.
    assert torch.equal(layouts["A2"]["v"][:3], layouts["A4"]["v"][:3])
    layouts["A4"]["v"][0].add_(128)
    operations["A2_pack"]()
    bench.verify_packed(layouts, identity)
    assert torch.equal(layouts["A2"]["v"][0], layouts["A4"]["v"][0])


def test_joint_chain_packs_changed_source_before_consumption(sample, monkeypatch):
    identity, layouts, operations, observed = cpu_operations(sample, monkeypatch)
    layouts["A4"]["v"][0].add_(128)
    layouts["A2"]["k"].fill_(float("nan"))
    layouts["A2"]["v"].fill_(float("nan"))
    result = operations["A2_pack_attention"]()
    assert observed == ["A2"]
    assert torch.equal(result, layouts["A4"]["v"][0, 0])
    bench.verify_packed(layouts, identity)


def test_pack_identity_gate_rejects_stale_destination(sample, monkeypatch):
    identity, layouts, _, _ = cpu_operations(sample, monkeypatch)
    layouts["A4"]["v"][0].add_(128)
    with pytest.raises(AssertionError, match="Packing differs"):
        bench.verify_packed(layouts, identity)


class FakeEvent:
    def __init__(self, name, log):
        self.name, self.log = name, log
    def record(self):
        self.log.append(self.name)
    def elapsed_time(self, other):
        self.log.append(f"elapsed_{self.name}_{other.name}")
        return .25


@pytest.mark.parametrize("condition", bench.CONDITIONS)
def test_ordinary_wall_has_no_event_calls_and_only_batch_sync(monkeypatch, condition):
    log = []
    monkeypatch.setattr(bench.torch.cuda, "synchronize", lambda: log.append("sync"))
    monkeypatch.setattr(bench.torch.cuda, "Event", lambda **kwargs: pytest.fail("ordinary O created an Event"))
    class ForbiddenBank:
        def __len__(self): pytest.fail("ordinary O touched Event bank")
        def __getitem__(self, key): pytest.fail("ordinary O touched Event bank")
    graph = SimpleNamespace(replay=lambda: log.append("graph"))
    result = bench.measure_batch(graph, mode="O", condition=condition, iterations=3,
                                 sweep=lambda: log.append("sweep"), event_bank=ForbiddenBank())
    assert log[:6] == ["graph"] * 5 + ["sync"]
    expected = (["sweep", "graph"] * 3 if condition == "cache_sweep" else ["graph"] * 3) + ["sync"]
    assert log[6:] == expected
    assert not result["timing_events"] and result["sweep_in_wall"] == (condition == "cache_sweep")
    assert result["per_call_wall_us"] == result["wall_us"] / 3 and "cuda_span_us" not in result


@pytest.mark.parametrize("condition", bench.CONDITIONS)
def test_event_conditioning_is_outside_span_and_not_serial_cpu_sync(monkeypatch, condition):
    log = []
    monkeypatch.setattr(bench.torch.cuda, "synchronize", lambda: log.append("sync"))
    bank = [(FakeEvent(f"begin{i}", log), FakeEvent(f"end{i}", log)) for i in range(3)]
    graph = SimpleNamespace(replay=lambda: log.append("graph"))
    result = bench.measure_batch(graph, mode="E", condition=condition, iterations=3,
                                 sweep=lambda: log.append("sweep"), event_bank=bank)
    assert log[:6] == ["graph"] * 5 + ["sync"]
    if condition == "cache_sweep":
        expected = [value for i in range(3) for value in ("sweep", f"begin{i}", "graph", f"end{i}")] + ["sync"]
        assert log[6:19] == expected
        assert result["event_intervals_us"] == [250.] * 3
    else:
        assert log[6:12] == ["begin0", "graph", "graph", "graph", "end0", "sync"]
        assert "sweep" not in log and result["event_intervals_us"] == [250.]
    assert log.count("sync") == 2
    assert result["timing_events"] and not result["sweep_in_event_span"] and "wall_us" not in result
    assert result["per_call_cuda_span_us"] == result["cuda_span_us"] / 3


def test_event_bank_initializes_all_events_before_measurement(monkeypatch):
    log = []
    count = iter(range(4))
    monkeypatch.setattr(bench.torch.cuda, "Event", lambda **kwargs: FakeEvent(str(next(count)), log))
    monkeypatch.setattr(bench.torch.cuda, "synchronize", lambda: log.append("sync"))
    events = bench.make_event_bank(2)
    assert len(events) == 2 and log == ["0", "1", "2", "3", "sync"]


def synthetic_samples():
    rows = []
    for section, modes in (("primary", ("O", "E")), ("confirmation", ("O",))):
        for condition in bench.CONDITIONS:
            for mode in modes:
                for block in range(6):
                    for index, operation in enumerate(bench.OPERATIONS):
                        value = float(20 + index + block)
                        field = "per_call_wall_us" if mode == "O" else "per_call_cuda_span_us"
                        rows.append(dict(section=section, condition=condition, mode=mode, block=block,
                                         operation=operation, iterations=128, **{field: value}))
    return rows


def test_summary_pairs_blocks_without_treating_replays_as_independent():
    rows = synthetic_samples()
    result = bench.summarize_samples(rows)
    assert len(rows) == 216 and len(result["cells"]) == 36 and len(result["paired"]) == 42
    comparison = next(row for row in result["paired"] if row["section"] == "primary" and
                      row["condition"] == "warm" and row["mode"] == "O" and row["candidate"] == "A2_pack_attention")
    assert comparison["candidate_minus_reference_us"] == [3.] * 6
    assert comparison["blocks"] == 6 and comparison["candidate_faster_blocks"] == 0
    assert "not independent processes" in result["scope"]
    assert "n_independent_process_blocks" not in json.dumps(result)


@pytest.mark.parametrize("corruption", ["missing", "duplicate", "nan"])
def test_summary_rejects_incomplete_duplicate_or_nonfinite_samples(corruption):
    rows = synthetic_samples()
    if corruption == "missing": rows.pop()
    elif corruption == "duplicate": rows[-1] = copy.deepcopy(rows[-7])
    else: rows[-1]["per_call_wall_us"] = float("nan")
    with pytest.raises(AssertionError):
        bench.summarize_samples(rows)


def proof_fixture(tmp_path):
    directory = tmp_path / "proof"
    directory.mkdir()
    capture = tmp_path / "source"
    report = dict(schema="kvzap-attention-layout-phase-a-1", status="PASS", phase_a_pass=True,
        source_capture=str(capture), device=dict(name="NVIDIA A100-PCIE-40GB", uuid="target"),
        completed_variants=12, output_checks=72, layers={})
    for layer in bench.phase_a.LAYERS:
        layer_dir = directory / f"layer_{layer}"
        layer_dir.mkdir()
        (layer_dir / "source_inputs.pt").write_bytes(b"source")
        variants = {}
        for name in bench.phase_a.VARIANTS:
            path = layer_dir / name
            path.mkdir()
            outputs = []
            for index in range(6):
                artifact = f"result_{index}.pt"
                (path / artifact).write_bytes(b"output")
                outputs.append(dict(numerical_pass=True, finite=True, artifact=artifact))
            variants[name] = dict(status="PASS", input_readonly=True, graph_reads_latest=True,
                                  padding_isolation=True, outputs=outputs)
        report["layers"][str(layer)] = dict(status="PASS", variants=variants)
    (directory / "summary.json").write_text(json.dumps(report))
    return directory, capture, report


def test_proof_requires_selected_same_device_source_and_actual_artifacts(tmp_path):
    directory, capture, report = proof_fixture(tmp_path)
    assert bench.validate_proof(directory, capture, "GPU-target")["status"] == "PASS"
    with pytest.raises(AssertionError, match="same GPU"):
        bench.validate_proof(directory, capture, "another")
    with pytest.raises(AssertionError, match="another source"):
        bench.validate_proof(directory, tmp_path / "different", "target")
    (directory / "layer_17/A4/result_2.pt").unlink()
    with pytest.raises(AssertionError, match="evidence incomplete"):
        bench.validate_proof(directory, capture, "target")


def test_current_proof_requires_all_108_snapshots_and_referenced_source(tmp_path):
    directory, capture, report = proof_fixture(tmp_path)
    capture.mkdir()
    manifest = current_manifest()
    (capture / "summary.json").write_text(json.dumps(manifest))
    template = report["layers"]["0"]
    report.update(source_kind="current_36_layer", completed_variants=432, output_checks=2592, layers={})
    for entry in manifest["snapshots"]:
        key = entry["snapshot_id"]
        folder = directory / key
        folder.mkdir()
        source = capture / entry["source_inputs"]
        source.parent.mkdir(parents=True)
        source.write_bytes(b"source")
        (folder / "source_reference.json").write_text(json.dumps(dict(source_inputs=str(source))))
        report["layers"][key] = copy.deepcopy(template)
        for name, variant in template["variants"].items():
            (folder / name).mkdir()
            for output in variant["outputs"]:
                (folder / name / output["artifact"]).write_bytes(b"output")
    (directory / "summary.json").write_text(json.dumps(report))
    assert bench.validate_proof(directory, capture, "target")["status"] == "PASS"
    report["layers"].pop("u257_layer_35")
    (directory / "summary.json").write_text(json.dumps(report))
    with pytest.raises(AssertionError, match="incomplete"):
        bench.validate_proof(directory, capture, "target")
    report["layers"]["u257_layer_35"] = copy.deepcopy(template)
    (directory / "summary.json").write_text(json.dumps(report))
    reference = directory / "u130_layer_17/source_reference.json"
    reference.write_text(json.dumps(dict(source_inputs=str(capture / "snapshots/u001_layer_17/source_inputs.pt"))))
    with pytest.raises(AssertionError, match="source reference differs"):
        bench.validate_proof(directory, capture, "target")


def test_failed_phase_a_and_existing_output_never_enter_measurement(tmp_path, monkeypatch):
    directory, capture, report = proof_fixture(tmp_path)
    report["phase_a_pass"] = False
    (directory / "summary.json").write_text(json.dumps(report))
    args = SimpleNamespace(output=tmp_path / "out", capture=capture, phase_a_proof=directory,
                           device="cuda:0", expected_gpu_uuid="target")
    monkeypatch.setattr(bench.phase_a, "load_capture", lambda path: pytest.fail("invalid proof entered source loading"))
    with pytest.raises(AssertionError, match="did not pass"):
        bench.run(args)
    result = json.loads((args.output / "summary.json").read_text())
    assert result["status"] == "ERROR" and not result["phase_b_pass"]
    assert result["layers"] == {} and (args.output / "error.txt").is_file()
    with pytest.raises(FileExistsError):
        bench.run(args)


def test_failed_numerical_output_is_recorded_before_stop(tmp_path, monkeypatch):
    stats = dict(numerical_pass=False, finite=True, artifact="before_A1.pt")
    monkeypatch.setattr(bench.phase_a, "check_output", lambda *args, **kwargs: (dict(stats), {}))
    graphs = {"A1": dict(graph=SimpleNamespace(replay=lambda: None), output=torch.zeros(1))}
    layouts = {"A1": dict(q=torch.zeros(1))}
    checks, saves = [], []
    with pytest.raises(AssertionError, match="numerical gate"):
        bench.check_outputs("before", graphs, layouts, {"selected": torch.ones(1, 1, dtype=torch.bool)},
                            torch.zeros(1), torch.zeros(1), tmp_path, checks, lambda: saves.append(len(checks)))
    assert saves == [1] and len(checks) == 1 and checks[0]["artifact"] == "checks/before_A1.pt"


def test_post_measurement_check_does_not_overwrite_timed_output(tmp_path, monkeypatch):
    stats = dict(numerical_pass=True, finite=True, artifact="after_A1.pt")
    observed = []
    def check(query, keys, values, selected, output, directory, label):
        observed.append(output.clone())
        return dict(stats, artifact=label + ".pt"), {}
    monkeypatch.setattr(bench.phase_a, "check_output", check)
    graphs = {name: dict(graph=SimpleNamespace(replay=lambda: pytest.fail("post check replayed")),
                       output=torch.tensor([index]))
              for index, name in enumerate(bench.ATTENTION_OPERATIONS)}
    checks = []
    bench.check_outputs("after_primary", graphs, {"A1": {"q": torch.zeros(1)}},
                        {"selected": torch.ones(1, 1, dtype=torch.bool)}, torch.zeros(1), torch.zeros(1),
                        tmp_path, checks, lambda: None)
    assert [int(x) for x in observed] == list(range(5))
    assert all(x["output_origin"] == "last_measured_graph_replay" for x in checks)
