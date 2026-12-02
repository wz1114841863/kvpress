#!/usr/bin/env bash
# Independent cold-process Full/fixed-post O/Trace observation; not resident timing.
set -Eeuo pipefail
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_PROGRESS_BARS=1
PROJECT=/home/myserver/san/zsy/zsy_2/kvpress
TASK_ROOT="$PROJECT/analysis/experiments/phase2/20261201_request_trace_node01_r2"
BASE_ROOT="$PROJECT/analysis/experiments/phase2/20261130_fixed_selection_perf_node01_r1"
MODEL=/home/myserver/san/zsy/zsy_2/Cache/HF_Cache/hub/models--Qwen--Qwen3-8B/snapshots/b968826d9c46dd6066d109eabc6255188de91218
PREDICTOR="$PROJECT/analysis/experiments/phase2/20261116_native_r1/code/predictor"
REQUEST="$PROJECT/analysis/experiments/phase2/20261116_gather_long_r2/selected_request.jsonl"
PYTHON="$PROJECT/.venv/bin/python"
SYSTEM_PYTHON=/usr/bin/python3
GPU_UUID=GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552
export CUDA_VISIBLE_DEVICES="$GPU_UUID" PYTHONPATH="$TASK_ROOT/code"
cd "$TASK_ROOT/code"
mkdir "$TASK_ROOT/run"
exec > >(tee "$TASK_ROOT/run/launch.log") 2>&1
monitor_pid=''
finish_run() {
    run_status=$?
    trap - EXIT
    if [[ -n "$monitor_pid" ]]; then
        kill "$monitor_pid" 2>/dev/null || true
        wait "$monitor_pid" 2>/dev/null || true
    fi
    printf '%s\n' "$run_status" > "$TASK_ROOT/run/exit_code"
    printf '%s\tEND\t%s\n' "$(date --iso-8601=seconds)" "$run_status" | tee -a "$TASK_ROOT/run/stages.tsv"
    nvidia-smi -i "$GPU_UUID" -q > "$TASK_ROOT/run/gpu_after.txt" || true
    tmux wait-for -S kvzap-request-trace-node01-1201-done || true
    exit "$run_status"
}
trap finish_run EXIT
guard_idle() {
    "$SYSTEM_PYTHON" -B - "$GPU_UUID" <<'PY'
import csv,io,subprocess,sys
uuid=sys.argv[1]
rows=csv.reader(io.StringIO(subprocess.check_output(['nvidia-smi','--query-compute-apps=gpu_uuid,pid,used_gpu_memory','--format=csv,noheader,nounits'],text=True)))
active=[row for row in rows if row and row[0].strip()==uuid]
name,free=subprocess.check_output(['nvidia-smi','-i',uuid,'--query-gpu=name,memory.free','--format=csv,noheader,nounits'],text=True).strip().rsplit(',',1)
if active or int(free)<35000 or name.strip()!='NVIDIA A100-PCIE-40GB':
    raise RuntimeError(f'Selected GPU unavailable: {name}, free={free}, processes={active}')
print('GPU_IDLE',uuid,free.strip(),flush=True)
PY
}
resource_gate() {
    kill -0 "$monitor_pid"
    "$SYSTEM_PYTHON" -B "$TASK_ROOT/resource_monitor.py" --root "$TASK_ROOT" --gpu "$GPU_UUID" --gate
}
run_child() {
    local stage_name="$1"
    shift
    resource_gate
    guard_idle >> "$TASK_ROOT/run/idle_preflight.log"
    printf '%s\n' "$stage_name" > "$TASK_ROOT/run/current_stage"
    printf '%s\t%s_BEGIN\n' "$(date --iso-8601=seconds)" "$stage_name" | tee -a "$TASK_ROOT/run/stages.tsv"
    "$@" <&0 > "$TASK_ROOT/run/$stage_name.log" 2>&1 &
    local child_pid=$!
    "$SYSTEM_PYTHON" -B "$TASK_ROOT/resource_monitor.py" --root "$TASK_ROOT" --gpu "$GPU_UUID" --register "$child_pid" --stage "$stage_name"
    wait "$child_pid"
    resource_gate
    printf '%s\t%s_PASS\n' "$(date --iso-8601=seconds)" "$stage_name" | tee -a "$TASK_ROOT/run/stages.tsv"
}
guard_idle > "$TASK_ROOT/run/idle_preflight.log"
nvidia-smi -q > "$TASK_ROOT/run/server_gpu_before.txt"
free -h > "$TASK_ROOT/run/host_memory_before.txt"
df -h "$TASK_ROOT" > "$TASK_ROOT/run/disk_before.txt"
"$SYSTEM_PYTHON" -B "$TASK_ROOT/resource_monitor.py" --root "$TASK_ROOT" --gpu "$GPU_UUID" --register "$BASHPID" --stage pipeline
"$SYSTEM_PYTHON" -B "$TASK_ROOT/resource_monitor.py" --root "$TASK_ROOT" --gpu "$GPU_UUID" > "$TASK_ROOT/run/resource_monitor.log" 2>&1 &
monitor_pid=$!
for ((attempt=0; attempt<120; attempt++)); do
    [[ -f "$TASK_ROOT/run/resource_monitor_ready.json" ]] && break
    kill -0 "$monitor_pid"
    sleep .25
