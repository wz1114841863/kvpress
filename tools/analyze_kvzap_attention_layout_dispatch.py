"""Small, separate Phase B dispatch observations; never ordinary timing data.

As in run_kvzap_persistent_baseline, only kernel/gpu_memcpy/gpu_memset are
device leaf activities. Graph API spans and GPU annotations are not kernels.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import warnings


def kernel_role(name):
    name = name.lower()
    if "flash_fwd_splitkv_combine" in name:
        return "attention_combine"
    if "flash_fwd_splitkv_kernel" in name:
        return "attention_split_main"
    if "flash_fwd_kernel" in name:
        return "attention_standard_main"
    if "catarray" in name or ("cat" in name and "kernel" in name):
        return "packing_cat"
    return "other"


def launch_dimensions(args, field):
    value = args.get(field)
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    if not all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in value):
        return None
    return list(value)


def analyze_trace(trace, operation, replays):
    if operation not in {"A1", "A2", "A3", "A4", "A2_pack", "A2_pack_attention"} or replays < 1:
        raise ValueError("unknown operation or nonpositive replay count")
    events = trace.get("traceEvents")
    if not isinstance(events, list):
        raise ValueError("missing Chrome trace events")
    activities = []
    annotations = 0
    graph_apis = 0
    for event in events:
        if event.get("ph") != "X":
            continue
        category = event.get("cat")
        if category == "gpu_user_annotation":
            annotations += 1
        if category == "cuda_runtime" and "cudaGraphLaunch" in event.get("name", ""):
            graph_apis += 1
        if category not in {"kernel", "gpu_memcpy", "gpu_memset"}:
            continue
        start, duration = float(event["ts"]), float(event["dur"])
        if not math.isfinite(start) or not math.isfinite(duration) or duration < 0:
            raise ValueError("invalid device activity interval")
        args = event.get("args", {})
        grid = launch_dimensions(args, "grid")
        block = launch_dimensions(args, "block")
        name = str(event.get("name", ""))
        activities.append(dict(category=category, name=name, start_us=start, duration_us=duration,
            role=kernel_role(name) if category == "kernel" else category,
            grid=grid, block=block, ctas=math.prod(grid) if grid else None,
            stream=args.get("stream"), device=args.get("device"), correlation=args.get("correlation")))
    roles = {role: [row for row in activities if row["role"] == role] for role in
             ("attention_combine", "attention_split_main", "attention_standard_main", "packing_cat", "other")}
    main = roles["attention_split_main"] + roles["attention_standard_main"]
    combine = roles["attention_combine"]
    needs_attention = operation != "A2_pack"
    # Expected replay activity is a coverage check, not proof that CUPTI lost no records.
    main_coverage = len(main) == replays if needs_attention else len(main) == 0
    # A split main can legitimately omit combine for a single split, but this
    # trace alone cannot distinguish that from missing combine activities.
    combine_coverage = (len(combine) == replays if roles["attention_split_main"]
                        else len(combine) == 0)
    known_work = bool(activities) and main_coverage and combine_coverage
    if operation in {"A2_pack", "A2_pack_attention"}:
        known_work = known_work and len(roles["packing_cat"]) >= 2 * replays
    observed = {
        role: dict(activities=len(rows), duration_sum_us=sum(row["duration_us"] for row in rows),
                   observed_us_per_replay=sum(row["duration_us"] for row in rows) / replays)
        for role, rows in roles.items()
    }
    return dict(status="OBSERVED" if known_work else "UNKNOWN_COVERAGE", operation=operation,
        requested_replays=replays, graph_launch_api_count=graph_apis,
        excluded_gpu_annotations=annotations, activities=activities, observed_roles=observed,
        attention_main_plus_combine_us_per_replay=(sum(row["duration_us"] for row in main + combine) / replays
                                                   if needs_attention and known_work else None),
        combine_observation="observed" if combine else "not_observed",
        main_count_matches_replays=main_coverage,
        cta_status="OBSERVED" if main and all(row["ctas"] is not None for row in main) else "UNKNOWN",
        activity_loss_status="Unknown: no definitive dropped-record counter is available here",
        scope="Separate warm Graph diagnostic. Activity sums are resource work under profiler perturbation; "
              "not ordinary O time, CUDA Event duration, or end-to-end critical-path time. "
              "Missing activities and unrecognized names remain unknown.")


def collect_dispatch(*, layer, operations, graphs, output_dir):
    """Observe three replays per operation after primary timing, before O confirmation."""
    import torch

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=False)
    report = dict(schema="kvzap-attention-layout-dispatch-1", layer=layer, status="RUNNING",
        used_for_primary_timing=False, replays_per_operation=3, operations={})

    def save():
        (output_dir / "summary.json").write_text(json.dumps(report, indent=2) + "\n")

    save()
    try:
        supported = torch.profiler.supported_activities()
        if torch.profiler.ProfilerActivity.CUDA not in supported:
            report.update(status="UNKNOWN_UNAVAILABLE", reason="CUDA profiler activity is unsupported")
            save()
            return report
        if set(operations) != set(graphs):
            raise ValueError("dispatch operations differ from captured Graphs")
        for name in operations:
            graph = graphs[name]["graph"]
            for _ in range(3):
                graph.replay()
            torch.cuda.synchronize()
            path = output_dir / f"{name}.json"
            with warnings.catch_warnings(record=True) as messages:
                warnings.simplefilter("always")
                with torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU,
                        torch.profiler.ProfilerActivity.CUDA], record_shapes=False,
                        profile_memory=False, with_stack=False) as profiler:
                    with torch.profiler.record_function(f"phase_b_dispatch_layer_{layer}_{name}"):
                        for _ in range(3):
                            graph.replay()
                    torch.cuda.synchronize()
                profiler.export_chrome_trace(str(path))
            result = analyze_trace(json.loads(path.read_text()), name, 3)
            result["trace_file"] = path.name
            result["warnings"] = [str(message.message) for message in messages]
            if any("overflow" in text.lower() or "dropped" in text.lower() for text in result["warnings"]):
                result["status"] = "UNKNOWN_ACTIVITY_LOSS_WARNING"
                result["attention_main_plus_combine_us_per_replay"] = None
            report["operations"][name] = result
            save()
        report["status"] = "OBSERVED" if all(row["status"] == "OBSERVED" for row in report["operations"].values()) else "PARTIAL_UNKNOWN"
    except BaseException as error:
        report.update(status="ERROR", error=repr(error))
        save()
        raise
    save()
    return report
