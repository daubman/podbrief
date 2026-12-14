from flask import Blueprint, jsonify, request
from sqlalchemy import func as db_func
from models.db import get_session, Source, Topic, TopicWeight
from config import TOPIC_LABELS
from routes.helpers import require_admin

topics_bp = Blueprint('topics', __name__)


@topics_bp.route("/api/topics", methods=["GET"])
def list_topics():
    session = get_session()
    try:
        topics = session.query(Topic).order_by(Topic.sort_order, Topic.key).all()
        if not topics:
            return jsonify(TOPIC_LABELS)
        return jsonify({t.key: t.label for t in topics})
    finally:
        session.close()


@topics_bp.route("/api/topics/full", methods=["GET"])
def list_topics_full():
    session = get_session()
    try:
        topics = session.query(Topic).order_by(Topic.sort_order, Topic.key).all()
        source_counts = {}
        for key, count in session.query(Source.topic, db_func.count(Source.id)).filter(Source.enabled == True).group_by(Source.topic).all():
            source_counts[key] = count
        return jsonify([{
            "id": t.id,
            "key": t.key,
            "label": t.label,
            "sort_order": t.sort_order,
            "source_count": source_counts.get(t.key, 0),
            "category": t.category,
            "allow_reviews": bool(t.allow_reviews) if t.allow_reviews is not None else False,
        } for t in topics])
    finally:
        session.close()


def _build_google_news_query(label):
    """Build a Google News search query from a topic label."""
    from urllib.parse import quote_plus
    words = label.lower().split()
    if len(words) == 1:
        term = words[0]
        query = f'"{term}" OR "{term} news"'
    else:
        query = f'"{label.lower()}"'
    return f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"


@topics_bp.route("/api/topics", methods=["POST"])
@require_admin
def create_topic():
    session = get_session()
    try:
        data = request.json
        key = data.get("key", "").strip().lower().replace(" ", "_").replace("-", "_")
        label = data.get("label", "").strip()
        if not key or not label:
            return jsonify({"error": "Key and label required"}), 400
        existing = session.query(Topic).filter_by(key=key).first()
        if existing:
            return jsonify({"error": f"Topic '{key}' already exists"}), 409
        max_order = session.query(db_func.max(Topic.sort_order)).scalar() or 0
        topic = Topic(key=key, label=label, sort_order=max_order + 10)
        session.add(topic)

        source_id = None
        create_source = data.get("create_source", False)
        source_query = data.get("source_query", "")
        if create_source:
            from urllib.parse import quote_plus
            if source_query:
                url = f"https://news.google.com/rss/search?q={quote_plus(source_query)}&hl=en-US&gl=US&ceid=US:en"
            else:
                url = _build_google_news_query(label)
            source = Source(
                name=f"Google News: {label}",
                source_type="rss",
                url=url,
                topic=key,
                enabled=True,
            )
            session.add(source)
            session.flush()
            source_id = source.id

        session.commit()
        result = {"id": topic.id, "key": topic.key, "ok": True}
        if source_id:
            result["source_id"] = source_id
        result["suggested_query"] = label.lower()
        result["suggested_url"] = _build_google_news_query(label)
        return jsonify(result)
    finally:
        session.close()


@topics_bp.route("/api/topics/<topic_key>", methods=["PUT"])
@require_admin
def update_topic(topic_key):
    session = get_session()
    try:
        data = request.json
        topic = session.query(Topic).filter_by(key=topic_key).first()
        if not topic:
            return jsonify({"error": "Not found"}), 404
        if "label" in data:
            topic.label = data["label"]
        if "sort_order" in data:
            topic.sort_order = data["sort_order"]
        if "allow_reviews" in data:
            topic.allow_reviews = bool(data["allow_reviews"])
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@topics_bp.route("/api/topics/<topic_key>", methods=["DELETE"])
@require_admin
def delete_topic(topic_key):
    session = get_session()
    try:
        topic = session.query(Topic).filter_by(key=topic_key).first()
        if not topic:
            return jsonify({"error": "Not found"}), 404
        source_count = session.query(Source).filter_by(topic=topic_key).count()
        if source_count > 0:
            return jsonify({"error": f"Cannot delete topic with {source_count} sources. Remove sources first."}), 400
        session.query(TopicWeight).filter_by(topic=topic_key).delete()
        session.delete(topic)
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()
