"""A pool-jump day is visible in the pool before it is visible in history.

Every under-prediction in the 69-run record was a day the used count jumped
past anything the last three runs had seen (ep389: 127 after history 49/39/50).
History alone cannot see that coming; the pool is already in hand when the
reserve is computed, and used/pool has never fallen under ~0.11, so
0.15 * pool is a floor that catches the jump without inflating normal days.
"""
import inspect
import sys

import pytest

sys.path.insert(0, ".")

from pipeline import orchestrator as orch  # noqa: E402

FIXED = orch.TTS_RESERVE_MIN + orch.UPLOAD_RESERVE_MIN + orch.SAFETY_MARGIN_MIN


@pytest.fixture
def hist_50(monkeypatch):
    monkeypatch.setattr(orch, "_expected_used_stories", lambda *a, **k: 50)


def test_pool_jump_overrides_history(hist_50):
    """800-story pool: 0.15*800 = 120 predicted used beats history's 50."""
    assert orch._reserve_minutes(1, "d", pool_size=800) == pytest.approx(
        orch.SCRIPT_MIN_PER_USED_STORY * 120 + FIXED)


def test_normal_pool_defers_to_history(hist_50):
    """200-story pool: 0.15*200 = 30 is below history, history wins."""
    assert orch._reserve_minutes(1, "d", pool_size=200) == pytest.approx(
        orch.SCRIPT_MIN_PER_USED_STORY * 50 + FIXED)


def test_no_pool_is_the_old_behaviour(hist_50):
    assert orch._reserve_minutes(1, "d", pool_size=None) == pytest.approx(
        orch.SCRIPT_MIN_PER_USED_STORY * 50 + FIXED)


def test_caller_passes_the_pool():
    src = inspect.getsource(orch.run_daily_pipeline)
    assert "pool_size=len(scored)" in src
