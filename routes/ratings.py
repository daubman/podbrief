import json
from datetime import datetime, timezone
from flask import Blueprint, jsonify, request
from models.db import get_session, Episode, Story, StoryFeedback, ChapterRating, UserPreference, Entity

ratings_bp = Blueprint('ratings', __name__)


def canonical_pref_key(dimension, key):
    """The key a preference is stored under.

    Entity keys arrive as whatever the UI chip said, which is the raw string the
    scorer extracted - so "Trump" and "Donald Trump" wrote to DIFFERENT rows and
    split the listener's signal. Measured 2026-09-10: 49 (user, entity) groups
    were split across distinct spellings, Trump among them at 93 ratings on one
    row and 1 on the other.

    Resolution already knows these are one thing - resolve_entity("Donald
    Trump") is "trump" - it was simply never applied at the write.
    """
    k = (key or "").strip()
    if dimension != "entity" or not k:
        return k
    try:
        from pipeline.entities import resolve_entity
        return resolve_entity(k) or k
    except Exception:
        return k


def _upsert_pref(session, user_id, dimension, key, delta):
    """Helper to upsert a preference with a given delta."""
    key = canonical_pref_key(dimension, key)
    pref = session.query(UserPreference).filter(
        UserPreference.user_id == user_id,
        UserPreference.dimension == dimension,
        UserPreference.key == key,
    ).first()
    if pref:
        pref.score = pref.score + delta
        pref.count += 1
        pref.mass = (pref.mass or 0) + abs(delta)
        pref.explicit_count = (pref.explicit_count or 0) + 1
        pref.updated_at = datetime.now(timezone.utc)
        return
    # (user_id, dimension, key) is UNIQUE. Query-then-insert races: two
    # overlapping sessions both saw no row and both inserted, splitting a
    # listener's signal across duplicate rows. Fold into the winner instead.
    from sqlalchemy.exc import IntegrityError
    sp = session.begin_nested()
    try:
        session.add(UserPreference(
            user_id=user_id,
            dimension=dimension,
            key=key,
            score=delta,
            count=1,
            mass=abs(delta),
            explicit_count=1,
        ))
        sp.commit()
    except IntegrityError:
        sp.rollback()
        pref = session.query(UserPreference).filter(
            UserPreference.user_id == user_id,
            UserPreference.dimension == dimension,
            UserPreference.key == key,
        ).first()
        if pref:
            pref.score = (pref.score or 0) + delta
            pref.count = (pref.count or 0) + 1
            pref.mass = (pref.mass or 0) + abs(delta)
            pref.explicit_count = (pref.explicit_count or 0) + 1
            pref.updated_at = datetime.now(timezone.utc)


def _update_preferences(session, user_id, topic, delta):
    if not topic or topic in ("brief", "signoff"):
        return
    _upsert_pref(session, user_id, "topic", topic, delta * 0.1)

    # Topic -> entity bridge: boost entities whose home_topic matches the rated topic
    try:
        home_ents = session.query(Entity).filter(Entity.home_topic == topic).limit(20).all()
        for he in home_ents:
            _upsert_pref(session, user_id, "entity", he.canonical, delta * 0.02)
    except Exception:
        pass

    # Category propagation: slight boost to sibling topics in same category
    from models.db import TOPIC_CATEGORY_DEFAULTS
    current_cat = TOPIC_CATEGORY_DEFAULTS.get(topic)
    if current_cat:
        siblings = [t for t, c in TOPIC_CATEGORY_DEFAULTS.items() if c == current_cat and t != topic]
        for sib in siblings[:5]:
            _upsert_pref(session, user_id, "topic", sib, delta * 0.01)


