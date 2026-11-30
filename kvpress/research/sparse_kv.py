"""Small, untimed sparse-KV reference for the native KVzap post-hook profile.

The algorithm supplies its actual masks.  This module neither evaluates scores
nor implements Route-A pages, admission, or attention partial/merge hardware.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import torch


def native_selected(masked_indices, heads: int, tokens: int) -> torch.Tensor:
    selected = torch.ones(heads, tokens, dtype=torch.bool)
    if masked_indices is not None:
        batch, head, position = (x.detach().cpu().long() for x in masked_indices)
        if torch.any(batch != 0):
            raise ValueError("the first profile requires batch one")
        selected[head, position] = False
    return selected


@dataclass(frozen=True)
class SparseKVStateDescriptor:
    sequence_instance: str
    layer: int
    version: int
    supersedes: int | None
    selection_epoch: int
    boundary: str
    call_index: int
    selected: torch.Tensor
    protected: torch.Tensor
    original_positions: tuple[int, ...]
    record_serials: tuple[int, ...]

    @property
    def final_keep(self) -> torch.Tensor:
        return self.selected & ~self.protected

    def record_ids(self, head: int) -> tuple[tuple[str, int, int, int], ...]:
        return tuple(
            (self.sequence_instance, self.layer, head, self.record_serials[i])
            for i in torch.where(self.selected[head])[0].tolist()
        )


class NativeKVzapAdapter:
    """Observe native Attention first, then consume DMS's actual post-hook mask."""

    profile = "kvzap_native_post_hook"

    def __init__(self, sequence_instance: str, layer: int, heads: int):
        self.sequence_instance, self.layer, self.heads = sequence_instance, layer, heads
        self.current: SparseKVStateDescriptor | None = None
        self.waiting_post = False

    def _snapshot(self, selected, protected, boundary, call_index, epoch):
        selected, protected = selected.cpu().bool().clone(), protected.cpu().bool().clone()
        if selected.shape != protected.shape or torch.any(protected & ~selected):
            raise ValueError("protected records must be selected")
        previous = self.current
        if previous is not None:
            old_tokens = previous.selected.shape[1]
            if selected.shape[1] < old_tokens:
                raise ValueError("native record domain cannot shrink")
            if torch.any(previous.final_keep & ~((selected & ~protected)[:, :old_tokens])):
                raise ValueError("a final KEEP cannot be revoked or reprotected")
            if torch.any(~previous.selected & selected[:, :old_tokens]):
                raise ValueError("a final DROP cannot be resurrected")
        tokens = selected.shape[1]
        self.current = SparseKVStateDescriptor(
            self.sequence_instance, self.layer, 0 if previous is None else previous.version + 1,
            None if previous is None else previous.version, epoch, boundary, call_index,
            selected, protected, tuple(range(tokens)), tuple(range(tokens)),
        )
        return self.current

    def observe_attention(self, *, total_tokens: int, new_positions, masked_indices=None):
        if self.waiting_post:
            raise ValueError("the preceding native post-hook has not committed")
        previous = self.current
        old_tokens = 0 if previous is None else previous.selected.shape[1]
        positions = torch.as_tensor(new_positions).reshape(-1).cpu().tolist()
        if positions != list(range(old_tokens, total_tokens)) or not positions:
            raise ValueError("the first profile requires contiguous newly created records")
        selected = native_selected(masked_indices, self.heads, total_tokens)
        expected = torch.ones_like(selected)
        protected = torch.ones_like(selected)
        if previous is not None:
            expected[:, :old_tokens] = previous.selected
            protected[:, :old_tokens] = previous.protected
        if not torch.equal(selected, expected):
            raise ValueError("native current mask disagrees with the preceding post-hook")
        call = 0 if previous is None else previous.call_index + 1
        epoch = -1 if previous is None else previous.selection_epoch
        result = self._snapshot(selected, protected, "attention_input", call, epoch)
        self.waiting_post = True
        return result

    def observe_post_hook(self, *, matured_start, matured_drop_mask, score_buffer_length: int, masked_indices=None):
        if not self.waiting_post or self.current is None:
            raise ValueError("a native Attention input must precede its post-hook")
        previous = self.current
        selected, protected = previous.selected.clone(), previous.protected.clone()
        if matured_drop_mask is not None:
            drop = matured_drop_mask.detach().cpu().bool()
            if drop.ndim == 3:
                if drop.shape[0] != 1:
                    raise ValueError("the first profile requires batch one")
                drop = drop[0]
            start = int(matured_start)
            end = start + drop.shape[1]
            if drop.shape[0] != self.heads or not torch.all(protected[:, start:end]):
                raise ValueError("native maturity must finalize previously protected records")
            selected[:, start:end] &= ~drop
            protected[:, start:end] = False
        expected_p = torch.zeros_like(protected)
        if score_buffer_length:
            expected_p[:, -int(score_buffer_length):] = True
        if not torch.equal(protected, expected_p):
            raise ValueError("post-hook protection differs from the native score buffer")
        if not torch.equal(selected, native_selected(masked_indices, self.heads, selected.shape[1])):
            raise ValueError("post-hook selected records differ from native masked indices")
        result = self._snapshot(selected, protected, "cache_commit", previous.call_index, previous.selection_epoch + 1)
        self.waiting_post = False
        return result


