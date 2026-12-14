import os
from datetime import datetime, timezone
from models.db import get_session, User, Episode
from pipeline.aggregator import fetch_all_stories
from pipeline.scorer import score_stories
from pipeline.scriptwriter import generate_script
from pipeline.tts import generate_audio
from pipeline.uploader import upload_episode
from pipeline import progress as prog
from pipeline.progress import log


def _user_local_date(user_id=None):
    from zoneinfo import ZoneInfo
    tz_str = "America/New_York"
    if user_id:
        try:
            session = get_session()
            user = session.get(User, user_id)
            tz_str = getattr(user, 'timezone', None) or "America/New_York"
            session.close()
        except Exception:
            pass
    return datetime.now(ZoneInfo(tz_str)).strftime("%Y-%m-%d")


# --- deadline-driven rounds --------------------------------------------------
#
# The pipeline used to fetch ONCE, at the start, so everything published between
# that fetch and delivery was invisible to the episode. Measured over 14 morning
# runs: a 1.2-4.2 hour blind window each, 1087 stories published inside them.
# For a morning news podcast that is the worst window to be blind in - it is
# exactly the overnight international and early-US news.
#
# So when a deadline is known, fetch and score in ROUNDS until the time left is
# only just enough to script, synthesise and upload, then stop and finish.
#
# Every constant below is measured over 40 real runs (2026-09-05..09-14), not
# chosen. See docs/deadline-driven-pipeline.md.

# Minutes of scripting per story that reaches the SCRIPT (`used_story_ids`).
# Measured over 69 runs: mean 1.079, sd 0.191, max 1.624. The rate now sits at
# ~mean + 0.6sd, NOT the old mean + 2sd: it is the POOL term below, not the
# rate, that carries the jump days, so paying 2sd here was buying cushion the
# pool term already provides.
#
# THE UNITS HERE COST A NIGHT. The first version read `len(get_curated_stories())`
# - the pre-filter pool, 316-365 stories - and multiplied it by a rate measured
# against `used_story_ids`, the 46-95 stories that actually reach the script. The
# reserve came out 526 minutes against 173 available, so `spare` was -353 and an
# extra round was arithmetically impossible on 2026-09-15. The feature ran and
# did nothing.
#
# Recalibrating against the curated count is NOT the fix: it correlates only
# +0.533 with script time against used_story_ids' +0.840, and 2026-09-15 landed
# 3.7 sd off that weaker line. So the reserve predicts the USED count from this
# listener's own recent runs, which is stable (39-95), and applies the rate that
# was actually measured.
SCRIPT_MIN_PER_USED_STORY = 1.20

# Floor on the used-story prediction: used/pool sits at 0.11-0.17 in the
# afternoon and 0.17-0.38 in the morning, so 0.15 * pool is a lower bound a
# normal day cannot fall under - and a POOL-JUMP day is visible in the pool
# before it is visible in history (ep389: used 127 after history 49/39/50;
# ep416: 147 after 53/49/95; ep440: 127 after 99/64/52). Every under-prediction
# any tighter rate produced in the 69-run record was one of those days.
# Backtested on the 27 pool-known runs since 09-16 at 1.20/0.15: zero
# under-predictions, worst-case headroom +37, mean over-prediction 87 min -
# down from 113 at the previous 1.55 flat-history reserve.
POOL_USED_RATIO = 0.15

# TTS measured 6.3 mean / 9.6 worst. Upload has spiked to 10.1.
TTS_RESERVE_MIN = 12.0
UPLOAD_RESERVE_MIN = 12.0

# Flat cushion on top. Backtested over 52 real runs, this combination
# under-predicted the remaining work ZERO times, worst case +9.9 min of headroom.
# At margin 15 it under-predicted once. Do not trim these without re-running
# scripts/ - an under-prediction is a missed episode.
SAFETY_MARGIN_MIN = 25.0

# No history yet for this listener.
DEFAULT_USED_STORIES = 95

# Below this there is no point waiting: fetch_rss sends If-None-Match, so a
# quick re-fetch mostly returns 304 and adds nothing.
MIN_WAIT_MIN = 10.0
MIN_SLACK_FOR_ROUND_MIN = 15.0
FETCH_ALLOWANCE_MIN = 2.0

# Highest publication rate observed (91/h midday, 22/h overnight). Used only
# before a real per-gap rate has been measured.
DEFAULT_STORIES_PER_HOUR = 90.0

MAX_ROUNDS = 4


