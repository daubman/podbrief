"""The continuous, listen-whenever feed.

Scheduled episodes curate once per run; the feed derives the best unheard
queue lazily, per item delivery, so a story that arrived a minute ago can
outrank one queued an hour ago. Nothing is snapshotted: pre-emption is the
derivation itself.

Three kinds of "not fresh" are handled differently:

- listened   - a `listened` StoryEvent within HEARD_COOLDOWN_H. Excluded from
               the primary pool; eligible to resurface after the cooldown on
               heavy-listening days, with a score penalty.
- skipped    - a `skipped` StoryEvent inside its reason's cooldown. Same
               resurfacing path, sooner.
- unplayed   - served in a session that closed, or narrated in an episode with
               no listen events. Stays fully eligible (served) or re-enters
               via the resurface tier (episode-delivered) after a short
               cooldown - "delivered" is weaker evidence than "heard".

Episode-delivered stories (in used_story_ids of a recent episode) are excluded
from the primary pool for NARRATED_COOLDOWN_H even with no listen events:
Spotify plays leave no StoryEvents, so absence of events cannot prove the
episode was never heard.

M5 is never consulted here. Its demotions arrive as `m5_screen` exclusions and
`demoted` story status, which the derivation reads as ordinary data.
"""
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func

from models.db import (CATEGORY_ORDER, TOPIC_CATEGORY_DEFAULTS, Episode,
                       ListenSession, SessionItem, Story, StoryAudioFile,
                       StoryEvent, StoryStatus, StorySegment, TopicWeight,
                       UserStoryScore)
from pipeline.progress import log

ENABLED = os.getenv("CONTINUOUS_FEED", "1").lower() not in ("0", "false", "no")

FEED_MIN_SCORE = float(os.getenv("FEED_MIN_SCORE", "0.5"))
FEED_WINDOW_DAYS = 2            # episode_date horizon, same as carryover
RESURFACE_DAYS = 7              # how far back resurfacing can reach
SESSION_CAP = 30
TOPIC_CAP = 4                   # per topic in the first pass
MIN_FRESH_ITEMS = 5             # below this, admit resurfaced items
SESSION_TTL_MIN = 120           # idle longer than this = next open starts fresh

HEARD_COOLDOWN_H = 48
NARRATED_COOLDOWN_H = 20        # episode-delivered, no events: weaker than heard
SKIP_COOLDOWN_H = {"button": 18, "bailout": 18, "jumped": 6}
SKIP_COOLDOWN_DEFAULT_H = 12

RESURFACE_PENALTY = 0.7         # score multiplier for resurfaced items
RESURFACE_MAX_PLAYS = 2         # lifetime listened events before never again
AUDIO_READY_BONUS = 0.05
SEGMENT_REUSE_BONUS = 0.10      # mirrors scriptwriter's constant
JUST_IN_BONUS = 0.08
JUST_IN_HOURS = 2

# Per-tick bounds for the enrichment pre-write pass. Segments are shared across
# listeners so writes dedupe; audio is per-voice so each user costs separately.
PRESYNTH_TOP_N = 15
SEGMENT_WRITES_PER_TICK = 6
SYNTH_PER_TICK = 10

# Interactive warm-up: when a listener opens Listen (or changes voice), the
# head of their queue synthesises in the background so pressing play does not
# wait on a cold LLM+TTS call inside the audio request. Bounded and throttled;
# presynth at tick end remains the primary warmer.
WARM_TOP_N = int(os.getenv("FEED_WARM_TOP_N", "4"))
WARM_MIN_INTERVAL_S = float(os.getenv("FEED_WARM_MIN_INTERVAL_S", "60"))

# One lock per (story_id, voice-key): an on-demand audio GET and a background
# warm for the same render must not race - two synthesisers would write the
# same mp3 path concurrently and the loser could serve a truncated file.
_SYNTH_LOCKS_GUARD = threading.Lock()
_SYNTH_LOCKS = {}
_WARM_GUARD = threading.Lock()
_WARM_RUNNING = set()
_WARM_LAST = {}


def _synth_lock(story_id, key_voice):
    with _SYNTH_LOCKS_GUARD:
        return _SYNTH_LOCKS.setdefault(
            (story_id, key_voice), threading.Lock())

# Verdicts that keep a story out regardless of score. Same durability rule the
# carryover uses: freshness/dedup/entity-net/junk are durable; 'budget' ran out
# of room and 'llm_relevance' is one stochastic draw, so both earn another look.
DURABLE_EXCLUSIONS = {
    "llm_freshness", "entity_repeat", "scorer_duplicate", "dedup",
    "no_narratable_source", "m5_screen", "junk",
}


def _latest_exclusion(uss):
    """Most recent exclusion_history verdict for a score row, or the scalar."""
    hist = uss.exclusion_history or {}
    if hist:
        return hist[max(hist)]
    return uss.exclusion_reason


