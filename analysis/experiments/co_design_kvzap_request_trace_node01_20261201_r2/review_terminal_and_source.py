#!/usr/bin/env python3
"""CPU-only readback of completed terminal tensors and the execution snapshot."""
import argparse
import json
from pathlib import Path
import tarfile


def compare_tree(actual, expected, path, rows, issues, torch):
    if isinstance(actual, torch.Tensor) or isinstance(expected, torch.Tensor):
        if not isinstance(actual, torch.Tensor) or not isinstance(expected, torch.Tensor):
            issues.append(dict(path=path, reason='tensor/type mismatch'))
            return
        same_shape = actual.shape == expected.shape
        same_dtype = actual.dtype == expected.dtype
        equal = same_shape and same_dtype and bool(torch.equal(actual, expected))
        nonfinite = int((~torch.isfinite(actual)).sum()) if actual.is_floating_point() or actual.is_complex() else 0
        reference_nonfinite = int((~torch.isfinite(expected)).sum()) if expected.is_floating_point() or expected.is_complex() else 0
        row = dict(path=path, shape=list(actual.shape), dtype=str(actual.dtype),
            numel=actual.numel(), payload_bytes=actual.numel()*actual.element_size(),
            equal=equal, nonfinite=nonfinite, reference_nonfinite=reference_nonfinite)
        if actual.dtype == torch.bool:
            row['true_count'] = int(actual.sum())
        rows.append(row)
        if not equal or nonfinite or reference_nonfinite:
            issues.append(dict(path=path, reason='tensor mismatch or nonfinite',
                shape_equal=same_shape, dtype_equal=same_dtype, equal=equal,
                nonfinite=nonfinite, reference_nonfinite=reference_nonfinite))
        return
    if type(actual) is not type(expected):
        issues.append(dict(path=path, reason='container/scalar type mismatch'))
    elif isinstance(actual, dict):
        if actual.keys() != expected.keys():
            issues.append(dict(path=path, reason='key mismatch', actual=list(actual), expected=list(expected)))
        for key in actual.keys() & expected.keys():
            compare_tree(actual[key], expected[key], path+'/'+str(key), rows, issues, torch)
    elif isinstance(actual, (list, tuple)):
        if len(actual) != len(expected):
            issues.append(dict(path=path, reason='sequence length mismatch'))
        for index, (left, right) in enumerate(zip(actual, expected)):
            compare_tree(left, right, path+'/'+str(index), rows, issues, torch)
    elif actual != expected:
        issues.append(dict(path=path, reason='scalar mismatch'))


def terminals(root, base):
    import torch
    torch.set_num_threads(1)
    reports = {}
    for variant, stage in (('full', '00_check_full_T'), ('fixed', '01_check_fixed_T')):
        actual_path = root/'request_trace_comparison'/stage/'terminal.pt'
        expected_path = base/f'{variant}_validate/terminal.pt'
        actual = torch.load(actual_path, map_location='cpu', weights_only=True)
        expected = torch.load(expected_path, map_location='cpu', weights_only=True)
        rows, issues = [], []
        compare_tree(actual, expected, '', rows, issues, torch)
        required = {'logits', '0', '17', '35'}
        if set(actual) != required:
            issues.append(dict(reason='unexpected top-level terminal keys', keys=list(actual)))
        layer_fields = {}
        kv_bytes = 0
        kv_records = {}
        for layer in ('0', '17', '35'):
            if layer not in actual:
                continue
            fields = set(actual[layer])
            required_fields = {'keys', 'values', 'attention'} | ({'selected', 'score_ring'} if variant == 'fixed' else set())
            if fields != required_fields:
                issues.append(dict(layer=layer, reason='unexpected per-layer terminal fields', actual=sorted(fields), expected=sorted(required_fields)))
            layer_fields[layer] = sorted(fields)
            layer_kv = {key: actual[layer][key] for key in ('keys', 'values')}
            kv_bytes += sum(tensor.numel()*tensor.element_size() for tensor in layer_kv.values())
            kv_records[layer] = {key: tensor.numel()//128 for key, tensor in layer_kv.items()}
        reports[variant] = dict(status='EXACT_FINITE_MATCH' if not issues else 'FAIL',
            actual_file=str(actual_path), reference_file=str(expected_path),
            tensor_count=len(rows), top_level_keys=sorted(actual), layer_fields=layer_fields,
            tensor_rows=sorted(rows, key=lambda row: row['path']), total_live_kv_payload_bytes=kv_bytes,
            per_layer_head_position_records=kv_records, issues=issues)
        del actual, expected
    return dict(paths=reports, torch=str(torch.__version__), cuda_context_initialized=torch.cuda.is_initialized(),
        selected_scope='Sparse selected Tensor is copied from the frozen expected mask in check; '
            'the runner also checks actual state.positions and recent-slot identity against it. '
            'K/V, attention, score ring and logits are outputs of the current execution. '
            'This file readback does not rerun or independently recompute selection.')


def source_snapshot(root):
    archive = root/'code.tar.gz'
    code = root/'code'
    issues, expected = [], set()
    with tarfile.open(archive, 'r:gz') as tar:
        for member in tar:
            if not member.isfile():
                issues.append(dict(path=member.name, reason='unexpected nonregular archive member'))
                continue
            expected.add(member.name)
            path = code/member.name
            if not path.is_file() or path.read_bytes() != tar.extractfile(member).read():
                issues.append(dict(path=member.name, reason='missing or bytewise different execution source'))
    actual = {str(path.relative_to(code)) for path in code.rglob('*')
        if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc'}
    extra = sorted(actual-expected)
    if extra:
        issues.append(dict(reason='additional execution-tree files', paths=extra))
    if len(expected) != 227:
        issues.append(dict(reason='unexpected source member count', count=len(expected)))
    return dict(status='BYTEWISE_MATCH' if not issues else 'FAIL', archive=str(archive),
        archive_bytes=archive.stat().st_size, source_members=len(expected),
        execution_files=len(actual), issues=issues)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = dict(schema='kvzap-terminal-source-review-1',
        terminal=terminals(args.root, args.base), source=source_snapshot(args.root))
    result['status'] = ('PASS' if result['source']['status'] == 'BYTEWISE_MATCH'
        and all(row['status'] == 'EXACT_FINITE_MATCH' for row in result['terminal']['paths'].values()) else 'FAIL')
    with args.output.open('x') as output:
        json.dump(result, output, indent=2)
        output.write('\n')
    print(json.dumps(dict(status=result['status'], output=str(args.output))))
    if result['status'] != 'PASS':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
