"""Retired prompts must not consume optimisation effort.

`chapter` stopped writing episodes when chapters moved to assembled per-story
segments. Its 395 examples describe an output shape nothing produces now, which
is why preflight reported it at 0.86 trivial - a number that can never improve
because the data is obsolete, not thin.
"""
from pipeline.dspy_optimize import RETIRED_PROMPTS, preflight_check


def test_chapter_is_retired():
    assert "chapter" in RETIRED_PROMPTS


def test_preflight_reports_retired_not_merely_unready():
    pf = preflight_check("chapter")
    assert pf.get("retired") is True
    assert pf["ready"] is False
    assert "segment" in pf["reason"].lower()


def test_retired_preflight_does_not_load_examples():
    # It should short-circuit rather than reporting a trivial baseline that
    # invites someone to "fix" the data.
    pf = preflight_check("chapter")
    assert "trivial_baseline" not in pf


def test_live_prompts_are_not_retired():
    for key in ("scorer", "relevance", "freshness", "dedup", "segment"):
        assert key not in RETIRED_PROMPTS


def test_auto_optimizer_skips_retired():
    import inspect
    from pipeline import auto_optimizer
    src = inspect.getsource(auto_optimizer)
    assert "RETIRED_PROMPTS" in src