def _events_by_story(session, user_id):
    """Latest StoryEvent per story, plus listen counts, over the resurface
    horizon. Events older than that cannot matter: the story is outside the
    query window anyway.

    Returned as {story_id: StoryEvent} and {story_id: int}.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=RESURFACE_DAYS)
    rows = (session.query(StoryEvent)
            .filter(StoryEvent.user_id == user_id,
                    StoryEvent.created_at >= cutoff)
            .order_by(StoryEvent.created_at.asc()).all())
    latest = {}
    listens = {}
    for ev in rows:
        latest[ev.story_id] = ev
        if ev.kind == "listened":
            listens[ev.story_id] = listens.get(ev.story_id, 0) + 1
    return latest, listens


def _narrated_map(session, user_id):
    """story_id -> newest episode delivery time over the resurface window.

    Delivered in an episode is weaker evidence than a listen event (Spotify
    plays leave none), but it still counts: inside NARRATED_COOLDOWN_H the
    story sits out entirely, after that it can only come back through the
    resurface tier.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=RESURFACE_DAYS)
    out = {}
    for ep in (session.query(Episode)
               .filter(Episode.user_id == user_id,
                       Episode.created_at >= cutoff).all()):
        ids = ep.used_story_ids
        if isinstance(ids, str):
            import json
            try:
                ids = json.loads(ids)
            except Exception:
                ids = []
        for sid in (ids or []):
            if sid not in out or ep.created_at > out[sid]:
                out[sid] = ep.created_at
    return out


def _current_segment_version():
    """The prompt_version get_segment would write under right now."""
    from pipeline.prompt_manager import get_prompt as _gp_seg
    from pipeline.segments import SEGMENT_PROMPT_VERSION, SEGMENT_SYSTEM
    _, _, variant = _gp_seg("segment", SEGMENT_SYSTEM)
    return (SEGMENT_PROMPT_VERSION if variant == "baseline"
            else f"{SEGMENT_PROMPT_VERSION}+opt")


def eligible_pool(session, user_id, exclude_ids=None, include_resurfaced=False):
    """Scored, subscribed, unheard stories - the feed's candidate set.

    Each returned story carries `feed_score`, `feed_tier` ('fresh' or one of
    the resurface reasons) and `has_audio` for ordering and audit.
    """
    user_topics = {tw.topic: tw.weight for tw in session.query(TopicWeight).filter(
        TopicWeight.user_id == user_id, TopicWeight.weight > 0)}
    if not user_topics:
        return []

    now = datetime.now(timezone.utc)
    today = now.date()
    dates = [(today - timedelta(days=d)).strftime("%Y-%m-%d")
             for d in range(FEED_WINDOW_DAYS + 1)]
    score_expr = func.coalesce(UserStoryScore.relevance_score, Story.llm_score)

    latest_ev, listen_counts = _events_by_story(session, user_id)
    narrated = _narrated_map(session, user_id)
    exclude_ids = set(exclude_ids or ())

    def _age_h(ts):
        if ts and not ts.tzinfo:
            ts = ts.replace(tzinfo=timezone.utc)
        return (now - ts).total_seconds() / 3600 if ts else 999.0

    # Where a story stands relative to this listener: None = untouched, "cool"
    # = inside a cooldown (hard block), anything else = a resurface tier name.
    # A `listened` event is durable evidence - it can never be fresh again, it
    # can only come back through resurfacing once the cooldown expires.
    def _classify(story_id):
        ev = latest_ev.get(story_id)
        if ev is not None:
            age = _age_h(ev.created_at)
            if ev.kind == "listened":
                return "cool" if age < HEARD_COOLDOWN_H else ("resurface:heard", age)
            cool = SKIP_COOLDOWN_H.get(ev.reason, SKIP_COOLDOWN_DEFAULT_H)
            return "cool" if age < cool else ("resurface:skipped", age)
        ep_at = narrated.get(story_id)
        if ep_at is not None:
            age = _age_h(ep_at)
            return "cool" if age < NARRATED_COOLDOWN_H else ("resurface:narrated", age)
        return None

    rows = _candidates(session, user_id, user_topics, dates, score_expr)

    seg_ver = _current_segment_version()
    from pipeline.segments import MIN_SEGMENT_WORDS
    cand_ids = [st.id for st, _ in rows]
    seg_ids = {r.story_id for r in session.query(StorySegment.story_id).filter(
        StorySegment.story_id.in_(cand_ids),
        StorySegment.prompt_version == seg_ver,
        StorySegment.word_count >= MIN_SEGMENT_WORDS)} if cand_ids else set()
    # The stored voice is the full cache key (remote name + rate/pitch
    # suffix), so the readiness check must use the same key - comparing the
    # bare remote name never matches a tuned voice and every queued item
    # reports has_audio=False.
    key_voice = (_remote_key_voice_for(session, user_id)
                 or _remote_voice_for(session, user_id)
                 or _user_voice(session, user_id))
    audio_ids = {r.story_id for r in session.query(StoryAudioFile.story_id).filter(
        StoryAudioFile.story_id.in_(cand_ids),
        StoryAudioFile.voice == key_voice,
        StoryAudioFile.prompt_version == seg_ver)} if cand_ids else set()

    def _attach(st, uss):
        score = (uss.relevance_score if uss and uss.relevance_score is not None
                 else (st.llm_score or 0.3))
        st.feed_score = score
        st.has_audio = st.id in audio_ids
        st.has_segment = st.id in seg_ids

    fresh, resurfaced = [], []
    from pipeline.geo_scope import drop_reason as _geo_drop_reason
    for st, uss in rows:
        if st.id in exclude_ids:
            continue
        if uss and _latest_exclusion(uss) in DURABLE_EXCLUSIONS:
            continue
        # Geographic relevance: far-town municipal local_news and deals the
        # listener cannot use never enter the queue.
        if _geo_drop_reason(st.title or "", st.summary or "", st.topic):
            continue
        cls = _classify(st.id)
        if cls == "cool":
            continue
        if cls is None:
            _attach(st, uss)
            st.feed_tier = "fresh"
            fresh.append(st)
        elif include_resurfaced:
            tier, age_h = cls
            if listen_counts.get(st.id, 0) >= RESURFACE_MAX_PLAYS:
                continue
            _attach(st, uss)
            st.feed_tier = tier
            st.resurface_age_h = round(age_h, 1)
            # Score and time-since-heard both matter: the flat penalty plus a
            # decay means something heard six hours ago loses to something
            # heard two days ago.
            decay = min(1.0, age_h / HEARD_COOLDOWN_H)
            st.feed_score = st.feed_score * RESURFACE_PENALTY * (0.5 + 0.5 * decay)
            resurfaced.append(st)

    # Resurfacing also reaches beyond the fresh window: a story whose cooldown
    # expired is older than the primary horizon by definition, so the first
    # query cannot see it. Only queried when the fresh pool is thin.
    if include_resurfaced and len(fresh) < MIN_FRESH_ITEMS:
        fresh_ids = {s.id for s in fresh}
        r_dates = [(today - timedelta(days=d)).strftime("%Y-%m-%d")
                   for d in range(FEED_WINDOW_DAYS + 1, RESURFACE_DAYS + 1)]
        for st, uss in _candidates(session, user_id, user_topics,
                                   r_dates, score_expr):
            if st.id in exclude_ids or st.id in fresh_ids:
                continue
            if uss and _latest_exclusion(uss) in DURABLE_EXCLUSIONS:
                continue
            if _geo_drop_reason(st.title or "", st.summary or "", st.topic):
                continue
            cls = _classify(st.id)
            if not cls or cls == "cool":
                continue        # never touched stories this old are just stale
            tier, age_h = cls
            if listen_counts.get(st.id, 0) >= RESURFACE_MAX_PLAYS:
                continue
            _attach(st, uss)
            st.feed_tier = tier
            st.resurface_age_h = round(age_h, 1)
            decay = min(1.0, age_h / HEARD_COOLDOWN_H)
            st.feed_score = st.feed_score * RESURFACE_PENALTY * (0.5 + 0.5 * decay)
            resurfaced.append(st)

    # Routine-incident local_news demotes below civic items in the queue,
    # matching the episode pass. Verdicts are cached story-keyed, so a
    # repeat feed build costs no LLM call. Fail-open on any error.
    try:
        from pipeline.local_blotter import (BLOTTER_PENALTY,
                                            flag_routine_incidents)
        _bflagged = flag_routine_incidents(fresh + resurfaced)
        if _bflagged:
            for st in fresh + resurfaced:
                if st.id in _bflagged:
                    st.feed_score = max(0.0, st.feed_score - BLOTTER_PENALTY)
            fresh.sort(key=lambda s: s.feed_score, reverse=True)
            resurfaced.sort(key=lambda s: s.feed_score, reverse=True)
    except Exception as e:
        log(f"[Blotter] feed demotion skipped: {e}")
    return fresh, resurfaced


