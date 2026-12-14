"""Continuous shared enrichment.

86% of LLM time is shared, user-independent work (docs/continuous-enrichment.md),
yet it ran inside each listener's pipeline run. This module fetches and
LLM-scores the story pool on a timer instead, so a per-listener run finds the
pool already enriched and only does its personalization.

Safety contract:
- A tick never starts while a pipeline run is pending or running
  (pipeline_active fails CLOSED on an unreadable status).
- A tick yields between scorer batches when a run becomes due: the scheduler
  sets _stop, score_stories breaks out of its batch loop, and the run proceeds.
- All progress is stamped under SHARED_PROGRESS_USER (0) via
  progress.redirect, so a tick is never mistaken for a listener's run.
"""
import json
import os
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

from models.db import get_session, Story, User
from pipeline import progress
from pipeline.progress import log

ENABLED = os.getenv("SHARED_ENRICHMENT", "1").strip() != "0"
INTERVAL_MIN = int(os.getenv("ENRICH_INTERVAL_MIN", "30"))
# Load-gate: defer a tick while the HOST is hot (loadavg is host-wide even
# inside the container). Enrichment is opportunistic work - it should not
# stack on top of frigate/*arr/etc spikes, which are the other half of the
# box's sustained load. MAX_LOAD_SKIPS bounds the deferral so a busy host
# cannot starve enrichment past ~3 intervals.
LOAD_GATE = float(os.getenv("ENRICH_LOAD_GATE", "12"))
MAX_LOAD_SKIPS = int(os.getenv("ENRICH_MAX_LOAD_SKIPS", "2"))
SHARED_PROGRESS_USER = 0   # progress key for ticks; the deploy gate only reads users 1 and 2

_lock = threading.Lock()
_thread = None
_stop = threading.Event()
_state = {
    "ticks": 0,
    "last_attempt": None,
    "last_started": None,
    "last_finished": None,
    "last_skip_reason": None,
    "last_error": None,
    "last_summary": None,
    "consecutive_errors": 0,
    "consecutive_load_skips": 0,
}


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


# An interval trigger first fires one interval AFTER start, so for the first
# INTERVAL_MIN after every restart there is legitimately no attempt yet. The
# staleness clock starts from process start, not from a None it reads as stale.
_loaded_at = _now_iso()


def next_episode_date(now=None):
    """The local date of the soonest desired-by slot across all users.

    Schedules are lists of {"hour", "minute", "enabled"} in the user's own
    timezone; the pool a tick should enrich belongs to whichever episode is
    wanted next, which near midnight can be a different date than "today".
    """
    if now is None:
        now = datetime.now(timezone.utc)
    from zoneinfo import ZoneInfo
    session = get_session()
    try:
        users = session.query(User).order_by(User.id).all()
        best = None  # (instant, local_date)
        for u in users:
            sched = u.schedule
            if isinstance(sched, str):
                try:
                    sched = json.loads(sched) if sched else []
                except Exception:
                    sched = []
            if not sched:
                continue
            try:
                tz = ZoneInfo(u.timezone or "America/New_York")
            except Exception:
                tz = ZoneInfo("America/New_York")
            now_local = now.astimezone(tz)
            for slot in sched:
                if not slot.get("enabled", True):
                    continue
                desired = now_local.replace(
                    hour=slot["hour"], minute=slot["minute"],
                    second=0, microsecond=0)
                if desired <= now_local:
                    desired += timedelta(days=1)
                if best is None or desired < best[0]:
                    best = (desired, desired.strftime("%Y-%m-%d"))
        if best is not None:
            return best[1]
    finally:
        session.close()
    from pipeline.orchestrator import _user_local_date
    return _user_local_date()


