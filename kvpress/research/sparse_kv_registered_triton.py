"""A replay producer: fill fixed inputs, never select or update KV records."""
import triton
import triton.language as tl


@triton.jit
def _fill(Sources, Decisions, Position, Q, K, V, Keep,
          INITIAL: tl.constexpr, QNUM: tl.constexpr, KVNUM: tl.constexpr,
          SPARSE: tl.constexpr, BLOCK: tl.constexpr):
    # Position is advanced only by the unchanged backend's publication kernel.
    # Thus U(t) reads exactly row t-1, including during Graph replay.
    row = tl.load(Position) - INITIAL
    metadata = Sources + row * 5
    pid = tl.program_id(0)
    lane = tl.arange(0, BLOCK)
    qblocks: tl.constexpr = triton.cdiv(QNUM, BLOCK)
    kvblocks: tl.constexpr = triton.cdiv(KVNUM, BLOCK)
    if pid < qblocks:
        index = pid * BLOCK + lane
        source = tl.load(metadata).to(tl.pointer_type(tl.bfloat16))
        offset = (index // 128) * tl.load(metadata + 3) + (index % 128) * tl.load(metadata + 4)
        tl.store(Q + index, tl.load(source + offset, index < QNUM, other=0), index < QNUM)
    elif pid < qblocks + kvblocks:
        index = (pid - qblocks) * BLOCK + lane
        source = tl.load(metadata + 1).to(tl.pointer_type(tl.bfloat16))
        tl.store(K + index, tl.load(source + index, index < KVNUM, other=0), index < KVNUM)
    else:
        index = (pid - qblocks - kvblocks) * BLOCK + lane
        source = tl.load(metadata + 2).to(tl.pointer_type(tl.bfloat16))
        tl.store(V + index, tl.load(source + index, index < KVNUM, other=0), index < KVNUM)
    if SPARSE:
        if pid == 0:
            head = tl.arange(0, 8)
            decision = tl.load(Decisions + row * 8 + head)
            tl.store(Keep + head, tl.where(row == 0, True, decision))


def fill(context):
    qnum, kvnum = context.query_slot.numel(), context.key_slot.numel()
    block = 1024
    _fill[(triton.cdiv(qnum, block) + 2 * triton.cdiv(kvnum, block),)](
        context.source_table, context.keep_tape, context.position_cuda,
        context.query_slot, context.key_slot, context.value_slot,
        None if context.full else context.state.keep_cuda,
        INITIAL=context.initial_tokens, QNUM=qnum, KVNUM=kvnum,
        SPARSE=not context.full, BLOCK=block, num_warps=4)
