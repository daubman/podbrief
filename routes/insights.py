from datetime import datetime, timedelta, timezone
import json
import math
from flask import Blueprint, jsonify, request
from models.db import (
    get_session, Episode, Story, Source, Topic, StoryFeedback,
    UserPreference, Entity, StoryEvent, UserStoryScore, User,
)

insights_bp = Blueprint('insights', __name__)


def _dates_with_counts(dlist, days=14):
    """Dates for the trend sparkline, preserving repeats so the frontend's
    per-day grouping yields real frequency. The old `sorted(set(dates))`
    collapsed every day to count 1 - a flat line for every tag, which read
    as 'the same trend for all concepts'. Covers the last `days` distinct
    days, not the last N raw entries."""
    keep = set(sorted(set(dlist))[-days:])
    return sorted(d for d in dlist if d in keep)


@insights_bp.route("/api/insights/tag-cloud", methods=["GET"])
def insights_tag_cloud():
    session = get_session()
    try:
        user_id = request.args.get("user_id", type=int)
        if not user_id:
            return jsonify({"error": "user_id required"}), 400

        start_date = request.args.get("start_date")
        end_date = request.args.get("end_date")
        filter_type = request.args.get("filter_type")  # entity, topic, source
        min_count = request.args.get("min_count", 1, type=int)
        listened_only = request.args.get("listened_only", "").lower() in ("true", "1", "yes")

        # Query episodes for this user in date range
        q = session.query(Episode).filter(Episode.user_id == user_id)
        if start_date:
            q = q.filter(Episode.date >= start_date)
        if end_date:
            q = q.filter(Episode.date <= end_date)
        episodes = q.order_by(Episode.date.desc()).all()

        # Filter to only listened episodes if requested
        if listened_only:
            from routes.spotify import spotify_play_state
            play_state_resp = spotify_play_state(user_id)
            play_data = play_state_resp.get_json() if hasattr(play_state_resp, 'get_json') else {}
            listened_ids = set()
            for ep_ps in play_data.get("episodes", []):
                if ep_ps.get("status") in ("completed", "in_progress") and ep_ps.get("episode_id"):
                    listened_ids.add(ep_ps["episode_id"])
            if listened_ids:
                episodes = [ep for ep in episodes if ep.id in listened_ids]

        # Collect entities, topics, and sources from chapters
        entity_counts = {}
        entity_display = {}  # key -> {original_form: count} for case-preserving display
        topic_counts = {}
        source_counts = {}
        entity_story_ids = {}
        topic_story_ids = {}
        source_story_ids = {}
        # Track dates for trend data
        entity_dates = {}
        topic_dates = {}
        source_dates = {}

        for ep in episodes:
            script_data = None
            if ep.script:
                try:
                    script_data = json.loads(ep.script) if isinstance(ep.script, str) else ep.script
                except Exception:
                    pass
            chapters = (script_data or {}).get("chapters", []) if script_data else []
            for ch in chapters:
                topic = ch.get("topic", "")
                if topic and topic not in ("intro", "signoff", "brief"):
                    topic_counts[topic] = topic_counts.get(topic, 0) + 1
                    if topic not in topic_dates:
                        topic_dates[topic] = []
                    topic_dates[topic].append(ep.date)
                    story_ids = ch.get("story_ids", [])
                    if topic not in topic_story_ids:
                        topic_story_ids[topic] = set()
                    topic_story_ids[topic].update(story_ids)

                # Extract entities from story_entities arrays
                from pipeline.entities import resolve_entity
                story_entities_list = ch.get("story_entities", [])
                story_ids = ch.get("story_ids", [])
                for ent_list in story_entities_list:
                    if isinstance(ent_list, list):
                        for ent in ent_list:
                            if isinstance(ent, str) and len(ent) > 1:
                                key = resolve_entity(ent)
                                entity_counts[key] = entity_counts.get(key, 0) + 1
                                if key not in entity_dates:
                                    entity_dates[key] = []
                                entity_dates[key].append(ep.date)
                                if key not in entity_story_ids:
                                    entity_story_ids[key] = set()
                                entity_story_ids[key].update(story_ids)
                                if key not in entity_display:
                                    entity_display[key] = {}
                                entity_display[key][ent.strip()] = entity_display[key].get(ent.strip(), 0) + 1

        # Collect source names from stories used in these episodes
        all_story_ids = set()
        for ep in episodes:
            if ep.used_story_ids:
                ids = json.loads(ep.used_story_ids) if isinstance(ep.used_story_ids, str) else ep.used_story_ids
                if isinstance(ids, list):
                    all_story_ids.update(ids)

        if all_story_ids:
            stories_with_sources = session.query(Story).filter(
                Story.id.in_(list(all_story_ids))
            ).all()
            for s in stories_with_sources:
                if s.source:
                    src_name = s.source.name
                    source_counts[src_name] = source_counts.get(src_name, 0) + 1
                    if src_name not in source_dates:
                        source_dates[src_name] = []
                    source_dates[src_name].append(s.episode_date or "")
                    if src_name not in source_story_ids:
                        source_story_ids[src_name] = set()
                    source_story_ids[src_name].add(s.id)

        # Get topic labels from DB
        topic_labels = {}
        db_topics = session.query(Topic).all()
        for t in db_topics:
            topic_labels[t.key] = t.label

        # Calculate sentiment from StoryFeedback
        all_feedback_story_ids = set()
        for sid_set in list(entity_story_ids.values()) + list(topic_story_ids.values()) + list(source_story_ids.values()):
            all_feedback_story_ids.update(sid_set)

        feedback_by_story = {}
        if all_feedback_story_ids:
            feedbacks = session.query(StoryFeedback).filter(
                StoryFeedback.user_id == user_id,
                StoryFeedback.story_id.in_(list(all_feedback_story_ids)),
            ).all()
            for fb in feedbacks:
                feedback_by_story[fb.story_id] = fb.rating or 0

        def calc_sentiment(story_ids_set):
            if not story_ids_set:
                return 0.0
            ratings = [feedback_by_story.get(sid, 0) for sid in story_ids_set if sid in feedback_by_story]
            if not ratings:
                return 0.0
            return sum(ratings) / len(ratings)

        def calc_thumbs(story_ids_set):
            up = 0
            down = 0
            for sid in story_ids_set:
                r = feedback_by_story.get(sid, 0)
                if r > 0:
                    up += 1
                elif r < 0:
                    down += 1
            return up, down

        # Build result
        # Load learned preferences for this user
        user_prefs = {}
        prefs = session.query(UserPreference).filter(
            UserPreference.user_id == user_id,
        ).all()
        for p in prefs:
            user_prefs[(p.dimension, p.key)] = {"score": round(p.score, 3), "count": p.count}

        result = []

        # Preload entity metadata for enriching tag cloud
        entity_meta = {}
        if not filter_type or filter_type == "entity":
            ent_keys = list(entity_counts.keys())
            for chunk_start in range(0, len(ent_keys), 500):
                chunk = ent_keys[chunk_start:chunk_start + 500]
                for ent in session.query(Entity).filter(Entity.canonical.in_(chunk)).all():
                    parent_name = None
                    if ent.parent_id:
                        parent = session.get(Entity, ent.parent_id)
                        if parent:
                            parent_name = parent.display_name or parent.canonical
                    entity_meta[ent.canonical] = {
                        "entity_type": ent.entity_type,
                        "home_topic": ent.home_topic,
                        "parent": parent_name,
                        "watched": bool(ent.watched),
                    }

            for key, count in entity_counts.items():
                if count >= min_count:
                    display_forms = entity_display.get(key, {})
                    display_name = max(display_forms, key=display_forms.get) if display_forms else key
                    sentiment = calc_sentiment(entity_story_ids.get(key, set()))
                    up, down = calc_thumbs(entity_story_ids.get(key, set()))
                    meta = entity_meta.get(key, {})
                    ent_type = meta.get("entity_type")
                    is_concept = ent_type == "concept"
                    pref = user_prefs.get(("concept" if is_concept else "entity", key), {})
                    entry = {
                        "text": display_name, "count": count,
                        "type": "concept" if is_concept else "entity",
                        "sentiment": round(sentiment, 2),
                        "thumbs_up": up, "thumbs_down": down,
                        "pref_score": pref.get("score", 0),
                        "pref_count": pref.get("count", 0),
                        "dates": _dates_with_counts(entity_dates.get(key, [])),
                    }
                    if ent_type:
                        entry["entity_type"] = ent_type
                    if meta.get("home_topic"):
                        entry["home_topic"] = meta["home_topic"]
                    if meta.get("parent"):
                        entry["parent"] = meta["parent"]
                    if meta.get("watched"):
                        entry["watched"] = True
                    result.append(entry)

        if not filter_type or filter_type == "topic":
            for text, count in topic_counts.items():
                if count >= min_count:
                    sentiment = calc_sentiment(topic_story_ids.get(text, set()))
                    up, down = calc_thumbs(topic_story_ids.get(text, set()))
                    pref = user_prefs.get(("topic", text), {})
                    result.append({
                        "text": topic_labels.get(text, text.replace("_", " ").title()),
                        "key": text,
                        "count": count, "type": "topic",
                        "sentiment": round(sentiment, 2),
                        "thumbs_up": up, "thumbs_down": down,
                        "pref_score": pref.get("score", 0),
                        "pref_count": pref.get("count", 0),
                        "dates": _dates_with_counts(topic_dates.get(text, [])),
                    })

        if not filter_type or filter_type == "source":
            for text, count in source_counts.items():
                if count >= min_count:
                    sentiment = calc_sentiment(source_story_ids.get(text, set()))
                    up, down = calc_thumbs(source_story_ids.get(text, set()))
                    pref = user_prefs.get(("source", text.lower()), {})
                    result.append({
                        "text": text, "count": count, "type": "source",
                        "sentiment": round(sentiment, 2),
                        "thumbs_up": up, "thumbs_down": down,
                        "pref_score": pref.get("score", 0),
                        "pref_count": pref.get("count", 0),
                        "dates": _dates_with_counts(source_dates.get(text, [])),
                    })

        # Per-type limits so each category gets fair representation
        by_type = {}
        for r in result:
            tp = r["type"]
            if tp not in by_type:
                by_type[tp] = []
            by_type[tp].append(r)
        for tp in by_type:
            by_type[tp].sort(key=lambda x: x["count"], reverse=True)

        type_limits = {"entity": 50, "topic": 25, "source": 50, "concept": 40}
        capped = []
        for tp, items in by_type.items():
            limit = type_limits.get(tp, 30)
            capped.extend(items[:limit])
        result = capped
        result.sort(key=lambda x: x["count"], reverse=True)

        return jsonify(result)
    finally:
        session.close()