def _candidates(session, user_id, user_topics, dates, score_expr):
    return (session.query(Story, UserStoryScore)
            .outerjoin(UserStoryScore,
                       (UserStoryScore.story_id == Story.id)
                       & (UserStoryScore.user_id == user_id))
            .filter(Story.episode_date.in_(dates),
                    Story.topic.in_(user_topics.keys()),
                    Story.status.in_([StoryStatus.PENDING, StoryStatus.PROMOTED]),
                    Story.duplicate_of.is_(None),
                    score_expr >= FEED_MIN_SCORE)
            .order_by(score_expr.desc()).all())


def _user_voice(session, user_id):
    from models.db import User
    u = session.get(User, user_id)
    return (u.voice if u and u.voice else None) or "af_heart"


def derive_queue(session, user_id, exclude_ids=None):
    """The ordered would-be queue for this listener right now.

    Topic-structured: CATEGORY_ORDER first, then topics by subscription weight,
    then stories by adjusted score inside the topic. Fresh items always precede
    resurfaced ones; resurfacing only engages when the fresh pool is thin.
    """
    fresh, resurfaced = eligible_pool(
        session, user_id, exclude_ids=exclude_ids,
        include_resurfaced=True)
    pool = fresh if len(fresh) >= MIN_FRESH_ITEMS else fresh + resurfaced

    weights = {tw.topic: tw.weight for tw in session.query(TopicWeight).filter(
        TopicWeight.user_id == user_id, TopicWeight.weight > 0)}
    now = datetime.now(timezone.utc)

    def adj(st):
        s = st.feed_score
        if getattr(st, "has_segment", False):
            s += SEGMENT_REUSE_BONUS
        if getattr(st, "has_audio", False):
            s += AUDIO_READY_BONUS
        fa = st.fetched_at
        if fa and not fa.tzinfo:
            fa = fa.replace(tzinfo=timezone.utc)
        if fa and (now - fa).total_seconds() < JUST_IN_HOURS * 3600:
            s += JUST_IN_BONUS
        return s

    def cat_idx(topic):
        cat = TOPIC_CATEGORY_DEFAULTS.get(topic, "lifestyle")
        return CATEGORY_ORDER.index(cat) if cat in CATEGORY_ORDER else 99

    ordered = []
    per_topic = {}
    for tier_name, group in (("fresh", [s for s in pool if s.feed_tier == "fresh"]),
                             ("resurfaced", [s for s in pool if s.feed_tier != "fresh"])):
        group_sorted = sorted(
            group, key=lambda s: (cat_idx(s.topic),
                                  -weights.get(s.topic, 1.0),
                                  -adj(s)))
        # First pass honours the per-topic cap; the second fills any room left.
        deferred = []
        for st in group_sorted:
            if per_topic.get(st.topic, 0) >= TOPIC_CAP:
                deferred.append(st)
                continue
            per_topic[st.topic] = per_topic.get(st.topic, 0) + 1
            ordered.append(st)
        for st in deferred:
            if len(ordered) >= SESSION_CAP:
                break
            ordered.append(st)

    return ordered[:SESSION_CAP]