def _current_sequence(user_id, episode_date):
    """Which slot this run is - 0 for the day's first episode, 1 for the second.

    Derived exactly as `scriptwriter` derives `Episode.sequence`: the count of
    episodes this listener already has for the date. The row for THIS run does
    not exist yet when the reserve is computed, so the count is the sequence
    this run is about to take.
    """
    try:
        session = get_session()
        try:
            return session.query(Episode).filter(
                Episode.user_id == user_id,
                Episode.date == episode_date).count()
        finally:
            session.close()
    except Exception:
        return None


def _expected_used_stories(user_id, episode_date=None):
    """How many stories this listener's recent runs CHARGED to `used_story_ids`.

    This is the input the reserve needs, and it cannot be read from the current
    pool: it is only known once scripting has finished. It is however stable per
    listener (39-95 across every run), which is what makes predicting it from
    history sound where predicting it from the pre-filter pool is not.

    **`used_story_ids` is NOT "the stories that were narrated", and this
    docstring used to say it was.** It is the scriptwriter's "do not serve this
    again" ledger, and it deliberately also carries `get_dropped_ids()` (stories
    dedup removed) and every story in `topic_stories` - which includes the
    OVERFLOW that was never sent to the writer. Measured on EP418: 51 ids
    against 37 segments that actually appear in the spoken script, a 27% gap.

    That does NOT make the reserve wrong, and the distinction is the point.
    `SCRIPT_MIN_PER_USED_STORY` was fitted as `script_time / len(used_story_ids)`
    against this same quantity, so numerator and denominator agree and the
    arithmetic is self-consistent. It WOULD become a units bug the moment
    somebody "corrects" one side of it - which is exactly how the 2026-09-15
    reserve bug happened, by multiplying a rate fitted on used stories by a
    candidate-pool count.

    Returns the MAX of the last three, not the mean: finishing early is free and
    finishing late means no episode.
    """
    import json as _json
    try:
        session = get_session()
        try:
            # SAME SLOT ONLY. Morning and afternoon differ by ~3x in used
            # stories, and taking the max across both charged a morning run with
            # an afternoon outlier: on 2026-09-16 user 1's morning run was
            # predicted at 147 used stories (inherited from EP416, whose
            # 975-story pool came from a one-off 3.5h hold) and actually used 51.
            # The reserve came out 277 min against 70 min of real finishing work,
            # so the rounds loop computed slack=-83 and declined - on a run that
            # finished 124 minutes EARLY. The feature has never fired on a normal
            # run for exactly this reason.
            q = (session.query(Episode)
                 .filter(Episode.user_id == user_id,
                         Episode.used_story_ids.isnot(None)))
            seq = _current_sequence(user_id, episode_date) if episode_date else None
            if seq is not None:
                q = q.filter(Episode.sequence == seq)
            rows = q.order_by(Episode.id.desc()).limit(3).all()

            def _counts(rs):
                out = []
                for ep in rs:
                    ids = ep.used_story_ids
                    if isinstance(ids, str):
                        ids = _json.loads(ids) if ids.strip() else []
                    if ids:
                        out.append(len(ids))
                return out

            counts = _counts(rows)
            # A slot with no history of its own must NOT under-reserve. Narrowing
            # to the same sequence makes the reserve smaller, which is the point
            # - but only where there is evidence. With fewer than two same-slot
            # runs, fall back to the wider, more conservative pool.
            if len(counts) < 2:
                wide = (session.query(Episode)
                        .filter(Episode.user_id == user_id,
                                Episode.used_story_ids.isnot(None))
                        .order_by(Episode.id.desc()).limit(3).all())
                counts = _counts(wide)
        finally:
            session.close()
        if counts:
            return max(counts)
    except Exception as e:
        log(f"[Orchestrator] used-story history unavailable ({e})")
    return DEFAULT_USED_STORIES


def _reserve_minutes(user_id, episode_date=None, pool_size=None):
    """Minutes still needed after the last round: script + TTS + upload + cushion.

    Backtested on the 27 pool-known runs since 09-16 (the period with
    `stories_scored` recorded): zero under-predictions, worst-case headroom
    +37 min, mean over-prediction 87 min - down from 113 at the previous
    1.55 flat-history reserve. The earlier "zero under-predictions over 52
    runs, worst +9.9" claim is superseded; it predates the pool term and the
    jump days that broke every tighter rate.
    """
    used = _expected_used_stories(user_id, episode_date)
    if pool_size:
        used = max(used, POOL_USED_RATIO * pool_size)
    return (SCRIPT_MIN_PER_USED_STORY * used
            + TTS_RESERVE_MIN + UPLOAD_RESERVE_MIN + SAFETY_MARGIN_MIN)


