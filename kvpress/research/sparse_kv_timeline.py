"""Request and launch observation; neither supplies model inputs.

RequestTrace retains Host clock endpoints and leaves GPU activity to Kineto.
LaunchTrace marks selected Host scopes for Nsight; its nsys mode explicitly
drains once at the end of the window. Tool operations are separately recorded.
"""
from contextlib import contextmanager
import ast
import copy
import inspect
import json
import os
from pathlib import Path
import sys
import threading
import textwrap
import time
from types import MethodType
import warnings

import torch

_CURRENT_CALL = object()

class RequestTrace:
    details = True

    def __init__(self, output, *, profile_memory=True, profiler_factory=None):
        self.output = Path(output)
        self.profile_memory = profile_memory
        self.profiler_factory = profiler_factory or torch.profiler.profile
        self.spans, self.stack, self.handles, self.pairs = [], [], [], {}
        self.rows = self.spans  # Existing recorder interface; no second timing system.
        self.call_index = None
        self.profiler = None
        self.started = self.stopped = self.exported = False
        self.enter_attempted = False
        self.failed = False
        self.warning_context = None
        self.caught_warnings = []
        self.tool_timing, self.request_window = {}, {}
        self.configuration = dict(profile_memory=profile_memory, record_shapes=False,
                                  with_stack=False, schedule='one uninterrupted request',
                                  added_cuda_events=0, added_cuda_waits=0,
                                  added_cuda_synchronizations=0,
                                  added_operation_scope='Explicit observer operations only; profiler internals may synchronize')

    def start(self, model=None):
        if self.started or self.stopped:
            raise ValueError('request trace can start only once')
        start = time.perf_counter_ns()
        self.warning_context = warnings.catch_warnings(record=True)
        self.caught_warnings = self.warning_context.__enter__()
        try:
            activities = [torch.profiler.ProfilerActivity.CPU]
            if torch.cuda.is_available():
                activities.append(torch.profiler.ProfilerActivity.CUDA)
            self.configuration['activities'] = [str(a) for a in activities]
            self.configuration['torch'] = str(torch.__version__)
            # Do not silently fall back if an installed profiler cannot support
            # sync-event observation. Remote capability is still separately checked.
            experimental = torch._C._profiler._ExperimentalConfig(enable_cuda_sync_events=True)
            self.configuration['enable_cuda_sync_events'] = True
            self.profiler = self.profiler_factory(activities=activities,
                profile_memory=self.profile_memory, record_shapes=False, with_stack=False,
                experimental_config=experimental)
            self.enter_attempted = True
            self.profiler.__enter__()
            self.started = True
            if model is not None:
                self.install_model(model)
        except BaseException as error:
            self.close(error)
            raise
        finally:
            self.tool_timing['start_wall_us'] = (time.perf_counter_ns()-start)/1000

    def register_pair(self, layer, pair, frontend=None):
        self.pairs[layer] = (pair, frontend)

    def state(self, layer):
        if layer not in self.pairs:
            return {}
        pair, frontend = self.pairs[layer]
        contexts = list(pair.contexts.values())
        c = contexts[0] if len(contexts) == 1 else None
        p = pair.producer
        # Only Host scalars/references; never read Tensor values or GPU lengths.
        result = dict(pair_call=pair.call,
            producer_current_call=None if p is None else p.current_call,
            producer_post_call=None if p is None else p.post_call)
        if c is not None:
            result.update(phase=c.phase, consumer_call=c.call, post_version=c.post_version,
                          published_call=c.published_call,
                          mature_position=getattr(c, 'pending_mature_position', None))
        if frontend is not None:
            result.update(score_cursor=frontend.cursor, score_post_call=frontend.post_call)
        return result

    def begin(self, layer, call, path, stage):
        if not self.started or self.stopped:
            raise ValueError('Host scopes require an active request trace')
        serial = len(self.spans)
        label = f'kvzap_request/{serial}/{stage}/l{layer}/u{call}'
        row = dict(id=serial, trace_label=label, stage=stage, path=path,
                   layer=layer, call=call, parent_id=self.stack[-1][0]['id'] if self.stack else None,
                   pid=os.getpid(), tid=threading.get_native_id(),
                   state_before=self.state(layer))
        span = torch.profiler.record_function(label)
        row['start_perf_ns'] = time.perf_counter_ns()
        span.__enter__()
        row['start_after_perf_ns'] = time.perf_counter_ns()
        self.spans.append(row)
        self.stack.append((row, span))
        return serial

    def end(self, token=None, error=None):
        if not self.stack:
            raise ValueError('request trace has no open scope')
        if token is not None and self.stack[-1][0]['id'] != token:
            raise ValueError('request trace scopes must close in nesting order')
        row, span = self.stack.pop()
        row['end_before_perf_ns'] = time.perf_counter_ns()
        span.__exit__(type(error) if error is not None else None, error,
                      error.__traceback__ if error is not None else None)
        row['end_perf_ns'] = time.perf_counter_ns()
        row['state_after'] = self.state(row['layer'])
        row['failed'] = error is not None
        self.failed |= error is not None

    @contextmanager
    def scope(self, stage, *, layer=None, call=_CURRENT_CALL, path='model'):
        token = self.begin(layer, self.call_index if call is _CURRENT_CALL else call, path, stage)
        try:
            yield
        except BaseException as error:
            self._abort_through(token, error)
            raise
        else:
            self.end(token)

    def _abort_through(self, token, error):
        self.failed = True
        while self.stack:
            current = self.stack[-1][0]['id']
            try:
                self.end(error=error)
            except BaseException as failure:
                if hasattr(error, 'add_note'):
                    error.add_note(f'Request trace scope cleanup failed: {failure}')
            if current == token:
                break

    def call(self, layer, call, path, stage, function):
        with self.scope(stage, layer=layer, call=call, path=path):
            return function()

    def detail(self, label, function):
        if not self.stack:
            raise ValueError('detail requires its existing parent scope')
        parent = self.stack[-1][0]
        return self.call(parent['layer'], parent['call'], parent['path'], label, function)

    def ready(self, layer, call, boundary):
        # A Host enqueue boundary is not evidence of GPU input completion.
        with self.scope('host_boundary_'+boundary, layer=layer, call=call):
            pass

    def _module_hooks(self, module, stage, layer):
        pending = []

        def before(_module, _inputs):
            pending.append((self.begin(layer, self.call_index, 'model', stage),
                            sys.exc_info()[1], sys.exc_info()[2]))

        def after(_module, _inputs, output):
            if pending:
                token, previous_error, previous_traceback = pending.pop()
                error = sys.exc_info()[1]
                if error is previous_error and sys.exc_info()[2] is previous_traceback:
                    error = None  # A caller may already be handling an unrelated error.
                if self.stack and self.stack[-1][0]['id'] == token:
                    self.end(token, error)
                elif error is not None:
                    self._abort_through(token, error)
                else:
                    # A nested forward failed before a recorder end. Unwind in
                    # close(), preserving the original exception and raw scopes.
                    self.failed = True
            return None  # Observer hooks must never replace model output.

        self.handles.append(module.register_forward_pre_hook(before))
        self.handles.append(module.register_forward_hook(after, always_call=True))

    def install_model(self, model):
        for layer, block in enumerate(model.model.layers):
            self._module_hooks(block, 'decoder_layer', layer)
            self._module_hooks(block.self_attn, 'attention', layer)
            self._module_hooks(block.self_attn.o_proj, 'o_proj', layer)
            self._module_hooks(block.mlp, 'ffn', layer)

    def stop(self):
        if self.stopped or not self.enter_attempted:
            return
        if self.stack:
            raise ValueError('cannot stop a successful trace with unclosed scopes')
        start = time.perf_counter_ns()
        try:
            self.profiler.__exit__(None, None, None)
        except BaseException:
            self.failed = True
            raise
        finally:
            self.stopped = True
            self.tool_timing['stop_wall_us'] = (time.perf_counter_ns()-start)/1000
            self._remove_hooks()
            self._close_warnings()
            self.pairs.clear()

    def _remove_hooks(self):
        for handle in self.handles:
            handle.remove()
        self.handles.clear()

    def _close_warnings(self):
        if self.warning_context is not None:
            self.warning_context.__exit__(None, None, None)
            self.warning_context = None

    def close(self, error=None):
        """Always restore hooks; cleanup failure must not mask a request error."""
        self.failed |= error is not None
        cleanup_errors = []
        try:
            while self.stack:
                try:
                    self.end(error=error or RuntimeError('request scope aborted'))
                except BaseException as failure:
                    cleanup_errors.append(failure)
            try:
                self.stop()
            except BaseException as failure:
                cleanup_errors.append(failure)
        finally:
            self._remove_hooks()
            self._close_warnings()
            self.pairs.clear()
        if cleanup_errors:
            self.failed = True
            if error is None:
                raise cleanup_errors[0]
            if hasattr(error, 'add_note'):
                for cleanup_error in cleanup_errors:
                    error.add_note(f'Request trace cleanup also failed: {cleanup_error}')

    def export(self, *, request_start, request_end):
        if not self.stopped or self.failed:
            raise ValueError('only a stopped, successful request trace can be exported')
        if self.exported:
            raise ValueError('request trace already exported')
        for name in ('request_trace.json', 'request_trace_capture.json'):
            if (self.output/name).exists():
                raise FileExistsError(self.output/name)
        self.request_window = dict(start_perf_ns=request_start, end_perf_ns=request_end)
        start = time.perf_counter_ns()
        self.profiler.export_chrome_trace(str(self.output/'request_trace.json'))
        self.tool_timing['export_wall_us'] = (time.perf_counter_ns()-start)/1000
        metadata = dict(schema='kvzap-request-trace-1', mode='trace',
            status='CAPTURED_UNREVIEWED', scope_complete=True, failed=False,
            request_window=self.request_window, spans=self.spans,
            configuration=self.configuration, tool_timing=self.tool_timing,
            warnings=[str(w.message) for w in self.caught_warnings],
            native_diagnostics='CUPTI/native stderr is not intercepted; retain process stderr separately',
            clock=dict(host='perf_counter_ns', host_to_trace='record_function endpoint interval anchors',
                       gpu_provider='Kineto/CUPTI activity timestamps and API correlations',
                       gpu_calibration_precision='Unknown: association is not a physical-clock error bound'),
            scope='One start/stop from request setup through finish. Graph internals unmodified. '
                  'scope_complete means capture lifetime, not proof of activity completeness. '
                  'Host module boundaries do not prove GPU hidden readiness.',
            unknown=['Activity loss/overflow requires raw trace and native-log review',
                     'Kernel submission-order perturbation versus O',
                     'Resource contention, DRAM/L2 counters and complete critical-path attribution'])
        with (self.output/'request_trace_capture.json').open('x') as handle:
            json.dump(metadata, handle, indent=2)
            handle.write('\n')
        self.exported = True
        return dict(mode='trace', status='CAPTURED_UNREVIEWED',
                    trace='request_trace.json', capture='request_trace_capture.json',
                    tool_timing=self.tool_timing, scope_complete=True)


