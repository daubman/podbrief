from datetime import datetime, timezone
from flask import Blueprint, jsonify, request
from models.db import get_session, UserPreference

preferences_bp = Blueprint('preferences', __name__)


@preferences_bp.route("/api/preferences/<int:user_id>", methods=["GET"])
def get_preferences(user_id):
    session = get_session()
    try:
        prefs = session.query(UserPreference).filter(
            UserPreference.user_id == user_id,
        ).order_by(UserPreference.dimension, UserPreference.score.desc()).all()
        return jsonify([{
            "id": p.id, "dimension": p.dimension, "key": p.key,
            "topic": p.topic, "score": round(p.score, 3), "count": p.count,
            "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        } for p in prefs])
    finally:
        session.close()


@preferences_bp.route("/api/preferences/<int:user_id>", methods=["POST"])
def add_preference(user_id):
    data = request.json
    dimension = data.get("dimension", "").strip()
    key = data.get("key", "").strip()
    score = data.get("score", 0)
    if not dimension or not key:
        return jsonify({"error": "dimension and key required"}), 400
    if dimension == "entity":
        from pipeline.entities import resolve_entity
        key = resolve_entity(key)
    else:
        key = key.lower()
    session = get_session()
    try:
        existing = session.query(UserPreference).filter(
            UserPreference.user_id == user_id,
            UserPreference.dimension == dimension,
            UserPreference.key == key,
        ).first()
        # A directly SET preference, not an accumulated one, so mass is reset to
        # match rather than added to. Without mass this row would evaluate to
        # zero strength under _pref_strength and the setting would silently do
        # nothing; explicit_count marks it as deliberate so it is never held
        # behind the implicit-noise gate.
        if existing:
            existing.score = score
            existing.mass = abs(score)
            existing.explicit_count = max(existing.explicit_count or 0, 1)
            existing.updated_at = datetime.now(timezone.utc)
        else:
            session.add(UserPreference(
                user_id=user_id, dimension=dimension, key=key,
                score=score, count=0, mass=abs(score), explicit_count=1,
                updated_at=datetime.now(timezone.utc),
            ))
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@preferences_bp.route("/api/preferences/<int:pref_id>", methods=["PUT"])
def update_preference(pref_id):
    data = request.json
    session = get_session()
    try:
        p = session.get(UserPreference, pref_id)
        if not p:
            return jsonify({"error": "Not found"}), 404
        if "score" in data:
            p.score = data["score"]
        if "key" in data:
            p.key = data["key"]
        p.updated_at = datetime.now(timezone.utc)
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@preferences_bp.route("/api/preferences/<int:pref_id>", methods=["DELETE"])
def delete_preference(pref_id):
    session = get_session()
    try:
        p = session.get(UserPreference, pref_id)
        if not p:
            return jsonify({"error": "Not found"}), 404
        session.delete(p)
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()