def audit_native_lifecycle_events(evidence, layer, *, steps=None, target_births=128):
    """Audit raw native events on CPU, including consumption after maturity.

    A DROP decision is consumed when the next Attention excludes that record;
    it does not mean the dropped K/V is read. Branch coverage counts decisions
    with a verified next Attention and is separate from chain completeness.
    No scores are evaluated here.
    """
    if evidence.get("profile") != NativeKVzapAdapter.profile:
        raise ValueError("lifecycle audit requires the native KVzap post-hook profile")
    window = int(evidence["window"])
    if window < 1 or target_births < 1:
        raise ValueError("window and target_births must be positive")
    frames = [frame for frame in evidence["frames"] if frame["layer"] == layer]
    if not frames or frames[0]["call_index"] != 0:
        raise ValueError("lifecycle audit requires the complete initial Prefill frame")
    steps = int(evidence.get("decode_steps", frames[-1]["call_index"]) if steps is None else steps)
    if steps < 0 or len(frames) < steps + 1:
        raise ValueError("lifecycle audit prefix exceeds the available real Decode frames")
    initial_tokens = int(frames[0].get("total_tokens", frames[0]["keys"].shape[2]))
    heads = frames[0]["keys"].shape[1]
    adapter = NativeKVzapAdapter(evidence["sequence_instance"], layer, heads)
    records = [dict(head=head, position=initial_tokens + birth - 1, expected_birth=birth,
                    birth=None, expected_mature=birth + window, mature=None,
                    expected_first_consumed=birth + window + 1, first_consumed=None, keep=None)
               for head in range(heads) for birth in range(1, target_births + 1)]
    for call, frame in enumerate(frames[:steps + 1]):
        if frame["call_index"] != call:
            raise ValueError("native lifecycle frames must have consecutive call indices")
        tokens = int(frame["total_tokens"] if "total_tokens" in frame else frame["keys"].shape[2])
        new_positions = torch.as_tensor(frame["new_positions"]).reshape(-1).cpu()
        if call and (tokens != initial_tokens + call or new_positions.tolist() != [tokens - 1]):
            raise ValueError("native Decode must create one record at the next original position")
        current = adapter.observe_attention(total_tokens=tokens, new_positions=new_positions,
                                            masked_indices=frame["masked_before"])
        if call and not bool(current.protected[:, -1].all() & current.selected[:, -1].all()):
            raise ValueError("a newly created native record must be protected and selected")
        if 1 <= call <= target_births:
            for head in range(heads):
                records[head * target_births + call - 1]["birth"] = call
        consumed_birth = call - window - 1
        if 1 <= consumed_birth <= target_births:
            for head in range(heads):
                record = records[head * target_births + consumed_birth - 1]
                position = record["position"]
                if (record["mature"] != call - 1 or record["keep"] is None or
                        bool(current.protected[head, position]) or
                        bool(current.selected[head, position]) != record["keep"]):
                    raise ValueError("next Attention does not consume the native maturity decision")
                record["first_consumed"] = call
        raw = frame["post_hook"]
        if int(raw["score_buffer_length"]) != min(window, tokens):
            raise ValueError("native post-hook protection does not match the declared window")
        post = adapter.observe_post_hook(**raw)
        if raw["matured_drop_mask"] is not None:
            drop = raw["matured_drop_mask"].detach().cpu().bool()
            if drop.ndim == 3:
                drop = drop[0]
            start = int(raw["matured_start"])
            for offset in range(drop.shape[1]):
                birth = start + offset - initial_tokens + 1
                if not 1 <= birth <= target_births:
                    continue
                for head in range(heads):
                    record = records[head * target_births + birth - 1]
                    keep = not bool(drop[head, offset])
                    position = record["position"]
                    if (record["birth"] != birth or call != record["expected_mature"] or
                            not bool(current.protected[head, position]) or
                            bool(post.protected[head, position]) or bool(post.selected[head, position]) != keep):
                        raise ValueError("raw native maturity differs from the record lifecycle boundary")
                    record.update(mature=call, keep=keep)
    per_head = []
    for head in range(heads):
        rows = records[head * target_births:(head + 1) * target_births]
        counts = {f"{label}_{kind}": sum(row["keep"] is keep and
                  (kind == "decisions" or row["first_consumed"] is not None) for row in rows)
                  for label, keep in (("keep", True), ("drop", False)) for kind in ("decisions", "consumed")}
        per_head.append({"head": head, **counts,
                         "missing_branches": [label.upper() for label in ("keep", "drop") if not counts[f"{label}_consumed"]]})
    missing = [label.upper() for label in ("keep", "drop") if not any(row[f"{label}_consumed"] for row in per_head)]
    consumed = sum(record["first_consumed"] is not None for record in records)
    return {"chain_status": "PASS" if consumed == len(records) else "INCOMPLETE",
            "layer": layer, "steps": steps, "window": window, "initial_tokens": initial_tokens,
            "target_births": target_births, "expected_target_records": len(records), "consumed_records": consumed,
            "global_both_branches": not missing, "global_missing_branches": missing,
            "per_head": per_head, "records": records}