def _update_story_preference(session, user_id, story, rating):
    """Update user preferences based on story-level rating."""
    # Source preference
    if story.source:
        src_name = story.source.name
        pref = session.query(UserPreference).filter(
            UserPreference.user_id == user_id,
            UserPreference.dimension == "source",
            UserPreference.key == src_name,
        ).first()
        if pref:
            pref.score += rating * 0.1
            pref.count += 1
            pref.mass = (pref.mass or 0) + abs(rating * 0.1)
            pref.explicit_count = (pref.explicit_count or 0) + 1
            pref.updated_at = datetime.now(timezone.utc)
        else:
            session.add(UserPreference(
                user_id=user_id,
                dimension="source",
                key=src_name,
                score=rating * 0.1,
                count=1,
                mass=abs(rating * 0.1),
                explicit_count=1,
            ))

    # Topic preference
    _update_preferences(session, user_id, story.topic, rating)

    # Content-class preference: a rating on a blotter-shaped non-local crime
    # story teaches "routine crime" itself, not just its topic or entities -
    # which is the signal a listener means when they downvote it.
    from pipeline.geo_scope import routine_crime_tag
    if routine_crime_tag(story.title, story.summary):
        _upsert_pref(session, user_id, "content_class", "routine_crime",
                     rating * 0.05)

    # Entity and concept preferences (if entities extracted)
    if story.entities:
        from pipeline.entities import resolve_entity
        propagation_types = {"related", "product", "subsidiary", "division", "brand", "sub-brand"}
        try:
            entities = json.loads(story.entities) if isinstance(story.entities, str) else story.entities
            for entity in entities[:5]:
                ent_key = resolve_entity(entity)

                # Look up entity record once for type, home_topic, parent
                ent_obj = session.query(Entity).filter_by(canonical=ent_key).first()
                is_concept = ent_obj and ent_obj.entity_type == "concept"

                if is_concept:
                    # Concept preference: gentler than entity (0.03 vs 0.05)
                    # because concepts are broader - "AI safety" spans many stories
                    _upsert_pref(session, user_id, "concept", ent_key, rating * 0.03)
                else:
                    # Named entity preference
                    _upsert_pref(session, user_id, "entity", ent_key, rating * 0.05)

                    # Entity -> topic bridge: boost home_topic for rated entities
                    if ent_obj and ent_obj.home_topic:
                        _upsert_pref(session, user_id, "topic", ent_obj.home_topic, rating * 0.02)

                    # Propagate to parent entity with 50% decay (1 level only)
                    if ent_obj and ent_obj.parent_id:
                        rel_type = ent_obj.relationship_type or "related"
                        if rel_type in propagation_types:
                            parent = session.query(Entity).get(ent_obj.parent_id)
                            if parent:
                                _upsert_pref(session, user_id, "entity", parent.canonical, rating * 0.025)
        except Exception:
            pass


@ratings_bp.route("/api/ratings/<int:episode_id>", methods=["GET"])
def get_ratings(episode_id):
    session = get_session()
    try:
        ratings = session.query(ChapterRating).filter(
            ChapterRating.episode_id == episode_id,
        ).all()
        return jsonify([{
            "id": r.id,
            "chapter_index": r.chapter_index,
            "rating": r.rating,
            "topic": r.topic,
        } for r in ratings])
    finally:
        session.close()


@ratings_bp.route("/api/ratings/<int:episode_id>/<int:chapter_index>", methods=["POST"])
def rate_chapter(episode_id, chapter_index):
    session = get_session()
    try:
        data = request.json
        rating_val = data.get("rating", 0)
        if rating_val not in (-1, 1):
            return jsonify({"error": "Rating must be -1 or 1"}), 400

        episode = session.get(Episode, episode_id)
        if not episode:
            return jsonify({"error": "Episode not found"}), 404

        chapters = episode.chapters if isinstance(episode.chapters, list) else json.loads(episode.chapters or "[]")
        if chapter_index >= len(chapters):
            return jsonify({"error": "Invalid chapter index"}), 400

        chapter = chapters[chapter_index]
        topic = chapter.get("topic", "")

        existing = session.query(ChapterRating).filter(
            ChapterRating.episode_id == episode_id,
            ChapterRating.chapter_index == chapter_index,
            ChapterRating.user_id == episode.user_id,
        ).first()

        if existing:
            if existing.rating == rating_val:
                session.delete(existing)
                _update_preferences(session, episode.user_id, topic, -rating_val)
                session.commit()
                return jsonify({"ok": True, "action": "removed"})
            existing.rating = rating_val
            _update_preferences(session, episode.user_id, topic, rating_val * 2)
        else:
            r = ChapterRating(
                user_id=episode.user_id,
                episode_id=episode_id,
                chapter_index=chapter_index,
                rating=rating_val,
                topic=topic,
            )
            session.add(r)
            _update_preferences(session, episode.user_id, topic, rating_val)

        session.commit()
        return jsonify({"ok": True, "action": "rated"})
    finally:
        session.close()


