"""A failed call is not a wrong answer.

`_evaluate` used to do `except Exception: total += 1`, so a timeout or a
truncated response scored exactly like a confidently incorrect judgement. That
is the worst available handling: candidates that reason at length truncate more
often, so they were penalised for reasoning rather than for being wrong, and
unevenly - which corrupts the comparison between candidates rather than merely
lowering all of them. The 2026-09-01 relevance run hit max_tokens during a full
evaluation and every one of those counted against the candidate.
"""
import sys

sys.path.insert(0, ".")

from pipeline.dspy_optimize import (  # noqa: E402
    _LAST_EVAL,
    MAX_EVAL_FAILURE_RATE,
    _evaluate,
)


class _Ex(dict):
    def __getitem__(self, k):
        return dict.get(self, k, "")


def _examples(n):
    return [_Ex(story_title=f"t{i}") for i in range(n)]


def test_failures_are_excluded_from_the_denominator():
    """8 right, 2 broken calls -> 100%, not 80%."""
    calls = {"n": 0}

    def program(**kw):
        calls["n"] += 1
        if calls["n"] > 8:
            raise RuntimeError("truncated")
        return object()

    score = _evaluate(program, _examples(10), lambda e, p, t=None: True, "relevance")
    assert score == 1.0
    assert _LAST_EVAL["failed"] == 2
    assert _LAST_EVAL["scored"] == 8


def test_a_wrong_answer_still_counts_against_the_score():
    """Excluding failures must not also excuse genuine mistakes."""
    score = _evaluate(lambda **kw: object(), _examples(10),
                      lambda e, p, t=None: False, "relevance")
    assert score == 0.0
    assert _LAST_EVAL["failed"] == 0


def test_the_failure_rate_is_reported_not_smoothed_away():
    def program(**kw):
        raise RuntimeError("truncated")

    _evaluate(program, _examples(10), lambda e, p, t=None: True, "relevance")
    assert _LAST_EVAL["failure_rate"] == 1.0
    assert "RuntimeError" in _LAST_EVAL["kinds"]
    # Excluding failures can bias a class, so the rate has to stay visible.
    assert _LAST_EVAL["failure_rate"] > MAX_EVAL_FAILURE_RATE
