"""MIPROv2 progress must reach the UI.

The optimizer reports trials only through the logging module and takes no
callback, so the Prompts tab sat at "trial 0/13" for an entire 80-minute run
with no sign it was alive. These are real log lines from the 2026-08-31
relevance run.
"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.dspy_optimize import _MiproProgressHandler, _live_status


def _emit(handler, message):
    handler.emit(logging.LogRecord("x", logging.INFO, "x", 0, message, None, None))


def test_parses_real_mipro_log_lines():
    h = _MiproProgressHandler()
    _live_status["trial_scores"] = []
    _emit(h, "== Trial 11 / 13 - Minibatch ==")
    assert _live_status["trial"] == 11 and _live_status["total_trials"] == 13
    _emit(h, "Score: 71.75 on minibatch of size 66 with parameters ['Predictor 0: Instruction 1']")
    assert abs(_live_status["current_score"] - 0.7175) < 1e-6
    _emit(h, "Best full score so far: 76.56")
    assert abs(_live_status["best_score"] - 0.7656) < 1e-6


def test_unparseable_lines_never_disturb_the_run():
    h = _MiproProgressHandler()
    for junk in ("", "Bootstrapping set 3/5", "Average Metric: 47.35 / 66 (71.8%)", None):
        _emit(h, junk)   # must not raise


def test_scores_accumulate_for_the_sparkline():
    h = _MiproProgressHandler()
    _live_status["trial_scores"] = []
    for s in (66.68, 70.17, 63.82):
        _emit(h, f"Score: {s} on minibatch of size 66")
    assert len(_live_status["trial_scores"]) == 3
