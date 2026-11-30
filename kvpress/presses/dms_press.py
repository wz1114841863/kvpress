# SPDX-FileCopyrightText: Copyright (c) 1993-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from dataclasses import dataclass, field
from typing import Callable, Optional

import torch
import torch.nn as nn

from kvpress.presses.base_press import BasePress, is_prefilling
from kvpress.presses.scorer_press import ScorerPress
from kvpress.utils import extract_keys_and_values


@dataclass
class DMSPress(BasePress):
    """
    Based on Dynamic Memory Sparsification (DMS, https://arxiv.org/abs/2506.05345) inference.
    Wraps a ScorerPress and evicts keys/values with scores below a given threshold.
    This press implements a dense-prefill version of DMS, not the sparse-prefill version,
    and does not include the trained evictors from the paper.
    For a faithful implementation, please refer to https://huggingface.co/nvidia/Qwen3-8B-DMS-8x or
    https://github.com/NVIDIA/Model-Optimizer/tree/main/experimental/dms

    Unlike most presses that use a fixed compression_ratio, DMSPress uses a score threshold
    to determine which KV pairs to evict. This allows for adaptive compression where the actual
    compression ratio depends on the input content.

    Importantly, this press can be used both during prefilling and during decoding (if decoding=True).

    A sliding window protects the most recent tokens from eviction, ensuring that recently
    generated tokens are always available for attention.

    Parameters
    ----------
    press : ScorerPress
        The underlying scorer press used to compute importance scores for each token.
    threshold : float, optional
        Tokens with scores below this threshold are evicted. The optimal threshold
        depends on the scorer press being used.
    sliding_window_size : int, default=128
        Number of recent tokens protected from eviction.
    decoding : bool, default=False
        If True, compression is also applied during the decoding phase (token generation).
        If False, compression only occurs during prefill.
    trace_callback : callable, optional
        Debug/instrumentation callback invoked after each scored layer call. It is disabled
        by default. Tensor copies and serialization are the callback's responsibility.
    device_callback : callable, optional
        Current final DROP publication for the bounded contiguous native-cache profile.
        Receives existing device tensors and shape-derived host metadata, without the
        trace callback's scalar readbacks or extra predicted-DROP computation. This
        does not remove native is_prefilling or mask-maintenance synchronization.
    stage_callback : callable, optional
        Observation only: called with (layer_idx, stage, "begin"/"end"). Stages are
        setup, predictor, maturity, native_mask_maintenance and native_ratio. Callback
        dispatch/publication and the optional legacy trace are outside these stages.
    decode_drop_output : callable, optional
        Research-only destination for the final one-record Decode comparison.
        Receives (layer_idx, matured_scores), returns a stable bool Tensor or None
        for an unadapted layer. Requires no drop_mask_transform. Its owner must
        order old readers before overwriting; Prefill uses the native allocation.
    selection_frontends : dict, optional
        Research-only per-layer prepared scorer/window adapter for a single contiguous
        request. Default is empty. Native mask/ratio and publication remain below;
        an adapted scores_buffer is a physical ring, with its cursor owned by the adapter.
    native_mask_disabled_layers : set, optional
        Explicit research consumer takeover. These layers still select and publish
        DROP, but do not build the native cumulative mask or its ratio statistic.
        Their caller must supply sparse Attention instead of the native fake-key path.
    """

    press: ScorerPress
    threshold: Optional[float] = None
    sliding_window_size: int = 128
    decoding: bool = False
    trace_callback: Optional[Callable[..., None]] = field(default=None, repr=False, compare=False)
    drop_mask_transform: Optional[Callable[[torch.Tensor, float, int], torch.Tensor]] = field(
        default=None, repr=False, compare=False
    )
    device_callback: Optional[Callable[..., None]] = field(default=None, repr=False, compare=False)
    stage_callback: Optional[Callable[[int, str, str], None]] = field(default=None, repr=False, compare=False)
    # Optional final Decode comparison destination. Prefill and default behavior stay native.
    decode_drop_output: Optional[Callable[[int, torch.Tensor], Optional[torch.Tensor]]] = field(
        default=None, repr=False, compare=False
    )
    selection_frontends: dict = field(default_factory=dict, repr=False, compare=False)
    native_mask_disabled_layers: set[int] = field(default_factory=set, repr=False, compare=False)
    scores_buffer: dict[int, torch.Tensor] = field(default_factory=dict, init=False, repr=False)
    compression_ratios: dict[int, float] = field(default_factory=dict, init=False, repr=False)

    def post_init_from_model(self, model):
        self.press.post_init_from_model(model)

    @property
    def compression_ratio(self):
        """Average compression ratio across all layers (computed after forward pass)."""
        assert len(self.compression_ratios) > 0, "Forward pass must be run to compute the compression ratio"
        return sum(self.compression_ratios.values()) / len(self.compression_ratios)

    @compression_ratio.setter
    def compression_ratio(self, value):
        """Compression ratio is read-only since it depends on threshold and input content."""
        raise AttributeError(f"compression ratio cannot be set for {type(self).__name__}")

    def forward_hook(self, module: nn.Module, input: list[torch.Tensor], kwargs: dict, output: list):
        # These optional observations do not select, move or read back tensor data.
        layer_idx: int = module.layer_idx  # type: ignore[assignment]
        stage = self.stage_callback
        if stage is not None:
            stage(layer_idx, "setup", "begin")
        hidden_states = kwargs["hidden_states"]
        cache = kwargs["past_key_values"]
        q_len = hidden_states.shape[1]
        frontend = self.selection_frontends.get(layer_idx)
        if frontend is None:
            cache_len = kwargs["cache_position"][-1] + 1
            prefilling = is_prefilling(kwargs["cache_position"], q_len)
        else:
            cache_len, prefilling = frontend.begin(hidden_states)

        # Reset the scores buffer and compression ratios if we are in prefilling
        if prefilling and (layer_idx == 0):
            self.scores_buffer.clear()
            self.compression_ratios.clear()

        # Skip compression during decoding if not enabled
        if not prefilling and not self.decoding:
            if stage is not None:
                stage(layer_idx, "setup", "end")
            return output

        # Compute importance scores for the new tokens using the underlying scorer press
        keys, values = extract_keys_and_values(cache, layer_idx)
        if stage is not None:
            stage(layer_idx, "setup", "end")
            stage(layer_idx, "predictor", "begin")
        if frontend is None:
            scores = self.press.score(module, hidden_states, keys[:, :, -q_len:], values[:, :, -q_len:], None, kwargs)
        else:
            scores = frontend.score(module, hidden_states, keys, values, kwargs)
        if stage is not None:
            stage(layer_idx, "predictor", "end")
            stage(layer_idx, "maturity", "begin")

        if frontend is not None:
            matured_scores, matured_drop_mask, matured_start = frontend.mature(scores)
            self.scores_buffer[layer_idx] = frontend.window
        else:
            # Accumulate scores in the buffer: reset during prefill, append during decoding
            if prefilling:
                self.scores_buffer[layer_idx] = scores
            else:
                self.scores_buffer[layer_idx] = torch.cat([self.scores_buffer[layer_idx], scores], dim=-1)

            matured_scores = None
            matured_drop_mask = None
            matured_start = None

            # Once the buffer exceeds the sliding window, evict tokens with low scores
            if self.scores_buffer[layer_idx].shape[-1] > self.sliding_window_size:
                n_to_evict = self.scores_buffer[layer_idx].shape[-1] - self.sliding_window_size
                scores_to_evict = self.scores_buffer[layer_idx][..., :n_to_evict]
                self.scores_buffer[layer_idx] = self.scores_buffer[layer_idx][..., n_to_evict:]
                matured_scores = scores_to_evict
                if not prefilling and self.decode_drop_output is not None:
                    if self.drop_mask_transform is not None or q_len != 1 or n_to_evict != 1:
                        raise ValueError("fixed DROP output requires one final native Decode decision without transform")
                    matured_drop_mask = self.decode_drop_output(layer_idx, scores_to_evict)
                    if matured_drop_mask is None:
                        matured_drop_mask = scores_to_evict < self.threshold
                    else:
                        if (matured_drop_mask.shape != scores_to_evict.shape or matured_drop_mask.dtype != torch.bool
                                or matured_drop_mask.device != scores_to_evict.device):
                            raise ValueError("fixed DROP output shape/dtype/device differs")
                        torch.lt(scores_to_evict, self.threshold, out=matured_drop_mask)
                else:
                    matured_drop_mask = scores_to_evict < self.threshold
                matured_start = cache_len - scores_to_evict.shape[2] - self.sliding_window_size
                if self.drop_mask_transform is not None:
                    transformed = self.drop_mask_transform(scores_to_evict, float(self.threshold), int(matured_start))
                    if transformed.shape != matured_drop_mask.shape or transformed.dtype != torch.bool:
                        raise ValueError("DMS drop_mask_transform must return a boolean tensor matching matured scores")
                    matured_drop_mask = transformed

        if stage is not None:
            stage(layer_idx, "maturity", "end")
        native_mask_enabled = layer_idx not in self.native_mask_disabled_layers
        if native_mask_enabled:
            self._maintain_native_mask(module, keys, matured_drop_mask, matured_start, stage)
        elif getattr(module, "masked_key_indices", None) is not None:
            raise ValueError("mask-free consumer must start from a fresh native mask state")

        if self.device_callback is not None:
            # A prepared frontend tracks original positions independently of
            # storage: a backend-owned Decode cache may expose only current KV.
            # Its begin() returns an int, without a cache_position GPU readback.
            extent = keys.shape[2] if frontend is None else cache_len
            self.device_callback(
                layer_idx=layer_idx,
                prefilling=prefilling,
                cache_len=extent,
                q_len=q_len,
                matured_start=(None if matured_drop_mask is None else
                               extent - matured_drop_mask.shape[-1] - self.sliding_window_size),
                matured_drop_mask=matured_drop_mask,
                score_buffer_length=self.scores_buffer[layer_idx].shape[-1],
            )

        if self.trace_callback is not None:
            cache_len_int = int(cache_len.item() if isinstance(cache_len, torch.Tensor) else cache_len)
            matured_start_int = (
                None
                if matured_start is None
                else int(matured_start.item() if isinstance(matured_start, torch.Tensor) else matured_start)
            )
            n_masked = (None if not native_mask_enabled else
                        0 if module.masked_key_indices is None else len(module.masked_key_indices[0]))
            self.trace_callback(
                layer_idx=layer_idx,
                prefilling=prefilling,
                cache_len=cache_len_int,
                q_len=q_len,
                score_start=cache_len_int - q_len,
                scores=scores,
                predicted_drop_mask=scores < self.threshold,
                threshold=float(self.threshold),
                matured_start=matured_start_int,
                matured_scores=matured_scores,
                matured_drop_mask=matured_drop_mask,
                score_buffer_length=self.scores_buffer[layer_idx].shape[-1],
                cumulative_masked_tokens=n_masked,
                compression_ratio=self.compression_ratios[layer_idx] if native_mask_enabled else None,
            )

        return output

    def _maintain_native_mask(self, module, keys, matured_drop_mask, matured_start, stage):
        """Native fake-key consumer support; not the algorithm's DROP decision."""
        layer_idx = module.layer_idx
        if stage is not None:
            stage(layer_idx, "native_mask_maintenance", "begin")
        if matured_drop_mask is not None:
            # Find tokens below threshold: returns (batch_idx, head_idx, token_idx) tuples
            new_masked_key_indices = list(torch.where(matured_drop_mask))

            if len(new_masked_key_indices[0]) > 0:
                # Convert buffer-relative indices to cache-absolute indices
                # During prefill shift=0; during decoding we offset by the number of previously processed tokens
                new_masked_key_indices[-1] += matured_start

                # Merge new masked indices with existing ones
                if module.masked_key_indices is None:
                    module.masked_key_indices = new_masked_key_indices  # type: ignore[assignment]
                else:
                    module.masked_key_indices = list(  # type: ignore[assignment]
                        torch.cat([i, new_i]) for i, new_i in zip(module.masked_key_indices, new_masked_key_indices)
                    )

        if stage is not None:
            stage(layer_idx, "native_mask_maintenance", "end")
            stage(layer_idx, "native_ratio", "begin")
        # Track compression ratio as the fraction of masked tokens
        if module.masked_key_indices is not None:
            bsz, num_key_value_heads, cache_len, _ = keys.shape
            n_masked = len(module.masked_key_indices[0])  # type: ignore[index]
            self.compression_ratios[layer_idx] = n_masked / (bsz * num_key_value_heads * cache_len)
        else:
            self.compression_ratios[layer_idx] = 0
        if stage is not None:
            stage(layer_idx, "native_ratio", "end")
