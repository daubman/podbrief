import json
import os
from flask import Blueprint, jsonify, request
from models.db import get_session, Story, StoryStatus, Topic, TopicWeight
from config import DATA_DIR, TOPIC_LABELS

stories_bp = Blueprint('stories', __name__)


@stories_bp.route("/api/stories/<int:user_id>/<date>", methods=["GET"])
def get_stories(user_id, date):
    session = get_session()
    try:
        # Stories are shared (user_id=0) - filter by user's topics instead
        user_topics = {tw.topic for tw in session.query(TopicWeight).filter(TopicWeight.user_id == user_id).all()}
        stories = session.query(Story).filter(
            Story.episode_date == date,
            Story.topic.in_(user_topics) if user_topics else True,
        ).order_by(Story.relevance_score.desc()).all()
        topic_labels = {t.key: t.label for t in session.query(Topic).all()}
        topic_labels.update(TOPIC_LABELS)

        # Why this listener did not hear each story. Recorded per stage by the
        # scriptwriter: the specific stage-1 predicate, then llm_relevance,
        # identical_title, llm_dedup, and budget for stories that survived
        # everything and lost only to the chapter word budget. Fetched in one
        # query rather than per story.
        from models.db import UserStoryScore
        exclusions = dict(
            session.query(UserStoryScore.story_id, UserStoryScore.exclusion_reason)
            .filter(UserStoryScore.user_id == user_id,
                    UserStoryScore.exclusion_reason.isnot(None))
            .all()
        )

        from models.db import Entity as _Ent
        _display = {e.canonical: e.display_name for e in session.query(_Ent).all()}

        def _parse_entities(s):
            """Entities as the listener should SEE them: one chip per thing.

            The raw stored strings carry both "Trump" and "Donald Trump", so the
            chips showed the same person twice and a rating on one did not count
            for the other. Collapse to the resolved canonical and label it with
            the registry's display name.
            """
            if not s.entities:
                return []
            try:
                raw = json.loads(s.entities) if isinstance(s.entities, str) else (s.entities or [])
            except Exception:
                return []
            from pipeline.entities import resolve_entity
            seen, out = set(), []
            for e in raw or []:
                canon = resolve_entity(str(e)) or str(e)
                if canon in seen:
                    continue
                seen.add(canon)
                out.append(_display.get(canon) or str(e))
            return out

        return jsonify([{
            "id": s.id,
            "title": s.title,
            "url": s.url,
            "summary": s.summary,
            "clean_summary": s.clean_summary,
            "topic": s.topic,
            "topic_label": topic_labels.get(s.topic, s.topic),
            "relevance_score": s.relevance_score,
            "base_score": s.base_score,
            "status": s.status.value if s.status else "pending",
            "duplicate_of": s.duplicate_of,
            "cluster_id": s.cluster_id,
            "cluster_best": s.cluster_best,
            "source_name": s.source.name if s.source else None,
            "entities": _parse_entities(s),
            "secondary_topic": s.secondary_topic,
            "related_to": s.related_to,
            "related_verified": s.related_verified,
            "force_separate": s.force_separate or False,
            "exclusion_reason": exclusions.get(s.id),
        } for s in stories])
    finally:
        session.close()