def _sleep_with_progress(seconds, user_id, episode_date, deadline):
    """Wait between rounds without looking stalled, and never past the deadline.

    app.py's watchdog alerts when progress has not advanced; a silent 35-minute
    sleep would trip it every round. Ticking also means a deadline that moves
    underneath us still stops the wait.

    The wait is LLM-free, so the run releases the scheduler gate while it
    sleeps - measured 2026-10-06, a ~95min late-refresh hold kept the other
    listener's run pending for hours with the model idle.
    """
    import time as _time
    from pipeline.run_holds import hold, release
    end = _time.time() + seconds
    hold(user_id)
    try:
        while True:
            now = _time.time()
            if now >= end:
                return
            if deadline and now >= deadline:
                return
            left = int((end - now) / 60) + 1
            prog.update(user_id, episode_date, "waiting",
                        f"Waiting {left} more min for newer stories, then one more pass",
                        20)
            _time.sleep(min(60.0, end - now))
    finally:
        release(user_id)


def run_daily_pipeline(user_id, episode_date=None, skip_upload=False, voice=None,
                       deadline=None):
    import time as _time

    if episode_date is None:
        episode_date = _user_local_date(user_id)

    session = get_session()
    user = session.get(User, user_id)
    user_name = user.name if user else "Listener"
    if voice is None:
        voice = user.voice if user else None
    session.close()

    from pipeline.run_estimate import TIMING_SCHEMA
    timing = {"schema": TIMING_SCHEMA,
              "started": datetime.now(timezone.utc).isoformat()}
    t0 = _time.time()

    prog.update(user_id, episode_date, "fetching", "Starting pipeline...", 0)

    # ROUNDS. With no deadline this executes exactly once and is byte-for-byte
    # the old behaviour; that is the safety property. The loop can only ever ADD
    # passes when there is measured time to spare, and any failure inside it
    # breaks out to scripting rather than losing the episode.
    rounds_on = os.getenv("PIPELINE_ROUNDS", "1").strip() != "0"
    deadline_ts = deadline.timestamp() if deadline else None
    if deadline_ts and not rounds_on:
        log("[Orchestrator] PIPELINE_ROUNDS=0 - single pass despite a deadline")
        deadline_ts = None

    timing["fetch"] = 0.0
    timing["score"] = 0.0
    timing["rounds"] = 0
    stories, scored = [], []
    last_round_new = None      # new stories seen in the last waited round
    last_gap_min = 0.0         # how long we waited before that round
    prev_total = 0

    while True:
        timing["rounds"] += 1
        rnd = timing["rounds"]

        t1 = _time.time()
        stories = fetch_all_stories(user_id, episode_date)
        timing["fetch"] = round(timing["fetch"] + _time.time() - t1, 1)
        prog.update(user_id, episode_date, "fetch_done",
                    f"Round {rnd}: fetched {len(stories)} stories", 10)

        t1 = _time.time()
        scored = score_stories(user_id, episode_date)
        round_score_min = (_time.time() - t1) / 60.0
        timing["score"] = round(timing["score"] + _time.time() - t1, 1)
        prog.update(user_id, episode_date, "score_done",
                    f"Round {rnd}: scored {len(scored)} stories", 30)
        new_this_round = max(0, len(scored) - prev_total)
        prev_total = len(scored)
        # The inputs a better predictor would be fitted against. Stage times
        # alone cannot explain themselves - 2026-09-15's scoring took 127min
        # because 316 stories arrived, which is only visible if the count is
        # stored next to the duration.
        timing.setdefault("new_per_round", []).append(new_this_round)
        timing["stories_scored"] = len(scored)
        # Round 1 is the accumulated backlog since the previous RUN, which says
        # nothing about what a GAP-sized round yields. Only rounds 2+ measure a
        # real per-gap rate.
        if rnd >= 2 and last_gap_min > 0:
            last_round_new = new_this_round
        log(f"[Orchestrator] Round {rnd} scoring complete for user {user_name}: "
            f"{len(scored)} stories ({new_this_round} new) in {round_score_min:.1f}min")

        if not deadline_ts:
            break

        try:
            now = _time.time()
            left_min = (deadline_ts - now) / 60.0
            used_hist = _expected_used_stories(user_id, episode_date)
            pool_driven = bool(scored) and POOL_USED_RATIO * len(scored) > used_hist
            used_charged = POOL_USED_RATIO * len(scored) if pool_driven else used_hist
            reserve = _reserve_minutes(user_id, episode_date, pool_size=len(scored))
            slack = left_min - reserve
            timing["reserve_predicted"] = round(reserve, 1)
            timing["reserve_used_pred"] = round(used_charged, 1)

            # WAIT AS LATE AS POSSIBLE, then do ONE more round - rather than
            # fixed gaps. Freshness is the whole point, so the last fetch should
            # sit as close to the deadline as the reserve allows; and a fixed
            # 35-minute gap needed ~58 minutes of slack before it could fire at
            # all, which on a normal morning is slack that does not exist.
            # Spending whatever slack there IS as wait time converts any surplus
            # into freshness instead of needing a block.
            #
            # Solve for the longest wait that still leaves room to score what
            # arrives during it:
            #     wait + fetch + 0.382 * rate * (wait/60) <= slack
            rate_per_hour = (DEFAULT_STORIES_PER_HOUR if last_round_new is None
                             else max(5.0, last_round_new / max(0.1, last_gap_min / 60.0)))
            per_min_cost = 1.0 + 0.382 * rate_per_hour / 60.0
            wait_min = (slack - FETCH_ALLOWANCE_MIN) / per_min_cost

            log(f"[Orchestrator] Round {rnd} done: {left_min:.0f}min to deadline, "
                f"finishing needs {reserve:.0f}min (predicted from "
                f"{used_charged:.0f} used stories{', pool-driven' if pool_driven else ''}), "
                f"slack={slack:.0f}min, "
                f"rate={rate_per_hour:.0f}/h -> wait {wait_min:.0f}min")

            if rnd >= MAX_ROUNDS:
                log(f"[Orchestrator] Stopping at the {MAX_ROUNDS}-round cap")
                break
            if slack < MIN_SLACK_FOR_ROUND_MIN:
                log("[Orchestrator] No slack for another round - finishing")
                break
            if wait_min < MIN_WAIT_MIN:
                log(f"[Orchestrator] Only {wait_min:.0f}min of wait available; a "
                    f"re-fetch that soon mostly returns 304 - finishing")
                break

            _sleep_with_progress(wait_min * 60.0, user_id, episode_date, deadline_ts)
            last_gap_min = wait_min
            timing["waited_min"] = round(timing.get("waited_min", 0.0) + wait_min, 1)
        except Exception as e:
            # A broken reserve calculation must never cost the episode.
            log(f"[Orchestrator] Round control failed ({type(e).__name__}: {e}) - "
                f"finishing with what we have")
            break

    t1 = _time.time()
    log(f"[Orchestrator] Starting script generation for user {user_name}")
    script_started_at = datetime.now(timezone.utc)
    script = generate_script(user_id, episode_date, user_name)
    timing["script"] = round(_time.time() - t1, 1)
    log(f"[Orchestrator] Script generation {'succeeded' if script else 'FAILED'} for user {user_name} in {timing['script']}s")
    if not script:
        prog.update(user_id, episode_date, "error", "No script generated")
        return {"status": "error", "error": "No script generated"}

    # Late refresh: selection froze when the script loaded its pool, hours
    # before the deadline on a conservative start. Spend the post-script idle
    # time on a wait, then splice in stories fetched since - they arrive as a
    # closing "Just In" chapter before the sign-off. Fails open: anything
    # going wrong leaves the script untouched.
    try:
        from pipeline.late_refresh import late_refresh_episode
        t1 = _time.time()
        lr = late_refresh_episode(
            user_id, episode_date, user_name,
            frozen_at=script_started_at, deadline=deadline)
        timing["late_refresh"] = round(_time.time() - t1, 1)
        timing["late_refresh_added"] = lr.get("added", 0)
        # The hold is deliberate idle time; the start-time estimate must see
        # it separately or slack recycles into a longer run forever.
        timing["hold_min"] = lr.get("held_min", 0.0)
    except Exception as e:
        log(f"[Orchestrator] Late refresh skipped ({type(e).__name__}: {e})")
        timing["late_refresh"] = round(_time.time() - t1, 1)
        timing["late_refresh_added"] = 0

    t1 = _time.time()
    audio_path = generate_audio(user_id, episode_date, voice=voice)
    timing["tts"] = round(_time.time() - t1, 1)
    if not audio_path:
        prog.update(user_id, episode_date, "error", "No audio generated")
        return {"status": "error", "error": "No audio generated"}

    # Guard: don't upload episodes shorter than 2 minutes
    MIN_EPISODE_SECONDS = 120
    session = get_session()
    try:
        ep = session.query(Episode).filter(
            Episode.user_id == user_id, Episode.date == episode_date,
        ).order_by(Episode.id.desc()).first()
        ep_duration = ep.duration_seconds if ep else 0
    finally:
        session.close()
    if ep_duration and ep_duration < MIN_EPISODE_SECONDS:
        prog.update(user_id, episode_date, "error",
                     f"Episode too short ({ep_duration}s) - not uploading. Check story filters.")
        timing["total"] = round(_time.time() - t0, 1)
        timing["finished"] = datetime.now(timezone.utc).isoformat()
        _record_reserve_accuracy(user_id, episode_date, timing)
        _save_timing(user_id, episode_date, timing)
        return {"status": "error", "error": f"Episode too short ({ep_duration}s)", "timing": timing}

    if not skip_upload:
        try:
            prog.update(user_id, episode_date, "uploading", "Uploading to Spotify...", 90)
            t1 = _time.time()
            ep_id = upload_episode(user_id, episode_date)
            timing["upload"] = round(_time.time() - t1, 1)
            prog.update(user_id, episode_date, "done", f"Uploaded: {ep_id}", 100)
        except Exception as e:
            timing["upload"] = round(_time.time() - t1, 1)
            prog.update(user_id, episode_date, "done", f"Audio ready (upload failed: {e})", 100)
            timing["total"] = round(_time.time() - t0, 1)
            timing["finished"] = datetime.now(timezone.utc).isoformat()
            _save_timing(user_id, episode_date, timing)
            return {"status": "partial", "error": str(e), "timing": timing}
    else:
        prog.update(user_id, episode_date, "done", "Audio ready (upload skipped)", 100)

    timing["total"] = round(_time.time() - t0, 1)
    timing["finished"] = datetime.now(timezone.utc).isoformat()
    _record_reserve_accuracy(user_id, episode_date, timing)
    _save_timing(user_id, episode_date, timing)
    return {"status": "ok", "timing": timing}