done
resource_gate

run_child preflight "$PYTHON" -B -u - "$MODEL" "$PREDICTOR" "$REQUEST" "$BASE_ROOT" "$TASK_ROOT" "$GPU_UUID" <<'PY'
import json,os,shutil,sys
from pathlib import Path
import torch,triton,transformers,flash_attn
from tools.run_kvzap_single_path import check_gate
from tools.run_kvzap_software_loop import capture_prefix,select_capture_request
model,predictor,request,base,task=map(Path,sys.argv[1:6])
uuid=sys.argv[6]
versions=dict(torch=str(torch.__version__),triton=triton.__version__,transformers=transformers.__version__,flash_attn=flash_attn.__version__)
assert versions==dict(torch='2.10.0+cu128',triton='3.6.0',transformers='5.0.0',flash_attn='2.8.3.post1'),versions
assert torch.cuda.is_available() and torch.cuda.device_count()==1
properties=torch.cuda.get_device_properties(0)
torch_gpu_uuid_raw=str(properties.uuid)
assert torch_gpu_uuid_raw.removeprefix('GPU-')==uuid.removeprefix('GPU-'),(torch_gpu_uuid_raw,uuid)
assert torch.profiler.kineto_available()
torch._C._profiler._ExperimentalConfig(enable_cuda_sync_events=True)
disk=shutil.disk_usage(task)
assert disk.free>=30*2**30, disk
mem={line.split(':')[0]:int(line.split()[1]) for line in Path('/proc/meminfo').read_text().splitlines() if ':' in line and line.split()[1].isdigit()}
assert mem['MemAvailable']>=64*2**20,mem['MemAvailable']
for asset in (model,predictor,request):
    assert asset.exists() and os.access(asset,os.R_OK),asset
index=model/'model.safetensors.index.json'
shards=sorted(set(json.loads(index.read_text())['weight_map'].values()))
assert shards and all((model/name).is_file() and (model/name).stat().st_size>0 for name in shards)
tokenizer=transformers.AutoTokenizer.from_pretrained(model,local_files_only=True)
record=select_capture_request(request,'cached_book__row000000')
ids,total=capture_prefix(tokenizer,record,4096)
gates={}
for variant,path in (('full','full'),('fixed','sparse')):
    proof=json.loads((base/f'{variant}_validate/summary.json').read_text())
    check_gate(proof,proof['contract'],257)
    c=proof['contract']
    assert c['path']==path and c['layers']==[0,17,35] and c['context_tokens']==4096 and c['capacity']==257
    assert c['dtype']=='bf16' and c['threshold']==-4 and c['window']==128
    assert c['selected_cache_ownership']=='backend_after_prefill' and not c['native_cache_retained']
    assert c['model']==str(model.resolve()) and c['predictor']==str(predictor.resolve()) and c['request']==str(request.resolve())
    assert ids[0].tolist()==c['prefill_token_ids']
    if variant=='fixed':
        assert c['selection_dispatch']=='fixed_single_fused_w128_v1' and 'score_execution' not in c
    assert (base/f'{variant}_validate/terminal.pt').is_file()
    jit=json.loads((base/f'{variant}_first_jit/summary.json').read_text())
    assert jit['status']=='PASS' and jit['action']=='first_jit' and jit['contract']==c
    cache=base/f'triton_{variant}'
    assert cache.is_dir() and len(list(cache.rglob('*.json')))==jit['jit_entries_after']
    gates[variant]=dict(status='FROZEN_GATE_VALID',jit_entries=jit['jit_entries_after'])