def _merge_dup_rows(session, user_id, story_id):
    """Collapse duplicate (user, story) feedback rows into one.

    The table has no unique constraint on (user_id, story_id) and a racing
    pair of POSTs once created two rows for the same flag (observed
    2026-09-28: rows 757/758 on story 85824). Reads then disagreed about
    which row was authoritative - the submit response and /mine returned
    different categories. Newest row wins for rating/flag/note; categories
    union across rows so no flag is silently lost.
    """
    rows = (session.query(StoryFeedback)
            .filter(StoryFeedback.user_id == user_id,
                    StoryFeedback.story_id == story_id)
            .order_by(StoryFeedback.id.desc()).all())
    if len(rows) <= 1:
        return rows[0] if rows else None
    keeper, dupes = rows[0], rows[1:]
    cats = []
    for r in rows:
        for c in _split_categories(r.flag_category):
            if c not in cats:
                cats.append(c)
    keeper.flag_category = ",".join(cats) or None
    keeper.flagged = keeper.flagged or any(r.flagged for r in dupes)
    if keeper.rating is None:
        keeper.rating = next((r.rating for r in dupes if r.rating is not None), None)
    if not keeper.flag_note:
        keeper.flag_note = next((r.flag_note for r in dupes if r.flag_note), None)
    if keeper.episode_id is None:
        keeper.episode_id = next((r.episode_id for r in dupes if r.episode_id), None)
    for r in dupes:
        session.delete(r)
    return keeper


def _split_categories(raw):
    """'dupe,wrong_topic' -> ['dupe', 'wrong_topic']. flag_category is stored
    comma-joined so one story can carry several issues."""
    if not raw:
        return []
    return [c for c in (x.strip() for x in raw.split(",")) if c]


@ratings_bp.route("/api/story-feedback/mine", methods=["GET"])
def get_my_story_feedback():
    """Every story this user has rated or flagged, as one map.

    The episode view rendered a feedback control per story and each fetched its
    own state, so opening an episode fired ~50 requests that all hit the same
    small table. Browsers allow six connections per host, so the tail of that
    queue landed seconds late. The whole table is a few hundred rows per user.
    """
    session = get_session()
    try:
        user_id = request.args.get("user_id", type=int)
        if not user_id:
            return jsonify({"error": "user_id required"}), 400
        rows = session.query(StoryFeedback).filter(
            StoryFeedback.user_id == user_id).all()
        return jsonify({
            str(r.story_id): {
                "rating": r.rating,
                "flagged": bool(r.flagged),
                "flag_category": r.flag_category,
                "flag_categories": _split_categories(r.flag_category),
                "flag_note": r.flag_note,
            } for r in rows
        })
    finally:
        session.close()


@ratings_bp.route("/api/story-feedback/<int:story_id>", methods=["GET"])
def get_story_feedback(story_id):
    session = get_session()
    try:
        user_id = request.args.get("user_id", type=int)
        if not user_id:
            return jsonify({"error": "user_id required"}), 400
        fb = session.query(StoryFeedback).filter(
            StoryFeedback.user_id == user_id,
            StoryFeedback.story_id == story_id,
        ).first()
        if fb:
            return jsonify({"rating": fb.rating, "flagged": fb.flagged,
                            "flag_category": fb.flag_category,
                            "flag_categories": _split_categories(fb.flag_category),
                            "flag_note": fb.flag_note})
        return jsonify({"rating": None, "flagged": False})
    finally:
        session.close()


