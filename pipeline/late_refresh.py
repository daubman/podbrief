"""Pick up stories that arrived after script selection froze.

A scheduled run starts early because its start is back-planned from the
desired-by time minus a worst-case duration estimate - and selection happens
once, when generate_script loads the pool. Everything published between that
moment and upload is invisible to the episode. Measured on run 392
(2026-10-02): selection froze at ~03:10 local for a 07:00 target; the script
stage then ran 109 minutes and the finished episode sat idle for ~2h while the
overnight-US news window kept publishing. The rounds loop cannot cover this -
its slack is consumed before the script stage starts, and for the first
listener the effective deadline is pulled in to the next listener's start, so
there is never room for a late round.

This pass spends the idle time instead: it waits until the finishing reserve
(audio + upload) leaves just enough room, re-fetches and re-scores so the pool
reflects the deadline, then appends a short chapter of stories that were
literally fetched after selection froze - the honest set for "came in after we
went to press".

Fail-open by contract: any error returns zero and the episode proceeds with
the script it already has. A skipped refresh costs a few minutes of freshness;
a broken one must never cost the episode.
"""

import json
from datetime import datetime, timezone

from pipeline.progress import log

# Up to this many stories join the closing chapter. The segment renders are
# the budget (~60-90s each); the chapter stays a bulletin, not a second
# episode.
LATE_REFRESH_MAX_STORIES = 4
LATE_REFRESH_WORD_MAX = 500

# Per-user score floor. This chapter plays right before the sign-off - the bar
# should sit at "clearly worth interrupting the ending for", which is above
# the pool's inclusion floor.
LATE_REFRESH_MIN_SCORE = 0.6

# fetch (~1min of mostly-304s) + score of the new arrivals + up to
# LATE_REFRESH_MAX_STORIES segment renders. If the pass exceeds this it stops
# adding work and ships what it has.
LATE_REFRESH_BUDGET_MIN = 15.0

# Extra cushion between the refresh and the audio+upload reserve so a slow
# segment render cannot push the episode past the deadline.
LATE_MARGIN_MIN = 5.0

# The hold wakes on this interval to fetch and score arrivals rather than
# sleeping through: the tick is blocked for the whole run, so without the
# poll nothing published mid-hold can ever qualify at the check.
HOLD_POLL_S = 10 * 60

# Spoken opener for the chapter. Must match tts._TOPIC_HEADER_RE
# (^(?:Now|And now|Next),?\s+in\b.{0,60}$) so the TTS paragraph filter and the
# story->paragraph mapping treat it exactly like every other chapter header.
LATE_CHAPTER_HEADER = "And now, in news that came in after we went to press."


