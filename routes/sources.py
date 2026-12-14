from flask import Blueprint, jsonify, request
from models.db import get_session, Source, Topic, User
from config import TOPIC_LABELS
from routes.helpers import require_admin

sources_bp = Blueprint('sources', __name__)


@sources_bp.route("/api/sources", methods=["GET"])
def list_sources():
    session = get_session()
    try:
        topic_filter = request.args.get("topic")
        q = session.query(Source)
        if topic_filter:
            q = q.filter(Source.topic == topic_filter)
        sources = q.order_by(Source.topic, Source.name).all()
        topic_labels = {t.key: t.label for t in session.query(Topic).all()}
        topic_labels.update(TOPIC_LABELS)
        return jsonify([{
            "id": s.id,
            "name": s.name,
            "source_type": s.source_type,
            "url": s.url,
            "topic": s.topic,
            "topic_label": topic_labels.get(s.topic, s.topic),
            "config": {k: v for k, v in (s.config or {}).items() if not k.startswith("auth_")},
            "enabled": s.enabled,
            "disabled_reason": s.disabled_reason,
            "consecutive_failures": s.consecutive_failures or 0,
        } for s in sources])
    finally:
        session.close()


@sources_bp.route("/api/sources", methods=["POST"])
@require_admin
def add_source():
    session = get_session()
    try:
        data = request.json
        source = Source(
            name=data["name"],
            source_type=data.get("source_type", "rss"),
            url=data.get("url"),
            topic=data["topic"],
            config=data.get("config", {}),
            enabled=data.get("enabled", True),
        )
        session.add(source)
        session.commit()
        return jsonify({"id": source.id, "ok": True})
    finally:
        session.close()


@sources_bp.route("/api/sources/<int:source_id>", methods=["PUT"])
@require_admin
def update_source(source_id):
    session = get_session()
    try:
        data = request.json
        source = session.get(Source, source_id)
        if not source:
            return jsonify({"error": "Not found"}), 404
        for field in ["name", "source_type", "url", "topic", "config", "enabled", "disabled_reason"]:
            if field in data:
                setattr(source, field, data[field])
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@sources_bp.route("/api/sources/<int:source_id>", methods=["DELETE"])
@require_admin
def delete_source(source_id):
    session = get_session()
    try:
        source = session.get(Source, source_id)
        if source:
            session.delete(source)
            session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@sources_bp.route("/api/sources/<int:source_id>/test", methods=["POST"])
@require_admin
def test_source(source_id):
    session = get_session()
    try:
        source = session.get(Source, source_id)
        if not source:
            return jsonify({"error": "Not found"}), 404
        try:
            if source.source_type == "rss":
                from sources.rss import fetch_rss
                stories = fetch_rss(source.url)
            elif source.source_type == "hackernews":
                from sources.hackernews import fetch_hackernews
                stories = fetch_hackernews(max_items=5)
            elif source.source_type == "google_news_local":
                from sources.rss import fetch_rss
                from pipeline.aggregator import _build_google_news_local_url
                # Use a sample location for testing, or the first user's location
                test_location = request.args.get("location", "")
                if test_location:
                    from sources.weather import _geocode
                    geo = _geocode(test_location)
                    if geo:
                        url = _build_google_news_local_url(geo["name"], geo.get("admin1", ""))
                    else:
                        return jsonify({"ok": False, "error": f"Could not resolve location: {test_location}"})
                else:
                    # Try to find any user with a location set
                    user_with_loc = session.query(User).filter(User.location.isnot(None), User.location != "").first()
                    if user_with_loc:
                        from sources.weather import _geocode
                        geo = _geocode(user_with_loc.location)
                        if geo:
                            url = _build_google_news_local_url(geo["name"], geo.get("admin1", ""))
                        else:
                            return jsonify({"ok": False, "error": "Could not resolve user location"})
                    else:
                        return jsonify({"ok": False, "error": "No user has a location set. Set a location in Setup first."})
                stories = fetch_rss(url)
            elif source.source_type == "web_scrape":
                from sources.web_scrape import fetch_web_scrape
                stories = fetch_web_scrape(source.url, source.config or {})
            elif source.source_type == "guardian":
                from sources.guardian import fetch_guardian
                stories = fetch_guardian(source.url, max_items=5)
            else:
                return jsonify({"error": f"Unknown source type: {source.source_type}"}), 400

            filter_keywords = (source.config or {}).get("filter_keywords")
            if filter_keywords:
                stories = [s for s in stories if any(
                    kw.lower() in f"{s['title']} {s.get('summary', '')}".lower()
                    for kw in filter_keywords
                )]

            return jsonify({
                "ok": True,
                "count": len(stories),
                "sample": [{"title": s["title"], "url": s.get("url", "")} for s in stories[:5]],
            })
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)})
    finally:
        session.close()
