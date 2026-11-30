"""CPU checks for long-Decode checkpoints and sample-paired interval statistics."""

import copy

import pytest

from tools import run_kvzap_graph_comparison as comparison


def test_short_checkpoints_are_preserved_and_long_run_reaches_declared_end():
    assert comparison.comparison_prefixes(4) == [4]
    assert comparison.comparison_prefixes(257) == [4, 128, 130, 257]
    assert comparison.comparison_prefixes(4096) == [4, 128, 130, 257, 512, 1024, 2048, 4096]


def paired_samples():
    groups = []
    # These deliberately make median(end)-median(start) differ from the
    # median of within-sample differences, both for setup and later intervals.
    for trial, (initial, first, second) in enumerate(zip((10, 110, 210), (100, 1, 2), (6, 30, 12))):
        samples = []
        for path in comparison.PATHS:
            factor = 1 if path == "sparse_slot_graph" else 2

            def point(call, value):
                return {"decode_calls": call, "synchronized_wall_us": value * factor,
                        "cuda_interval_us": value * factor * 3}

            samples.append({"path": path, "initialization": point(0, initial),
                            "prefixes": [point(4, initial + first), point(257, initial + first + second)]})
        # Pair by group/path, never by incidental sample order.
        groups.append({"trial_index": trial, "samples": samples[trial:] + samples[:trial]})
    return groups


def test_intervals_difference_each_sample_and_use_interval_step_count():
    groups = paired_samples()
    saved = copy.deepcopy(groups)
    result = comparison.interval_results(groups, [4, 257])
    first, second = result["timing"]["sparse_slot_graph"]
    assert (first["start_decode_call"], first["end_decode_call"], first["interval_decode_calls"]) == (0, 4, 4)
    assert first["synchronized_wall_us"]["trials"] == [100, 1, 2]
    assert first["synchronized_wall_us"]["median"] == 2
    assert first["average_wall_us_per_decode"]["median"] == 0.5
    assert (second["start_decode_call"], second["end_decode_call"], second["interval_decode_calls"]) == (4, 257, 253)
    assert second["synchronized_wall_us"]["trials"] == [6, 30, 12]
    assert second["synchronized_wall_us"]["median"] == 12
    assert second["average_wall_us_per_decode"]["median"] == pytest.approx(12 / 253)
    assert second["average_cuda_interval_us_per_decode"]["median"] == pytest.approx(36 / 253)
    assert groups == saved
    steady = comparison.steady_results(groups, [4, 257])["timing"]["sparse_slot_graph"]
    assert steady[0]["synchronized_wall_us"]["trials"] == [100, 1, 2]
    assert steady[1]["synchronized_wall_us"]["trials"] == [106, 31, 14]


def test_interval_pairs_keep_trial_identity_and_per_step_units():
    rows = comparison.interval_results(paired_samples(), [4, 257])["paired_comparisons"][
        "sparse_slot_graph_vs_full_slot_graph"]
    first, second = rows
    assert first["synchronized_wall_us"]["difference_us"]["trials"] == [-100, -1, -2]
    assert second["synchronized_wall_us"]["difference_us"]["trials"] == [-6, -30, -12]
    assert second["synchronized_wall_us"]["difference_us_per_decode"]["median"] == pytest.approx(-12 / 253)
    for row in rows:
        for metric in ("synchronized_wall_us", "cuda_interval_us"):
            assert row[metric]["ratio"]["trials"] == [0.5] * 3
            assert row[metric]["faster_pairs"] == 3


def test_long_terminal_interval_covers_only_last_2048_decode_calls():
    prefixes = comparison.comparison_prefixes(4096)
    groups = [{"trial_index": 0, "samples": [
        {"path": path, "initialization": {"synchronized_wall_us": 1000, "cuda_interval_us": 900},
         "prefixes": [{"decode_calls": n, "synchronized_wall_us": 1000 + 2 * n,
                       "cuda_interval_us": 900 + 3 * n} for n in prefixes]}
        for path in comparison.PATHS]}]
    last = comparison.interval_results(groups, prefixes)["timing"]["sparse_slot_graph"][-1]
    assert (last["start_decode_call"], last["end_decode_call"], last["interval_decode_calls"]) == (2048, 4096, 2048)
    assert last["synchronized_wall_us"]["median"] == 4096
    assert last["average_wall_us_per_decode"]["median"] == 2
    assert last["average_cuda_interval_us_per_decode"]["median"] == 3