class LaunchTrace:
    """Selected NVTX launch scopes; Nsight supplies CUDA API/kernel activity.

    ``nvtx`` records the same Host scopes without starting a CUDA capture or
    adding a fence. ``nsys`` starts before the first selected step and drains
    once after the last selected step before stopping capture. Neither mode is
    an ordinary latency measurement; no events or waits are added to the model.
    """

    def __init__(self, output, *, mode, window, layers, device='cuda:0'):
        if mode not in {'nvtx', 'nsys'} or len(window) != 2 or not 0 < window[0] <= window[1]:
            raise ValueError('launch observation requires nvtx/nsys and a positive ordered window')
        self.output, self.mode = Path(output), mode
        self.window, self.layers, self.device = tuple(window), tuple(layers), torch.device(device)
        self.call_index = None
        self.started = self.stopped = self.failed = self.exported = False
        self.window_complete = False
        self.spans, self.stack, self.handles, self.restores = [], [], [], []
        self.pairs, self.tool_timing = {}, {}
        self.step_token = None
        self.counts = dict(cuda_profiler_start=0, cuda_profiler_stop=0,
                           device_synchronize=0, nvtx_push=0, nvtx_pop=0, decode_steps=0)

    @property
    def active(self):
        return (self.started and not self.stopped and self.call_index is not None
                and self.window[0] <= self.call_index <= self.window[1])

    def _tool_call(self, name, function):
        before = time.perf_counter_ns()
        try:
            return function()
        finally:
            after = time.perf_counter_ns()
            self.tool_timing[name] = dict(before_perf_ns=before, after_perf_ns=after,
                                          wall_us=(after-before)/1000)

    def before_step(self, call):
        if self.step_token is not None or (self.call_index is not None and call <= self.call_index):
            raise ValueError('launch observation requires increasing, closed Decode steps')
        self.call_index = call
        if call == self.window[0]:
            if self.started:
                raise ValueError('launch capture can start only once')
            if self.mode == 'nsys':
                self._tool_call('capture_start', torch.cuda.profiler.start)
                self.counts['cuda_profiler_start'] += 1
            self.started = True
        elif call > self.window[0] and not self.started:
            raise ValueError('launch capture window start was skipped')
        if self.active:
            self.step_token = self.begin(None, call, 'model', 'decode_step')
            self.counts['decode_steps'] += 1

    def after_step(self, call):
        if call != self.call_index:
            raise ValueError('launch observation closes the wrong Decode step')
        if self.step_token is not None:
            self.end(self.step_token)
            self.step_token = None
        if call == self.window[1]:
            self._stop_capture()
            self.window_complete = True

    def _stop_capture(self):
        if not self.started or self.stopped:
            return
        try:
            if self.mode == 'nsys':
                self.counts['device_synchronize'] += 1
                self._tool_call('capture_drain', lambda: torch.cuda.synchronize(self.device))
        finally:
            try:
                if self.mode == 'nsys':
                    self._tool_call('capture_stop', torch.cuda.profiler.stop)
                    self.counts['cuda_profiler_stop'] += 1
            finally:
                self.stopped = True

    def begin(self, layer, call, path, stage):
        if not self.active:
            return None
        serial = len(self.spans)
        label = f'kvzap_launch/{serial}/{stage}/l{layer}/u{call}'
        row = dict(id=serial, trace_label=label, stage=stage, path=path, layer=layer, call=call,
                   parent_id=self.stack[-1]['id'] if self.stack else None,
                   pid=os.getpid(), tid=threading.get_native_id())
        row['start_perf_ns'] = time.perf_counter_ns()
        torch.cuda.nvtx.range_push(label)
        row['start_after_perf_ns'] = time.perf_counter_ns()
        self.counts['nvtx_push'] += 1
        self.spans.append(row)
        self.stack.append(row)
        return serial

    def end(self, token, error=None):
        if not self.stack or self.stack[-1]['id'] != token:
            raise ValueError('launch NVTX scopes must close in nesting order')
        row = self.stack.pop()
        row['end_before_perf_ns'] = time.perf_counter_ns()
        torch.cuda.nvtx.range_pop()
        row['end_perf_ns'] = time.perf_counter_ns()
        row['failed'] = error is not None
        self.counts['nvtx_pop'] += 1
        self.failed |= error is not None

    @contextmanager
    def scope(self, stage, *, layer=None, call=None, path='frontend'):
        token = self.begin(layer, self.call_index if call is None else call, path, stage)
        try:
            yield
        except BaseException as error:
            if token is not None:
                self.end(token, error)
            raise
        else:
            if token is not None:
                self.end(token)

    def _module_hooks(self, module, stage, layer):
        pending = []

        def before(_module, _inputs):
            pending.append((self.begin(layer, self.call_index, 'model', stage),
                            sys.exc_info()[1], sys.exc_info()[2]))

        def after(_module, _inputs, _output):
            if not pending:
                return
            token, previous_error, previous_traceback = pending.pop()
            if token is not None:
                error = sys.exc_info()[1]
                if error is previous_error and sys.exc_info()[2] is previous_traceback:
                    error = None
                if self.stack and self.stack[-1]['id'] == token:
                    self.end(token, error)
                elif error is None:
                    self.failed = True

        self.handles.append(module.register_forward_pre_hook(before))
        self.handles.append(module.register_forward_hook(after, always_call=True))

    def install_model(self, model):
        for layer in self.layers:
            block = model.model.layers[layer]
            self._module_hooks(block.self_attn, 'attention', layer)
            self._module_hooks(block.self_attn.o_proj, 'o_proj', layer)
            self._module_hooks(block.mlp, 'ffn', layer)

    def _wrap(self, obj, name, layer, stage, call):
        original = getattr(obj, name)
        had_attr, original_attr = name in obj.__dict__, obj.__dict__.get(name)

        def wrapped(*args, **kwargs):
            if not self.active:
                return original(*args, **kwargs)
            label = stage(args, kwargs) if callable(stage) else stage
            with self.scope(label, layer=layer, call=call(args, kwargs)):
                return original(*args, **kwargs)

        setattr(obj, name, wrapped)
        self.restores.append((obj, name, had_attr, original_attr))

    def attach_pair(self, pair, frontend=None):
        self.pairs[pair.layer] = pair
        self._wrap(pair, 'before_attention', pair.layer, 'backend', lambda *_: pair.call + 1)
        if frontend is None:
            return
        current = lambda *_: pair.call
        after_ffn = getattr(frontend, 'after_ffn', False)
        stages = [('forward_hook', 'post_prepare' if after_ffn else 'post'),
                  ('_predict_scores' if hasattr(frontend, '_predict_scores') else 'predictor', 'predictor'),
                  ('update_window', 'mature')]
        if after_ffn:
            stages.append(('after_decoder_hook', 'post'))
        for name, stage in stages:
            self._wrap(frontend, name, pair.layer, stage, current)
        if hasattr(frontend, 'before_consumer'):
            self._wrap(frontend, 'before_consumer', pair.layer, 'before_consumer', lambda a, _: a[0])
            self._wrap(frontend, '_join', pair.layer, lambda a, _: 'join_' + a[1], lambda a, _: a[0])

    def close(self, error=None):
        self.failed |= error is not None
        cleanup_errors = []
        try:
            while self.stack:
                try:
                    self.end(self.stack[-1]['id'], error or RuntimeError('launch scope aborted'))
                except BaseException as failure:
                    cleanup_errors.append(failure)
            try:
                self._stop_capture()
            except BaseException as failure:
                cleanup_errors.append(failure)
        finally:
            for handle in self.handles:
                handle.remove()
            self.handles.clear()
            for obj, name, had_attr, original_attr in reversed(self.restores):
                if had_attr:
                    setattr(obj, name, original_attr)
                else:
                    delattr(obj, name)
            self.restores.clear()
            self.pairs.clear()
        if cleanup_errors:
            self.failed = True
            if error is None:
                raise cleanup_errors[0]
            if hasattr(error, 'add_note'):
                for failure in cleanup_errors:
                    error.add_note(f'Launch observation cleanup also failed: {failure}')

    def export(self, *, request_start, request_end):
        if (not self.started or not self.stopped or not self.window_complete or self.stack or self.failed
                or self.counts['decode_steps'] != self.window[1] - self.window[0] + 1):
            raise ValueError('launch observation requires a completed successful capture window')
        if self.exported:
            raise ValueError('launch observation already exported')
        metadata = dict(schema='kvzap-launch-observation-1', mode=self.mode,
            status='CAPTURE_REQUESTED_UNREVIEWED' if self.mode == 'nsys' else 'ANNOTATED_UNREVIEWED',
            window=list(self.window), layers=list(self.layers), spans=self.spans,
            counts=self.counts, tool_timing=self.tool_timing,
            request_window=dict(start_perf_ns=request_start, end_perf_ns=request_end),
            clock=dict(host='perf_counter_ns', host_to_nsys='NVTX endpoint bracket intersection',
                       gpu_provider='Nsight CUDA API/activity correlation, to be checked externally',
                       physical_clock_precision='Unknown'),
            scope='Selected Host launch scopes only. Nsight report must prove actual CUDA activity and Graph nodes; '
                  'one global drain at the end of nsys capture is an explicit perturbation. '
                  'NVTX spans, GPU activity and ordinary request latency are not additive.',
            added_cuda_events=0, added_cuda_waits=0,
            configuration=dict(torch_profiler=False, cpu_op_trace=False, profile_memory=False,
                               nvtx_hooks_outside_window='inactive checks only'))
        with (self.output/'launch_observation.json').open('x') as output:
            json.dump(metadata, output, indent=2)
            output.write('\n')
        self.exported = True
        return {key: metadata[key] for key in ('schema', 'mode', 'status', 'window', 'counts', 'tool_timing')}