@stories_bp.route("/api/stories/<int:story_id>/ungroup", methods=["POST"])
def ungroup_story(story_id):
    session = get_session()
    try:
        story = session.get(Story, story_id)
        if not story:
            return jsonify({"error": "Not found"}), 404
        story.duplicate_of = None
        story.related_to = None
        story.force_separate = True
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@stories_bp.route("/api/stories/<int:story_id>/status", methods=["PUT"])
def update_story_status(story_id):
    session = get_session()
    try:
        data = request.json
        story = session.get(Story, story_id)
        if not story:
            return jsonify({"error": "Not found"}), 404
        story.status = StoryStatus(data["status"])
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@stories_bp.route("/api/scoring-log/<date>", methods=["GET"])
def get_scoring_log(date):
    """View the scoring log for quality review."""
    import re as _re
    if not _re.match(r'^\d{4}-\d{2}-\d{2}$', date):
        return jsonify({"error": "Invalid date format"}), 400
    user_id = request.args.get("user_id", "1")
    if not _re.match(r'^\d+$', str(user_id)):
        return jsonify({"error": "Invalid user_id"}), 400
    log_path = os.path.join(DATA_DIR, "scoring_logs", f"{date}_user{user_id}.jsonl")
    if not os.path.abspath(log_path).startswith(os.path.abspath(DATA_DIR)):
        return jsonify({"error": "Invalid path"}), 400
    if not os.path.exists(log_path):
        return jsonify({"error": "No scoring log found"}), 404
    entries = []
    with open(log_path) as f:
        for line in f:
            try:
                entries.append(json.loads(line))
            except Exception:
                pass
    # Summary stats
    scores = [e["score"] for e in entries if e.get("score") is not None]
    dupes = [e for e in entries if e.get("duplicate_of")]
    return jsonify({
        "total": len(entries),
        "avg_score": round(sum(scores) / len(scores), 2) if scores else 0,
        "duplicates_found": len(dupes),
        "batches": max((e.get("batch", 0) for e in entries), default=0) + 1 if entries else 0,
        "entries": entries[-50:],  # last 50 entries
    })


@stories_bp.route("/api/stories/<int:user_id>/<date>/reset-scores", methods=["POST"])
def reset_story_scores(user_id, date):
    session = get_session()
    try:
        stories = session.query(Story).filter(
            Story.episode_date == date,
        ).all()
        for s in stories:
            s.relevance_score = 0.0
            s.base_score = 0.0
            s.llm_score = None
            s.entities = None
            s.clean_summary = None
            s.duplicate_of = None
            s.cluster_id = None
            s.cluster_best = False
        session.commit()
        return jsonify({"ok": True, "reset": len(stories)})
    finally:
        session.close()


@stories_bp.route("/api/stories/<int:story_id>/card", methods=["GET"])
def get_story_card(story_id):
    """Everything needed to render one story on its own, for a share link.

    Deliberately carries no user context: the recipient views a shared story
    without their own active user, settings or preferences being touched.
    """
    from pipeline.story_audio import story_card

    session = get_session()
    try:
        card = story_card(session, story_id)
        if not card:
            return jsonify({"error": "Story not found"}), 404
        return jsonify(card)
    finally:
        session.close()


@stories_bp.route("/api/audio/story/<int:story_id>", methods=["GET"])
def get_story_audio(story_id):
    """A standalone MP3 of one story, sliced from the episode on first request."""
    from flask import send_file

    from pipeline.story_audio import story_audio_path

    session = get_session()
    try:
        path = story_audio_path(session, story_id)
        if not path or not os.path.exists(path):
            return jsonify({"error": "No audio for this story"}), 404
        return send_file(path, mimetype="audio/mpeg", conditional=True)
    finally:
        session.close()


@stories_bp.route("/api/stories/<int:story_id>/link", methods=["GET"])
def follow_story_link(story_id):
    """Redirect to the publisher's article for this story.

    A link per row cannot be rendered directly, because roughly a third of
    stories arrive as news.google.com/rss/articles/CBMi... stubs that resolve
    only through a network round trip. Redirecting on click keeps the episode
    view free of per-story requests, and the resolution is persisted so the
    second visitor pays nothing.
    """
    from flask import redirect

    session = get_session()
    try:
        story = session.get(Story, story_id)
        if not story or not story.url:
            return jsonify({"error": "No link for this story"}), 404
        target = story.resolved_url
        if not target:
            target = story.url
            if "news.google.com" in story.url:
                try:
                    from sources.web_search import resolve_google_news_url
                    target = resolve_google_news_url(story.url) or story.url
                except Exception:
                    target = story.url
            story.resolved_url = target
            session.commit()
        return redirect(target, code=302)
    finally:
        session.close()