@ratings_bp.route("/api/story-feedback/<int:story_id>", methods=["POST"])
def submit_story_feedback(story_id):
    session = get_session()
    try:
        data = request.json
        user_id = data.get("user_id")
        rating = data.get("rating")  # +1, -1, or null
        # Absent means "leave the flag alone". Defaulting to False made a plain
        # thumbs-up POST silently clear an existing flag, since the update below
        # only skips on None.
        flagged = data.get("flagged")
        # Multi-flag submissions arrive as `flag_categories`; the legacy
        # single `flag_category` field still works. Stored comma-joined.
        flag_categories = data.get("flag_categories")
        flag_category = data.get("flag_category")
        flag_note = data.get("flag_note")
        episode_id = data.get("episode_id")

        if not user_id:
            return jsonify({"error": "user_id required"}), 400

        story = session.get(Story, story_id)
        if not story:
            return jsonify({"error": "Story not found"}), 404

        existing = _merge_dup_rows(session, user_id, story_id)

        if flag_categories is not None:
            # An explicit list replaces the category set wholesale, so an
            # unchecked box really un-checks. An empty list is meaningful:
            # submitted with flagged=false it clears the flag entirely.
            flag_category = ",".join(c for c in flag_categories if c) or None
        # A flag with no category and no note carries no signal; callers
        # that mean "flag, reason unknown" land on 'other'. Unflagging
        # clears categories and note the same way /unflag does.
        if flagged and not flag_category and not flag_note:
            flag_category = "other"
        if flagged is False:
            flag_category = None
            flag_note = None

        if existing:
            if rating is not None:
                if existing.rating == rating:
                    existing.rating = None  # toggle off
                else:
                    existing.rating = rating
            if flagged is not None:
                existing.flagged = flagged
            if flag_category or flag_categories is not None:
                existing.flag_category = flag_category
            if flag_note is not None:
                existing.flag_note = flag_note or None
        else:
            existing = StoryFeedback(
                user_id=user_id,
                story_id=story_id,
                episode_id=episode_id,
                rating=rating,
                flagged=bool(flagged),
                flag_category=flag_category,
                flag_note=flag_note,
            )
            session.add(existing)

        # Update preferences based on rating
        if rating and story.source:
            _update_story_preference(session, user_id, story, rating)

        # Backfill DSPy example labels from feedback
        # Rating alone only labels scorer (the prompt that valued this story)
        # Flag categories target specific prompts
        try:
            from pipeline.llm_logger import backfill_label
            if rating == -1:
                backfill_label(story_id, "bad", "user_rating", prompt_keys=["scorer"])
            elif rating == 1:
                backfill_label(story_id, "good", "user_rating", prompt_keys=["scorer"])
            flag_prompt_map = {
                "dupe": ["dedup"],
                "wrong_topic": ["scorer"],
                "ad": ["relevance"],
                "irrelevant": ["relevance"],
                "not_local": ["relevance"],
                "celebrity": ["relevance"],
                "stale": ["freshness"],
                "garbled": ["chapter"],
                "not_news": ["relevance"],
            }
            for cat in _split_categories(existing.flag_category):
                if cat in flag_prompt_map:
                    backfill_label(story_id, "bad", f"flag_{cat}",
                                   prompt_keys=flag_prompt_map[cat])
        except Exception:
            pass

        session.commit()
        return jsonify({
            "ok": True,
            "rating": existing.rating,
            "flagged": existing.flagged,
            "flag_categories": _split_categories(existing.flag_category),
            "flag_note": existing.flag_note,
        })
    finally:
        session.close()


@ratings_bp.route("/api/story-feedback/flagged", methods=["GET"])
def get_flagged_stories():
    """List all flagged stories for review."""
    from sqlalchemy.orm import joinedload
    session = get_session()
    try:
        flagged = session.query(StoryFeedback).filter(
            StoryFeedback.flagged == True,
        ).order_by(StoryFeedback.created_at.desc()).limit(50).all()
        story_ids = [f.story_id for f in flagged]
        stories_map = {}
        if story_ids:
            stories = session.query(Story).options(joinedload(Story.source)).filter(
                Story.id.in_(story_ids)
            ).all()
            stories_map = {s.id: s for s in stories}
        results = []
        for f in flagged:
            story = stories_map.get(f.story_id)
            results.append({
                "id": f.id,
                "story_id": f.story_id,
                "user_id": f.user_id,
                "title": story.title if story else "?",
                "topic": story.topic if story else "?",
                "source": story.source.name if story and story.source else "?",
                "flag_category": f.flag_category,
                "flag_note": f.flag_note,
                "rating": f.rating,
                "created_at": f.created_at.isoformat() if f.created_at else None,
            })
        return jsonify(results)
    finally:
        session.close()


