"""One fixed-W128 score-ring update, after the current reader on its stream.

The caller owns lifecycle checks and binds CUDA BF16 [1, 8, 128] storage,
contiguous [1, 8, 1] scores/mature output and a bool DROP output. The bounded
frontend uses the original fixed threshold -4; no selection or publication is
performed early by this kernel.
"""
import triton
import triton.language as tl


@triton.jit(do_not_specialize=["cursor"])
def _mature(Window, Scores, Mature, Drop, cursor):
    head = tl.arange(0, 8)
    slot = head * 128 + cursor
    old = tl.load(Window + slot)
    new = tl.load(Scores + head)
    tl.store(Mature + head, old)
    # Strict comparison preserves equality-as-KEEP and NaN-as-not-DROP.
    # -4 is exactly representable in BF16 and FP32.
    tl.store(Drop + head, old.to(tl.float32) < -4.0)
    tl.store(Window + slot, new)


def mature(window, scores, mature_score, drop, cursor):
    """Update one time position for all heads; retain the caller's stream order."""
    _mature[(1,)](window, scores, mature_score, drop, cursor, num_warps=1)