@insights_bp.route("/api/insights/tag-detail", methods=["GET"])
def insights_tag_detail():
    """Get recent stories for a given entity/topic/source."""
    session = get_session()
    try:
        user_id = request.args.get("user_id", type=int)
        tag_type = request.args.get("type")  # entity, topic, source
        tag_text = request.args.get("text", "")
        tag_key = request.args.get("key", "")  # for topics, use the key
        limit = request.args.get("limit", 20, type=int)

        if not user_id or not tag_type or not tag_text:
            return jsonify({"error": "user_id, type, and text required"}), 400

        q = session.query(Story)

        if tag_type in ("entity", "concept"):
            # Entities and concepts live in the same entities JSON column -
            # the tag-cloud splits them by entity_meta.entity_type. A concept
            # with no branch here ran the query UNFILTERED and returned the
            # newest stories for every concept (reported 2026-09-29).
            #
            # The column is DOUBLE-encoded JSON (a JSON string containing a
            # JSON array) on ~all rows, so elements appear as \"name\" - a
            # plain %"name"% match never fired, for entities either.
            from sqlalchemy import or_
            q = q.filter(or_(
                Story.entities.like(f'%\\"{tag_text}\\"%'),
                Story.entities.like(f'%"{tag_text}"%'),
            ))
        elif tag_type == "topic":
            # Use key if available, fall back to text
            topic_key = tag_key or tag_text
            q = q.filter(Story.topic == topic_key)
        elif tag_type == "source":
            q = q.join(Source).filter(Source.name == tag_text)

        stories = q.order_by(Story.fetched_at.desc()).limit(limit).all()

        # Get feedback for these stories
        story_ids = [s.id for s in stories]
        feedbacks = {}
        if story_ids:
            fbs = session.query(StoryFeedback).filter(
                StoryFeedback.user_id == user_id,
                StoryFeedback.story_id.in_(story_ids),
            ).all()
            for fb in fbs:
                feedbacks[fb.story_id] = {"rating": fb.rating, "flagged": fb.flagged}

        result = []
        for s in stories:
            fb = feedbacks.get(s.id, {})
            result.append({
                "id": s.id,
                "title": s.title,
                "url": s.url,
                "topic": s.topic,
                "summary": s.clean_summary or s.summary or "",
                "source": s.source.name if s.source else None,
                "episode_date": s.episode_date,
                "rating": fb.get("rating"),
                "flagged": fb.get("flagged", False),
            })

        return jsonify(result)
    finally:
        session.close()


