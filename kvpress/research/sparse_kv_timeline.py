"""One continuous request trace; observation never supplies model inputs.

Host scopes retain original clock endpoints. CUDA activity and Graph nodes are
left to Kineto/CUPTI: no new CUDA Events, waits, synchronization or device reads
are inserted by this recorder. Profiler start/stop/export are separately billed.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import threading
import time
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