def pipeline_active():
    """A reason a tick must not start, or None. Fails closed."""
    try:
        import routes.helpers
        for t in list(routes.helpers._pipeline_threads.values()):
            if t.is_alive():
                return "pipeline thread alive"
    except Exception:
        return "status unreadable"
    try:
        from models.db import ScheduledRun
        session = get_session()
        try:
            run = session.query(ScheduledRun).filter(
                ScheduledRun.status.in_(["pending", "running"]),
            ).order_by(ScheduledRun.id).first()
            if run is not None:
                return f"scheduled run {run.id} {run.status}"
        finally:
            session.close()
    except Exception:
        return "status unreadable"
    return None


def is_running():
    t = _thread
    return t is not None and t.is_alive()


def request_stop():
    _stop.set()


def clear_stop():
    _stop.clear()


def stop_and_join(timeout=None):
    request_stop()
    t = _thread
    if t is not None and t.is_alive():
        t.join(timeout)
    clear_stop()
    return not is_running()


# Per-tick bounds on the prepass LLM work. A tick that tried to judge the
# whole pool in one shot would hold the model as long as a run does; these
# caps spread the judging across ticks while still draining the backlog.
# Freshness/relevance verdicts are cheap per story because most candidates
# auto-pass or replay; dedup is the expensive one.
PREPASS_FRESHNESS_CALLS = int(os.getenv("PREPASS_FRESHNESS_CALLS", "8"))
PREPASS_DEDUP_CALLS = int(os.getenv("PREPASS_DEDUP_CALLS", "10"))
PRESEGMENT_PER_TICK = int(os.getenv("PRESEGMENT_PER_TICK", "8"))


def _prepass_judgments(users, date):
    """Pre-judge everything a listener's run pays LLM calls for.

    Runs the same stage sequence generate_script does, on the same pool, so
    the persisted verdicts are the ones the run looks up: priors and
    freshness (freshness_verdicts), relevance (relevance_verdicts), dedup
    (dedup_pairs + dedup_batches), geo (geo_verdicts). Every stage is bounded
    and honours _stop between LLM calls - a due run still preempts.
    """
    from pipeline.aggregator import get_curated_stories
    from pipeline.scriptwriter import (
        evaluate_freshness, recent_used_story_ids, _llm_relevance_filter,
        _junk_reason, _no_narratable_source)
    from pipeline.dedup import (llm_dedup_stories, collapse_identical_titles)
    from pipeline.geo_filter import flag_foreign_domestic
    from pipeline.geo_scope import drop_reason as _geo_drop
    from models.db import Topic

    try:
        from models.db import get_session as _tgs
        _ts = _tgs()
        try:
            _review_exempt = frozenset(
                t.key for t in _ts.query(Topic).filter(
                    Topic.allow_reviews == True).all())
        finally:
            _ts.close()
    except Exception:
        from models.db import TOPIC_ALLOW_REVIEWS
        _review_exempt = TOPIC_ALLOW_REVIEWS

    seg_budget = PRESEGMENT_PER_TICK
    for uid in users:
        if _stop.is_set():
            return
        session = get_session()
        try:
            used = recent_used_story_ids(session, uid, date)
            stories = get_curated_stories(
                uid, date, exclude_story_ids=used or None)
            if not stories:
                continue
            # Freshness judges the raw curated pool in a run (the junk filter
            # lives downstream in _select_topics), so the tick judges the same
            # pool - otherwise junk stories would still cost calls at run time.
            fresh_ids, _cov = evaluate_freshness(
                uid, stories, session, date,
                prog_user=SHARED_PROGRESS_USER,
                call_budget=PREPASS_FRESHNESS_CALLS,
                stop_check=_stop.is_set)
            session.rollback()   # release the read snapshot between stages
            if _stop.is_set():
                return
            stories = [s for s in stories if s.id in fresh_ids
                       and not getattr(s, "duplicate_of", None)]

            # Fast local filters, same as _select_topics stage 1 - the later
            # judgments should cover the pool a run actually filters.
            stories = [s for s in stories
                       if not (_junk_reason(s, _review_exempt)
                               or _geo_drop(s.title or "", s.summary or "",
                                            s.topic)
                               or _no_narratable_source(s))]

            # Same stage order as _select_topics: relevance, then identical-
            # title collapse, then dedup. Applying each stage's verdicts keeps
            # the dedup pool the same shape a run's is - the batch-skip index
            # only pays off when batch composition matches.
            stories = _llm_relevance_filter(stories, user_id=uid)
            session.rollback()
            if _stop.is_set():
                return

            stories = collapse_identical_titles(stories)
            stories = llm_dedup_stories(stories, skip_text_dedup=True,
                                        episode_date=date,
                                        stop_check=_stop.is_set,
                                        max_llm_calls=PREPASS_DEDUP_CALLS)
            if _stop.is_set():
                return
            flag_foreign_domestic(stories, uid)

            # Pre-write narration segments for the stories this listener is
            # most likely to hear. The pool is judged, so the top by
            # personalized relevance approximates the episode's picks; misses
            # only mean a segment gets written during the run as before.
            if seg_budget > 0:
                from pipeline.segments import get_segment
                picks = sorted(
                    stories,
                    key=lambda s: s.relevance_score or 0, reverse=True)
                for s in picks[:40]:
                    if _stop.is_set() or seg_budget <= 0:
                        break
                    try:
                        _text, _cached = get_segment(s)
                        if not _cached:
                            seg_budget -= 1
                    except Exception as e:
                        log(f"[Enrichment] presegment story {s.id} failed: {e}")
                        seg_budget -= 1
        except Exception as e:
            log(f"[Enrichment] prepass for user {uid} failed: "
                f"{type(e).__name__}: {e}")
        finally:
            session.close()


