import json
from flask import Blueprint, jsonify, request
from sqlalchemy import func as db_func
from models.db import (
    get_session, User, Topic, TopicWeight,
    TOPIC_TIER_DEFAULTS, TOPIC_CATEGORIES, CATEGORY_ORDER,
)
from config import TOPIC_LABELS
from sources.seed import DEFAULT_TOPIC_WEIGHTS
from routes.helpers import require_admin

users_bp = Blueprint('users', __name__)


@users_bp.route("/api/users", methods=["GET"])
def list_users():
    from pipeline.uploader import auth_status
    session = get_session()
    try:
        users = session.query(User).all()
        result = []
        for u in users:
            spotify = auth_status(u.id)
            sched = u.schedule
            if isinstance(sched, str):
                sched = json.loads(sched) if sched else None
            result.append({
                "id": u.id,
                "name": u.name,
                "show_name": u.show_name,
                "spotify_show_id": u.spotify_show_id,
                "spotify_connected": spotify.get("authenticated", False),
                "voice": u.voice or "am_adam",
                "edge_voice": getattr(u, 'edge_voice', None) or "",
                "edge_rate": getattr(u, 'edge_rate', None) or "",
                "edge_pitch": getattr(u, 'edge_pitch', None) or "",
                "gemini_voice": getattr(u, 'gemini_voice', None) or "",
                "schedule": sched or [{"hour": 6, "minute": 15, "enabled": True}],
                "timezone": u.timezone or "America/New_York",
                "location": u.location or "",
                "home_location": u.home_location or "",
                "story_pause_ms": getattr(u, 'story_pause_ms', 1000) or 1000,
                "show_gen_time": getattr(u, 'show_gen_time', True) if getattr(u, 'show_gen_time', None) is not None else True,
                "playback_speed": getattr(u, 'playback_speed', 1.0) or 1.0,
                "color_theme": getattr(u, 'color_theme', 'dark-github') or 'dark-github',
                "text_size": getattr(u, 'text_size', 'small') or 'small',
                "is_admin": bool(getattr(u, 'is_admin', False)),
            })
        return jsonify(result)
    finally:
        session.close()


@users_bp.route("/api/users", methods=["POST"])
@require_admin
def create_user():
    session = get_session()
    try:
        data = request.json
        name = data.get("name", "").strip()
        if not name:
            return jsonify({"error": "Name is required"}), 400
        is_first = session.query(User).count() == 0
        user = User(
            name=name,
            show_name=data.get("show_name", f"{name}'s Daily Brief and Deep Dives"),
            is_admin=is_first,
        )
        session.add(user)
        session.flush()
        tier_counts = {}
        for topic, defaults in DEFAULT_TOPIC_WEIGHTS.items():
            tier = TOPIC_TIER_DEFAULTS.get(topic, 5)
            pos = tier_counts.get(tier, 0)
            tier_counts[tier] = pos + 1
            session.add(TopicWeight(
                user_id=user.id,
                topic=topic,
                weight=defaults["weight"],
                max_deep_dive_minutes=defaults["max_deep_dive_minutes"],
                tier=tier,
                tier_position=pos,
            ))
        session.commit()
        return jsonify({"id": user.id, "ok": True})
    finally:
        session.close()


@users_bp.route("/api/users/<int:user_id>", methods=["PUT"])
def update_user(user_id):
    session = get_session()
    try:
        data = request.json
        user = session.get(User, user_id)
        if not user:
            return jsonify({"error": "Not found"}), 404
        if "name" in data:
            user.name = data["name"]
        if "show_name" in data:
            user.show_name = data["show_name"]
        if "voice" in data:
            user.voice = data["voice"]
        if "edge_voice" in data:
            user.edge_voice = str(data["edge_voice"])[:100] or None
        if "edge_rate" in data:
            user.edge_rate = str(data["edge_rate"])[:20] or None
        if "edge_pitch" in data:
            user.edge_pitch = str(data["edge_pitch"])[:20] or None
        if "gemini_voice" in data:
            user.gemini_voice = str(data["gemini_voice"])[:100] or None
        if "schedule" in data:
            user.schedule = json.dumps(data["schedule"]) if isinstance(data["schedule"], list) else data["schedule"]
        if "timezone" in data:
            user.timezone = data["timezone"]
        if "location" in data:
            user.location = data["location"]
        if "home_location" in data:
            user.home_location = data["home_location"]
        if "story_pause_ms" in data:
            user.story_pause_ms = max(0, min(3000, int(data["story_pause_ms"])))
        if "show_gen_time" in data:
            user.show_gen_time = bool(data["show_gen_time"])
        if "playback_speed" in data:
            user.playback_speed = max(0.5, min(3.0, float(data["playback_speed"])))
        if "color_theme" in data:
            user.color_theme = str(data["color_theme"])[:50]
        if "text_size" in data:
            if data["text_size"] in ("small", "medium", "large"):
                user.text_size = data["text_size"]
        if "is_admin" in data:
            user.is_admin = bool(data["is_admin"])
        session.commit()
        # A voice/rate/pitch change re-keys this listener's audio cache:
        # everything pre-synthesised under the old voice is now invisible, so
        # start re-rendering the queue head under the new one immediately.
        if any(k in data for k in ("voice", "edge_voice", "edge_rate",
                                   "edge_pitch", "gemini_voice")):
            try:
                from pipeline import feed as feed_mod
                feed_mod.warm_queue_async(user_id, force=True)
            except Exception:
                pass
        return jsonify({"ok": True})
    finally:
        session.close()