def _as_utc(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _same_event(candidate, narrated_ids, narrated_titles, session,
                episode_date):
    """Cheap equivalents of the run's dedup stages, replayed against the
    narrated set: stored same-event pairs first, then title word overlap.

    Pairs are scoped to the last few episode_dates - same-event is a property
    of the stories, and a pair judged against yesterday's pool still means the
    listener just heard this story.
    """
    from datetime import timedelta
    from models.db import DedupPair
    since = (frozen_at_fallback(episode_date) - timedelta(days=2)) \
        .strftime("%Y-%m-%d")
    pairs = session.query(DedupPair).filter(
        DedupPair.episode_date >= since).all()
    for p in pairs:
        other = None
        if p.story_a == candidate.id:
            other = p.story_b
        elif p.story_b == candidate.id:
            other = p.story_a
        if other in narrated_ids:
            return True

    from pipeline.dedup import _normalize_title
    cwords = _normalize_title(candidate.title or "")
    if len(cwords) >= 3:
        for title in narrated_titles:
            twords = _normalize_title(title or "")
            if len(twords) >= 2 and \
                    len(cwords & twords) >= max(3, len(cwords) * 0.6):
                return True
    return False


def frozen_at_fallback(episode_date):
    return datetime.strptime(episode_date, "%Y-%m-%d").replace(
        tzinfo=timezone.utc)


def _late_candidates(user_id, episode_date, frozen_at, used_ids,
                     narrated_ids):
    """Stories fetched after selection froze that deserve the closing chapter.

    Runs the same cheap gates the scriptwriter applies - junk, geo scope,
    narratable-source, duplicates - plus the per-listener relevance and
    freshness verdicts where they exist, so the late chapter is held to the
    episode's own standards rather than "anything new".
    """
    from models.db import get_session, Story, UserStoryScore, Topic
    from pipeline.scriptwriter import (
        evaluate_freshness, _junk_reason, _no_narratable_source,
        _llm_relevance_filter)
    from pipeline.geo_scope import drop_reason as _geo_drop

    session = get_session()
    try:
        rows = (session.query(Story, UserStoryScore.relevance_score)
                .join(UserStoryScore,
                      (UserStoryScore.story_id == Story.id)
                      & (UserStoryScore.user_id == user_id))
                .filter(Story.episode_date == episode_date)
                .all())
        candidates = []
        n_post_freeze = 0
        for story, score in rows:
            fetched = _as_utc(story.fetched_at)
            if not fetched or fetched <= frozen_at:
                continue
            n_post_freeze += 1
            if story.id in used_ids:
                continue
            if score is None or score < LATE_REFRESH_MIN_SCORE:
                continue
            if story.duplicate_of:
                continue
            if story.cluster_id and not story.cluster_best:
                continue
            candidates.append(story)
        funnel = [f"{n_post_freeze} post-freeze",
                  f"{len(candidates)} >= {LATE_REFRESH_MIN_SCORE}"]
        if not candidates:
            log(f"[LateRefresh] funnel: {', '.join(funnel)}")
            return []

        try:
            review_exempt = frozenset(
                t.key for t in session.query(Topic).filter(
                    Topic.allow_reviews == True).all())
        except Exception:
            from models.db import TOPIC_ALLOW_REVIEWS
            review_exempt = TOPIC_ALLOW_REVIEWS

        candidates = [s for s in candidates
                      if not (_junk_reason(s, review_exempt)
                              or _geo_drop(s.title or "", s.summary or "",
                                           s.topic)
                              or _no_narratable_source(s))]
        funnel.append(f"{len(candidates)} clean")
        if not candidates:
            log(f"[LateRefresh] funnel: {', '.join(funnel)}")
            return []

        # Cross-day freshness: a just-fetched story can still be a rehash of
        # yesterday's event. Small call budget - this pass is bounded.
        try:
            fresh_ids, _cov = evaluate_freshness(
                user_id, candidates, session, episode_date,
                call_budget=3)
            candidates = [s for s in candidates if s.id in fresh_ids]
        except Exception as e:
            log(f"[LateRefresh] freshness check skipped: {e}")
        session.rollback()
        funnel.append(f"{len(candidates)} fresh")
        if not candidates:
            log(f"[LateRefresh] funnel: {', '.join(funnel)}")
            return []

        # The same per-listener relevance filter the episode used; verdicts
        # are persisted so a tick that already judged a story costs nothing.
        try:
            candidates = _llm_relevance_filter(candidates, user_id=user_id)
        except Exception as e:
            log(f"[LateRefresh] relevance filter skipped: {e}")
        session.rollback()
        funnel.append(f"{len(candidates)} relevant")
        if not candidates:
            log(f"[LateRefresh] funnel: {', '.join(funnel)}")
            return []

        narrated = (session.query(Story.title)
                    .filter(Story.id.in_(list(narrated_ids)[:400])).all()
                    if narrated_ids else [])
        narrated_titles = [t for (t,) in narrated]
        candidates = [s for s in candidates
                      if not _same_event(s, narrated_ids, narrated_titles,
                                         session, episode_date)]
        funnel.append(f"{len(candidates)} new-event")
        log(f"[LateRefresh] funnel: {', '.join(funnel)}")

        score_by_id = {s.id: sc for s, sc in rows}
        candidates.sort(key=lambda s: score_by_id.get(s.id) or 0,
                        reverse=True)
        out = list(candidates)
        for s in out:
            session.expunge(s)
        return out
    finally:
        session.close()


def late_refresh_episode(user_id, episode_date, user_name,
                         frozen_at, deadline=None):
    """Wait as late as the deadline allows, then splice fresh stories.

    `frozen_at` is the moment generate_script loaded its pool - the selection
    freeze. `deadline` is the run's effective desired-by (already pulled in for
    the next listener when serialized). Returns {"added": int, "held_min":
    float} - held_min is the sleep time, so pipeline timing can separate
    deliberate wait from compute instead of folding it into the estimate.

    The wait is the point: a run that finished scripting two hours early was
    wasting that slack entirely. Holding the chapter build until deadline
    minus the finishing reserve converts idle time into freshness - the same
    trade the rounds loop makes, applied to the post-script window it cannot
    reach.
    """
    from pipeline.aggregator import fetch_all_stories
    from pipeline.scorer import score_stories
    from pipeline.segments import select_for_budget, assemble_chapter
    from pipeline.orchestrator import (
        _sleep_with_progress, TTS_RESERVE_MIN, UPLOAD_RESERVE_MIN)
    from models.db import get_session, Episode
    from pipeline import progress as prog
    import time as _time

    frozen_at = _as_utc(frozen_at) or datetime.now(timezone.utc)
    held_s = 0.0

    def _ret(n):
        return {"added": n, "held_min": round(held_s / 60.0, 1)}

    # Work out the hold FIRST. Measured 2026-10-09: a run whose script
    # finished with ~27min to deadline still paid ~62min of fetch+score
    # before checking the clock, blew the deadline, then discarded its own
    # candidates at the render guard. When there is no dead time, the
    # candidate query only sees tick-scored stories anyway, so the whole
    # pre-pass is spend without benefit.
    delay = None
    if deadline is not None:
        finish_reserve = (LATE_REFRESH_BUDGET_MIN + TTS_RESERVE_MIN
                          + UPLOAD_RESERVE_MIN + LATE_MARGIN_MIN)
        delay = deadline.timestamp() - finish_reserve * 60 - _time.time()

    # Fetch + score BEFORE the hold, not after - but only when dead time
    # exists to spend it in. Measured 2026-10-05: the post-hold fetch+score
    # took ~50min (full enrichment of everything the ticks hadn't reached
    # yet) and pushed the pass past its render guard - user 2's run found
    # candidates (the Nobel story, fetched and scored by this very call)
    # and shipped them anyway as "out of budget". Scoring while slack
    # exists means the expensive work happens in dead time; the enrichment
    # tick keeps scoring during the hold, so the post-hold phase only
    # needs a cheap fetch + a fresh candidate query.
    if delay is None or delay > 60:
        fetch_all_stories(user_id, episode_date)
        score_stories(user_id, episode_date)

    if delay is not None and delay > 60:
        # Recompute: the pre-pass just consumed some of the dead time.
        delay = deadline.timestamp() - finish_reserve * 60 - _time.time()
        if delay > 60:
            log(f"[LateRefresh] user {user_name}: script is ready early; "
                f"holding {delay / 60:.0f}min so the closing chapter can "
                f"pick up stories published in the meantime")
            # Poll instead of sleeping through: the enrichment tick cannot
            # start while this run is active, so a story published mid-hold
            # is only fetched - unscored, hence ineligible - by the post-hold
            # pass below. Scoring arrivals on each wake converts dead time
            # into candidates; the model is idle and the work is incremental
            # after the pre-pass. Measured on 2026-10-17: user 2's 38min hold
            # left 64 post-freeze stories scored only after the candidate
            # check and 33 never scored - the window was dark by design.
            while delay > 60:
                t_hold = _time.time()
                _sleep_with_progress(min(delay, HOLD_POLL_S), user_id,
                                     episode_date, deadline.timestamp())
                held_s += _time.time() - t_hold
                delay = (deadline.timestamp() - finish_reserve * 60
                         - _time.time())
                if delay <= 30:
                    break
                try:
                    fetch_all_stories(user_id, episode_date)
                    score_stories(user_id, episode_date)
                except Exception as e:
                    log(f"[LateRefresh] hold poll failed "
                        f"({type(e).__name__}: {e})")
                delay = (deadline.timestamp() - finish_reserve * 60
                         - _time.time())

    prog.update(user_id, episode_date, "late_refresh",
                "Checking for stories published since scripting...", 75)
    # Cheap fetch only - no score_stories here. A story fetched in this call
    # has no per-user score and cannot qualify anyway; the tick scores it
    # later for the feed. Rescoring inside the finishing reserve is what
    # burned the pass's whole budget on 10-05.
    fetch_all_stories(user_id, episode_date)

    session = get_session()
    try:
        episode = (session.query(Episode)
                   .filter(Episode.user_id == user_id,
                           Episode.date == episode_date)
                   .order_by(Episode.id.desc()).first())
        if not episode or not episode.script:
            return _ret(0)
        script_data = episode.script
        while isinstance(script_data, str):
            script_data = json.loads(script_data)
        chapters = script_data.get("chapters") or []
        if not chapters:
            return _ret(0)
        used_ids = set(script_data.get("_used_story_ids") or [])
        narrated_ids = set()
        for ch in chapters:
            narrated_ids.update(ch.get("story_ids") or [])
        used_ids.update(narrated_ids)
    finally:
        session.close()

    candidates = _late_candidates(user_id, episode_date, frozen_at, used_ids,
                                  narrated_ids)
    if not candidates:
        log(f"[LateRefresh] user {user_name}: no qualifying stories arrived "
            f"after selection froze")
        return _ret(0)

    # The audio+upload reserve starts after this pass. If the candidates' own
    # judging already ate the budget, stop rather than let a slow segment
    # render push the episode past the deadline.
    if deadline is not None:
        finish_only = (TTS_RESERVE_MIN + UPLOAD_RESERVE_MIN
                       + LATE_MARGIN_MIN) * 60
        if _time.time() > deadline.timestamp() - finish_only:
            log(f"[LateRefresh] user {user_name}: out of budget before "
                f"segment rendering; shipping the script as-is")
            return _ret(0)

    prog.update(user_id, episode_date, "late_refresh",
                f"Writing the closing chapter ({min(len(candidates), LATE_REFRESH_MAX_STORIES)} stories)...", 80)
    texts, chosen, used_words, _reused = select_for_budget(
        candidates, LATE_REFRESH_WORD_MAX, LATE_REFRESH_MAX_STORIES)
    if not chosen:
        log(f"[LateRefresh] user {user_name}: {len(candidates)} candidates "
            f"but no renderable segments")
        return _ret(0)

    from pipeline.scriptwriter import _parse_story_entities
    chapter = {
        "title": "Just In",
        "topic": "late_breaking",
        "script": (LATE_CHAPTER_HEADER + "\n\n"
                   + assemble_chapter(texts)),
        "story_para_counts": [
            max(1, len([q for q in t.split("\n\n") if q.strip()]))
            for t in texts],
        "story_ids": [s.id for s in chosen],
        "story_titles": [s.title for s in chosen],
        "story_entities": [_parse_story_entities(s) for s in chosen],
        "overflow_ids": [],
        "overflow_titles": [],
    }

    session = get_session()
    try:
        episode = (session.query(Episode)
                   .filter(Episode.user_id == user_id,
                           Episode.date == episode_date)
                   .order_by(Episode.id.desc()).first())
        if not episode or not episode.script:
            return _ret(0)
        script_data = episode.script
        while isinstance(script_data, str):
            script_data = json.loads(script_data)
        chapters = script_data.get("chapters") or []

        # Before the sign-off. The chapter is a bulletin, so it belongs after
        # the topic chapters but before "Thanks for listening".
        insert_at = len(chapters)
        if chapters and chapters[-1].get("topic") == "signoff":
            insert_at -= 1
        chapters.insert(insert_at, chapter)

        used = script_data.get("_used_story_ids") or []
        used.extend(s.id for s in chosen)
        script_data["_used_story_ids"] = used
        script_data["chapters"] = chapters

        episode.script = json.dumps(script_data)
        episode.chapters = chapters
        existing_used = episode.used_story_ids
        try:
            existing_used = json.loads(existing_used) if existing_used else []
            while isinstance(existing_used, str):
                existing_used = json.loads(existing_used)
        except Exception:
            existing_used = []
        episode.used_story_ids = json.dumps(existing_used + chapter["story_ids"])
        session.commit()
    finally:
        session.close()

    log(f"[LateRefresh] user {user_name}: added {len(chosen)} stories "
        f"({used_words}w) as a closing chapter")
    return _ret(len(chosen))