def wilson_interval(successes: int, total: int, z: float = 1.95996) -> tuple[float, float]:
    """Wilson score confidence interval for a binomial proportion."""
    if total <= 0:
        return 0.0, 0.0
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    spread = (z / denom) * math.sqrt((p * (1.0 - p) / total) + ((z * z) / (4.0 * total * total)))
    low = 0.0 if successes == 0 else max(0.0, center - spread)
    high = 1.0 if successes == total else min(1.0, center + spread)
    return low, high


def compute_freshness_health(session, days: int = 30, user_id: int | None = None) -> dict:
    """Compute empirical freshness vs listener feedback metrics."""
    since_dt = datetime.now(timezone.utc) - timedelta(days=days) if days else None
    since_date_str = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d") if days else None

    # 1. Gather all StoryEvents (skips and listens)
    ev_q = session.query(StoryEvent, Story).join(Story, StoryEvent.story_id == Story.id)
    if since_dt:
        ev_q = ev_q.filter(StoryEvent.created_at >= since_dt)
    if user_id:
        ev_q = ev_q.filter(StoryEvent.user_id == user_id)

    events_and_stories = ev_q.all()

    lineage = {
        "novel": {"listened": 0, "skipped": 0, "skips_by_reason": {}, "total": 0},
        "has_prior": {"listened": 0, "skipped": 0, "skips_by_reason": {}, "total": 0},
    }

    events = []
    for ev, story in events_and_stories:
        events.append(ev)
        is_prior = bool(story and story.related_to is not None)
        key = "has_prior" if is_prior else "novel"
        lineage[key]["total"] += 1
        if ev.kind == "listened":
            lineage[key]["listened"] += 1
        elif ev.kind == "skipped":
            lineage[key]["skipped"] += 1
            r = ev.reason or "unknown"
            lineage[key]["skips_by_reason"][r] = lineage[key]["skips_by_reason"].get(r, 0) + 1

    # 2. Gather StoryFeedback (explicit flags and ratings)
    fb_q = session.query(StoryFeedback).join(Story, StoryFeedback.story_id == Story.id)
    if since_dt:
        fb_q = fb_q.filter(StoryFeedback.created_at >= since_dt)
    if user_id:
        fb_q = fb_q.filter(StoryFeedback.user_id == user_id)

    feedbacks = fb_q.all()
    flags_by_lineage = {
        "novel": {"total": 0, "by_category": {}, "dupe_stale": 0},
        "has_prior": {"total": 0, "by_category": {}, "dupe_stale": 0},
    }

    for fb in feedbacks:
        if not fb.flagged:
            continue
        is_prior = bool(fb.story and fb.story.related_to is not None)
        key = "has_prior" if is_prior else "novel"
        flags_by_lineage[key]["total"] += 1
        for cat in (fb.flag_category or "unknown").split(","):
            cat = cat.strip() or "unknown"
            flags_by_lineage[key]["by_category"][cat] = flags_by_lineage[key]["by_category"].get(cat, 0) + 1
        if cat in ("dupe", "stale"):
            flags_by_lineage[key]["dupe_stale"] += 1

    # Rates and Wilson intervals
    for key in ("novel", "has_prior"):
        tot = lineage[key]["total"]
        sk = lineage[key]["skipped"]
        sk_rate = (sk / tot) if tot > 0 else 0.0
        sk_low, sk_high = wilson_interval(sk, tot)
        lineage[key]["skip_rate"] = round(sk_rate, 4)
        lineage[key]["skip_ci95"] = [round(sk_low * 100, 2), round(sk_high * 100, 2)]

        ds = flags_by_lineage[key]["dupe_stale"]
        flags_by_lineage[key]["dupe_stale_rate"] = round(ds / tot, 4) if tot > 0 else 0.0

    # 3. Leak Stories: Stories with a prior that passed freshness and received negative feedback
    leak_q = session.query(Story).filter(Story.related_to.isnot(None))
    if since_date_str:
        leak_q = leak_q.filter(Story.episode_date >= since_date_str)
    all_prior_stories = leak_q.all()

    prior_ids = {s.related_to for s in all_prior_stories if s.related_to}
    prior_map = {p.id: p for p in session.query(Story).filter(Story.id.in_(list(prior_ids))).all()}
    users_map = {u.id: u.name for u in session.query(User).all()}

    feedback_map = {}
    if all_prior_stories:
        fb_all = session.query(StoryFeedback).filter(
            StoryFeedback.story_id.in_([s.id for s in all_prior_stories])
        ).all()
        for f in fb_all:
            feedback_map[(f.user_id, f.story_id)] = f

    leaks = []
    for s in all_prior_stories:
        s_skips = [e for e in events if e.story_id == s.id and e.kind == "skipped"]
        s_flags = [f for f in feedbacks if f.story_id == s.id and f.flagged
                   and {"dupe", "stale"} & set((f.flag_category or "").split(","))]

        if not s_skips and not s_flags:
            continue

        prior_story = prior_map.get(s.related_to)
        for ev in s_skips:
            user_fb = feedback_map.get((ev.user_id, s.id))
            leaks.append({
                "story_id": s.id,
                "user_id": ev.user_id,
                "user_name": users_map.get(ev.user_id, f"User {ev.user_id}"),
                "episode_date": s.episode_date,
                "topic": s.topic,
                "title": s.title,
                "prior_id": s.related_to,
                "prior_title": prior_story.title if prior_story else "Unknown",
                "signal_type": f"skip:{ev.reason or 'unspecified'}",
                "note": "",
                "review_label": user_fb.reviewed_note if (user_fb and user_fb.reviewed) else None,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            })
        for fb in s_flags:
            leaks.append({
                "story_id": s.id,
                "user_id": fb.user_id,
                "user_name": users_map.get(fb.user_id, f"User {fb.user_id}"),
                "episode_date": s.episode_date,
                "topic": s.topic,
                "title": s.title,
                "prior_id": s.related_to,
                "prior_title": prior_story.title if prior_story else "Unknown",
                "signal_type": f"flag:{fb.flag_category}",
                "note": fb.flag_note or "",
                "review_label": fb.reviewed_note if fb.reviewed else None,
                "created_at": fb.created_at.isoformat() if fb.created_at else None,
            })

    leaks.sort(key=lambda x: x.get("created_at") or "", reverse=True)

    # 4. Over-Exclusion / Starvation: llm_freshness exclusion rate by topic
    topic_uss_q = session.query(UserStoryScore)
    if since_dt:
        topic_uss_q = topic_uss_q.filter(UserStoryScore.created_at >= since_dt)
    if user_id:
        topic_uss_q = topic_uss_q.filter(UserStoryScore.user_id == user_id)

    scores = topic_uss_q.all()
    starvation = {}
    scored_story_ids = {sc.story_id for sc in scores if sc.story_id}
    topics_map = {}
    if scored_story_ids:
        for st in session.query(Story.id, Story.topic).filter(Story.id.in_(list(scored_story_ids))).all():
            topics_map[st[0]] = st[1] or "unclassified"

    for sc in scores:
        top = topics_map.get(sc.story_id, "unknown")
        if top not in starvation:
            starvation[top] = {"total_evaluated": 0, "freshness_excluded": 0}
        starvation[top]["total_evaluated"] += 1
        if sc.exclusion_reason == "llm_freshness":
            starvation[top]["freshness_excluded"] += 1

    for top, data in starvation.items():
        tot = data["total_evaluated"]
        exc = data["freshness_excluded"]
        data["exclusion_rate"] = round(100.0 * exc / tot, 1) if tot > 0 else 0.0

    diff_pp = (lineage["has_prior"]["skip_rate"] - lineage["novel"]["skip_rate"]) * 100.0
    if abs(diff_pp) < 2.0:
        health_status = "healthy"
    elif diff_pp > 2.0:
        health_status = "elevated"
    else:
        health_status = "favorable"

    return {
        "period_days": days,
        "user_id": user_id,
        "lineage_events": lineage,
        "lineage_flags": flags_by_lineage,
        "diff_pp": round(diff_pp, 2),
        "health_status": health_status,
        "leaks": leaks,
        "starvation_by_topic": starvation,
    }


