import json
import os
from flask import Blueprint, jsonify, request, send_file
from models.db import get_session, Episode, EpisodeStatus
from config import DATA_DIR

episodes_bp = Blueprint('episodes', __name__)


@episodes_bp.route("/api/episodes/<int:user_id>", methods=["GET"])
def list_episodes(user_id):
    session = get_session()
    try:
        episodes = session.query(Episode).filter(
            Episode.user_id == user_id,
        ).order_by(Episode.date.desc(), Episode.id.desc()).limit(30).all()
        return jsonify([{
            "id": e.id,
            "date": e.date,
            "title": e.title,
            "status": e.status.value if e.status else "draft",
            "duration_seconds": e.duration_seconds,
            "chapters": e.chapters,
            "spotify_episode_id": e.spotify_episode_id,
            "error_message": e.error_message,
            "created_at": e.created_at.isoformat() if e.created_at else None,
            "pipeline_timing": json.loads(e.pipeline_timing) if e.pipeline_timing else None,
            "web_play_position_ms": getattr(e, 'web_play_position_ms', 0) or 0,
        } for e in episodes])
    finally:
        session.close()


@episodes_bp.route("/api/episodes/by-id/<int:episode_id>/script", methods=["GET"])
def get_episode_script_by_id(episode_id):
    session = get_session()
    try:
        episode = session.get(Episode, episode_id)
        if not episode:
            return jsonify({"error": "Not found"}), 404
        script = json.loads(episode.script) if episode.script else None
        return jsonify({
            "id": episode.id,
            "title": episode.title,
            "script": script,
            "chapters": episode.chapters,
            "status": episode.status.value if episode.status else "draft",
            "duration_seconds": episode.duration_seconds,
        })
    finally:
        session.close()


@episodes_bp.route("/api/episodes/<int:user_id>/<date>/script", methods=["GET"])
def get_episode_script(user_id, date):
    session = get_session()
    try:
        episode = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.date == date,
        ).first()
        if not episode:
            return jsonify({"error": "Not found"}), 404
        script = json.loads(episode.script) if episode.script else None
        return jsonify({
            "title": episode.title,
            "script": script,
            "chapters": episode.chapters,
            "status": episode.status.value,
        })
    finally:
        session.close()


@episodes_bp.route("/api/episodes/<int:user_id>/<date>/script", methods=["PUT"])
def update_episode_script(user_id, date):
    session = get_session()
    try:
        data = request.json
        episode = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.date == date,
        ).first()
        if not episode:
            return jsonify({"error": "Not found"}), 404
        episode.script = json.dumps(data["script"])
        episode.chapters = data["script"]["chapters"]
        episode.title = data["script"].get("title", episode.title)
        episode.status = EpisodeStatus.SCRIPT_READY
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@episodes_bp.route("/api/episodes/<int:episode_id>", methods=["DELETE"])
def delete_episode(episode_id):
    session = get_session()
    try:
        ep = session.get(Episode, episode_id)
        if not ep:
            return jsonify({"error": "Not found"}), 404
        # Delete audio file if exists
        if ep.audio_path:
            if os.path.exists(ep.audio_path):
                os.remove(ep.audio_path)
                # Remove directory if empty
                ep_dir = os.path.dirname(ep.audio_path)
                if os.path.isdir(ep_dir) and not os.listdir(ep_dir):
                    os.rmdir(ep_dir)
        session.delete(ep)
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@episodes_bp.route("/api/episodes/<int:episode_id>/reset-audio", methods=["POST"])
def reset_episode_audio(episode_id):
    session = get_session()
    try:
        ep = session.get(Episode, episode_id)
        if not ep:
            return jsonify({"error": "Not found"}), 404
        if ep.audio_path:
            if os.path.exists(ep.audio_path):
                os.remove(ep.audio_path)
        ep.audio_path = None
        ep.duration_seconds = None
        ep.status = EpisodeStatus.SCRIPT_READY
        ep.spotify_episode_id = None
        session.commit()
        return jsonify({"ok": True, "status": "script_ready"})
    finally:
        session.close()


