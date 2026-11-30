"""Three kernels for the fixed P256/W128, H8/D128 local update.

No page allocation, selection or Attention lives here. All launches use the
caller's current stream. The first two kernels only read the old counts; the
third publishes new counts after all data and identity writes have completed.
"""

import triton
import triton.language as tl


@triton.jit
def _stage_drop(K, V, Position, Bases, Cold, Tail, Keep, ScratchK, ScratchV,
                ScratchPosition, D: tl.constexpr, BLOCK: tl.constexpr):
    tile, head = tl.program_id(0), tl.program_id(1)
    drop = tl.load(Keep + head) == 0
    if drop:
        length = tl.load(Cold + head) + tl.load(Tail + head)
        source = tl.load(Bases + head) + length - 128
        x = tile * BLOCK + tl.arange(0, BLOCK)
        valid = x < 128 * D
        address = (source + x // D) * D + x % D
        scratch = head * 128 * D + x
        tl.store(ScratchK + scratch, tl.load(K + address, valid, other=0), valid)
        tl.store(ScratchV + scratch, tl.load(V + address, valid, other=0), valid)
        if tile == 0:
            row = tl.arange(0, 128)
            tl.store(ScratchPosition + head * 128 + row, tl.load(Position + source + row))


@triton.jit(do_not_specialize=["new_position"])
def _write_append(K, V, Position, Bases, Cold, Tail, Keep, ScratchK, ScratchV,
                  ScratchPosition, NewK, NewV, new_position, D: tl.constexpr, BLOCK: tl.constexpr,
                  DEVICE_POSITION: tl.constexpr = False):
    tile, head = tl.program_id(0), tl.program_id(1)
    drop = (tl.load(Keep + head) == 0).to(tl.int32)
    length = tl.load(Cold + head) + tl.load(Tail + head)
    base = tl.load(Bases + head)
    if drop:
        x = tile * BLOCK + tl.arange(0, BLOCK)
        valid = x < 128 * D
        destination = (base + length - 129 + x // D) * D + x % D
        scratch = head * 128 * D + x
        tl.store(K + destination, tl.load(ScratchK + scratch, valid, other=0), valid)
        tl.store(V + destination, tl.load(ScratchV + scratch, valid, other=0), valid)
    if tile == 0:
        # Append is beyond the shifted destination range, so other tiles
        # cannot race with it. The position sidecar also has one writer/head.
        col = tl.arange(0, D)
        destination = base + length - drop
        tl.store(K + destination * D + col, tl.load(NewK + head * D + col))
        tl.store(V + destination * D + col, tl.load(NewV + head * D + col))
        if drop:
            row = tl.arange(0, 128)
            tl.store(Position + base + length - 129 + row,
                     tl.load(ScratchPosition + head * 128 + row))
        if DEVICE_POSITION:
            position = tl.load(new_position)
        else:
            position = new_position
        tl.store(Position + destination, position.to(tl.int64))


@triton.jit
def _commit_counts(Cold, Tail, Keep, Lengths, Promoted, HEADS: tl.constexpr,
                   NextPosition=None, DEVICE_POSITION: tl.constexpr = False):
    head = tl.arange(0, HEADS)
    cold, tail = tl.load(Cold + head), tl.load(Tail + head)
    drop = (tl.load(Keep + head) == 0).to(tl.int32)
    count = tail - drop + 1
    promoted = ((count - 129) // 256) * 256
    tl.store(Cold + head, cold + promoted)
    tl.store(Tail + head, count - promoted)
    tl.store(Lengths + head, cold + count)
    tl.store(Promoted + head, promoted)
    if DEVICE_POSITION:
        # This kernel has one program. The scalar store has one writer, after
        # the preceding write kernel has consumed the previous position.
        position = tl.load(NextPosition)
        tl.store(NextPosition, position + 1)


def stage_drop(state):
    _stage_drop[(64, state.heads)](
        state.keys, state.values, state.position_pool, state.row_bases_cuda,
        state.cold_counts_cuda, state.tail_counts_cuda, state.keep_cuda,
        state.scratch_keys, state.scratch_values, state.scratch_positions,
        D=128, BLOCK=256, num_warps=4)


def write_append(state, new_keys, new_values, new_position):
    _write_append[(64, state.heads)](
        state.keys, state.values, state.position_pool, state.row_bases_cuda,
        state.cold_counts_cuda, state.tail_counts_cuda, state.keep_cuda,
        state.scratch_keys, state.scratch_values, state.scratch_positions,
        new_keys, new_values, new_position, D=128, BLOCK=256, num_warps=4)


def commit_counts(state):
    _commit_counts[(1,)](state.cold_counts_cuda, state.tail_counts_cuda, state.keep_cuda,
                         state.lengths_cuda, state._last_promoted_cuda, HEADS=8, num_warps=4)


def write_append_device(state, new_keys, new_values, position_cuda):
    _write_append[(64, state.heads)](
        state.keys, state.values, state.position_pool, state.row_bases_cuda,
        state.cold_counts_cuda, state.tail_counts_cuda, state.keep_cuda,
        state.scratch_keys, state.scratch_values, state.scratch_positions,
        new_keys, new_values, position_cuda, D=128, BLOCK=256,
        DEVICE_POSITION=True, num_warps=4)


def commit_counts_device(state, position_cuda):
    _commit_counts[(1,)](state.cold_counts_cuda, state.tail_counts_cuda, state.keep_cuda,
                         state.lengths_cuda, state._last_promoted_cuda, HEADS=8,
                         NextPosition=position_cuda, DEVICE_POSITION=True, num_warps=4)


@triton.jit
def _full_append(Pool, New, NextPosition, CAPACITY: tl.constexpr, D: tl.constexpr):
    head = tl.program_id(0)
    col = tl.arange(0, D)
    position = tl.load(NextPosition)
    tl.store(Pool + (head * CAPACITY + position) * D + col, tl.load(New + head * D + col))


@triton.jit
def _full_commit(Lengths, NextPosition, HEADS: tl.constexpr):
    position = tl.load(NextPosition) + 1
    tl.store(Lengths + tl.arange(0, HEADS), position.to(tl.int32))
    tl.store(NextPosition, position)


def full_append(pool, new, position_cuda, capacity):
    """One K or V append; Full keeps separate K/V launches for the ABI control."""
    _full_append[(8,)](pool, new, position_cuda, CAPACITY=capacity, D=128, num_warps=4)


def full_commit(state, position_cuda):
    _full_commit[(1,)](state.lengths_cuda, position_cuda, HEADS=8, num_warps=4)
