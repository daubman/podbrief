"""How long a pipeline run is expected to take, from recent timing data.

Lives in pipeline/ rather than app.py so m5_screen and routes/system can use
it without `from app import ...` - importing app while app.py is running as
__main__ re-executes the whole module a second time (a second, unstarted
scheduler and Flask app, plus a duplicate set of boot log lines on every
container start).
"""
import json

from models.db import Episode, get_session

# Bump whenever a change materially alters what pipeline_timing means -
# the estimator only trusts rows written by the same schema, which is how
# "a fix landed, the old durations are no longer predictive" gets encoded
# instead of hoped for. 1 = pre-schema rows (total includes deliberate
# hold/wait time). 2 = hold_min and waited_min recorded separately.
TIMING_SCHEMA = 2


def _estimate_pipeline_duration(user_id, sequence=None):
    """Estimate pipeline duration in minutes from recent timing data.

    `sequence` restricts the history to the same slot. Morning and afternoon are
    genuinely different workloads - user 2's median is 92 min in the morning and
    145 in the afternoon - because the afternoon run covers a busier publication
    window. Mixing them is only worth ~6 min of MAE for the START-time estimate,
    which is why the default still pools them, but it matters a lot for the
    deadline COUPLING: using user 2's afternoon-inflated 234 min to reserve room
    for the morning run would pull user 1's deadline two hours earlier than
    necessary and suppress every freshness round.
    """
    session = get_session()
    try:
        q = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.pipeline_timing.isnot(None),
        )
        if sequence is not None:
            q = q.filter(Episode.sequence == sequence)
        recent = q.order_by(Episode.id.desc()).limit(6).all()
        if not recent:
            return 120
        durations = []
        for ep in recent:
            try:
                t = json.loads(ep.pipeline_timing) if isinstance(ep.pipeline_timing, str) else ep.pipeline_timing
                if not t or t.get("schema") != TIMING_SCHEMA:
                    # Pre-schema totals fold the deliberate freshness waits
                    # into the number - slack recycled into the estimate
                    # made runs start hours early, then hold the slot while
                    # idle (the 2026-10-06 ordering failure). Only rows from
                    # the current schema are predictive.
                    continue
                total = t.get("total") or 0
                idle = (t.get("waited_min") or 0) + (t.get("hold_min") or 0)
                # The start must cover COMPUTE plus finishing work; waits
                # size themselves to whatever slack is left, so estimating
                # them would just chase its own tail.
                active = total / 60 - idle
                if active > 0:
                    durations.append(active)
            except Exception:
                pass
        if not durations:
            return 120
        # A MEAN lags a step change, and for a deadline the two errors are not
        # symmetric: finishing early is free, finishing late means the episode
        # is not there when the listener wants it. Durations went 46 -> 175
        # minutes in two days (bigger segment context, more chapters, no cache
        # reuse after a prompt version bump) and a mean would have started the
        # next run roughly 90 minutes too late.
        #
        # Use a high-water mark - the 75th percentile of recent runs - plus a
        # 15% margin, so a single slow run pulls the start earlier immediately.
        # Take the WORST of the three most recent runs, not a percentile over
        # six: when the change is permanent the newest runs are the predictive
        # ones. A percentile still returned 98 minutes for a listener whose last
        # run took 175. `recent` is newest-first.
        #
        # One correction to "worst of three": a lone spike that is NOT the
        # newest run is noise, not a regime. user 1's seq0 window read
        # [119, 136, 207] on 2026-10-02 and the 207-minute run dragged a 07:00
        # episode's start to 03:02 - selection froze three hours before
        # delivery and the episode missed the overnight-US window. Finishing
        # early is not free; it is measured staleness. But a slow NEWEST run
        # can be the leading edge of a step change (durations went 46 -> 175
        # in two days when segment context grew), and dropping that is the
        # EP420 failure this window exists to prevent. So drop the max only
        # when it exceeds 1.5x the window median AND the newest run is not
        # the max - a real regime confirms itself in the next run or two,
        # while an unconfirmed spike ages out immediately.
        window = durations[:3]
        if len(window) >= 3:
            med = sorted(window)[1]
            hi = max(window)
            if hi > med * 1.5 and window[0] < hi:
                window = [d for d in window if d != hi]
        estimate = max(window) * 1.15
        # The ceiling was 300, and it became the binding constraint rather than a
        # safety rail: user 1's afternoon runs now take 269 min at the median and
        # 432 at the max, so the cap truncated a correct 464-minute estimate to
        # 300 and EP420 shipped 2h11m late on 2026-09-16. A cap exists to stop a
        # corrupt history pulling a start into the previous day, not to assert
        # how long a run may take - 600 is still under a half-day and leaves the
        # runaway guard intact.
        return int(max(60, min(600, round(estimate))))
    finally:
        session.close()


def clamped_slot_starts(slots):
    """Clamp computed start times so deadline order can't invert.

    `slots` is a list of dicts each with aware-datetime "deadline" and
    "start" keys; returns a list of clamped starts in the same order.

    A later-deadline run must never be created - and therefore never take
    the shared LLM - before an earlier-deadline one. On 2026-10-06 user 2's
    estimate (inflated by hold time) put that run's start at 05:05 EDT while
    user 1's earlier-deadline run computed 05:16; user 2's row was created first
    and user 1's sat pending for hours. Clamping each slot's start to no earlier
    than the earliest start among earlier-deadline slots restores the
    ordering the deadlines imply, at the cost of at most a few minutes.
    """
    out = []
    for s in slots:
        earlier = [o["start"] for o in slots
                   if o["deadline"] < s["deadline"]]
        out.append(max(s["start"], min(earlier)) if earlier else s["start"])
    return out
