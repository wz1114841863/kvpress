"""C candidate: write one new row/head, then publish lengths on the same stream.

The 129-entry map identifies recent records, not a 129-token protection policy.
KEEP appends; DROP reuses exactly its predecessor post's mature record slot.
"""
import triton
import triton.language as tl


@triton.jit
def _write(K, V, Position, Bases, Lengths, Recent, Keep, NewK, NewV, NextPosition,
           INITIAL: tl.constexpr, D: tl.constexpr):
    head = tl.program_id(0)
    position = tl.load(NextPosition)
    ring = (position - (INITIAL - 128)) % 129
    keep = tl.load(Keep + head)
    length = tl.load(Lengths + head)
    # U1 is all KEEP; its not-yet-populated map entry must never be read.
    old_slot = tl.load(Recent + head * 129 + ring, mask=~keep, other=0)
    slot = tl.where(keep, length, old_slot)
    row = tl.load(Bases + head) + slot
    col = tl.arange(0, D)
    tl.store(K + row * D + col, tl.load(NewK + head * D + col))
    tl.store(V + row * D + col, tl.load(NewV + head * D + col))
    tl.store(Position + row, position)
    tl.store(Recent + head * 129 + ring, slot.to(tl.int64))


@triton.jit
def _publish(Lengths, Keep, NextPosition, HEADS: tl.constexpr):
    head = tl.arange(0, HEADS)
    tl.store(Lengths + head, tl.load(Lengths + head) + tl.load(Keep + head).to(tl.int32))
    tl.store(NextPosition, tl.load(NextPosition) + 1)


def write(state, keys, values, position):
    _write[(state.heads,)](state.keys, state.values, state.position_pool,
        state.row_bases_cuda, state.lengths_cuda, state.recent_slots_cuda, state.keep_cuda,
        keys, values, position, INITIAL=state.initial_tokens, D=128, num_warps=4)


def publish(state, position):
    _publish[(1,)](state.lengths_cuda, state.keep_cuda, position, HEADS=8, num_warps=4)