@users_bp.route("/api/users/<int:user_id>", methods=["DELETE"])
@require_admin
def delete_user(user_id):
    session = get_session()
    try:
        user = session.get(User, user_id)
        if user:
            session.delete(user)
            session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@users_bp.route("/api/users/<int:user_id>/topics", methods=["GET"])
def get_user_topics(user_id):
    session = get_session()
    try:
        weights = session.query(TopicWeight).filter(
            TopicWeight.user_id == user_id
        ).order_by(TopicWeight.tier, TopicWeight.tier_position).all()
        topic_labels = {t.key: t.label for t in session.query(Topic).all()}
        topic_labels.update(TOPIC_LABELS)
        return jsonify([{
            "id": tw.id,
            "topic": tw.topic,
            "label": topic_labels.get(tw.topic, tw.topic),
            "weight": tw.weight,
            "max_deep_dive_minutes": tw.max_deep_dive_minutes,
            "tier": tw.tier if tw.tier is not None else TOPIC_TIER_DEFAULTS.get(tw.topic, 5),
            "tier_position": tw.tier_position or 0,
        } for tw in weights])
    finally:
        session.close()


@users_bp.route("/api/tiers", methods=["GET"])
def get_tiers():
    # Return categories for the new UI
    return jsonify([
        {"id": i, "key": key, "name": TOPIC_CATEGORIES[key]}
        for i, key in enumerate(CATEGORY_ORDER)
    ])


@users_bp.route("/api/tiers", methods=["PUT"])
def update_tiers():
    data = request.json
    user_id = data.get("user_id")
    names = data.get("names", {})
    if not user_id:
        return jsonify({"error": "user_id required"}), 400
    session = get_session()
    try:
        user = session.get(User, user_id)
        if not user:
            return jsonify({"error": "User not found"}), 404
        user.tier_names = names
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@users_bp.route("/api/users/<int:user_id>/topics", methods=["PUT"])
def update_user_topics(user_id):
    session = get_session()
    try:
        data = request.json
        for item in data:
            tw = session.get(TopicWeight, item["id"])
            if tw and tw.user_id == user_id:
                tw.weight = item.get("weight", tw.weight)
                tw.max_deep_dive_minutes = item.get("max_deep_dive_minutes", tw.max_deep_dive_minutes)
                if "tier" in item:
                    tw.tier = item["tier"]
                if "tier_position" in item:
                    tw.tier_position = item["tier_position"]
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@users_bp.route("/api/users/<int:user_id>/topics", methods=["POST"])
def add_user_topic(user_id):
    session = get_session()
    try:
        data = request.json
        default_tier = TOPIC_TIER_DEFAULTS.get(data["topic"], 5)
        max_pos = session.query(db_func.max(TopicWeight.tier_position)).filter(
            TopicWeight.user_id == user_id, TopicWeight.tier == default_tier
        ).scalar() or -1
        tw = TopicWeight(
            user_id=user_id,
            topic=data["topic"],
            weight=data.get("weight", 1.0),
            max_deep_dive_minutes=data.get("max_deep_dive_minutes", 5),
            tier=default_tier,
            tier_position=max_pos + 1,
        )
        session.add(tw)
        session.commit()
        return jsonify({"id": tw.id, "ok": True})
    finally:
        session.close()


@users_bp.route("/api/users/<int:user_id>/topics/<int:topic_id>", methods=["DELETE"])
def delete_user_topic(user_id, topic_id):
    session = get_session()
    try:
        tw = session.get(TopicWeight, topic_id)
        if tw and tw.user_id == user_id:
            session.delete(tw)
            session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()
