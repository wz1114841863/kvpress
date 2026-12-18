"""Fill fixed execution slots from the current GPU inputs in one kernel.

The caller owns shape, stream and source-lifetime checks. This supply kernel
accepts current tensor pointers directly; production has no future source/KEEP table,
does not make a selection, and does not update the KV cache or its position.
The explicitly bound P4_graph diagnostic additionally stages a recorded current
DROP after latching its predecessor. Production execution never binds a tape.
"""
import triton
import triton.language as tl


@triton.jit(do_not_specialize=["Q_HEAD_STRIDE", "Q_DIM_STRIDE", "K_HEAD_STRIDE", "K_DIM_STRIDE",
                             "V_HEAD_STRIDE", "V_DIM_STRIDE", "DROP_HEAD_STRIDE"])
def _fill_current(SourceQ, SourceK, SourceV, Drop, Position, Q, K, V, Keep, DropTape,
                  Q_HEAD_STRIDE, Q_DIM_STRIDE, K_HEAD_STRIDE, K_DIM_STRIDE,
                  V_HEAD_STRIDE, V_DIM_STRIDE, DROP_HEAD_STRIDE,
                  INITIAL: tl.constexpr, QNUM: tl.constexpr, KVNUM: tl.constexpr,
                  SPARSE: tl.constexpr, STAGE_DROP: tl.constexpr, BLOCK: tl.constexpr):
    pid = tl.program_id(0)
    lane = tl.arange(0, BLOCK)
    qblocks: tl.constexpr = triton.cdiv(QNUM, BLOCK)
    kvblocks: tl.constexpr = triton.cdiv(KVNUM, BLOCK)
    if pid < qblocks:
        index = pid * BLOCK + lane
        offset = (index // 128) * Q_HEAD_STRIDE + (index % 128) * Q_DIM_STRIDE
        tl.store(Q + index, tl.load(SourceQ + offset, index < QNUM, other=0), index < QNUM)
    elif pid < qblocks + kvblocks:
        index = (pid - qblocks) * BLOCK + lane
        offset = (index // 128) * K_HEAD_STRIDE + (index % 128) * K_DIM_STRIDE
        tl.store(K + index, tl.load(SourceK + offset, index < KVNUM, other=0), index < KVNUM)
    else:
        index = (pid - qblocks - kvblocks) * BLOCK + lane
        offset = (index // 128) * V_HEAD_STRIDE + (index % 128) * V_DIM_STRIDE
        tl.store(V + index, tl.load(SourceV + offset, index < KVNUM, other=0), index < KVNUM)
    if SPARSE:
        if pid == 0:
            head = tl.arange(0, 8)
            # U1 has no predecessor Decode decision. Its placeholder is never
            # read; subsequent calls consume the original post(t-1) GPU DROP.
            has_drop = tl.load(Position) > INITIAL
            drop = tl.load(Drop + head * DROP_HEAD_STRIDE, mask=has_drop, other=False)
            tl.store(Keep + head, ~drop)
            if STAGE_DROP:
                # One lane per head reads the old outlet before overwriting it.
                # Only Keep is consumed by KV update; post publication remains
                # in the original Hook. Position advances later in the Graph.
                row = tl.load(Position) - INITIAL
                current = tl.load(DropTape + row * 8 + head)
                tl.store(Drop + head * DROP_HEAD_STRIDE, current)


def fill(context, query, keys, values, drop=None):
    """Launch current QKV/decision supply before the unchanged backend Graph.

    Inputs are BF16 [1, heads, 1, 128]; head/channel strides may differ for each
    tensor. Sparse DROP is bool [1, 8, 1], except U1 uses a masked placeholder.
    Runtime guarantees that only U1 omits DROP and all sources remain valid
    through this same-stream read. Full never consumes a Sparse decision.
    """
    qnum, kvnum = context.query_slot.numel(), context.key_slot.numel()
    block = 1024
    decision = None if context.full else (context.first_keep_cuda if drop is None else drop)
    tape = getattr(context, "diagnostic_drop_tape", None)
    _fill_current[(triton.cdiv(qnum, block) + 2 * triton.cdiv(kvnum, block),)](
        query, keys, values, decision, context.position_cuda,
        context.query_slot, context.key_slot, context.value_slot,
        None if context.full else context.state.keep_cuda, tape,
        query.stride(1), query.stride(3), keys.stride(1), keys.stride(3),
        values.stride(1), values.stride(3), 1 if drop is None else drop.stride(1),
        INITIAL=context.initial_tokens, QNUM=qnum, KVNUM=kvnum,
        SPARSE=not context.full, STAGE_DROP=tape is not None, BLOCK=block, num_warps=4)