def _story_entities(st):
    """Entity display names for chips. The JSON column stores a JSON string
    of the array, so the attribute is a str that needs one loads."""
    import json
    ents = st.entities
    for _ in range(2):
        if isinstance(ents, str):
            try:
                ents = json.loads(ents)
            except Exception:
                ents = []
    if not isinstance(ents, list):
        return []
    return [e.get("name") if isinstance(e, dict) else str(e)
            for e in ents if e][:8]


def _segment_texts(session, story_ids, seg_ver):
    """story_id -> narration text for ids with a cached segment."""
    if not story_ids:
        return {}
    return {r.story_id: r.text for r in session.query(
        StorySegment.story_id, StorySegment.text).filter(
        StorySegment.story_id.in_(story_ids),
        StorySegment.prompt_version == seg_ver)}


def _topic_labels():
    from pipeline.entities import get_topic_labels
    return get_topic_labels()


def queue_payload(session, user_id, exclude_ids=None):
    """JSON-ready queue view for the API and the debug endpoint."""
    stories = derive_queue(session, user_id, exclude_ids)
    seg_ver = _current_segment_version()
    texts = _segment_texts(session, [st.id for st in stories], seg_ver)
    labels = _topic_labels()
    out = []
    for i, st in enumerate(stories):
        out.append({
            "position": i,
            "story_id": st.id,
            "title": st.title,
            "topic": st.topic,
            "topic_label": labels.get(st.topic, st.topic),
            "category": TOPIC_CATEGORY_DEFAULTS.get(st.topic, "lifestyle"),
            "score": round(st.feed_score, 3),
            "tier": st.feed_tier,
            "has_audio": getattr(st, "has_audio", False),
            "has_segment": getattr(st, "has_segment", False),
            "entities": _story_entities(st),
            # What will be read aloud: the cached narration segment, or the
            # clean summary as a preview until the segment writer runs.
            "preview": texts.get(st.id) or st.clean_summary or st.summary or "",
            "source": st.source.name if st.source else None,
            "resurface_age_h": getattr(st, "resurface_age_h", None),
            "published_at": st.published_at.isoformat() if st.published_at else None,
            "fetched_at": st.fetched_at.isoformat() if st.fetched_at else None,
        })
    return out


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

