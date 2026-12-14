"""Continuous-feed routes: queue preview, sessions, per-story audio.

The queue endpoint is read-only and always on - it exists so the derivation can
be inspected without touching playback. Session and audio routes do real work
(audio synthesis can cost CPU), so they honour pipeline.feed.ENABLED.
"""
import os
from flask import Blueprint, jsonify, request, send_file

from models.db import ListenSession, SessionItem, get_session, run_with_lock_retry

feed_bp = Blueprint("feed", __name__)


def _feed_on():
    from pipeline import feed as feed_mod
    return feed_mod.ENABLED


@feed_bp.route("/api/feed/<int:user_id>/queue", methods=["GET"])
def feed_queue(user_id):
    """The would-be queue right now: ordered, scored, tiered. Read-only."""
    from datetime import datetime, timedelta, timezone

    from pipeline import feed as feed_mod
    session = get_session()
    try:
        sess = (session.query(ListenSession)
                .filter_by(user_id=user_id, status="open").first())
        if sess:
            la = sess.last_active_at
            if la and not la.tzinfo:
                la = la.replace(tzinfo=timezone.utc)
            stale = (la and la < datetime.now(timezone.utc)
                     - timedelta(minutes=feed_mod.SESSION_TTL_MIN))
            if stale:
                sess = None
        served = {i.story_id for i in session.query(SessionItem)
                  .filter_by(session_id=sess.id)} if sess else set()
        items = feed_mod.queue_payload(session, user_id, exclude_ids=served)
        # Opening Listen primes the queue head in the background so pressing
        # play does not wait on a cold render inside the audio request.
        feed_mod.warm_queue_async(user_id)
        return jsonify({"user_id": user_id, "count": len(items),
                        "session_id": sess.id if sess else None,
                        "items": items})
    finally:
        session.close()


@feed_bp.route("/api/feed/<int:user_id>/session", methods=["GET", "POST"])
def feed_session(user_id):
    """GET: current open session + item states. POST: open/resume + first item."""
    if not _feed_on():
        return jsonify({"error": "continuous feed disabled"}), 404
    from pipeline import feed as feed_mod
    session = get_session()
    try:
        if request.method == "GET":
            sess = (session.query(ListenSession)
                    .filter_by(user_id=user_id, status="open").first())
            if sess:
                from datetime import datetime, timedelta, timezone
                la = sess.last_active_at
                if la and not la.tzinfo:
                    la = la.replace(tzinfo=timezone.utc)
                if la and la < (datetime.now(timezone.utc)
                                - timedelta(minutes=feed_mod.SESSION_TTL_MIN)):
                    sess = None
            if not sess:
                return jsonify({"session": None})
            items = feed_mod.session_history_payload(session, sess)
            return jsonify({"session": {"id": sess.id, "user_id": user_id,
                                        "created_at": sess.created_at.isoformat(),
                                        "last_active_at": sess.last_active_at.isoformat(),
                                        "meta": sess.queue_meta},
                            "items": items})
        # restart=true closes the open session so served-but-unplayed items
        # re-enter eligibility - the "loop back to the top" when the queue
        # is exhausted.
        restart = bool((request.get_json(silent=True) or {}).get("restart"))

        def _do():
            s = get_session()
            try:
                sess = feed_mod.open_session(s, user_id, restart=restart)
                item = feed_mod.next_item(s, sess)
                return sess.id, item
            finally:
                s.close()
        session_id, item = run_with_lock_retry(_do, log_label="feed session")
        feed_mod.warm_queue_async(user_id)
        return jsonify({"session_id": session_id, "item": item})
    finally:
        session.close()


@feed_bp.route("/api/feed/<int:user_id>/next", methods=["POST"])
def feed_next(user_id):
    """Serve the head of the re-derived queue. Pre-emption lives here."""
    if not _feed_on():
        return jsonify({"error": "continuous feed disabled"}), 404
    from pipeline import feed as feed_mod

    def _do():
        session = get_session()
        try:
            sess = feed_mod.open_session(session, user_id)
            item = feed_mod.next_item(session, sess)
            return sess.id, item
        finally:
            session.close()
    session_id, item = run_with_lock_retry(_do, log_label="feed next")
    # Keep the warm pipeline ahead of the listener: while this item
    # plays, the next few are rendering in the background.
    feed_mod.warm_queue_async(user_id)
    return jsonify({"session_id": session_id, "item": item,
                    "empty": item is None})


@feed_bp.route("/api/feed/<int:user_id>/item-event", methods=["POST"])
def feed_item_event(user_id):
    """listened | skipped (reason: button|bailout|jumped) on a served item."""
    if not _feed_on():
        return jsonify({"error": "continuous feed disabled"}), 404
    from pipeline import feed as feed_mod
    data = request.json or {}
    story_id, kind = data.get("story_id"), data.get("kind")
    if not story_id or kind not in ("listened", "skipped"):
        return jsonify({"error": "story_id and kind listened|skipped required"}), 400

    def _do():
        session = get_session()
        try:
            sess = feed_mod.open_session(session, user_id)
            return feed_mod.record_item_event(
                session, sess, story_id, kind,
                reason=data.get("reason"), position_ms=data.get("position_ms", 0))
        finally:
            session.close()
    item = run_with_lock_retry(_do, log_label="feed item-event")
    if not item:
        return jsonify({"error": "story not found"}), 404
    return jsonify({"ok": True})


@feed_bp.route("/api/feed/<int:user_id>/item-state", methods=["POST"])
def feed_item_state(user_id):
    """Progress/position updates - no StoryEvent, just session bookkeeping."""
    if not _feed_on():
        return jsonify({"error": "continuous feed disabled"}), 404
    from pipeline import feed as feed_mod
    data = request.json or {}
    story_id = data.get("story_id")
    if not story_id:
        return jsonify({"error": "story_id required"}), 400

    def _do():
        session = get_session()
        try:
            sess = feed_mod.open_session(session, user_id)
            feed_mod.mark_item(session, sess, story_id,
                               data.get("state") or "in_progress",
                               position_ms=data.get("position_ms", 0))
        finally:
            session.close()
    run_with_lock_retry(_do, log_label="feed item-state")
    return jsonify({"ok": True})


@feed_bp.route("/api/feed/<int:user_id>/audio/<int:story_id>", methods=["GET"])
def feed_audio(user_id, story_id):
    """Per-story MP3 in this listener's voice: cached synth, own-episode
    slice, or on-demand synthesis."""
    if not _feed_on():
        return jsonify({"error": "continuous feed disabled"}), 404
    from pipeline import feed as feed_mod
    session = get_session()
    try:
        path, source = feed_mod.feed_audio_path(session, story_id, user_id)
        if not path or not os.path.exists(path):
            return jsonify({"error": f"no audio ({source})"}), 404
        return send_file(path, mimetype="audio/mpeg", conditional=True)
    finally:
        session.close()