def host_instrumented_method(original, scope, regions):
    """Diagnostic copy with scopes around exact statement ranges, made in Setup.

    Production functions are never edited. Regions name the first source line
    of their first/last statement (including an entire if/with statement).
    Removing the inserted scopes must recover the original AST exactly. The
    caller uses the copy only in Decode: original Prefill/super() is untouched.
    """
    source = textwrap.dedent(inspect.getsource(original))
    tree = ast.parse(source)
    baseline = ast.dump(tree, include_attributes=False)
    lines = source.splitlines()
    for label, first, last in regions:
        matches = []
        for parent in ast.walk(tree):
            for _, body in ast.iter_fields(parent):
                if not isinstance(body, list) or not body or not all(isinstance(s, ast.stmt) for s in body):
                    continue
                starts = [i for i, s in enumerate(body) if lines[s.lineno-1].strip() == first]
                ends = [i for i, s in enumerate(body) if lines[s.lineno-1].strip() == last]
                matches.extend((body, a, b) for a in starts for b in ends if a <= b)
        if len(matches) != 1:
            raise ValueError(f'Host observation source region changed: {original.__qualname__}/{label}')
        body, a, b = matches[0]
        marker = ast.With(items=[ast.withitem(context_expr=ast.Call(
            func=ast.Name(id='_kvzap_host_scope', ctx=ast.Load()), args=[ast.Constant(label)], keywords=[]))],
            body=body[a:b+1])
        ast.copy_location(marker, body[a])
        body[a:b+1] = [marker]
    # Identity is checked before compile, without normalizing or rewriting any
    # expressions, short-circuit conditions, return values or CUDA operations.
    plain = copy.deepcopy(tree)
    class Strip(ast.NodeTransformer):
        def visit_With(self, node):
            self.generic_visit(node)
            call = node.items[0].context_expr
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == '_kvzap_host_scope':
                return node.body
            return node
    if ast.dump(Strip().visit(plain), include_attributes=False) != baseline:
        raise AssertionError('Host instrumentation changed production statements')
    ast.fix_missing_locations(tree)
    namespace = dict(original.__globals__, _kvzap_host_scope=scope)
    exec(compile(tree, inspect.getsourcefile(original) + ':host_observation', 'exec'), namespace)
    return namespace[original.__name__]


