"""A pipeline that stops making progress must be noticed.

The scheduler already detects a run whose thread DIED. It cannot see a thread
that is alive but blocked: a self-deadlock in the LLM example logger held the
pipeline at 0% CPU for 66 minutes with the run still marked "running", no
exception, no log line, and the episode simply never arrived. Nothing in the
system noticed, because every existing check asks "is a thread alive?" and the
answer was yes.

Progress records its own timestamp, so a step that has not advanced is
detectable regardless of thread state. This is the check that turns a silent
66-minute hang into an alert.
"""
import sys

sys.path.insert(0, ".")

from pipeline.progress import (  # noqa: E402
    STALL_ALERT_MINUTES,
    stalled_minutes,
)

NOW = 1_000_000.0


def _p(step, age_minutes):
    return {"step": step, "detail": "", "pct": 50,
            "updated_at": NOW - age_minutes * 60}


def test_the_real_incident_would_have_alerted():
    """66 minutes stuck in scripting at 'Checking freshness...'."""
    mins = stalled_minutes(_p("scripting", 66), now=NOW)
    assert mins == 66
    assert mins >= STALL_ALERT_MINUTES


def test_a_healthy_step_does_not_alert():
    assert stalled_minutes(_p("scoring", 0.5), now=NOW) < STALL_ALERT_MINUTES


def test_a_slow_but_living_step_does_not_alert():
    """Scoring updates once per ~400s batch; that must not trip the watchdog."""
    assert stalled_minutes(_p("scoring", 7), now=NOW) < STALL_ALERT_MINUTES


def test_idle_is_not_a_stall():
    """A run between phases has nothing to report; it is not stuck."""
    assert stalled_minutes(_p("idle", 999), now=NOW) is None
    assert stalled_minutes({"step": "", "updated_at": 0}, now=NOW) is None


def test_missing_progress_is_not_a_stall():
    assert stalled_minutes(None, now=NOW) is None
    assert stalled_minutes({}, now=NOW) is None
    assert stalled_minutes({"step": "scoring"}, now=NOW) is None


def test_clock_skew_never_reports_negative_age():
    assert stalled_minutes(_p("scoring", -5), now=NOW) == 0.0


def test_threshold_leaves_room_for_the_slowest_real_step():
    """Scoring batches take ~400s (~7min); the bound must not be tighter."""
    assert STALL_ALERT_MINUTES >= 15


def test_the_scheduler_actually_runs_the_watchdog():
    """The helper is worthless if nothing calls it."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text()
    assert "stalled_minutes(" in src, "watchdog helper is never called"
    assert "pipeline_stalled" in src, "no notification category for a stall"
    # It must examine runs still marked running, not only dead-thread runs.
    assert 'ScheduledRun.status == "running"' in src


def test_real_progress_dict_shape_is_what_the_watchdog_expects():
    """Guards against progress.update() changing its keys underneath this."""
    import pipeline.progress as p
    p.update(999, "2026-09-01", "scoring", "Scored 1/2", 50)
    got = p.get(999, "2026-09-01")
    assert stalled_minutes(got) is not None
    assert stalled_minutes(got) < 1
    p.clear(999, "2026-09-01")
    assert stalled_minutes(p.get(999, "2026-09-01")) is None


def test_long_silent_phases_heartbeat_so_the_watchdog_does_not_cry_wolf():
    """Entity classification runs ~35min (14 batches x ~2.5min).

    It updated nothing while running, so a perfectly healthy pipeline looked
    frozen for longer than the 20-minute alert threshold - the watchdog would
    have fired a false `pipeline_stalled` alert on every normal run, which is
    the fastest way to make an alert worthless.
    """
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    ent = (root / "pipeline" / "entities.py").read_text()
    sco = (root / "pipeline" / "scorer.py").read_text()
    # The phase must accept and use a progress target.
    assert "def classify_entities_batch(" in ent
    assert "progress=None" in ent, "classification cannot heartbeat"
    assert "_prog.update(" in ent, "classification does not heartbeat"
    # And the caller must actually pass one.
    assert "classify_entities_batch(progress=(" in sco, \
        "scorer calls classification without a progress target"


def test_heartbeat_interval_stays_under_the_alert_threshold():
    """A batch is ~2.5min; heartbeating once per batch must beat 20min."""
    batch_minutes = 2.5
    assert batch_minutes < STALL_ALERT_MINUTES
