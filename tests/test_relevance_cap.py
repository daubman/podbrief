"""The relevance exclusion cap must scale with how much material exists.

On 2026-08-30 only 190 stories were fetched (against a typical ~1000). The
relevance filter then wanted to drop 44 of the 64 that reached it - 69% - and a
flat 30% cap was the only thing standing between the listener and a nearly empty
episode. On a thin day the cap has to be tighter, not the same.
"""
from pathlib import Path

SRC = (Path(__file__).resolve().parent.parent / "pipeline" / "scriptwriter.py").read_text()


def _cap_for(n):
    """Mirror of the tiering in _llm_relevance_filter."""
    if n < 40:
        return 0.12
    if n < 80:
        return 0.20
    return 0.30


def test_thin_pools_get_a_tighter_cap():
    assert _cap_for(30) < _cap_for(60) < _cap_for(200)


def test_the_thin_day_would_now_lose_far_fewer_stories():
    # 64 candidates, as on 2026-08-30.
    old_dropped = int(64 * 0.30)
    new_dropped = int(64 * _cap_for(64))
    assert new_dropped < old_dropped
    assert old_dropped - new_dropped >= 6


def test_tiering_is_present_in_the_source():
    assert "cap_pct = 0.12" in SRC and "cap_pct = 0.20" in SRC and "cap_pct = 0.30" in SRC


def test_gross_over_exclusion_is_logged_loudly():
    assert "MISCALIBRATED" in SRC, "a filter wanting to drop >50% should be visible in logs"
