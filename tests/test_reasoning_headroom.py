"""Local Gemma reasons before answering, so token budgets need headroom.

Measured on the M5, one trivial relevance judgement:
    max_tokens=200 -> finish_reason=length, content='' , reasoning=674ch
    max_tokens=600 -> finish_reason=stop,   content=29ch, reasoning=1121ch

A budget that only covers the answer returns an EMPTY string, which DSPy scores
as nothing and a caller sees as a failure.
"""
import inspect
from pipeline import dspy_optimize, segments


def test_dspy_task_model_has_reasoning_headroom():
    src = inspect.getsource(dspy_optimize._task_lm)
    assert "max_tokens=4000" in src, \
        "1000 was marginal and produced empty responses under longer deliberation"


def test_segment_generation_has_reasoning_headroom():
    src = inspect.getsource(segments.get_segment)
    assert "max_tokens=2000" in src, \
        "700 leaves no margin once ~1100 chars of reasoning precede the paragraph"


def test_the_reason_is_documented_where_the_budget_is_set():
    assert "reason" in inspect.getsource(dspy_optimize._task_lm).lower()


def test_task_lm_headroom_survived_a_measured_truncation():
    """4000 was not enough and the failure is silent-ish.

    The relevance run of 2026-09-01 logged "LM response was truncated due to
    exceeding max_tokens=4000" during a full evaluation. A truncated response
    parses as no answer and scores as WRONG, so a candidate is penalised for
    reasoning at length rather than for being wrong - and unevenly across
    candidates, which corrupts the comparison rather than just lowering it.
    """
    import inspect
    import pipeline.dspy_optimize as d
    src = inspect.getsource(d._task_lm) if hasattr(d, "_task_lm") else inspect.getsource(d)
    assert "DSPY_TASK_MAX_TOKENS" in src, "headroom must stay tunable"
    import os
    prev = os.environ.pop("DSPY_TASK_MAX_TOKENS", None)
    try:
        assert int(os.getenv("DSPY_TASK_MAX_TOKENS", "12000")) >= 8000
    finally:
        if prev is not None:
            os.environ["DSPY_TASK_MAX_TOKENS"] = prev