def open_session(session, user_id, restart=False):
    """Resume the open session if it's still warm, else close it and start one.

    One open session per user at a time. A session gone idle past SESSION_TTL
    is closed with its served items reverting to eligibility (unplayed).

    restart=True forces a fresh session even while the current one is warm:
    the served set resets, so stories served but never evented re-enter the
    queue immediately - that is the feed's "loop back to the top". Items with
    real listened/skipped events still honour their cooldowns.
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=SESSION_TTL_MIN)
    sess = (session.query(ListenSession)
            .filter(ListenSession.user_id == user_id,
                    ListenSession.status == "open")
            .order_by(ListenSession.id.desc()).first())
    if sess:
        la = sess.last_active_at
        if la and not la.tzinfo:
            la = la.replace(tzinfo=timezone.utc)
        if la and la >= cutoff and not restart:
            return sess
        sess.status = "closed"
        session.commit()
    fresh, resurfaced = eligible_pool(session, user_id, include_resurfaced=True)
    sess = ListenSession(user_id=user_id, status="open", queue_meta={
        "fresh": len(fresh), "resurfaced": len(resurfaced),
        "params": {"min_score": FEED_MIN_SCORE, "topic_cap": TOPIC_CAP,
                   "session_cap": SESSION_CAP},
    })
    session.add(sess)
    session.commit()
    return sess


def next_item(session, sess):
    """Serve the head of the re-derived queue, or None when it's empty.

    Idempotent: an item still 'served' or 'in_progress' is returned again with
    its saved position rather than advancing the queue, so a page reload or a
    flaky client resumes instead of skipping. The queue only advances on a
    terminal event (listened | skipped). Pre-emption lives in the derivation:
    the head is recomputed on every call, so a story fetched since the last
    item lands ahead of everything unserved.
    """
    if sess.status != "open":
        return None
    pending = (session.query(SessionItem)
               .filter(SessionItem.session_id == sess.id,
                       SessionItem.state.in_(["served", "in_progress"]))
               .order_by(SessionItem.id.desc()).first())
    if pending:
        st = session.get(Story, pending.story_id)
        if st:
            # Worth a log line: when this fires right after a story ended it
            # means the terminal event has not landed yet (lock contention or
            # a lost write), and the client re-serves a finished story.
            log(f"[Feed] re-serving pending story {st.id} "
                f"(state={pending.state}, session={sess.id})")
            return _item_payload(session, sess, pending, st)
        pending.state = "skipped"
        pending.skip_reason = "gone"
        session.commit()
    served = {i.story_id for i in session.query(SessionItem)
              .filter(SessionItem.session_id == sess.id)}
    queue = derive_queue(session, sess.user_id, exclude_ids=served)
    if not queue:
        log(f"[Feed] queue empty for user {sess.user_id} (session {sess.id})")
        return None
    # Prefer the first playable story over the raw head: a cold serve leaves
    # the audio GET parked through a whole segment write + synth (~2.5min
    # measured under Kokoro on 10-13) and dead air reads as a hang. A cold
    # head keeps its queue slot and is served once warm renders it; serve the
    # raw head only when nothing at all is playable.
    st = next((s for s in queue if getattr(s, "has_audio", False)), None)
    if st is None:
        st = next((s for s in queue if getattr(s, "has_segment", False)),
                  queue[0])
    item = SessionItem(session_id=sess.id, story_id=st.id, state="served")
    session.add(item)
    sess.last_active_at = datetime.now(timezone.utc)
    session.commit()
    log(f"[Feed] serving story {st.id} to user {sess.user_id} "
        f"(session {sess.id}, {(st.title or '')[:60]})")
    # Pull the render forward: an active session consumes the queue faster
    # than presynth ticks alone keep up with.
    warm_queue_async(sess.user_id)
    return _item_payload(session, sess, item, st)


def _item_payload(session, sess, item, st):
    seg_ver = _current_segment_version()
    key_voice = (_remote_key_voice_for(session, sess.user_id)
                 or _remote_voice_for(session, sess.user_id)
                 or _user_voice(session, sess.user_id))
    from pipeline.segments import MIN_SEGMENT_WORDS
    seg = (session.query(StorySegment)
           .filter_by(story_id=st.id, prompt_version=seg_ver).first())
    has_audio = (session.query(StoryAudioFile.id)
                 .filter_by(story_id=st.id, voice=key_voice,
                            prompt_version=seg_ver).first() is not None)
    labels = _topic_labels()
    return {
        "session_id": sess.id,
        "item_id": item.id,
        "story_id": st.id,
        "title": st.title,
        "topic": st.topic,
        "topic_label": labels.get(st.topic, st.topic),
        "category": TOPIC_CATEGORY_DEFAULTS.get(st.topic, "lifestyle"),
        "tier": getattr(st, "feed_tier", "fresh"),
        "score": round(getattr(st, "feed_score", st.llm_score or 0), 3),
        "item_state": item.state,
        "position_ms": item.position_ms or 0,
        "audio_url": f"/api/feed/{sess.user_id}/audio/{st.id}",
        "link_url": f"/api/stories/{st.id}/link",
        "source": st.source.name if st.source else None,
        "entities": _story_entities(st),
        "preview": ((seg.text if seg else None)
                    or st.clean_summary or st.summary or ""),
        "has_audio": has_audio,
        "has_segment": bool(seg and seg.word_count >= MIN_SEGMENT_WORDS),
        "published_at": st.published_at.isoformat() if st.published_at else None,
    }


def mark_item(session, sess, story_id, state, position_ms=0, skip_reason=None):
    item = (session.query(SessionItem)
            .filter_by(session_id=sess.id, story_id=story_id)
            .order_by(SessionItem.id.desc()).first())
    if not item:
        # A story played by clicking it in the queue never passed through
        # next_item - record it as served so the event has somewhere to land.
        item = SessionItem(session_id=sess.id, story_id=story_id,
                           state="served")
        session.add(item)
        session.flush()
    elif item.state == "listened":
        # A heard story stays heard. Trailing 'in_progress' ticks keep
        # arriving after the event (onPause fires on track end), and the
        # client's item-state 'skipped' close for a >50% listen must not
        # erase the listen. Position updates still land.
        item.position_ms = int(position_ms or 0)
        sess.last_active_at = datetime.now(timezone.utc)
        session.commit()
        return item
    elif item.state == "skipped" and state != "listened":
        # A skip stays a skip against 'in_progress' ticks; a genuine later
        # listen (resurfaced, played through) upgrades it below.
        item.position_ms = int(position_ms or 0)
        sess.last_active_at = datetime.now(timezone.utc)
        session.commit()
        return item
    item.state = state
    item.position_ms = int(position_ms or 0)
    if skip_reason:
        item.skip_reason = skip_reason
    sess.last_active_at = datetime.now(timezone.utc)
    session.commit()
    return item


def apply_listen_signal(session, user_id, story, kind, weight=1.0):
    """The implicit preference nudge for a listen or a skip.

    Same magnitudes the episode routes use: a listen is +0.002 source / +0.001
    per entity; a skip is -0.004/-0.002 scaled by weight (jumped = 0.5). Kept
    here so the feed and the episode player cannot drift apart.
    """
    import json
    from models.db import Entity
    from pipeline.entities import resolve_entity
    from pipeline.scorer import _implicit_upsert

    sign = 1.0 if kind == "listened" else -1.0
    src_mag, ent_mag = (0.002, 0.001) if kind == "listened" else (0.004, 0.002)
    try:
        if story.source:
            _implicit_upsert(session, user_id, "source",
                             story.source.name, sign * src_mag * weight)
        from pipeline.geo_scope import routine_crime_tag
        if routine_crime_tag(story.title, story.summary):
            _implicit_upsert(session, user_id, "content_class",
                             "routine_crime", sign * ent_mag * weight)
        if story.entities:
            ents = (json.loads(story.entities)
                    if isinstance(story.entities, str) else story.entities)
            for ent in (ents or [])[:5]:
                resolved = resolve_entity(ent)
                ent_obj = session.query(Entity).filter_by(
                    canonical=resolved).first()
                dim = ("concept" if ent_obj and ent_obj.entity_type == "concept"
                       else "entity")
                _implicit_upsert(session, user_id, dim, resolved,
                                 sign * ent_mag * weight)
        session.commit()
    except Exception as e:
        log(f"[Feed] implicit signal failed for story {story.id}: {e}")


def record_item_event(session, sess, story_id, kind, reason=None,
                      position_ms=0):
    """A listen or skip on a served item: SessionItem state + StoryEvent +
    implicit signal. Returns the updated item or None."""
    story = session.get(Story, story_id)
    if not story:
        return None
    weight = 0.5 if reason == "jumped" else 1.0
    # A second identical event on an already-terminal item is a duplicate -
    # the client marks 'listened' at >50% AND at ended, and a replayed story
    # must not burn both RESURFACE_MAX_PLAYS slots in one hearing.
    existing = (session.query(SessionItem)
                .filter_by(session_id=sess.id, story_id=story_id)
                .order_by(SessionItem.id.desc()).first())
    terminal = "listened" if kind == "listened" else "skipped"
    if existing and existing.state == terminal:
        return existing
    if existing and existing.state == "listened" and kind == "skipped":
        # A heard story can't become a skip: the listen already counted, and
        # recording a skip on top would apply a negative signal to a story
        # the listener played through.
        return existing
    item = mark_item(session, sess, story_id, terminal, position_ms, reason)
    session.add(StoryEvent(user_id=sess.user_id, story_id=story_id,
                           session_id=sess.id, source="feed",
                           kind=kind, reason=reason, weight=weight))
    session.commit()
    apply_listen_signal(session, sess.user_id, story, kind, weight)
    return item


def session_history_payload(session, sess):
    """A session's items in serve order, with display fields for the Listen
    history rail. Played rows stay mounted above the playhead, so a reload
    needs enough shape here to re-render them (title, source, entities,
    preview) - and to let a finished story's row accept flags and replays.
    """
    items = (session.query(SessionItem)
             .filter_by(session_id=sess.id)
             .order_by(SessionItem.id).all())
    stories = {st.id: st for st in session.query(Story).filter(
        Story.id.in_([i.story_id for i in items])).all()} if items else {}
    seg_ver = _current_segment_version()
    texts = _segment_texts(session, list(stories), seg_ver)
    labels = _topic_labels()
    scores = {r.story_id: r.relevance_score for r in session.query(
        UserStoryScore.story_id, UserStoryScore.relevance_score).filter(
            UserStoryScore.user_id == sess.user_id,
            UserStoryScore.story_id.in_(list(stories)))} if stories else {}
    key_voice = (_remote_key_voice_for(session, sess.user_id)
                 or _remote_voice_for(session, sess.user_id)
                 or _user_voice(session, sess.user_id))
    audio_ids = {r.story_id for r in session.query(
        StoryAudioFile.story_id).filter(
            StoryAudioFile.story_id.in_(list(stories)),
            StoryAudioFile.voice == key_voice,
            StoryAudioFile.prompt_version == seg_ver)} if stories else set()
    out = []
    for it in items:
        st = stories.get(it.story_id)
        if not st:
            continue
        sc = scores.get(st.id)
        out.append({
            "story_id": it.story_id,
            "state": it.state,
            "position_ms": it.position_ms or 0,
            "skip_reason": it.skip_reason,
            "title": st.title,
            "topic": st.topic,
            "topic_label": labels.get(st.topic, st.topic),
            "category": TOPIC_CATEGORY_DEFAULTS.get(st.topic, "lifestyle"),
            "score": round(sc if sc is not None else (st.llm_score or 0), 3),
            "source": st.source.name if st.source else None,
            "entities": _story_entities(st),
            "preview": texts.get(st.id) or st.clean_summary or st.summary or "",
            "has_audio": st.id in audio_ids,
            "has_segment": st.id in texts,
        })
    return out


def heard_story_ids(session, user_id, days=6):
    """Story ids with a real `listened` event in the window.

    The episode funnel's `already_heard` is built from used_story_ids -
    delivered, not necessarily played. Unioning this in is what stops tonight's
    episode repeating what the feed actually played at lunch.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return {r.story_id for r in session.query(StoryEvent.story_id).filter(
        StoryEvent.user_id == user_id,
        StoryEvent.kind == "listened",
        StoryEvent.created_at >= cutoff)}


# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------

SYNTH_DIR_NAME = "synth"


def feed_audio_path(session, story_id, user_id, voice=None):
    """Resolve audio for one story in this listener's voice.

    Order: a synthesized file at the current segment version; a slice from one
    of THIS listener's episodes (right voice, free); on-demand synthesis.
    Returns (path, source) or (None, reason).
    """
    from pipeline.story_audio import story_span

    story = session.get(Story, story_id)
    if not story:
        return None, "no_story"
    if voice is None:
        voice = _user_voice(session, user_id)
    remote_voice = _remote_voice_for(session, user_id)
    edge_rate, edge_pitch = _edge_tuning_for(session, user_id)
    # The cache key is the effective voice - the remote name (plus tuning
    # suffix) when a remote backend is active - so a backend flip, voice
    # change, or rate/pitch change cannot serve audio rendered differently
    # under a stale key.
    key_voice = (_remote_key_voice_for(session, user_id) or remote_voice
                 or voice)
    seg_ver = _current_segment_version()

    row = (session.query(StoryAudioFile)
           .filter_by(story_id=story_id, voice=key_voice,
                      prompt_version=seg_ver).first())
    if row and os.path.exists(row.path):
        return row.path, row.source

    # A background warm may be rendering this exact file right now. Holding
    # the keyed lock makes the GET wait for it and then read the row above,
    # instead of launching a second render that races the same output path.
    lock = _synth_lock(story_id, key_voice)
    with lock:
        row = (session.query(StoryAudioFile)
               .filter_by(story_id=story_id, voice=key_voice,
                          prompt_version=seg_ver).first())
        if row and os.path.exists(row.path):
            return row.path, row.source

        # An episode slice is in the episode owner's voice - only reuse it when
        # the slice comes from this listener's own episode. story_span prefers the
        # user's episodes first, so any hit here is the right voice.
        found = story_span(session, story_id, user_id=user_id)
        if found and found[0].user_id == user_id:
            from pipeline.story_audio import story_audio_path
            path = story_audio_path(session, story_id, user_id=user_id)
            if path:
                _record_audio_fresh(session, story_id, key_voice, seg_ver,
                                    path, source="episode_slice")
                return path, "episode_slice"

        path = synthesize_story_audio(story_id, voice, seg_ver,
                                      remote_voice=remote_voice,
                                      key_voice=key_voice,
                                      edge_rate=edge_rate, edge_pitch=edge_pitch)
    if path:
        _record_audio_fresh(session, story_id, key_voice, seg_ver, path,
                            source="on_demand")
        return path, "on_demand"
    return None, "synth_failed"