@dataclass
class KVBackingView:
    view_id: int
    keys: torch.Tensor | None
    values: torch.Tensor | None
    positions: tuple[tuple[int, ...], ...]
    serials: tuple[tuple[int, ...], ...]
    packed: bool = False
    owner: bool = True
    task_refs: int = 0
    plan_refs: int = 0
    reader_refs: int = 0
    ready_event: object | None = None
    reclaimed: bool = False
    scope: tuple[str, int] | None = None

    @property
    def lengths(self):
        return tuple(map(len, self.positions))

    def head(self, head: int):
        if self.reclaimed:
            raise ValueError("backing has been reclaimed")
        if self.packed:
            start = sum(self.lengths[:head])
            end = start + self.lengths[head]
            return self.keys[start:end, 0], self.values[start:end, 0]
        return self.keys[0, head], self.values[0, head]


@dataclass
class PackingTask:
    task_id: tuple[str, int, int]
    snapshot: SparseKVStateDescriptor
    source: KVBackingView
    destination: KVBackingView
    indices: tuple[torch.Tensor, ...]
    state: str = "queued"


@dataclass(frozen=True)
class Completion:
    task_id: tuple[str, int, int]
    snapshot_version: int
    destination_id: int
    counts: tuple[int, ...]
    status: str = "WRITE_COMPLETE"


@dataclass
class AttentionReadPlan:
    plan_id: tuple[str, int, int]
    snapshot: SparseKVStateDescriptor
    backing: KVBackingView
    query_position: int
    visible: bool
    retired: bool = False
    readers: set[int] = field(default_factory=set)