def _tick():
    global _thread
    started = time.time()
    with _lock:
        _state["last_started"] = _now_iso()
    stopped = False
    new_fetched = 0
    scored = 0
    date = None
    try:
        from pipeline.aggregator import fetch_all_stories
        from pipeline.scorer import score_stories

        date = next_episode_date()
        session = get_session()
        try:
            users = [u.id for u in session.query(User).order_by(User.id).all()]
            count_before = session.query(Story).filter(
                Story.episode_date == date).count()
            scored_before = session.query(Story).filter(
                Story.episode_date == date, Story.llm_score.isnot(None)).count()
        finally:
            session.close()

        with progress.redirect(SHARED_PROGRESS_USER, date):
            for uid in users:
                if _stop.is_set():
                    stopped = True
                    break
                try:
                    fetch_all_stories(uid, date)
                except Exception as e:
                    log(f"[Enrichment] Fetch failed for user {uid}: {type(e).__name__}: {e}")
                score_stories(uid, date, stop_event=_stop, shared_tick=True)
                if _stop.is_set():
                    stopped = True
                    break

        session = get_session()
        try:
            new_fetched = session.query(Story).filter(
                Story.episode_date == date).count() - count_before
            scored = session.query(Story).filter(
                Story.episode_date == date, Story.llm_score.isnot(None)).count() - scored_before
        finally:
            session.close()

        # Pre-judge the story pool for every listener: freshness, relevance,
        # dedup and geo verdicts all persist, and predicted episode picks get
        # their narration segments written. A run that starts after this finds
        # the judgments cached and only pays for stories scored since.
        if not stopped:
            try:
                _prepass_judgments(users, date)
            except Exception as e:
                log(f"[Enrichment] judgment prepass failed: "
                    f"{type(e).__name__}: {e}")
            stopped = stopped or _stop.is_set()

        # Pre-write the head of each listener's feed queue: segments are shared
        # and audio is per-voice, both bounded inside presynth_pass. Runs only
        # when the tick was not stopped early - a due scheduled run owns the LLM.
        if not stopped:
            try:
                from pipeline.feed import ENABLED as FEED_ON, presynth_pass
                if FEED_ON:
                    session = get_session()
                    try:
                        presynth_pass(session, stop_event=_stop)
                    finally:
                        session.close()
            except Exception as e:
                log(f"[Enrichment] feed pre-write failed: {type(e).__name__}: {e}")

        with _lock:
            _state["consecutive_errors"] = 0
            _state["last_error"] = None
    except Exception as e:
        log(f"[Enrichment] Tick failed: {type(e).__name__}: {e}")
        traceback.print_exc()
        with _lock:
            _state["last_error"] = f"{type(e).__name__}: {e}"
            _state["consecutive_errors"] += 1
    finally:
        mins = (time.time() - started) / 60
        summary = (f"[Enrichment] Tick {_state['ticks']}: date {date}, "
                   f"+{new_fetched} fetched, {scored} scored, {mins:.1f}min"
                   f"{', stopped early' if stopped else ''}")
        log(summary)
        with _lock:
            _state["last_finished"] = _now_iso()
            _state["last_summary"] = summary
        if date is not None:
            progress.update(SHARED_PROGRESS_USER, date, "idle")