def _remote_voice_for(session, user_id):
    """The configured remote-backend voice for this listener, or None."""
    from models.db import User
    from pipeline.tts import TTS_BACKEND, _remote_voice
    if TTS_BACKEND == "kokoro":
        return None
    return _remote_voice(session.get(User, user_id), TTS_BACKEND)


def _remote_key_voice_for(session, user_id):
    """Cache-key form of the remote voice, incl. edge rate/pitch tuning."""
    from models.db import User
    from pipeline.tts import TTS_BACKEND, _remote_voice_key
    if TTS_BACKEND == "kokoro":
        return None
    return _remote_voice_key(session.get(User, user_id), TTS_BACKEND)


def _edge_tuning_for(session, user_id):
    """This listener's effective edge (rate, pitch)."""
    from models.db import User
    from pipeline.tts import _edge_tuning
    return _edge_tuning(session.get(User, user_id))


def _record_audio(session, story_id, voice, seg_ver, path, source):
    row = (session.query(StoryAudioFile)
           .filter_by(story_id=story_id, voice=voice,
                      prompt_version=seg_ver).first())
    if not row:
        row = StoryAudioFile(story_id=story_id, voice=voice,
                             prompt_version=seg_ver, path=path, source=source)
        session.add(row)
    else:
        row.path, row.source = path, source
    session.commit()
    return row


def _record_audio_fresh(session, story_id, voice, seg_ver, path, source):
    """_record_audio after the session has sat across a slow render.

    The request session took a read snapshot when it looked the audio row up;
    a 30-90s synth later, any writer that committed meanwhile makes that
    snapshot stale, and the write fails "database is locked" no matter how
    much busy_timeout remains - a WAL upgrade cannot wait for a newer
    snapshot. Roll back first so the write lands on a fresh transaction, then
    retry through residual contention. A recording failure must not lose the
    rendered file: it is on disk and the next GET will find it.
    """
    def _write():
        session.rollback()
        return _record_audio(session, story_id, voice, seg_ver, path, source)
    try:
        from models.db import run_with_lock_retry
        return run_with_lock_retry(_write)
    except Exception as e:
        log(f"[Feed] audio row not recorded for story {story_id} "
            f"({path}): {type(e).__name__}: {e}")
        return None


def synthesize_story_audio(story_id, voice, seg_ver=None, remote_voice=None,
                           key_voice=None, edge_rate=None, edge_pitch=None):
    """Render one story's segment to a per-voice MP3. Returns path or None.

    Never raises: a synthesis failure drops the story from a feed session, it
    must not take the session down with it. `voice`/`remote_voice` are the
    Kokoro and remote-backend voice names for the owning listener.

    Owns its session on purpose: get_segment->get_article marks the caller's
    Story dirty (article_text), and a caller-session autoflush then holds the
    SQLite write lock across the whole LLM+TTS call, starving every other
    writer past the busy timeout. Measured 2026-09-25: one tick produced 8+
    "database is locked" drops across Metrics, llm_examples and segment cache.
    """
    from models.db import get_session
    from pipeline.story_audio import STORY_AUDIO_DIR
    session = get_session()
    try:
        story = session.get(Story, story_id)
        if not story:
            return None
        from pipeline.segments import MIN_SEGMENT_WORDS, get_segment
        text, _cached = get_segment(story)
        if not text or len(text.split()) < MIN_SEGMENT_WORDS:
            return None
        from pipeline.scriptwriter import _strip_tts_artifacts
        text = _strip_tts_artifacts(text)
        # Nothing this session carries is ever written - roll back before the
        # TTS render so a stray dirty mark (an ORM setter touched by any code
        # above) cannot pin the write lock for the whole synth.
        session.rollback()
        out_dir = os.path.join(STORY_AUDIO_DIR, SYNTH_DIR_NAME)
        os.makedirs(out_dir, exist_ok=True)
        fname = re.sub(r'[^A-Za-z0-9_.@-]', '_',
                       key_voice or remote_voice or voice)
        out = os.path.join(out_dir, f"{story_id}.{fname}.mp3")
        from pipeline.tts import _generate_segment
        _generate_segment(text, out, voice, story_pause_ms=0,
                          remote_voice=remote_voice,
                          edge_rate=edge_rate, edge_pitch=edge_pitch)
        if os.path.exists(out) and os.path.getsize(out) > 0:
            return out
        return None
    except Exception as e:
        log(f"[Feed] synth failed for story {story_id}: {type(e).__name__}: {e}")
        return None
    finally:
        session.close()