class HostSubmissionTrace(LaunchTrace):
    """M0/M1 Host-only scopes. No CUDA calls, NVTX or GPU-clock claims.

    Both modes use identical common boundaries. M1 adds diagnostic copies of
    a few original methods; O has neither these copies nor inactive wrappers.
    """
    def __init__(self, output, *, mode, window, layers, device='cuda:0'):
        if mode not in {'host_m0', 'host_m1'} or tuple(window) != (128, 131):
            raise ValueError('Host study requires M0/M1 and posts 128-130, consumers 129-131')
        super().__init__(output, mode='nvtx', window=window, layers=layers, device=device)
        self.mode = mode
        fields = ('id', 'layer', 'call', 'stage', 'path', 'parent_id', 'pid', 'tid', 'start_perf_ns',
                  'start_thread_ns', 'start_after_perf_ns', 'end_before_perf_ns', 'end_thread_ns',
                  'end_perf_ns', 'failed')
        self.records = [dict.fromkeys(fields) for _ in range(2048)]
        self.used = 0
        self.pid, self.tid = os.getpid(), threading.get_native_id()
        self.common = {'decode_step', 'o_proj', 'ffn', 'successor_norm', 'post', 'post_prepare',
                       'before_consumer', 'backend'}
        self.counts.update(host_begin=0, host_end=0)

    def begin(self, layer, call, path, stage):
        if not self.active:
            return None
        consumer = stage in {'before_consumer', 'backend', 'join_consumer', 'consumer_owner_check',
                             'consumer_generation_check', 'consumer_state', 'join_generation_check',
                             'consumer_wait', 'join_state'}
        if layer is not None and call not in (range(129, 132) if consumer else range(128, 131)):
            return None
        if self.used == len(self.records):
            self.failed = True
            raise RuntimeError('Host observation record buffer exhausted')
        row, token = self.records[self.used], self.used
        self.used += 1
        row.update(id=token, layer=layer, call=call, stage=stage, path=path,
                   parent_id=self.stack[-1]['id'] if self.stack else None, pid=self.pid, tid=self.tid)
        row['start_perf_ns'] = time.perf_counter_ns()
        row['start_thread_ns'] = time.thread_time_ns() if stage in self.common else None
        row['start_after_perf_ns'] = time.perf_counter_ns()
        self.stack.append(row)
        self.counts['host_begin'] += 1
        return token

    def end(self, token, error=None):
        if not self.stack or self.stack[-1]['id'] != token:
            raise ValueError('Host scopes must close in nesting order')
        row = self.stack.pop()
        row['end_before_perf_ns'] = time.perf_counter_ns()
        row['end_thread_ns'] = time.thread_time_ns() if row['stage'] in self.common else None
        row['end_perf_ns'] = time.perf_counter_ns()
        row['failed'] = error is not None
        self.failed |= error is not None
        self.counts['host_end'] += 1

    def install_model(self, model):
        for layer in self.layers:
            block = model.model.layers[layer]
            self._module_hooks(block.self_attn.o_proj, 'o_proj', layer)
            self._module_hooks(block.mlp, 'ffn', layer)
            successor = (model.model.layers[layer+1].input_layernorm
                         if layer+1 < len(model.model.layers) else model.model.norm)
            self._module_hooks(successor, 'successor_norm', layer)

    def _instrument(self, frontend, name, pair, regions, *, consumer=False):
        original = getattr(frontend, name)
        def scope(stage):
            return self.scope(stage, layer=pair.layer, call=pair.call+1 if consumer else pair.call)
        instrumented = MethodType(host_instrumented_method(original, scope, regions), frontend)
        def invoke(*args, **kwargs):
            call = pair.call+1 if consumer else pair.call
            if not self.active or call not in (range(129, 132) if consumer else range(128, 131)):
                return original(*args, **kwargs)
            return instrumented(*args, **kwargs)
        self.restores.append((frontend, name, name in frontend.__dict__, frontend.__dict__.get(name)))
        setattr(frontend, name, invoke)

    def attach_pair(self, pair, frontend=None):
        if frontend is None or not getattr(frontend, 'graph_mlp', False) and not hasattr(frontend, '_graph_predictor'):
            raise ValueError('Host study requires one of the three Graph frontends')
        self.pairs[pair.layer] = pair
        current = lambda *_: pair.call
        aux = hasattr(frontend, 'score_stream')
        if self.mode == 'host_m1':
            self._wrap(frontend, '_check_decode', pair.layer, 'check_decode', current)
            self._wrap(frontend, '_predict_scores', pair.layer, 'predictor', current)
            self._wrap(frontend, 'update_window', pair.layer, 'mature', current)
            if aux:
                self._instrument(frontend, 'forward_hook', pair, [
                    ('input_generation_check', 'if (self.last_consumer_call != call or self.pending_call is not None',
                     'if (self.last_consumer_call != call or self.pending_call is not None'),
                    ('input_copy', 'self.hidden_input.copy_(hidden)', 'self.hidden_input.copy_(hidden)'),
                    ('input_ready', 'self.input_ready.record(self.owner)', 'self.input_ready.record(self.owner)')])
                self._instrument(frontend, '_submit_post', pair, [
                    ('submit_check', 'if self.prepared_call != call or self.pending_call != call or call != self.pair.call:',
                     'if self.prepared_call != call or self.pending_call != call or call != self.pair.call:'),
                    ('branch_wait', 'self.score_stream.wait_event(self.input_ready)', 'self.score_stream.wait_event(self.input_ready)'),
                    ('stream_body', 'scores = self._predict_scores()', 'self.score_ready.record(self.score_stream)'),
                    ('ready_record', 'self.score_ready.record(self.score_stream)', 'self.score_ready.record(self.score_stream)'),
                    ('stream_context', 'with torch.cuda.stream(self.score_stream):', 'with torch.cuda.stream(self.score_stream):'),
                    ('submit_counters', 'self.score_launches += 1', 'self.cursor = (self.cursor + 1) % 128'),
                    ('publish_state', 'c = self.consumer', 'self.prepared_call = None')])
                self._instrument(frontend, 'before_consumer', pair, [
                    ('consumer_owner_check', 'self.producer.owner_check()', 'self.producer.owner_check()'),
                    ('consumer_generation_check', 'if (self.closed or self.drained or c is None or call != self.last_consumer_call + 1',
                     'if (self.closed or self.drained or c is None or call != self.last_consumer_call + 1'),
                    ('consumer_state', 'self.last_consumer_call = call', 'self.last_consumer_call = call')], consumer=True)
                self._instrument(frontend, '_join', pair, [
                    ('join_generation_check', 'if self.pending_call != call or call != self.joined_call + 1:',
                     'if self.pending_call != call or call != self.joined_call + 1:'),
                    ('consumer_wait', 'self.owner.wait_event(self.score_ready)', 'self.owner.wait_event(self.score_ready)'),
                    ('join_state', 'self.pending_call = None', 'if kind == "post":')], consumer=True)
                self._wrap(frontend, '_join', pair.layer, 'join_consumer', lambda *_: pair.call+1)
            else:
                self._instrument(frontend, 'forward_hook', pair, [
                    ('publish_state', 'c = self.consumer', 'self.decode_posts += 1')])
                # predictor is an instance alias of _graph_predictor, set in Setup.
                self._instrument(frontend, 'predictor', pair, [
                    ('input_copy', 'self.hidden_input.copy_(hidden)', 'self.hidden_input.copy_(hidden)')])
        self._wrap(pair, 'before_attention', pair.layer, 'backend', lambda *_: pair.call+1)
        self._wrap(frontend, 'forward_hook', pair.layer,
                   'post_prepare' if getattr(frontend, 'after_ffn', False) else 'post', current)
        if getattr(frontend, 'after_ffn', False):
            self._wrap(frontend, 'after_decoder_hook', pair.layer, 'post', current)
        if aux:
            self._wrap(frontend, 'before_consumer', pair.layer, 'before_consumer', lambda a, _: a[0])

    def export(self, *, request_start, request_end):
        if (not self.window_complete or self.failed or self.stack or self.exported
                or self.counts['decode_steps'] != 4 or self.counts['host_begin'] != self.counts['host_end']):
            raise ValueError('Host observation requires a complete successful window')
        self.spans = self.records[:self.used]
        metadata = dict(schema='kvzap-host-observation-1', mode=self.mode, status='HOST_CAPTURED_UNREVIEWED',
            window=list(self.window), centers=[128, 129, 130], layers=list(self.layers), spans=self.spans,
            counts=self.counts, tool_timing=self.tool_timing, failed=False,
            request_window=dict(start_perf_ns=request_start, end_perf_ns=request_end),
            added_cuda_events=0, added_cuda_waits=0, added_cuda_queries=0,
            clock=dict(host='perf_counter_ns', cpu='thread_time_ns', gpu_association=None),
            configuration=dict(preallocated_records=len(self.records), nvtx=False, profiler=False,
                exact_source_ast_preserved=True, ordinary_functions_unchanged=True),
            scope='Host operator boundaries, not CUDA API or GPU execution timestamps. M1 includes instrumentation '
                  'cost; exclusive intervals retain gaps. Thread CPU time does not identify OS/CUDA waiting. '
                  'No inference of ordinary critical-path contribution or kernel-order equivalence.')
        with (self.output/'launch_observation.json').open('x') as stream:
            json.dump(metadata, stream, indent=2)
            stream.write('\n')
        self.exported = True
        return {key: metadata[key] for key in ('schema', 'mode', 'status', 'window', 'counts', 'tool_timing')}