result=dict(status='PREFLIGHT_PASS',versions=versions,python=sys.version,executable=sys.executable,
    gpu_uuid=uuid,torch_gpu_uuid_raw=torch_gpu_uuid_raw,gpu_name=properties.name,model=str(model),predictor=str(predictor),request=str(request),
    request_id=record['request_id'],source_total_tokens=total,same_frozen_prefill_ids=True,
    frozen_evidence_root=str(base),proofs=gates,disk_free_bytes=disk.free,host_available_kib=mem['MemAvailable'],
    io_pressure=Path('/proc/pressure/io').read_text(),force_cudagraph_gc=torch.compiler.config.force_cudagraph_gc,
    execution_policy=dict(process='independent cold process per request',request_warmup=False,
        first_graph='inside request',model_loading='outside request and separately recorded',
        comparison='not combined with previous resident/preheated timing'))
with (task/'run/preflight.json').open('x') as output: json.dump(result,output,indent=2)
print(json.dumps(result,indent=2),flush=True)
PY

export TRITON_CACHE_DIR="$TASK_ROOT/capability_triton"
run_child graph_capability "$PYTHON" -B -m pytest -q -p no:cacheprovider \
    --basetemp "$TASK_ROOT/capability_tmp" --junitxml "$TASK_ROOT/run/graph_capability.xml" \
    tests/test_kvzap_request_trace.py::test_real_cuda_graph_trace_capability
run_child graph_capture_gate "$PYTHON" -B - "$TASK_ROOT" <<'PY'
import json,sys,xml.etree.ElementTree as ET
from pathlib import Path
from tools.analyze_kvzap_request_trace import clock_alignment
root=Path(sys.argv[1])
suites=ET.parse(root/'run/graph_capability.xml').getroot()
cases=list(suites.iter('testcase'))
assert len(cases)==1 and not any(list(case) for case in cases), 'Graph capability must pass, not skip'
paths=list((root/'capability_tmp').rglob('request_trace_capture.json'))
assert len(paths)==1
capture=json.loads(paths[0].read_text())
trace=json.loads(paths[0].with_name('request_trace.json').read_text())
assert capture['status']=='CAPTURED_UNREVIEWED' and not capture['failed']
clock,_=clock_alignment(trace['traceEvents'],capture['spans'])
assert clock['status']=='Verified',clock
result=dict(status='LOCAL_GRAPH_CAPABILITY_PASS',capture=str(paths[0]),clock=clock,
    scope='Small synthetic Graph only; full-model activity completeness and physical clock precision remain unverified')
with (root/'run/graph_capture_gate.json').open('x') as output: json.dump(result,output,indent=2)
print(json.dumps(result,indent=2))
PY

common=(--model "$MODEL" --predictor "$PREDICTOR" --input-jsonl "$REQUEST"
        --request-id cached_book__row000000 --layers 0 17 35 --threshold -4 --seed 42
        --capacity 257 --context-tokens 4096 --steps 257 --selected-cache backend --device cuda:0)
run_child request_trace "$PYTHON" -B -u tools/run_kvzap_paired_measurement.py request-trace \
    --task-root "$TASK_ROOT" --evidence-root "$BASE_ROOT" "${common[@]}"
comparison="$TASK_ROOT/request_trace_comparison"
run_child analyze_fixed "$PYTHON" -B tools/analyze_kvzap_request_trace.py "$comparison/04_bench_fixed_T" \
    --ordinary "$comparison/03_bench_fixed_O/summary.json" --output "$TASK_ROOT/analysis_fixed"
run_child analyze_full "$PYTHON" -B tools/analyze_kvzap_request_trace.py "$comparison/05_bench_full_T" \
    --ordinary "$comparison/02_bench_full_O/summary.json" --output "$TASK_ROOT/analysis_full"
resource_gate
printf 'Completed bounded O/Trace execution and offline analysis. Functional/capture evidence requires review; no optimization or performance-win claim.\n'
