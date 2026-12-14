"""A truncated response is not an answer, and must never be returned as one.

Hitting the output ceiling is far more damaging than a failed call, because it
fails as a PLAUSIBLE answer: truncated JSON scores as a bad judgement, a
truncated segment ships as a sentence that stops mid-clause, and a DSPy
candidate is penalised for reasoning at length rather than for being wrong. The
2026-09-01 relevance run logged "LM response was truncated due to exceeding
max_tokens=4000" and every one of those evaluated as an incorrect answer.

Worse, the JSON path used to CAUSE it: when the input was large it clamped
max_tokens to as little as 500 - below the ~600 this model spends reasoning
before it answers - so the clamp guaranteed truncation, logged a line, and
returned the fragment.
"""
import sys

import pytest

sys.path.insert(0, ".")

from pipeline.llm import (  # noqa: E402
    CONTEXT_LIMIT,
    MIN_VIABLE_OUTPUT,
    LLMContextExhausted,
    LLMTruncated,
    _finish_reason,
    _output_budget,
    _retry_on_truncation,
    get_truncation_stats,
)


def test_finish_reason_length_is_detected():
    assert _finish_reason({"choices": [{"finish_reason": "length"}]}) == "length"
    assert _finish_reason({"choices": [{"finish_reason": "stop"}]}) == "stop"
    assert _finish_reason({}) is None
    assert _finish_reason({"choices": []}) is None


def test_budget_never_clamps_below_the_reasoning_floor():
    """Clamping to 500 manufactured the truncation it meant to avoid."""
    budget = _output_budget(CONTEXT_LIMIT - MIN_VIABLE_OUTPUT - 10, 4000)
    assert budget >= MIN_VIABLE_OUTPUT


def test_an_oversized_prompt_raises_instead_of_clamping():
    with pytest.raises(LLMContextExhausted) as e:
        _output_budget(CONTEXT_LIMIT - 100, 4000)
    assert "Shorten the prompt" in str(e.value)


def test_budget_fits_inside_the_context():
    for input_tokens in (0, 1000, 8000, 12000):
        budget = _output_budget(input_tokens, 4000)
        assert input_tokens + budget <= CONTEXT_LIMIT


def test_truncation_is_retried_once_with_more_headroom():
    seen = []

    def call(mt):
        seen.append(mt)
        if len(seen) == 1:
            raise LLMTruncated("hit the ceiling")
        return "complete answer"

    assert _retry_on_truncation(call, "short prompt", None, 1000, "test") == "complete answer"
    assert len(seen) == 2 and seen[1] > seen[0], seen


def test_a_truncation_that_cannot_be_retried_is_raised_not_swallowed():
    """No room left means a loud failure, never a plausible fragment."""
    big = "x" * (CONTEXT_LIMIT * 3)

    def call(mt):
        raise LLMTruncated("hit the ceiling")

    with pytest.raises(LLMTruncated):
        _retry_on_truncation(call, big, None, 4000, "test")


def test_every_truncation_is_recorded_for_alerting():
    before = get_truncation_stats()["count"]

    def call(mt):
        raise LLMTruncated("hit the ceiling")

    with pytest.raises(LLMTruncated):
        _retry_on_truncation(call, "x" * (CONTEXT_LIMIT * 3), None, 4000, "unit-test-site")
    after = get_truncation_stats()
    assert after["count"] > before
    assert after["recent"][-1]["where"] == "unit-test-site"
    assert after["recent"][-1]["retried"] is False


def test_batch_call_sites_have_headroom_for_their_batch_size():
    """A per-item output ceiling must cover the whole batch.

    Both of these truncated in production on 2026-09-01 and were only caught
    because the guard started raising. Before that they returned fragments:
    50 entities cannot be classified inside 2000 tokens, and 20 enriched
    stories do not fit in 3000.
    """
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    ent = (root / "pipeline" / "entities.py").read_text()
    sco = (root / "pipeline" / "scorer.py").read_text()
    assert "max_tokens=2000," not in ent, "entity classify batch is back to 2000"
    assert "max_tokens=3000," not in sco, "scorer enrichment batch is back to 3000"
    # And they must still fit under the context limit alongside their input.
    from pipeline.llm import CONTEXT_LIMIT
    assert 6000 + 1000 < CONTEXT_LIMIT
    assert 7000 + 5600 < CONTEXT_LIMIT