def presynth_pass(session, stop_event=None):
    """Bounded pre-write of segments + audio for each user's queue head.

    Runs at the end of an enrichment tick, after scoring has refreshed
    per-user relevance. Segment writes dedupe across users (shared cache);
    audio is per-voice. Everything is bounded so the tick cannot fall behind;
    stop_event is honoured between items so a due run still preempts.

    The shared session must never carry a write across slow work: get_segment
    and get_article can dirty-mark caller-attached rows, and an autoflush at
    the next query would hold the SQLite write lock through the whole LLM/TTS
    call. The rollback points keep the session read-only between items.
    """
    from models.db import User
    users = session.query(User).order_by(User.id).all()
    seg_ver = _current_segment_version()
    seg_writes = 0
    for u in users:
        if stop_event is not None and stop_event.is_set():
            break
        session.rollback()
        remote_voice = _remote_voice_for(session, u.id)
        edge_rate, edge_pitch = _edge_tuning_for(session, u.id)
        voice = u.voice or "af_heart"
        key_voice = (_remote_key_voice_for(session, u.id) or remote_voice
                     or voice)
        queue = derive_queue(session, u.id)[:PRESYNTH_TOP_N]
        synths = 0
        for st in queue:
            if stop_event is not None and stop_event.is_set():
                break
            if not getattr(st, "has_segment", False):
                if seg_writes >= SEGMENT_WRITES_PER_TICK:
                    break
                from pipeline.segments import get_segment
                get_segment(st)
                seg_writes += 1
                st.has_segment = True
                session.rollback()
            if not getattr(st, "has_audio", False) and synths < SYNTH_PER_TICK:
                lock = _synth_lock(st.id, key_voice)
                if not lock.acquire(blocking=False):
                    continue    # a warm or an on-demand GET is rendering it
                try:
                    path = synthesize_story_audio(st.id, voice, seg_ver,
                                                  remote_voice=remote_voice,
                                                  key_voice=key_voice,
                                                  edge_rate=edge_rate,
                                                  edge_pitch=edge_pitch)
                finally:
                    lock.release()
                if path:
                    _record_audio_fresh(session, st.id, key_voice, seg_ver, path,
                                        source="pre_synth")
                    synths += 1
        if seg_writes or synths:
            log(f"[Feed] pre-write for user {u.id}: "
                f"{seg_writes} segments written so far, {synths} audio")


def warm_queue_async(user_id, force=False):
    """Kick a bounded background render of this listener's queue head.

    Triggered when Listen is opened or served and when TTS settings change
    (force): a voice/rate/pitch edit re-keys the whole audio cache, so
    without a warm the first play after any change blocks on a full
    LLM+TTS render inside the audio request - a dead-looking 0:00 player.
    One warm per user at a time, at most once per WARM_MIN_INTERVAL_S
    unless forced. Returns True when a warm was actually started.
    """
    if not ENABLED:
        return False
    now = time.time()
    with _WARM_GUARD:
        if user_id in _WARM_RUNNING:
            return False
        if not force and now - _WARM_LAST.get(user_id, 0) < WARM_MIN_INTERVAL_S:
            return False
        _WARM_RUNNING.add(user_id)
        _WARM_LAST[user_id] = now
    threading.Thread(target=_warm_queue, args=(user_id,), daemon=True,
                     name=f"feed-warm-{user_id}").start()
    return True


def _warm_queue(user_id):
    from models.db import get_session
    session = get_session()
    try:
        remote_voice = _remote_voice_for(session, user_id)
        edge_rate, edge_pitch = _edge_tuning_for(session, user_id)
        voice = _user_voice(session, user_id)
        key_voice = (_remote_key_voice_for(session, user_id)
                     or remote_voice or voice)
        seg_ver = _current_segment_version()
        warmed = 0
        for st in derive_queue(session, user_id)[:WARM_TOP_N]:
            if getattr(st, "has_audio", False):
                continue
            lock = _synth_lock(st.id, key_voice)
            if not lock.acquire(blocking=False):
                continue    # on-demand GET or another warm owns this render
            try:
                path = synthesize_story_audio(
                    st.id, voice, seg_ver, remote_voice=remote_voice,
                    key_voice=key_voice, edge_rate=edge_rate,
                    edge_pitch=edge_pitch)
            finally:
                lock.release()
            session.rollback()
            if path:
                _record_audio_fresh(session, st.id, key_voice, seg_ver, path,
                                    source="pre_synth")
                warmed += 1
        if warmed:
            log(f"[Feed] warm for user {user_id}: {warmed} audio ready")
    except Exception as e:
        log(f"[Feed] warm for user {user_id} failed: {type(e).__name__}: {e}")
    finally:
        try:
            session.close()
        except Exception:
            pass
        with _WARM_GUARD:
            _WARM_RUNNING.discard(user_id)
