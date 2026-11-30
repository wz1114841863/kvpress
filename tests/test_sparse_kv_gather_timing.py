"""CPU-only checks of timing order and records; no CUDA work is executed."""

import importlib.util
from pathlib import Path


_spec = importlib.util.spec_from_file_location(
    "gather_baseline_timing", Path(__file__).parents[1] / "tools/run_kvzap_gather_baseline.py"
)
baseline = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(baseline)


def test_paired_trials_alternate_and_initialize_events_before_timing(monkeypatch):
    events, calls, synchronizations = [], [], []

    class Event:
        def __init__(self, enable_timing):
            assert enable_timing
            self.records = 0
            events.append(self)

        def record(self):
            self.records += 1

        def synchronize(self):
            assert self.records >= 2

        def elapsed_time(self, end):
            assert self.records == end.records == 2
            return 0.1

    monkeypatch.setattr(baseline.torch.cuda, "Event", Event)
    monkeypatch.setattr(baseline.torch.cuda, "synchronize", lambda: synchronizations.append(True))

    def candidate(name):
        def call():
            if events:  # Warm-up precedes creation of the timed events.
                assert all(event.records >= 1 for event in events)
            calls.append(name)
        return call

    summaries, groups = baseline.measure_group(
        {"boolean": candidate("boolean"), "index": candidate("index")},
        warmup=2, iterations=2, trials=3,
    )
    assert calls[:4] == ["boolean", "index", "index", "boolean"]
    assert calls[4:] == ["boolean", "boolean", "index", "index",
                         "index", "index", "boolean", "boolean",
                         "boolean", "boolean", "index", "index"]
    assert len(events) == 12 and len(synchronizations) == 2
    assert [group["order"] for group in groups] == [["boolean", "index"], ["index", "boolean"], ["boolean", "index"]]
    for trial, group in enumerate(groups):
        assert group["trial_index"] == trial
        assert group["utc_start_ns"] <= group["utc_end_ns"]
        assert [sample["path"] for sample in group["samples"]] == group["order"]
        for sample in group["samples"]:
            assert sample["iterations"] == 2
            assert sample["utc_start_ns"] <= sample["utc_end_ns"]
            assert sample["cuda_interval_us_per_call"] == 50
            assert sample["synchronized_wall_us_per_call"] == sample["wall_elapsed_ns"] / 2000
    for summary in summaries.values():
        assert summary["cuda_interval_us_per_call"] == {"median": 50, "min": 50, "max": 50, "trials": [50, 50, 50]}
        assert len(summary["synchronized_wall_us_per_call"]["trials"]) == 3


def test_single_candidate_preserves_group_and_summary_interface(monkeypatch):
    class Event:
        def __init__(self, enable_timing):
            pass

        def record(self):
            pass

        def synchronize(self):
            pass

        def elapsed_time(self, end):
            return 0.02

    monkeypatch.setattr(baseline.torch.cuda, "Event", Event)
    monkeypatch.setattr(baseline.torch.cuda, "synchronize", lambda: None)
    stats = baseline.measure(lambda: None, warmup=1, iterations=2, trials=2)
    assert stats["cuda_interval_us_per_call"]["trials"] == [10, 10]
    assert [group["order"] for group in stats["trial_groups"]] == [["control"], ["control"]]