@insights_bp.route("/api/insights/freshness-health", methods=["GET"])
def insights_freshness_health():
    """Return empirical freshness vs listener feedback metrics and stale leaks."""
    session = get_session()
    try:
        user_id = request.args.get("user_id", type=int)
        days = request.args.get("days", 30, type=int)
        data = compute_freshness_health(session, days=days, user_id=user_id)
        return jsonify(data)
    finally:
        session.close()


@insights_bp.route("/api/insights/label-leak", methods=["POST"])
def label_leak():
    """Record a review label (true_leak, wrong_prior, disinterest) for a candidate leak."""
    session = get_session()
    try:
        data = request.json or {}
        story_id = data.get("story_id")
        user_id = data.get("user_id")
        verdict = data.get("verdict")  # "true_leak", "wrong_prior", "disinterest", or None to clear
        note = (data.get("note") or "").strip()

        if not story_id or not user_id:
            return jsonify({"error": "story_id and user_id required"}), 400

        fb = session.query(StoryFeedback).filter(
            StoryFeedback.user_id == user_id,
            StoryFeedback.story_id == story_id,
        ).first()

        label_str = f"[{verdict}] {note}".strip() if verdict else None

        if not fb:
            if not verdict:
                return jsonify({"ok": True, "review_label": None})
            fb = StoryFeedback(
                user_id=user_id,
                story_id=story_id,
                reviewed=True,
                reviewed_note=label_str,
            )
            session.add(fb)
        else:
            fb.reviewed = bool(verdict)
            fb.reviewed_note = label_str

        session.commit()
        return jsonify({"ok": True, "review_label": label_str})
    finally:
        session.close()