def maybe_start_tick():
    """Scheduler entry point. Starts a tick unless a run is in flight."""
    global _thread
    if not ENABLED:
        return
    with _lock:
        _state["last_attempt"] = _now_iso()
    if is_running():
        with _lock:
            _state["last_skip_reason"] = "tick still running"
        return
    reason = pipeline_active()
    if reason:
        with _lock:
            _state["last_skip_reason"] = reason
        return
    if LOAD_GATE > 0:
        try:
            load1 = os.getloadavg()[0]
        except OSError:
            load1 = 0.0
        if load1 > LOAD_GATE:
            with _lock:
                skips = _state["consecutive_load_skips"] + 1
                _state["consecutive_load_skips"] = skips
                if skips <= MAX_LOAD_SKIPS:
                    _state["last_skip_reason"] = (
                        f"host load {load1:.1f} > {LOAD_GATE}")
                    return
            log(f"[Enrichment] host load {load1:.1f} > {LOAD_GATE} for "
                f"{skips} consecutive ticks; forcing this one")
    with _lock:
        _state["consecutive_load_skips"] = 0
    clear_stop()
    with _lock:
        _thread = threading.Thread(target=_tick, daemon=True)
        _state["ticks"] += 1
        _state["last_skip_reason"] = None
        _thread.start()


def status():
    with _lock:
        s = dict(_state)
    s.update({
        "enabled": ENABLED,
        "interval_min": INTERVAL_MIN,
        "running": is_running(),
        "stop_requested": _stop.is_set(),
        "progress": progress.get(SHARED_PROGRESS_USER, next_episode_date()),
    })
    return s


def check_health():
    """Scheduler entry point, every minute. Alerts when ticks have stopped.

    Skipping because a pipeline is active is NOT stale - last_attempt still
    advances. Stale means the interval job itself stopped firing, or ticks keep
    dying.
    """
    if not ENABLED:
        return
    with _lock:
        snap = dict(_state)
    why = None
    if snap["consecutive_errors"] >= 3:
        why = (f"{snap['consecutive_errors']} consecutive tick errors; "
               f"last: {snap['last_error']}")
    else:
        last = snap["last_attempt"]
        try:
            attempted = datetime.fromisoformat(last or _loaded_at)
            age = datetime.now(timezone.utc) - attempted
            stale = age > timedelta(minutes=3 * INTERVAL_MIN)
        except Exception:
            stale = True
        if stale:
            why = (f"no tick attempt for >{3 * INTERVAL_MIN}min; "
                   f"last_attempt={last}, last_started={snap['last_started']}, "
                   f"last_finished={snap['last_finished']}, "
                   f"last_error={snap['last_error']}")
    try:
        from routes.helpers import _create_notification, _resolve_notification
        if why:
            _create_notification(
                "enrichment_stale",
                "Shared enrichment has stopped ticking",
                detail=why,
                level="warning")
        else:
            _resolve_notification("enrichment_stale")
    except Exception as e:
        log(f"[Enrichment] Health check failed: {e}")
