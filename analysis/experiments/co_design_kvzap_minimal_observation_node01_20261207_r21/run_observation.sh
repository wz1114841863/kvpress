#!/usr/bin/env bash
# Minimal O/M/T mechanism observation. All functional/resource gates precede measured requests.
set -Eeuo pipefail
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_PROGRESS_BARS=1
PROJECT=/home/myserver/san/zsy/zsy_2/kvpress
TASK_ROOT="$PROJECT/analysis/experiments/phase2/20261207_minimal_observation_node01_r21"
BASE_ROOT="$PROJECT/analysis/experiments/phase2/20261202_post_aux_node01_r1"
R7_ROOT="$PROJECT/analysis/experiments/phase2/20261203_deferred_causal_node01_r7"
FROZEN_SHORT="$R7_ROOT/short/fixed_validate/summary.json"
FROZEN_LONG="$R7_ROOT/long/fixed_validate/summary.json"
MODEL=/home/myserver/san/zsy/zsy_2/Cache/HF_Cache/hub/models--Qwen--Qwen3-8B/snapshots/b968826d9c46dd6066d109eabc6255188de91218
PREDICTOR="$PROJECT/analysis/experiments/phase2/20261116_native_r1/code/predictor"
REQUEST="$PROJECT/analysis/experiments/phase2/20261116_gather_long_r2/selected_request.jsonl"
PYTHON="$PROJECT/.venv/bin/python"
SYSTEM_PYTHON=/usr/bin/python3
GPU_UUID=GPU-6f7880e3-9b75-81cb-3abb-98e950db4989
export CUDA_VISIBLE_DEVICES="$GPU_UUID" PYTHONPATH="$TASK_ROOT/code"
cd "$TASK_ROOT/code"
mkdir "$TASK_ROOT/run"
exec > >(tee "$TASK_ROOT/run/launch.log") 2>&1
monitor_pid=''
date --iso-8601=seconds > "$TASK_ROOT/run/started_at"
finish_run() {
    run_status=$?
    trap - EXIT
    monitor_status=0
    if [[ -n "$monitor_pid" ]]; then
        kill "$monitor_pid" 2>/dev/null || true
        wait "$monitor_pid" || monitor_status=$?
        if ! "$SYSTEM_PYTHON" -B - "$TASK_ROOT" "$monitor_status" <<'PY_MONITOR_STOP'
import json,sys
from pathlib import Path
status=json.loads((Path(sys.argv[1])/'run/resource_monitor_status.json').read_text())
assert int(sys.argv[2]) == 0 and status['status'] == 'STOPPED', status
PY_MONITOR_STOP
        then
            run_status=2
        fi
    fi
    printf '%s\n' "$run_status" > "$TASK_ROOT/run/exit_code"
    date --iso-8601=seconds > "$TASK_ROOT/run/finished_at"
    printf '%s\tEND\t%s\n' "$(date --iso-8601=seconds)" "$run_status" | tee -a "$TASK_ROOT/run/stages.tsv"
    exit "$run_status"
}
trap finish_run EXIT
guard_idle() {
    "$SYSTEM_PYTHON" -B - "$GPU_UUID" <<'PY'
import csv,io,subprocess,sys,time
uuid=sys.argv[1]
def bounded_query(command):
    for attempt in range(2):
        try:
            return subprocess.check_output(command,text=True,timeout=30)
        except (subprocess.TimeoutExpired,subprocess.CalledProcessError) as error:
            print('IDLE_QUERY_FAILURE',attempt+1,repr(error),flush=True)
            if attempt == 1:
                raise
            time.sleep(1)
rows=csv.reader(io.StringIO(bounded_query(['nvidia-smi','-i',uuid,'--query-compute-apps=gpu_uuid,pid,used_gpu_memory','--format=csv,noheader,nounits'])))
active=[r for r in rows if r and r[0].strip()==uuid]
name,free=bounded_query(['nvidia-smi','-i',uuid,'--query-gpu=name,memory.free','--format=csv,noheader,nounits']).strip().rsplit(',',1)
if active or int(free)<35000 or name.strip()!='NVIDIA A100-PCIE-40GB':
    raise RuntimeError(f'Selected GPU unavailable: {name}, free={free}, processes={active}')
print('GPU_IDLE',uuid,free.strip(),flush=True)
PY
}
perf_now() {
    "$SYSTEM_PYTHON" -B -c 'import time; print(time.perf_counter_ns())'
}
resource_gate() {
    "$SYSTEM_PYTHON" -B "$TASK_ROOT/resource_monitor.py" --root "$TASK_ROOT" --gpu "$GPU_UUID" \
        --gate --wait-seconds 150 "$@" > "$TASK_ROOT/run/resource_gate_observation.json"
    kill -0 "$monitor_pid"
    "$SYSTEM_PYTHON" -B - "$TASK_ROOT" <<'PY_GATE'
import json,sys,time
from pathlib import Path
root=Path(sys.argv[1])
observation=json.loads((root/'run/resource_gate_observation.json').read_text())
assert observation['status']=='NO_SAMPLED_CONFLICT'
assert not (root/'run/resource_conflict').exists()
result=dict(observation, status='PASS',
    scope='Two-second selected-GPU samples; bounded observer recovery and explicit gaps. '
          'All child intervals reject gaps. Host jitter and unsampled interference remain unknown.')
result['gate_recorded_perf_ns']=time.perf_counter_ns()
(root/'run/resource_gate.json').write_text(json.dumps(result,indent=2)+'\n')
with (root/'run/resource_gate_history.jsonl').open('a') as stream:
    stream.write(json.dumps(result)+'\n')
print(json.dumps(result),flush=True)
PY_GATE
}
run_child() {
    local stage_name="$1"
    shift
    resource_gate --after-perf-ns "$(perf_now)"
    guard_idle >> "$TASK_ROOT/run/idle_preflight.log"
    printf '%s\n' "$stage_name" > "$TASK_ROOT/run/current_stage"
    printf '%s\t%s_BEGIN\n' "$(date --iso-8601=seconds)" "$stage_name" | tee -a "$TASK_ROOT/run/stages.tsv"
    local stage_start_perf_ns
    stage_start_perf_ns=$(perf_now)
    "$@" <&0 > "$TASK_ROOT/run/$stage_name.log" 2>&1 &
    local child_pid=$!
    "$SYSTEM_PYTHON" -B "$TASK_ROOT/resource_monitor.py" --root "$TASK_ROOT" --gpu "$GPU_UUID" --register "$child_pid" --stage "$stage_name"
    local child_status=0
    wait "$child_pid" || child_status=$?
    local stage_end_perf_ns
    stage_end_perf_ns=$(perf_now)
    "$SYSTEM_PYTHON" -B - "$TASK_ROOT" "$stage_name" "$child_pid" "$stage_start_perf_ns" "$stage_end_perf_ns" "$child_status" <<'PY_CHILD_EXIT'
import json,sys
from pathlib import Path
row=dict(stage=sys.argv[2],pid=int(sys.argv[3]),start_perf_ns=int(sys.argv[4]),
         end_perf_ns=int(sys.argv[5]),exit_code=int(sys.argv[6]))
with (Path(sys.argv[1])/'run/child_exits.jsonl').open('a') as stream:
    stream.write(json.dumps(row)+'\n')
PY_CHILD_EXIT
    resource_gate --after-perf-ns "$stage_end_perf_ns" --since-perf-ns "$stage_start_perf_ns"
    "$SYSTEM_PYTHON" -B - "$TASK_ROOT" "$stage_name" "$stage_start_perf_ns" "$stage_end_perf_ns" <<'PY_STAGE_GATE'
import json,sys
from pathlib import Path
root=Path(sys.argv[1])
record=dict(stage=sys.argv[2], start_perf_ns=int(sys.argv[3]), end_perf_ns=int(sys.argv[4]),
            strict_gap_check=True,
            observation=json.loads((root/'run/resource_gate_observation.json').read_text()))
with (root/'run/resource_stage_gates.jsonl').open('a') as stream:
    stream.write(json.dumps(record)+'\n')
PY_STAGE_GATE
    if (( child_status != 0 )); then
        printf '%s\t%s_FAIL\t%s\n' "$(date --iso-8601=seconds)" "$stage_name" "$child_status" | tee -a "$TASK_ROOT/run/stages.tsv"
        return "$child_status"
    fi
    printf '%s\t%s_PASS\n' "$(date --iso-8601=seconds)" "$stage_name" | tee -a "$TASK_ROOT/run/stages.tsv"
}
run_stage() {
    local stage_name="$1" variant="$2" action="$3" steps="$4"
    local path=sparse dispatch=fixed score=post
    [[ "$variant" != full ]] || { path=full; dispatch=generic; }
    [[ "$variant" != post_aux_* ]] || score="$variant"
    [[ "$variant" != fixed_graph ]] || score=post_graph
    shift 4
    export TRITON_CACHE_DIR="$TASK_ROOT/triton_$variant"
    run_child "$stage_name" "$PYTHON" -B -u tools/run_kvzap_single_path.py "$action" "${common[@]}" \
        --path "$path" --selection-dispatch "$dispatch" --score-execution "$score" --steps "$steps" \
        "$@" --output "$TASK_ROOT/$stage_name"
}
guard_idle > "$TASK_ROOT/run/idle_preflight.log"
timeout 35 nvidia-smi -i "$GPU_UUID" -q > "$TASK_ROOT/run/server_gpu_before.txt"
free -h > "$TASK_ROOT/run/host_memory_before.txt"
df -h "$TASK_ROOT" > "$TASK_ROOT/run/disk_before.txt"
"$SYSTEM_PYTHON" -B "$TASK_ROOT/resource_monitor.py" --root "$TASK_ROOT" --gpu "$GPU_UUID" --register "$BASHPID" --stage pipeline
"$SYSTEM_PYTHON" -B "$TASK_ROOT/resource_monitor.py" --root "$TASK_ROOT" --gpu "$GPU_UUID" > "$TASK_ROOT/run/resource_monitor.log" 2>&1 &
monitor_pid=$!
resource_gate --after-perf-ns "$(perf_now)"
run_child monitor_unit "$SYSTEM_PYTHON" -B "$TASK_ROOT/test_resource_monitor.py"
run_child preflight "$PYTHON" -B -u - "$MODEL" "$PREDICTOR" "$REQUEST" "$BASE_ROOT" "$TASK_ROOT" "$GPU_UUID" <<'PY'
import json,sys,os
from pathlib import Path
import torch,triton,transformers,flash_attn
from tools.run_kvzap_single_path import check_gate
from tools.run_kvzap_software_loop import capture_prefix,select_capture_request
model,predictor,request,base,task=map(Path,sys.argv[1:6])
uuid=sys.argv[6]
versions=dict(torch=str(torch.__version__),triton=triton.__version__,transformers=transformers.__version__,flash_attn=flash_attn.__version__)
assert versions==dict(torch='2.10.0+cu128',triton='3.6.0',transformers='5.0.0',flash_attn='2.8.3.post1'),versions
assert torch.cuda.is_available() and torch.cuda.device_count()==1
props=torch.cuda.get_device_properties(0)
assert str(props.uuid).removeprefix('GPU-')==uuid.removeprefix('GPU-')
tokenizer=transformers.AutoTokenizer.from_pretrained(model,local_files_only=True)
record=select_capture_request(request,'cached_book__row000000')
ids,total=capture_prefix(tokenizer,record,4096)
for variant in ('full','fixed','post_aux_deferred'):
    proof=json.loads((base/f'{variant}_validate/summary.json').read_text())
    check_gate(proof,proof['contract'],257)
    assert ids[0].tolist()==proof['contract']['prefill_token_ids']
    assert proof['contract']['capacity']==257 and proof['contract']['layers']==[0,17,35]