@episodes_bp.route("/api/episodes/<int:episode_id>/reset-script", methods=["POST"])
def reset_episode_script(episode_id):
    session = get_session()
    try:
        ep = session.get(Episode, episode_id)
        if not ep:
            return jsonify({"error": "Not found"}), 404
        if ep.audio_path:
            if os.path.exists(ep.audio_path):
                os.remove(ep.audio_path)
        ep.script = None
        ep.chapters = None
        ep.audio_path = None
        ep.duration_seconds = None
        ep.status = EpisodeStatus.DRAFT
        ep.spotify_episode_id = None
        session.commit()
        return jsonify({"ok": True, "status": "draft"})
    finally:
        session.close()


@episodes_bp.route("/api/episodes/cleanup/<int:user_id>", methods=["POST"])
def cleanup_episodes(user_id):
    session = get_session()
    try:
        # Delete episodes that have no audio and no spotify upload (failed/stale)
        stale = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.spotify_episode_id == None,
            Episode.status.in_([EpisodeStatus.DRAFT, EpisodeStatus.FAILED, EpisodeStatus.SCRIPT_READY]),
        ).all()

        # Keep the most recent script_ready per date (in case TTS hasn't run yet)
        by_date = {}
        for ep in stale:
            if ep.date not in by_date:
                by_date[ep.date] = []
            by_date[ep.date].append(ep)

        deleted = 0
        for date, eps in by_date.items():
            eps.sort(key=lambda e: e.id, reverse=True)
            # Keep newest script_ready, delete the rest
            kept_one = False
            for ep in eps:
                if ep.status == EpisodeStatus.SCRIPT_READY and not kept_one:
                    kept_one = True
                    continue
                session.delete(ep)
                deleted += 1

        session.commit()
        return jsonify({"deleted": deleted, "ok": True})
    finally:
        session.close()


@episodes_bp.route("/api/audio/<int:user_id>/<date>", methods=["GET"])
def serve_audio(user_id, date):
    # Try to find the episode's actual audio path from DB
    session = get_session()
    try:
        ep = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.date == date,
        ).order_by(Episode.id.desc()).first()
        if ep and ep.audio_path and os.path.exists(ep.audio_path):
            return send_file(ep.audio_path, mimetype="audio/mpeg")
    finally:
        session.close()
    # Fallback to old path structure
    path = os.path.join(DATA_DIR, "episodes", str(user_id), date, "episode.mp3")
    if os.path.exists(path):
        return send_file(path, mimetype="audio/mpeg")
    return jsonify({"error": "Not found"}), 404


@episodes_bp.route("/api/audio/episode/<int:episode_id>", methods=["GET"])
def serve_audio_by_id(episode_id):
    session = get_session()
    try:
        ep = session.get(Episode, episode_id)
        if ep and ep.audio_path and os.path.exists(ep.audio_path):
            return send_file(ep.audio_path, mimetype="audio/mpeg")
    finally:
        session.close()
    return jsonify({"error": "Not found"}), 404


@episodes_bp.route("/feed/<int:user_id>.xml")
def podcast_feed(user_id):
    """Serve a podcast RSS feed for a user. Subscribe in any podcast app."""
    from pipeline.feed_generator import generate_feed
    base_url = request.host_url.rstrip("/")
    feed = generate_feed(user_id, base_url=base_url)
    if not feed:
        return "User not found", 404
    return feed, 200, {"Content-Type": "application/rss+xml; charset=utf-8"}


@episodes_bp.route("/api/audio/<int:episode_id>")
def serve_episode_audio(episode_id):
    """Serve audio file for podcast feed enclosures."""
    session = get_session()
    try:
        ep = session.get(Episode, episode_id)
        if not ep or not ep.audio_path:
            return "Not found", 404
        if not os.path.exists(ep.audio_path):
            return "Audio file missing", 404
        return send_file(ep.audio_path, mimetype="audio/mpeg")
    finally:
        session.close()


