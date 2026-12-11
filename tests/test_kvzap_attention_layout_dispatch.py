import pytest

from tools.analyze_kvzap_attention_layout_dispatch import analyze_trace, kernel_role, launch_dimensions


def activity(name, start=0, duration=2, category="kernel", **args):
    return dict(ph="X", cat=category, name=name, ts=start, dur=duration, args=args)


def test_counts_main_and_combine_without_double_counting_graph_annotations():
    events = []
    for replay in range(3):
        events.extend([
            activity("cudaGraphLaunch", category="cuda_runtime", duration=90),
            activity("Graph Replay", category="gpu_user_annotation", duration=80),
            activity("void flash_fwd_splitkv_kernel<...>", start=replay * 10, grid=[1, 6, 8], block=[128, 1, 1]),
            activity("void flash_fwd_splitkv_combine_kernel<...>", start=replay * 10 + 2, duration=1),
        ])
    report = analyze_trace({"traceEvents": events}, "A3", 3)
    assert report["status"] == "OBSERVED"
    assert len(report["activities"]) == 6 and report["excluded_gpu_annotations"] == 3
    assert report["graph_launch_api_count"] == 3
    assert report["attention_main_plus_combine_us_per_replay"] == 3
    assert report["activities"][0]["ctas"] == 48
    assert report["observed_roles"]["attention_combine"]["activities"] == 3


def test_graph_api_alone_does_not_prove_gpu_activity_or_no_combine():
    report = analyze_trace({"traceEvents": [activity("cudaGraphLaunch", category="cuda_runtime")]}, "A4", 3)
    assert report["status"] == "UNKNOWN_COVERAGE"
    assert report["attention_main_plus_combine_us_per_replay"] is None
    assert report["combine_observation"] == "not_observed"


def test_partial_combine_and_missing_launch_dimensions_remain_unknown():
    events = [activity("flash_fwd_splitkv_kernel") for _ in range(3)]
    events.append(activity("flash_fwd_splitkv_combine_kernel"))
    report = analyze_trace({"traceEvents": events}, "A2", 3)
    assert report["status"] == "UNKNOWN_COVERAGE" and report["cta_status"] == "UNKNOWN"
    assert report["attention_main_plus_combine_us_per_replay"] is None


def test_standard_attention_without_combine_can_be_observed():
    report = analyze_trace({"traceEvents": [activity("flash_fwd_kernel") for _ in range(3)]}, "A1", 3)
    assert report["status"] == "OBSERVED"
    assert report["combine_observation"] == "not_observed"


def test_split_main_without_any_combine_does_not_become_combined_time():
    report = analyze_trace({"traceEvents": [activity("flash_fwd_splitkv_kernel") for _ in range(3)]}, "A3", 3)
    assert report["status"] == "UNKNOWN_COVERAGE"
    assert report["attention_main_plus_combine_us_per_replay"] is None
    assert report["observed_roles"]["attention_split_main"]["activities"] == 3


def test_one_cat_per_replay_does_not_prove_both_k_and_v_copies():
    report = analyze_trace({"traceEvents": [activity("CatArrayBatchedCopy") for _ in range(3)]}, "A2_pack", 3)
    assert report["status"] == "UNKNOWN_COVERAGE"


def test_pack_chain_keeps_packing_and_attention_work_separate():
    events = []
    for _ in range(3):
        events.extend([activity("CatArrayBatchedCopy_kernel", duration=4),
                       activity("CatArrayBatchedCopy_kernel", duration=4),
                       activity("flash_fwd_kernel", duration=2)])
    report = analyze_trace({"traceEvents": events}, "A2_pack_attention", 3)
    assert report["attention_main_plus_combine_us_per_replay"] == 2
    assert report["observed_roles"]["packing_cat"]["observed_us_per_replay"] == 8
    packing = analyze_trace({"traceEvents": events[:2] * 3}, "A2_pack", 3)
    assert packing["status"] == "OBSERVED" and packing["attention_main_plus_combine_us_per_replay"] is None


@pytest.mark.parametrize("dims", [None, [], [1, 2], [1, 2, 0], [True, 2, 3], [1.5, 2, 3], "1,2,3"])
def test_invalid_dimensions_are_not_invented(dims):
    assert launch_dimensions({"grid": dims}, "grid") is None


def test_bad_trace_intervals_and_unknown_operation_fail():
    with pytest.raises(ValueError):
        analyze_trace({"traceEvents": [activity("flash_fwd_kernel", duration=-1)]}, "A1", 1)
    with pytest.raises(ValueError):
        analyze_trace({"traceEvents": []}, "surprise", 1)
    assert kernel_role("flash_fwd_splitkv_combine_kernel") == "attention_combine"