@ratings_bp.route("/api/story-feedback/clear-flags", methods=["POST"])
def clear_all_flags():
    """Mark all flagged stories as reviewed (unflag them)."""
    session = get_session()
    try:
        flagged = session.query(StoryFeedback).filter(StoryFeedback.flagged == True).all()
        count = len(flagged)
        for fb in flagged:
            fb.flagged = False
        session.commit()
        return jsonify({"ok": True, "cleared": count})
    finally:
        session.close()


@ratings_bp.route("/api/story-feedback/<int:feedback_id>/unflag", methods=["POST"])
def unflag_story(feedback_id):
    session = get_session()
    try:
        fb = session.get(StoryFeedback, feedback_id)
        if not fb:
            return jsonify({"error": "Not found"}), 404
        fb.flagged = False
        fb.flag_category = None
        fb.flag_note = None
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


CHIP_STEP = 0.15


def chip_delta(rating, previous):
    """How much a tri-state chip should move a preference score.

    The endpoint used to apply `rating * CHIP_STEP` regardless of where the chip
    came from, so green-then-red sent +0.15 then -0.15 and netted zero: the chip
    showed red while the stored preference was neutral. Applying only the
    difference keeps the additive model that implicit learning also writes into,
    and makes returning to grey undo exactly what the chip put there.
    """
    return (rating - previous) * CHIP_STEP


@ratings_bp.route("/api/preference", methods=["POST"])
def adjust_preference():
    """Direct preference adjustment for entity/topic/concept chips."""
    session = get_session()
    try:
        data = request.json
        user_id = data.get("user_id")
        dimension = data.get("dimension")
        key = data.get("key")
        rating = data.get("rating")
        # The chip is a tri-state control, but this endpoint applied a cumulative
        # nudge: clicking green then red sent +0.15 then -0.15 and netted ZERO,
        # so the chip showed red while the stored preference was neutral, and
        # cycling back to grey never called the server at all. Take the state the
        # chip is moving FROM and apply only the difference, which keeps the
        # additive model that implicit learning also writes into.
        previous = data.get("previous", 0)
        if not user_id or not dimension or not key or rating not in (1, 0, -1):
            return jsonify({"error": "user_id, dimension, key, and rating (+1/0/-1) required"}), 400
        if previous not in (1, 0, -1):
            return jsonify({"error": "previous must be +1, 0 or -1"}), 400
        if rating == previous:
            return jsonify({"ok": True, "unchanged": True})
        if dimension not in ("entity", "topic", "concept", "source"):
            return jsonify({"error": "dimension must be entity, topic, concept, or source"}), 400
        if dimension in ("entity", "concept"):
            from pipeline.entities import resolve_entity
            resolved = resolve_entity(key)
            ent_obj = session.query(Entity).filter_by(canonical=resolved).first()
            if ent_obj and ent_obj.entity_type == "concept":
                dimension = "concept"
            elif ent_obj:
                dimension = "entity"
            key = resolved
        delta = chip_delta(rating, previous)
        _upsert_pref(session, user_id, dimension, key, delta)
        # A deliberate preference change must not be lost to transient write
        # contention, and must not make the user wait out busy_timeout.
        from routes.helpers import commit_with_retry
        commit_with_retry(session)
        pref = session.query(UserPreference).filter(
            UserPreference.user_id == user_id,
            UserPreference.dimension == dimension,
            UserPreference.key == key,
        ).first()
        return jsonify({"ok": True, "score": round(pref.score, 3) if pref else 0, "count": pref.count if pref else 0})
    finally:
        session.close()


@ratings_bp.route("/api/preference", methods=["GET"])
def get_preference():
    """Get current preference score for a specific entity/topic/concept."""
    session = get_session()
    try:
        user_id = request.args.get("user_id", type=int)
        dimension = request.args.get("dimension")
        key = request.args.get("key")
        if not user_id or not dimension or not key:
            return jsonify({"error": "user_id, dimension, and key required"}), 400
        pref = session.query(UserPreference).filter(
            UserPreference.user_id == user_id,
            UserPreference.dimension == dimension,
            UserPreference.key == key,
        ).first()
        if pref:
            return jsonify({"score": round(pref.score, 3), "count": pref.count})
        return jsonify({"score": 0, "count": 0})
    finally:
        session.close()
