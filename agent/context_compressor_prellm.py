"""Pre-LLM summary skips for ContextCompressor: compact deterministically without calling a summary model."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any, Dict, List

from agent.model_metadata import estimate_messages_tokens_rough
from hermes_cli.config import cfg_get, load_config
from persistence.workers.vocabulary import FALLBACK_PROBE_AT_MODEL_CONFIG_KEY

logger = logging.getLogger(__name__)

# Skip the LLM call when the compressible middle is below this fraction of the
# threshold (and a prior ineffectiveness strike exists); dropping alone suffices.
# See #60451.
_FEASIBILITY_SKIP_MIDDLE_FRACTION = 0.10
# Opt-in ``compression.defer_when_middle_too_small``: a summary reclaims about this share of the middle.
_DEFER_ASSUMED_RECLAIM_RATIO = 0.5
# Within this fraction of the real window the defer is bypassed, so a small reclaim can still run.
_RECLAIM_DEFER_HARD_LIMIT_MARGIN = 0.10


class PreLlmSkipMixin:
    """Decides, before the summary call, whether compress() should skip the summary model."""

    _last_reclaim_deferred = False
    if TYPE_CHECKING:  # attributes the host class provides
        context_length: int
        max_tokens: int | None
        threshold_tokens: int
        quiet_mode: bool

        @staticmethod
        def _effective_input_window(context_length: int, max_tokens: int | None) -> int: ...

    def _set_fallback_probe_at(self, at: float) -> None:
        """Set the summary-model probe deadline, persisting on change only (0 = unarmed) so a rebuilt
        compressor resumes the bench window instead of restarting it (same contract as #100185)."""
        if at == self._fallback_probe_at:
            return
        self._fallback_probe_at = at
        self._durable_write(
            "patch_session_model_config", "summary-model probe deadline", {FALLBACK_PROBE_AT_MODEL_CONFIG_KEY: at or None},
        )

    def _load_fallback_probe_at(self) -> None:
        self._load_durable(
            "_fallback_probe_at", "get_session_model_config_value", "summary-model probe deadline",
            float, 0.0, FALLBACK_PROBE_AT_MODEL_CONFIG_KEY, 0.0,
        )

    def _fallback_streak_skip(self, telemetry: dict[str, Any]) -> bool:
        """Pre-LLM skip while two summaries in a row fell back: compact deterministically instead of
        paying for a summary model that keeps failing (#63008). One probe per recovery window; a
        healthy summary resets the streak, another fallback benches it again."""
        if self._fallback_compression_streak < 2:
            self._set_fallback_probe_at(0.0)
            return False
        # Wall clock: the deadline is persisted on the session row so a gateway rebuild resumes the window.
        now = time.time()
        if self._fallback_probe_at and now >= self._fallback_probe_at:
            self._set_fallback_probe_at(0.0)
            if not self.quiet_mode:
                logger.info(
                    "Compression: probing the summary model again after %d fallback summaries in a row",
                    self._fallback_compression_streak,
                )
            return False
        if not self._fallback_probe_at or self._fallback_probe_at - now > self._ANTI_THRASH_RECOVERY_SECONDS:
            self._set_fallback_probe_at(now + self._ANTI_THRASH_RECOVERY_SECONDS)
        self._last_feasibility_skip = True
        telemetry["failure_class"] = "summary_model_benched"
        if not self.quiet_mode:
            logger.warning(
                "Compression: %d fallback summaries in a row — skipping LLM summarization, proceeding with "
                "deterministic message dropping. Next summary-model probe in %.0fs.",
                self._fallback_compression_streak, max(0.0, self._fallback_probe_at - now),
            )
        return True

    def _feasibility_skip(
        self, telemetry: dict[str, Any], turns_to_summarize: list[dict[str, Any]],
        compress_start: int, compress_end: int,
    ) -> bool:
        """Pre-LLM skip after a real-usage ineffectiveness strike (reads the counter, never writes)."""
        if self._ineffective_compression_count < 1:
            return False
        # Reuse the telemetry estimate so log and telemetry agree; None means the regions helper
        # no-op'd (0 is valid).
        middle_tokens = telemetry.get("middle_window_tokens")
        middle_tokens = estimate_messages_tokens_rough(turns_to_summarize) if middle_tokens is None else middle_tokens
        if middle_tokens >= int(self.threshold_tokens * _FEASIBILITY_SKIP_MIDDLE_FRACTION):
            return False
        self._last_feasibility_skip = True
        self._prellm_skip_count += 1
        telemetry["prellm_skip_count"] = self._prellm_skip_count
        if not self.quiet_mode:
            logger.warning(
                "Compression: middle section (%d tokens at indices %d-%d) is below %.0f%% of threshold (%d tokens) — "
                "skipping LLM summarization, proceeding with deterministic message dropping. prellm_skip_count=%d",
                middle_tokens, compress_start, compress_end,
                _FEASIBILITY_SKIP_MIDDLE_FRACTION * 100,
                self.threshold_tokens, self._prellm_skip_count,
            )
        return True

    def _reclaim_defer_hard_limit(self) -> int:
        """Tokens at or above which the expected-savings defer is bypassed."""
        window = self._effective_input_window(self.context_length, self.max_tokens)
        return int(window * (1.0 - _RECLAIM_DEFER_HARD_LIMIT_MARGIN))

    def _expected_savings_defer(
        self, telemetry: dict[str, Any], turns_to_summarize: list[dict[str, Any]],
        compress_start: int, compress_end: int, current_tokens: int | None,
    ) -> bool:
        """Opt-in: defer a pass whose middle cannot cover the over-threshold deficit, before any summary call.

        Unlike ``_feasibility_skip`` this runs on the first attempt, and it drops nothing: the caller returns
        the transcript unchanged. Inert below the trigger, with an unknown token count, and near the hard limit.
        """
        self._last_reclaim_deferred = False
        try:
            enabled = bool(cfg_get(load_config(), "compression", "defer_when_middle_too_small", default=False))
        except Exception:  # health: allow BLE001 -- best-effort fork boundary: a failure falls back to the documented default
            enabled = False
        if not enabled or current_tokens is None or current_tokens < self.threshold_tokens:
            return False
        if current_tokens >= self._reclaim_defer_hard_limit():
            return False
        middle_tokens = telemetry.get("middle_window_tokens")
        middle_tokens = estimate_messages_tokens_rough(turns_to_summarize) if middle_tokens is None else middle_tokens
        deficit = current_tokens - self.threshold_tokens
        if middle_tokens * _DEFER_ASSUMED_RECLAIM_RATIO >= deficit:
            return False
        self._last_reclaim_deferred = True
        telemetry["reclaim_deferred"] = True
        telemetry["failure_class"] = "reclaim_deferred"
        if not self.quiet_mode:
            logger.info(
                "Compression deferred: middle (%d tokens at indices %d-%d) cannot cover the %d-token deficit "
                "over the %d-token threshold.",
                middle_tokens, compress_start, compress_end, deficit, self.threshold_tokens,
            )
        return True
