"""Tests of the opt-in compression defer (finding 67358932c1b4), through ``ContextCompressor.compress``.

``compression.defer_when_middle_too_small`` (default off): when the compressible middle, at half reclaim,
cannot cover the tokens over the threshold, compress() returns the transcript unchanged and makes no
summary call. The tests show:
 - key on, small middle: transcript unchanged, no aux call, no strike, ``_last_reclaim_deferred`` set;
 - key off (default): the same transcript runs the summary call;
 - key on: a forced run, a count near the hard limit, a count under the trigger, and a small deficit
   do not defer.
"""
from unittest.mock import patch

from agent.context_compressor import ContextCompressor
from hermes_cli.config_defaults import DEFAULT_CONFIG

THRESHOLD = 40000
OVER_TRIGGER = 45000


def _compressor():
    with patch("agent.context_compressor.get_model_context_length", return_value=100000):
        c = ContextCompressor(model="test/model", threshold_percent=0.85, protect_first_n=2, protect_last_n=2, quiet_mode=True)
        _ = c.context_length
    c.threshold_tokens = THRESHOLD
    return c


def _small_middle():
    msgs = [{"role": "system", "content": "system prompt"}]
    for i in range(6):
        msgs.append({"role": "user", "content": f"eq{i}"})
        msgs.append({"role": "assistant", "content": "e" * 300})
    for i in range(2):
        msgs.append({"role": "user", "content": f"rq{i}"})
        msgs.append({"role": "assistant", "content": "r" * 24000})
    return msgs


def _run(enabled, **kwargs):
    c = _compressor()
    msgs = _small_middle()
    cfg = {"compression": {"defer_when_middle_too_small": enabled}}
    kwargs.setdefault("current_tokens", OVER_TRIGGER)
    with patch("agent.context_compressor_prellm.load_config", return_value=cfg), \
            patch.object(c, "_generate_summary", return_value="LLM summary") as gen:
        out = c.compress(list(msgs), **kwargs)
    return c, msgs, out, gen


def test_default_is_off():
    assert DEFAULT_CONFIG["compression"]["defer_when_middle_too_small"] is False


def test_on_defers_small_middle_without_aux_call():
    c, msgs, out, gen = _run(True)
    gen.assert_not_called()
    assert out == msgs
    assert c._last_reclaim_deferred is True
    assert c._ineffective_compression_count == 0
    assert c._prellm_skip_count == 0
    assert c._last_feasibility_skip is False
    assert (c._last_compression_telemetry or {}).get("failure_class") == "reclaim_deferred"


def test_off_still_summarizes():
    c, msgs, out, gen = _run(False)
    gen.assert_called_once()
    assert c._last_reclaim_deferred is False


def test_force_bypasses_defer():
    c, _, _, gen = _run(True, force=True)
    gen.assert_called_once()
    assert c._last_reclaim_deferred is False


def test_near_hard_limit_bypasses_defer():
    near = _compressor()._reclaim_defer_hard_limit()
    c, _, _, gen = _run(True, current_tokens=near)
    gen.assert_called_once()
    assert c._last_reclaim_deferred is False


def test_under_trigger_and_unknown_count_do_not_defer():
    for current in (None, THRESHOLD - 1):
        c, _, _, _ = _run(True, current_tokens=current)
        assert c._last_reclaim_deferred is False


def test_small_deficit_is_not_deferred():
    c, _, _, gen = _run(True, current_tokens=THRESHOLD + 100)
    gen.assert_called_once()
    assert c._last_reclaim_deferred is False
