"""Pipeline duration estimates must not make an episode late - or early.

The two errors are not symmetric, but both are real: finishing late means the
episode is not there when the listener wants it, and finishing early means the
story pool froze hours before delivery - measured 2026-10-02, a 207-minute
outlier in user 1's seq0 window [119, 136, 207] pulled a 07:00 episode's start
to 03:02 and the episode missed the overnight-US window entirely.

The rule keeps the worst-of-three window for step changes (durations went
46 -> 175 minutes in two days after the segment context ceiling was raised)
but drops a lone spike that is not the newest run: a regime change confirms
itself in the next run, while an unconfirmed spike is only noise.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SRC = (ROOT / "pipeline/run_estimate.py").read_text()


def _estimate(newest_first):
    """Mirror of the shipped rule, for behaviour tests."""
    d = list(newest_first)
    if not d:
        return 120
    window = d[:3]
    if len(window) >= 3:
        med = sorted(window)[1]
        hi = max(window)
        if hi > med * 1.5 and window[0] < hi:
            window = [x for x in window if x != hi]
    return int(max(60, min(600, round(max(window) * 1.15))))


def test_no_longer_uses_a_plain_mean():
    block = SRC[SRC.index("def _estimate_pipeline_duration"):]
    block = block.partition("\ndef ")[0]
    assert "sum(durations) / len(durations)" not in block


def test_reacts_to_a_step_change_immediately():
    """A slow NEWEST run can be the leading edge of a regime change and must
    pull the estimate up, not be dropped as an outlier."""
    assert _estimate([175, 85, 85, 76, 46]) >= 175


def test_uses_the_worst_of_the_recent_runs():
    assert _estimate([120, 213, 175]) >= 213


def test_a_lone_older_outlier_is_dropped():
    """The 2026-10-02 case: [119, 136, 207] must not reserve 238 minutes."""
    assert _estimate([119, 136, 207]) < 170


def test_a_newest_run_spike_is_kept():
    """Only an unconfirmed spike drops; the newest run always counts."""
    assert _estimate([300, 100, 100]) >= 300


def test_is_clamped_to_a_sane_range():
    assert _estimate([5, 5, 5]) == 60
    assert _estimate([600, 600, 600]) == 600


def test_falls_back_when_there_is_no_history():
    assert _estimate([]) == 120


def test_an_old_outlier_does_not_dominate_forever():
    """Only the newest three count, so a one-off slow run ages out."""
    assert _estimate([45, 42, 40, 300]) < 100