def _record_reserve_accuracy(user_id, episode_date, timing):
    """Score the reserve against what the run actually needed.

    A reserve that is never checked drifts. Storing `reserve_predicted` next to
    `reserve_actual` makes the error a QUERY rather than an archaeology
    exercise, which is what the constants will be re-tuned from - the units bug
    on 2026-09-15 was invisible for a whole run precisely because nothing
    compared the two.
    """
    try:
        actual = (float(timing.get("script") or 0)
                  + float(timing.get("tts") or 0)
                  + float(timing.get("upload") or 0)) / 60.0
        timing["reserve_actual"] = round(actual, 1)
        pred = timing.get("reserve_predicted")
        if pred is not None:
            timing["reserve_error"] = round(float(pred) - actual, 1)
            if timing["reserve_error"] < 0:
                log(f"[Orchestrator] RESERVE UNDER-PREDICTED by "
                    f"{-timing['reserve_error']:.0f}min - the episode was at risk; "
                    f"raise the constants in pipeline/orchestrator.py")
    except Exception as e:
        log(f"[Orchestrator] could not score the reserve: {e}")


def _save_timing(user_id, episode_date, timing):
    import json as _json
    try:
        session = get_session()
        ep = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.date == episode_date,
        ).order_by(Episode.id.desc()).first()
        if ep:
            ep.pipeline_timing = _json.dumps(timing)
            session.commit()
        session.close()
    except Exception:
        pass


def run_all_users(skip_upload=False):
    session = get_session()
    users = session.query(User).all()
    session.close()

    episode_date = _user_local_date()
    results = {}

    for user in users:
        log(f"[{datetime.now()}] Running pipeline for {user.name} ({episode_date})...")
        try:
            results[user.name] = run_daily_pipeline(
                user.id, episode_date, skip_upload=skip_upload, voice=user.voice
            )
            log(f"[{datetime.now()}] {user.name}: {results[user.name].get('status', '?')}")
        except Exception as e:
            results[user.name] = {"status": "error", "error": str(e)}
            log(f"[{datetime.now()}] {user.name}: ERROR - {e}")

    return results