class BranchCompletionProbe(LaunchTrace):
    """Tiny post-completion controls without NVTX or kernel/API capture.

    ready_query consults the existing functional ready event after the original
    post returns. event_order records two pre-materialized timing events per
    selected case and reads their signed device interval only after Finish.
    """

    def __init__(self, output, *, mode, window, layers, device='cuda:0'):
        if mode not in {'ready_query', 'event_order'}:
            raise ValueError('branch completion probe requires ready_query or event_order')
        super().__init__(output, mode='nvtx', window=window, layers=layers, device=device)
        self.mode = mode
        self.rows, self.event_pairs = {}, {}
        self.setup_owner = None
        self.materialized = mode == 'ready_query'
        self.counts.update(event_queries=0, timing_event_records=0,
                           setup_event_records=0, setup_stream_synchronize=0)

    def before_step(self, call):
        if self.call_index is not None and call <= self.call_index:
            raise ValueError('completion probe requires increasing Decode steps')
        self.call_index = call
        if call == self.window[0]:
            self.started = True
        elif call > self.window[0] and not self.started:
            raise ValueError('completion probe window start was skipped')
        if self.active:
            self.counts['decode_steps'] += 1

    def after_step(self, call):
        if call != self.call_index:
            raise ValueError('completion probe closes the wrong Decode step')
        if call == self.window[1]:
            self.stopped = self.window_complete = True

    def _replace(self, obj, name, wrapped):
        self.restores.append((obj, name, name in obj.__dict__, obj.__dict__.get(name)))
        setattr(obj, name, wrapped)

    def attach_pair(self, pair, frontend=None):
        if frontend is None or frontend.mode not in {'post_aux_join', 'post_aux_deferred'}:
            raise ValueError('completion probe requires the existing post auxiliary frontend')
        self.pairs[pair.layer] = pair
        if self.mode == 'event_order':
            if self.setup_owner is not None and self.setup_owner != frontend.owner:
                raise ValueError('completion probe requires one shared owner stream')
            self.setup_owner = frontend.owner
            before = time.perf_counter_ns()
            for call in range(self.window[0], self.window[1] + 1):
                events = tuple(torch.cuda.Event(enable_timing=True) for _ in range(2))
                for event in events:
                    event.record(frontend.owner)
                    self.counts['setup_event_records'] += 1
                self.event_pairs[pair.layer, call] = events
            after = time.perf_counter_ns()
            self.tool_timing['setup_records_layer_' + str(pair.layer)] = dict(
                before_perf_ns=before, after_perf_ns=after, wall_us=(after-before)/1000)
            original_update = frontend.update_window

            def measured_update(*args, **kwargs):
                result = original_update(*args, **kwargs)
                if self.active:
                    key = pair.layer, pair.call
                    row = self.rows.setdefault(key, dict(layer=pair.layer, call=pair.call))
                    row['done_record_before_perf_ns'] = time.perf_counter_ns()
                    self.event_pairs[key][0].record(frontend.score_stream)
                    row['done_record_after_perf_ns'] = time.perf_counter_ns()
                    row['done_record_wall_us'] = (
                        row['done_record_after_perf_ns']-row['done_record_before_perf_ns'])/1000
                    self.counts['timing_event_records'] += 1
                return result

            self._replace(frontend, 'update_window', measured_update)
        original_hook = frontend.forward_hook

        def measured_post(*args, **kwargs):
            observed = self.active
            before = time.perf_counter_ns() if observed else None
            result = original_hook(*args, **kwargs)
            if observed:
                after = time.perf_counter_ns()
                key = pair.layer, pair.call
                row = self.rows.setdefault(key, dict(layer=pair.layer, call=pair.call))
                row.update(post_before_perf_ns=before, post_after_perf_ns=after,
                           post_host_us=(after-before)/1000)
                if self.mode == 'ready_query':
                    row['query_before_perf_ns'] = time.perf_counter_ns()
                    row['ready'] = bool(frontend.score_ready.query())
                    row['query_after_perf_ns'] = time.perf_counter_ns()
                    row['query_wall_us'] = (row['query_after_perf_ns']-row['query_before_perf_ns'])/1000
                    self.counts['event_queries'] += 1
                else:
                    row['post_exit_record_before_perf_ns'] = time.perf_counter_ns()
                    self.event_pairs[key][1].record(frontend.owner)
                    row['post_exit_record_after_perf_ns'] = time.perf_counter_ns()
                    row['post_exit_record_wall_us'] = (
                        row['post_exit_record_after_perf_ns']-row['post_exit_record_before_perf_ns'])/1000
                    self.counts['timing_event_records'] += 1
            return result

        self._replace(frontend, 'forward_hook', measured_post)

    def install_model(self, model=None):
        # This mode never installs module hooks. Initial Event.record is
        # intentionally materialized in Setup, outside the selected window.
        if self.mode == 'event_order':
            if self.setup_owner is None:
                raise ValueError('completion timing events must be attached before materialization')
            self._tool_call('setup_event_materialization', self.setup_owner.synchronize)
            self.counts['setup_stream_synchronize'] += 1
            self.materialized = True

    def export(self, *, request_start, request_end):
        expected = len(self.layers) * (self.window[1] - self.window[0] + 1)
        if (not self.started or not self.stopped or not self.window_complete or self.failed
                or not self.materialized or len(self.rows) != expected
                or self.counts['decode_steps'] != self.window[1] - self.window[0] + 1):
            raise ValueError('completion probe requires a complete successful window and Finish drain')
        if (self.mode == 'ready_query' and self.counts['event_queries'] != expected) or (
                self.mode == 'event_order' and (self.counts['timing_event_records'] != 2 * expected
                    or self.counts['setup_event_records'] != 2 * expected
                    or self.counts['setup_stream_synchronize'] != 1)):
            raise ValueError('completion probe observation counts differ from the selected cases')
        if self.exported:
            raise ValueError('completion probe already exported')
        rows = []
        for key, row in sorted(self.rows.items()):
            row = dict(row)
            if self.mode == 'event_order':
                if 'done_record_after_perf_ns' not in row or 'post_exit_record_after_perf_ns' not in row:
                    raise ValueError('completion probe has an incomplete timing-event pair')
                row['done_to_post_exit_us'] = self.event_pairs[key][0].elapsed_time(
                    self.event_pairs[key][1]) * 1000
            rows.append(row)
        metadata = dict(schema='kvzap-launch-observation-1', mode=self.mode,
            status='COMPLETION_PROBE_UNREVIEWED', window=list(self.window), layers=list(self.layers),
            spans=[], rows=rows, counts=self.counts, tool_timing=self.tool_timing,
            request_window=dict(start_perf_ns=request_start, end_perf_ns=request_end),
            scope='Post-hook completion observation only, without NVTX or kernel capture. Query/record '
                  'operations can perturb Host submission. Positive done_to_post_exit_us means the '
                  'done timing marker precedes the main-stream post-exit marker; this is not kernel overlap. '
                  'post_host_us excludes the subsequent query/post-exit marker, but event_order includes '
                  'the done marker submission inside the original post.',
            configuration=dict(torch_profiler=False, nvtx=False, module_hooks=False,
                               cuda_profiler_api=False, window_synchronization=False))
        with (self.output/'launch_observation.json').open('x') as output:
            json.dump(metadata, output, indent=2)
            output.write('\n')
        self.exported = True
        return {key: metadata[key] for key in ('schema', 'mode', 'status', 'window', 'counts', 'tool_timing')}