result=dict(status='PREFLIGHT_PASS',versions=versions,gpu_uuid=uuid,gpu_name=props.name,
    model=str(model),predictor=str(predictor),request=str(request),source_total_tokens=total,
    same_frozen_prefill_ids=True,force_cudagraph_gc=torch.compiler.config.force_cudagraph_gc,
    inherited_environment={k:os.environ.get(k) for k in ('CUBLAS_WORKSPACE_CONFIG','NVIDIA_TF32_OVERRIDE',
        'PYTORCH_CUDA_ALLOC_CONF','PYTORCH_ALLOC_CONF','OMP_NUM_THREADS','MKL_NUM_THREADS')},
    execution_policy='Resident model, request warmups, fresh request state/Graph. All setup/first Graph/finish retained; model load/warmups/reset separately recorded.')
(task/'run/preflight.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2),flush=True)
PY
common=(--model "$MODEL" --predictor "$PREDICTOR" --input-jsonl "$REQUEST"
        --request-id cached_book__row000000 --layers 0 17 35 --threshold -4 --seed 42 --capacity 257
        --context-tokens 4096 --selected-cache backend --device cuda:0)
run_child capture_mode_probe "$PYTHON" -B "$TASK_ROOT/capture_mode_probe.py" "$TASK_ROOT"
export TRITON_CACHE_DIR="$TASK_ROOT/unit_triton"
run_child unit_checks "$PYTHON" -B -m pytest -q -p no:cacheprovider \
    --junitxml "$TASK_ROOT/run/unit_checks.xml" tests/test_kvzap_single_path.py tests/test_kvzap_post_aux.py tests/test_kvzap_launch_observation.py tests/test_kvzap_request_trace.py tests/test_kvzap_request_trace_analysis.py
run_child unit_gate "$SYSTEM_PYTHON" -B - "$TASK_ROOT/run/unit_checks.xml" <<'PY'
import sys,xml.etree.ElementTree as ET
cases=list(ET.parse(sys.argv[1]).getroot().iter('testcase'))
assert cases and not any(list(c) for c in cases),'GPU unit tests must pass without skip or error'
print('ALL_UNIT_CASES_PASSED',len(cases))
PY
# Graph-node/Event capture capability is checked before long model validation.
run_child trace_capability nsys profile --trace=cuda,nvtx --sample=none --cpuctxsw=none \
    --cuda-graph-trace=node --capture-range=cudaProfilerApi --capture-range-end=stop \
    --cuda-memory-usage=false --force-overwrite=false -o "$TASK_ROOT/capability" \
    "$PYTHON" -B "$TASK_ROOT/capability.py" "$TASK_ROOT"
run_child capability_export nsys export --type=sqlite --output="$TASK_ROOT/capability.sqlite" "$TASK_ROOT/capability.nsys-rep"
run_child capability_gate "$PYTHON" -B "$TASK_ROOT/review.py" capability "$TASK_ROOT"
# Original short and long exact/without-oracle gates, including repeated fixed.
export TRITON_CACHE_DIR="$TASK_ROOT/smoke_triton"
run_child smoke_fixed_validate "$PYTHON" -B -u tools/run_kvzap_single_path.py validate "${common[@]}" \
    --path sparse --selection-dispatch fixed --context-tokens 192 --steps 130 \
    --proof "$FROZEN_SHORT" --output "$TASK_ROOT/smoke/fixed_validate"
for variant in fixed_graph post_aux_deferred post_aux_after_ffn post_aux_graph post_aux_after_ffn_graph; do
    score="$variant"
    [[ "$variant" != fixed_graph ]] || score=post_graph
    for action in validate check; do
        extra=()
        [[ "$action" != check ]] || extra=(--proof "$TASK_ROOT/smoke/${variant}_validate/summary.json")
        run_child "smoke_${variant}_$action" "$PYTHON" -B -u tools/run_kvzap_single_path.py "$action" "${common[@]}" \
            --path sparse --selection-dispatch fixed --score-execution "$score" --context-tokens 192 --steps 130 \
            --selection-reference "$FROZEN_SHORT" "${extra[@]}" --output "$TASK_ROOT/smoke/${variant}_$action"
    done
    run_child "smoke_fixed_after_$variant" "$PYTHON" -B -u tools/run_kvzap_single_path.py validate "${common[@]}" \
        --path sparse --selection-dispatch fixed --context-tokens 192 --steps 130 \
        --proof "$FROZEN_SHORT" --output "$TASK_ROOT/controls/smoke_fixed_after_$variant"
done
variants=(full fixed fixed_graph post_aux_deferred post_aux_after_ffn post_aux_graph post_aux_after_ffn_graph)
for variant in "${variants[@]}"; do
    run_stage "${variant}_first_jit" "$variant" first_jit 1
    extra=()
    if [[ "$variant" == full ]]; then extra=(--proof "$BASE_ROOT/full_validate/summary.json"); fi
    if [[ "$variant" == fixed ]]; then extra=(--proof "$FROZEN_LONG"); fi
    if [[ "$variant" != full && "$variant" != fixed ]]; then extra=(--selection-reference "$FROZEN_LONG"); fi
    run_stage "${variant}_validate" "$variant" validate 257 "${extra[@]}"
    extra=()
    if [[ "$variant" != full && "$variant" != fixed ]]; then extra=(--selection-reference "$FROZEN_LONG"); fi
    run_stage "${variant}_check" "$variant" check 257 "${extra[@]}" --proof "$TASK_ROOT/${variant}_validate/summary.json"
    if [[ "$variant" != full && "$variant" != fixed ]]; then
        run_stage "fixed_after_$variant" fixed validate 257 --proof "$FROZEN_LONG"
    fi
done
run_child reset_check "$PYTHON" -B -u tools/run_kvzap_launch_observation.py --reset-check \
    --task-root "$TASK_ROOT" --label reset_check "${common[@]}"
run_child validation_gate "$PYTHON" -B "$TASK_ROOT/review.py" validation "$TASK_ROOT"
mkdir "$TASK_ROOT/nsys_reports"
run_child full_anchor_0 "$PYTHON" -B -u tools/run_kvzap_launch_observation.py \
    --task-root "$TASK_ROOT" --label full_anchor_0 --variant full --modes none "${common[@]}"
for group in 0 1; do
    order=(fixed fixed_graph post_aux_deferred post_aux_after_ffn post_aux_graph post_aux_after_ffn_graph)
    kinds=(controls trace)
    modes=(none nvtx)
    if (( group == 1 )); then
        order=(post_aux_after_ffn_graph post_aux_graph post_aux_after_ffn post_aux_deferred fixed_graph fixed)
        kinds=(trace controls)
        modes=(nvtx none)
    fi
    for variant in "${order[@]}"; do
        for kind in "${kinds[@]}"; do
            label="g${group}_${variant}_${kind}"
            if [[ "$kind" == controls ]]; then
                run_child "$label" "$PYTHON" -B -u tools/run_kvzap_launch_observation.py \
                    --task-root "$TASK_ROOT" --label "$label" --variant "$variant" --modes "${modes[@]}" "${common[@]}"
            else
                run_child "$label" nsys profile --trace=cuda,nvtx --sample=none --cpuctxsw=none \
                    --cuda-graph-trace=node --capture-range=cudaProfilerApi --capture-range-end=stop \
                    --cuda-memory-usage=false --force-overwrite=false -o "$TASK_ROOT/nsys_reports/$label" \
                    "$PYTHON" -B -u tools/run_kvzap_launch_observation.py \
                    --task-root "$TASK_ROOT" --label "$label" --variant "$variant" --modes nsys "${common[@]}"
                run_child "${label}_export" nsys export --type=sqlite \
                    --output="$TASK_ROOT/$label/01_measured_${variant}_nsys/launch_trace.sqlite" \
                    "$TASK_ROOT/nsys_reports/$label.nsys-rep"
                run_child "${label}_review" "$PYTHON" -B "$TASK_ROOT/review.py" trace "$TASK_ROOT" "$label"
            fi
        done
    done
done
run_child full_anchor_1 "$PYTHON" -B -u tools/run_kvzap_launch_observation.py \
    --task-root "$TASK_ROOT" --label full_anchor_1 --variant full --modes none "${common[@]}"
run_child observation_review "$PYTHON" -B "$TASK_ROOT/review.py" observation "$TASK_ROOT"
printf 'Minimal observations completed; review final monitor shutdown and artifacts. No follow-up performance or completion probe is scheduled.\n'
