#!/usr/bin/env python3
"""Bounded same-input Attention diagnosis; no model, timing or gate relaxation."""
import argparse
import json
from pathlib import Path
import sys

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.run_kvzap_software_loop import load_research


@torch.inference_mode()
def diagnose(directory, output):
    from flash_attn import flash_attn_with_kvcache
    attention = load_research('sparse_kv_attention')
    metadata = json.loads((directory/'attention_failure.json').read_text())
    if metadata['schema'] != 'kvzap-attention-failure-1' or metadata['status'] != 'CAPTURED_FAILURE':
        raise ValueError('requires a complete rejected Attention snapshot')
    output.mkdir(parents=True, exist_ok=False)
    saved = torch.load(directory/'attention_failure.pt', map_location='cpu', weights_only=True)
    torch.cuda.set_device(0)
    actual_uuid = str(torch.cuda.get_device_properties(0).uuid)
    expected_uuid = metadata.get('device_identity', {}).get('uuid', actual_uuid)
    if actual_uuid.removeprefix('GPU-') != expected_uuid.removeprefix('GPU-'):
        raise ValueError('replay must use the capture GPU')
    q, k, v = (saved[n].cuda() for n in ('query', 'keys', 'values'))
    selected, scale = saved['selected'], metadata['scale']
    if not bool(selected.all()) or q.shape != (1,32,1,128) or k.shape[1] != 8:
        raise ValueError('diagnosis requires captured Full Qwen3 inputs')
    pool_k, pool_v, lengths = (saved[n].cuda() for n in ('pool_keys','pool_values','lengths_cuda'))
    staged = saved['query_slot'].cuda()
    view = staged[0,:,0].reshape(8,1,4,128)
    tensors = {name: saved[name] for name in ('output','reference_fp32','reference_bf16','pytorch_baseline')}
    tensors['recomputed_fp32'] = attention.dense_reference(q.float(),k.float(),v.float(),selected,scale).cpu()
    tensors['recomputed_bf16'] = attention.dense_reference(q,k,v,selected,scale,upcast=False,reorder_ops=True).cpu()
    tensors['reference_fp64'] = attention.dense_reference(q.double(),k.double(),v.double(),selected,scale,
                                                          upcast=False).cpu()

    def consume(splits=0):
        return flash_attn_with_kvcache(view,pool_k,pool_v,k=None,v=None,rotary_cos=None,rotary_sin=None,
            cache_seqlens=lengths,block_table=None,softmax_scale=scale,causal=True,
            window_size=(-1,-1),num_splits=splits).reshape(q.shape)

    for splits in (0,1):
        for repeat in range(3):
            tensors[f'eager_splits{splits}_{repeat}'] = consume(splits).cpu().clone()
    owner = torch.cuda.current_stream()
    stream = torch.cuda.Stream()
    stream.wait_stream(owner)
    with torch.cuda.stream(stream):
        for _ in range(3):
            warmup = consume()
    stream.synchronize()
    del warmup
    graph = torch.cuda.CUDAGraph()
    with torch.cuda.graph(graph,stream=stream):
        graph_output = consume()
    stream.synchronize()
    owner.wait_stream(stream)
    for repeat in range(3):
        graph.replay()
        tensors[f'attention_only_graph_{repeat}'] = graph_output.cpu().clone()
    tensors['varlen'] = attention.flash_attention(q,saved['packed_keys'].cuda(),saved['packed_values'].cuda(),
                                                tuple(metadata['stats']['lengths']),scale).cpu()

    def bits_equal(a,b):
        return a.dtype == b.dtype and a.shape == b.shape and torch.equal(a.contiguous().view(torch.uint8),
                                                                        b.contiguous().view(torch.uint8))

    tokens = k.shape[2]
    invariants = dict(query_slot_exact=bits_equal(saved['query_slot'],saved['query']),
        key_slot_exact=bits_equal(saved['key_slot'],saved['keys'][:,:,-1:]),
        value_slot_exact=bits_equal(saved['value_slot'],saved['values'][:,:,-1:]),
        pool_keys_exact=bits_equal(saved['pool_keys'][:,:tokens,0],saved['keys'][0]),
        pool_values_exact=bits_equal(saved['pool_values'][:,:tokens,0],saved['values'][0]),
        lengths_exact=saved['lengths_cuda'].tolist()==[tokens]*8,
        replay_pool_keys_unchanged=bits_equal(pool_k.cpu(),saved['pool_keys']),
        replay_pool_values_unchanged=bits_equal(pool_v.cpu(),saved['pool_values']),
        replay_lengths_unchanged=bits_equal(lengths.cpu(),saved['lengths_cuda']))
    reference = tensors['reference_bf16'].float()
    allowed = metadata['stats']['allowed_max_abs_error']
    comparisons = {}
    for name,value in tensors.items():
        if name in {'reference_fp32','reference_fp64','recomputed_fp32'}:
            continue
        error = (value.float()-reference).abs()
        comparisons[name] = dict(exact_to_captured=bits_equal(value,tensors['output']),
            finite=bool(torch.isfinite(value).all()),max_abs_error=float(error.max()),
            mean_abs_error=float(error.mean()),original_envelope_pass=bool(error.max()<=allowed),
            max_error_vs_fp64=float((value.double()-tensors['reference_fp64']).abs().max()))
    error = (tensors['output'].float()-reference).abs().flatten()
    worst = []
    for flat in error.topk(5).indices.tolist():
        worst.append(dict(query_head=flat//128,kv_head=(flat//128)//4,channel=flat%128,
                          values={name:float(t.flatten()[flat]) for name,t in tensors.items()}))
    report = dict(status='DIAGNOSTIC_COMPLETE_NOT_VALIDATION_PASS',layer=metadata['layer'],call=metadata['call'],
        capture=str(directory),original_stats=metadata['stats'],input_invariants=invariants,
        fp32_reference_exact=bits_equal(tensors['recomputed_fp32'],tensors['reference_fp32']),
        bf16_reference_exact=bits_equal(tensors['recomputed_bf16'],tensors['pytorch_baseline']),
        fp32_vs_fp64_max_abs=float((tensors['reference_fp32'].double()-tensors['reference_fp64']).abs().max()),
        comparisons=comparisons,worst_coordinates=worst,
        scope='Same saved inputs. Fresh addresses; Attention-only Graph excludes original supply/update. '
              'num_splits=1 and varlen are diagnostic controls, not accepted optimizations. '
              'No model, performance samples, or changed validation threshold.')
    torch.save(tensors,output/'outputs.pt')
    (output/'analysis.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2),flush=True)
    return report


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    diagnose(args.capture,args.output)