class SoftwareReference:
    """One request/layer, out-of-place batches, explicit completion and readers.

    It owns reference copies, not the original model cache.  Reclaiming a view
    therefore proves reference lifetime correctness, not model-memory savings.
    """

    def __init__(self):
        self.views: dict[int, KVBackingView] = {}
        self.tasks: dict[tuple[str, int, int], PackingTask] = {}
        self.visible: set[tuple[str, int, int]] = set()
        self.current_plan: AttentionReadPlan | None = None
        self.reader_counter = 0
        self.last_published_version = -1
        self.scope: tuple[str, int] | None = None

    def bind_source(self, snapshot, keys, values):
        if keys.ndim != 4 or keys.shape != values.shape or keys.shape[0] != 1:
            raise ValueError("source K/V must be [1, KV heads, tokens, dim]")
        if keys.shape[1:3] != snapshot.selected.shape:
            raise ValueError("source does not cover the snapshot record domain")
        view = KVBackingView(
            len(self.views), keys.detach().clone(), values.detach().clone(),
            tuple(snapshot.original_positions for _ in range(keys.shape[1])),
            tuple(snapshot.record_serials for _ in range(keys.shape[1])),
            scope=(snapshot.sequence_instance, snapshot.layer),
        )
        if keys.is_cuda:
            view.ready_event = torch.cuda.Event()
            view.ready_event.record(torch.cuda.current_stream(keys.device))
        self.views[view.view_id] = view
        return view

    def prepare(self, snapshot, source, *, capacity_records=None):
        if source.reclaimed:
            raise ValueError("cannot queue a task against reclaimed source")
        scope = (snapshot.sequence_instance, snapshot.layer)
        if source.scope != scope or (self.scope is not None and scope != self.scope):
            raise ValueError("source and task belong to different request/layer scopes")
        if any(task.state in {"queued", "inflight", "complete", "failed"} for task in self.tasks.values()):
            raise ValueError("the first reference submits batches serially")
        self.scope = scope
        positions, serials, indices = [], [], []
        for head, keep in enumerate(snapshot.selected):
            selected = torch.where(keep)[0].tolist()
            wanted_serials = tuple(snapshot.record_serials[i] for i in selected)
            slots = {serial: i for i, serial in enumerate(source.serials[head])}
            try:
                indices.append(torch.tensor([slots[x] for x in wanted_serials], device=source.keys.device))
            except KeyError as error:
                raise ValueError("selected record lacks source backing") from error
            positions.append(tuple(snapshot.original_positions[i] for i in selected))
            if positions[-1] != tuple(source.positions[head][slots[x]] for x in wanted_serials):
                raise ValueError("source record identity and original position disagree")
            serials.append(wanted_serials)
        count = sum(map(len, positions))
        if capacity_records is not None and count > capacity_records:
            raise ValueError("destination capacity is insufficient")
        destination = KVBackingView(
            len(self.views), None, None, tuple(positions), tuple(serials), packed=True, owner=False,
            scope=scope,
        )
        self.views[destination.view_id] = destination
        task = PackingTask((*scope, len(self.tasks)), snapshot, source, destination, tuple(indices))
        source.task_refs += 1
        destination.task_refs += 1
        self.tasks[task.task_id] = task
        return task

    def execute(self, task):
        if task.state != "queued":
            raise ValueError("task must execute exactly once")
        if task.source.ready_event is not None:
            torch.cuda.current_stream(task.source.keys.device).wait_event(task.source.ready_event)
        task.state = "inflight"
        try:
            rows = [task.source.head(h) for h in range(len(task.indices))]
            task.destination.keys = torch.cat([k.index_select(0, i.long()) for (k, _), i in zip(rows, task.indices)]).unsqueeze(1)
            task.destination.values = torch.cat([v.index_select(0, i.long()) for (_, v), i in zip(rows, task.indices)]).unsqueeze(1)
            if task.destination.keys.is_cuda:
                event = torch.cuda.Event()
                event.record(torch.cuda.current_stream(task.destination.keys.device))
                event.synchronize()  # Functional reference; no latency claim.
                task.destination.ready_event = event
            task.state = "complete"
            return Completion(task.task_id, task.snapshot.version, task.destination.view_id, task.destination.lengths)
        except Exception:
            task.state = "failed"
            # Keep references: a failure alone is not proof that accesses drained.
            raise

    def make_visible(self, completion):
        task = self._match(completion)
        if task.destination.ready_event is not None:
            torch.cuda.current_stream(task.destination.keys.device).wait_event(task.destination.ready_event)
        self.visible.add(task.task_id)

    def _match(self, completion):
        task = self.tasks.get(completion.task_id)
        if (task is None or task.state != "complete" or completion.status != "WRITE_COMPLETE"
                or completion.snapshot_version != task.snapshot.version
                or completion.destination_id != task.destination.view_id
                or completion.counts != task.destination.lengths):
            raise ValueError("completion does not match this task/snapshot/layout/count")
        return task

    def publish(self, snapshot, completion, *, query_position, call_index):
        task = self._match(completion)
        if task.task_id not in self.visible:
            raise ValueError("destination is not consumer-visible")
        if snapshot is not task.snapshot or snapshot.boundary != "attention_input" or snapshot.call_index != call_index:
            raise ValueError("read plan must bind this call's complete Attention snapshot")
        if snapshot.version <= self.last_published_version:
            raise ValueError("an old snapshot cannot replace a newer read plan")
        if query_position != snapshot.original_positions[-1] or any(n == 0 for n in task.destination.lengths):
            raise ValueError("unsupported query boundary or empty head")
        if self.current_plan is not None:
            self.retire_current()
        plan = AttentionReadPlan(task.task_id, snapshot, task.destination, query_position, True)
        plan.backing.plan_refs += 1
        plan.backing.owner = True
        task.source.owner = False
        task.source.task_refs -= 1
        task.destination.task_refs -= 1
        task.state = "published"
        self.current_plan = plan
        self.last_published_version = snapshot.version
        return plan

    def begin_read(self, plan):
        if plan is not self.current_plan or plan.retired:
            raise ValueError("cannot launch a new reader on an old plan")
        token = self.reader_counter
        self.reader_counter += 1
        plan.readers.add(token)
        plan.backing.reader_refs += 1
        return token

    def end_read(self, plan, token):
        if token not in plan.readers:
            raise ValueError("reader is not active")
        if plan.backing.keys.is_cuda:
            event = torch.cuda.Event()
            event.record(torch.cuda.current_stream(plan.backing.keys.device))
            event.synchronize()
        plan.readers.remove(token)
        plan.backing.reader_refs -= 1
        if plan.retired and not plan.readers:
            plan.backing.plan_refs -= 1

    def retire_current(self):
        plan = self.current_plan
        if plan is None:
            return
        plan.retired = True
        plan.backing.owner = False
        if not plan.readers:
            plan.backing.plan_refs -= 1
        self.current_plan = None

    def reclaim(self, view):
        if view.owner or view.task_refs or view.plan_refs or view.reader_refs:
            raise ValueError("backing still has live ownership/task/plan/reader references")
        view.keys = view.values = None
        view.reclaimed = True
