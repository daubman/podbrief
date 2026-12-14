"""An optimization must be stoppable without restarting the container.

Before this the only way to stop a run was `docker compose restart`, which also
killed every other job in the container. A run whose candidates all sit below
the trivial baseline cannot produce a promotable prompt, so finishing it is
pure waste - that is the case this exists for.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.dspy_optimize import (
    OptimizationCancelled,
    _cancellable,
    _clear_cancel,
    _live_status,
    request_cancel,
)


def setup_function():
    _clear_cancel()
    _live_status["prompt_key"] = None
    _live_status["step"] = None


def teardown_function():
    _clear_cancel()
    _live_status["prompt_key"] = None
    _live_status["step"] = None


def test_cancel_is_refused_when_nothing_is_running():
    assert request_cancel() is False


def test_cancel_is_accepted_during_a_run():
    _live_status["prompt_key"] = "segment"
    _live_status["step"] = "optimizing"
    assert request_cancel() is True


def test_metric_unwinds_the_compile_after_a_cancel():
    _live_status["prompt_key"] = "segment"
    _live_status["step"] = "optimizing"
    metric = _cancellable(lambda ex, pred, trace=None: True)
    assert metric(None, None) is True          # still running
    request_cancel()
    try:
        metric(None, None)
    except OptimizationCancelled:
        return
    raise AssertionError("metric should raise once cancellation is requested")


def test_clearing_lets_the_next_run_proceed():
    _live_status["prompt_key"] = "segment"
    _live_status["step"] = "optimizing"
    request_cancel()
    _clear_cancel()
    metric = _cancellable(lambda ex, pred, trace=None: 0.5)
    assert metric(None, None) == 0.5


def test_metric_result_passes_through_untouched():
    metric = _cancellable(lambda ex, pred, trace=None: 0.75)
    assert metric(None, None) == 0.75


def test_cancellation_is_not_swallowed_by_a_generic_handler():
    """DSPy's Evaluate wraps each example in `except Exception` and continues.

    The first version of this raised a plain Exception, so a cancel request was
    counted as an evaluation error and the run carried on regardless.
    """
    assert issubclass(OptimizationCancelled, BaseException)
    assert not issubclass(OptimizationCancelled, Exception)

    _live_status["prompt_key"] = "segment"
    _live_status["step"] = "optimizing"
    request_cancel()
    metric = _cancellable(lambda ex, pred, trace=None: True)
    caught_by_generic = False
    try:
        try:
            metric(None, None)
        except Exception:                     # what DSPy does
            caught_by_generic = True
    except OptimizationCancelled:
        pass
    assert not caught_by_generic, "a generic handler must not absorb the cancel"