@episodes_bp.route("/api/episodes/<int:episode_id>/timestamps", methods=["GET"])
def get_sentence_timestamps(episode_id):
    """Get sentence-level timestamps for synced playback."""
    session = get_session()
    try:
        ep = session.get(Episode, episode_id)
        if not ep or not ep.script:
            return jsonify({"error": "Not found"}), 404
        script = json.loads(ep.script) if isinstance(ep.script, str) else ep.script
        return jsonify({
            "sentences": script.get("sentence_timestamps", []),
            "chapters": ep.chapters if isinstance(ep.chapters, list) else json.loads(ep.chapters or "[]"),
            "duration_ms": (ep.duration_seconds or 0) * 1000,
        })
    finally:
        session.close()


@episodes_bp.route("/api/episodes/<int:episode_id>/play-position", methods=["POST"])
def update_play_position(episode_id):
    """Update web player position for sync tracking."""
    session = get_session()
    try:
        ep = session.get(Episode, episode_id)
        if not ep:
            return jsonify({"error": "Not found"}), 404
        data = request.json or {}
        position_ms = data.get("position_ms", 0)
        ep.web_play_position_ms = int(position_ms)
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@episodes_bp.route("/api/episodes/<int:episode_id>/story-listened", methods=["POST"])
def record_story_listened(episode_id):
    """Record that a user listened to a specific story (>50% of its audio).

    Triggers implicit preference learning for the story's entities/concepts/source.
    """
    from models.db import Story
    from sqlalchemy.orm import joinedload
    session = get_session()
    try:
        ep = session.get(Episode, episode_id)
        if not ep:
            return jsonify({"error": "Not found"}), 404
        data = request.json or {}
        story_id = data.get("story_id")
        if not story_id:
            return jsonify({"error": "story_id required"}), 400

        story = session.query(Story).options(joinedload(Story.source)).filter(
            Story.id == story_id
        ).first()
        if not story:
            return jsonify({"error": "Story not found"}), 404

        # Record WHICH story this was, not just its effect on preferences. A
        # score that drifted with no record of the stories behind it could
        # neither be audited nor turned into training data.
        try:
            from models.db import StoryEvent
            session.add(StoryEvent(user_id=ep.user_id, story_id=story.id,
                                   episode_id=ep.id, kind="listened", weight=1.0))
        except Exception:
            pass

        # Record implicit positive signal for this specific story
        try:
            from pipeline.feed import apply_listen_signal
            apply_listen_signal(session, ep.user_id, story, "listened", 1.0)
        except Exception:
            pass

        return jsonify({"ok": True})
    finally:
        session.close()


@episodes_bp.route("/api/episodes/<int:episode_id>/story-skipped", methods=["POST"])
def record_story_skipped(episode_id):
    """Record that a user bailed out of a story partway through.

    Three kinds, and they are not equally strong evidence:

    - `button`  - the listener pressed "next story". The clearest statement of
                  "not this one" short of a thumbs-down.
    - `bailout` - they were inside the story (>=3s) and seeked forward out of it
                  before the quarter mark.
    - `jumped`  - they leapt over it to reach something further down and did not
                  come back. Real signal, but they may never have seen what they
                  were passing, so it carries HALF weight.

    Full weight is twice the implicit-listen magnitude and ~1/25th of an
    explicit thumbs-down.
    """
    from models.db import Story
    from sqlalchemy.orm import joinedload
    session = get_session()
    try:
        ep = session.get(Episode, episode_id)
        if not ep:
            return jsonify({"error": "Not found"}), 404
        data = request.json or {}
        story_id = data.get("story_id")
        if not story_id:
            return jsonify({"error": "story_id required"}), 400

        story = session.query(Story).options(joinedload(Story.source)).filter(
            Story.id == story_id
        ).first()
        if not story:
            return jsonify({"error": "Story not found"}), 404

        reason = data.get("reason") or "bailout"
        weight = 0.5 if reason == "jumped" else 1.0

        # The per-story record. A skip is the most abundant negative signal we
        # have; without this it existed only as a nudge to an aggregate score.
        try:
            from models.db import StoryEvent
            session.add(StoryEvent(user_id=ep.user_id, story_id=story.id,
                                   episode_id=ep.id, kind="skipped",
                                   reason=reason, weight=weight))
        except Exception:
            pass

        try:
            from pipeline.feed import apply_listen_signal
            apply_listen_signal(session, ep.user_id, story, "skipped", weight)
        except Exception:
            pass

        return jsonify({"ok": True})
    finally:
        session.close()
