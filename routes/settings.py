import json
from datetime import datetime, timezone
from flask import Blueprint, jsonify, request
from models.db import get_session, User, Source, TopicWeight
from routes.helpers import require_admin

settings_bp = Blueprint('settings', __name__)


@settings_bp.route("/api/entity-aliases", methods=["GET"])
def list_entity_aliases():
    from models.db import EntityAlias
    status_filter = request.args.get("status")
    session = get_session()
    try:
        q = session.query(EntityAlias)
        if status_filter:
            q = q.filter(EntityAlias.status == status_filter)
        aliases = q.order_by(EntityAlias.canonical, EntityAlias.variant).all()
        return jsonify([{
            "id": a.id, "variant": a.variant, "canonical": a.canonical,
            "source": a.source, "status": a.status or "active",
            "case_sensitive": bool(a.case_sensitive),
            "created_at": a.created_at.isoformat() if a.created_at else None,
        } for a in aliases])
    finally:
        session.close()


@settings_bp.route("/api/entity-aliases", methods=["POST"])
@require_admin
def add_entity_alias():
    from models.db import EntityAlias
    from pipeline.entities import reload_aliases
    data = request.json
    case_sensitive = data.get("case_sensitive", False)
    variant = data.get("variant", "").strip()
    if not case_sensitive:
        variant = variant.lower()
    canonical = data.get("canonical", "").lower().strip()
    if not variant or not canonical:
        return jsonify({"error": "variant and canonical required"}), 400
    session = get_session()
    try:
        existing = session.query(EntityAlias).filter_by(variant=variant).first()
        if existing:
            existing.canonical = canonical
            existing.source = "manual"
            existing.status = "active"
            existing.case_sensitive = case_sensitive
        else:
            session.add(EntityAlias(variant=variant, canonical=canonical, source="manual", case_sensitive=case_sensitive))
        session.commit()
        reload_aliases()
        return jsonify({"ok": True})
    finally:
        session.close()


@settings_bp.route("/api/entity-aliases/<int:alias_id>/approve", methods=["POST"])
@require_admin
def approve_entity_alias(alias_id):
    from models.db import EntityAlias
    from pipeline.entities import reload_aliases
    session = get_session()
    try:
        alias = session.get(EntityAlias, alias_id)
        if not alias:
            return jsonify({"error": "Not found"}), 404
        alias.status = "active"
        session.commit()
        reload_aliases()
        return jsonify({"ok": True})
    finally:
        session.close()


@settings_bp.route("/api/entity-aliases/<int:alias_id>", methods=["PUT"])
@require_admin
def update_entity_alias(alias_id):
    from models.db import EntityAlias
    from pipeline.entities import _db_aliases
    data = request.json
    session = get_session()
    try:
        alias = session.get(EntityAlias, alias_id)
        if not alias:
            return jsonify({"error": "Not found"}), 404
        old_variant = alias.variant
        if "variant" in data:
            alias.variant = data["variant"].lower().strip()
        if "canonical" in data:
            alias.canonical = data["canonical"].lower().strip()
        alias.source = "manual"
        session.commit()
        _db_aliases.pop(old_variant, None)
        _db_aliases[alias.variant] = alias.canonical
        from pipeline.entities import _clear_resolution_cache
        _clear_resolution_cache()
        return jsonify({"ok": True})
    finally:
        session.close()


@settings_bp.route("/api/entity-aliases/<int:alias_id>", methods=["DELETE"])
@require_admin
def delete_entity_alias(alias_id):
    from models.db import EntityAlias
    from pipeline.entities import _db_aliases
    session = get_session()
    try:
        alias = session.get(EntityAlias, alias_id)
        if not alias:
            return jsonify({"error": "Not found"}), 404
        variant = alias.variant
        # Soft-delete to "rejected": _save_alias skips variants with any existing
        # row, so a rejected suggestion can't be resubmitted. ?hard=1 removes the
        # row entirely for genuinely bogus entries.
        if request.args.get("hard") == "1":
            session.delete(alias)
        else:
            alias.status = "rejected"
        session.commit()
        _db_aliases.pop(variant, None)
        from pipeline.entities import _clear_resolution_cache
        _clear_resolution_cache()
        return jsonify({"ok": True})
    finally:
        session.close()


@settings_bp.route("/api/settings/export", methods=["GET"])
def export_settings():
    session = get_session()
    try:
        users = session.query(User).all()
        sources = session.query(Source).all()

        data = {
            "version": 1,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "users": [{
                "name": u.name,
                "show_name": u.show_name,
                "topics": [{
                    "topic": tw.topic,
                    "weight": tw.weight,
                    "max_deep_dive_minutes": tw.max_deep_dive_minutes,
                } for tw in u.topic_weights],
            } for u in users],
            "sources": [{
                "name": s.name,
                "source_type": s.source_type,
                "url": s.url,
                "topic": s.topic,
                "config": {k: v for k, v in (s.config or {}).items() if not k.startswith("auth_")},
                "enabled": s.enabled,
            } for s in sources],
        }
        return jsonify(data)
    finally:
        session.close()


@settings_bp.route("/api/settings/import", methods=["POST"])
@require_admin
def import_settings():
    session = get_session()
    try:
        data = request.json
        if data.get("version") != 1:
            return jsonify({"error": "Unsupported settings version"}), 400

        if "sources" in data:
            session.query(Source).delete()
            for src in data["sources"]:
                session.add(Source(
                    name=src["name"],
                    source_type=src["source_type"],
                    url=src.get("url"),
                    topic=src["topic"],
                    config=src.get("config", {}),
                    enabled=src.get("enabled", True),
                ))

        if "users" in data:
            for user_data in data["users"]:
                user = session.query(User).filter(User.name == user_data["name"]).first()
                if user:
                    user.show_name = user_data.get("show_name", user.show_name)
                    session.query(TopicWeight).filter(TopicWeight.user_id == user.id).delete()
                    for t in user_data.get("topics", []):
                        session.add(TopicWeight(
                            user_id=user.id,
                            topic=t["topic"],
                            weight=t.get("weight", 1.0),
                            max_deep_dive_minutes=t.get("max_deep_dive_minutes", 5),
                        ))

        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@settings_bp.route("/api/geocode", methods=["GET"])
def api_geocode():
    location = request.args.get("location", "")
    if not location:
        return jsonify({"error": "No location provided"}), 400
    from sources.weather import _geocode
    result = _geocode(location)
    if not result:
        return jsonify({"error": f"Could not resolve: {location}"}), 404
    return jsonify(result)


@settings_bp.route("/api/reverse-geocode", methods=["GET"])
def api_reverse_geocode():
    """Reverse-geocode lat/lon to a city and state name."""
    lat = request.args.get("lat", "")
    lon = request.args.get("lon", "")
    if not lat or not lon:
        return jsonify({"error": "lat and lon required"}), 400
    try:
        import httpx
        resp = httpx.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"lat": lat, "lon": lon, "format": "json", "zoom": 18, "addressdetails": 1},
            headers={"User-Agent": "PodBrief/1.0 (personal podcast generator)"},
            timeout=10,
        )
        if resp.status_code != 200:
            return jsonify({"error": "Reverse geocode failed"}), 502
        data = resp.json()
        address = data.get("address", {})
        city = (address.get("city") or address.get("town") or address.get("village")
                or address.get("municipality") or address.get("hamlet") or "")
        state = address.get("state", "")
        postcode = address.get("postcode", "")
        # For unincorporated areas, use zip code lookup for a better place name
        if not city and postcode and address.get("country_code") == "us":
            try:
                zip_resp = httpx.get(f"https://api.zippopotam.us/us/{postcode}", timeout=5)
                if zip_resp.status_code == 200:
                    places = zip_resp.json().get("places", [])
                    if places:
                        city = places[0].get("place name", "")
                        state = state or places[0].get("state", "")
            except Exception:
                pass
        # If still no city, find nearest named settlement via Nominatim search
        if not city and address.get("county"):
            try:
                county = address["county"].replace(" County", "")
                search_resp = httpx.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={"q": f"city near {county} {state}", "format": "json", "limit": 1,
                            "featuretype": "city"},
                    headers={"User-Agent": "PodBrief/1.0 (personal podcast generator)"},
                    timeout=5,
                )
                if search_resp.status_code == 200:
                    results = search_resp.json()
                    if results and isinstance(results, list) and len(results) > 0:
                        city = results[0].get("name", county)
            except Exception:
                pass
        if not city:
            city = address.get("county", "").replace(" County", "")
        return jsonify({"city": city, "state": state, "display": f"{city}, {state}" if city and state else city or state})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/api/voices", methods=["GET"])
def list_voices():
    from pipeline.tts import VOICE_OPTIONS
    return jsonify(VOICE_OPTIONS)


# ---- subscriber site credentials -------------------------------------------
#
# Keyed on DOMAIN and consumed by the shared fetch path, so a story is still
# fetched ONCE for everybody rather than once per listener. See sources/site_auth.

@settings_bp.route("/api/site-credentials", methods=["GET"])
@require_admin
def list_site_credentials():
    from sources.site_auth import status_summary
    return jsonify(status_summary())


@settings_bp.route("/api/site-credentials", methods=["POST"])
@require_admin
def add_site_credential():
    """Register or replace a subscriber session for one domain.

    The cookie is write-only: it is never returned by any endpoint, and the
    listing reports presence and age instead.
    """
    from models.db import DomainCredential, get_session
    data = request.get_json(force=True, silent=True) or {}
    # A double-encoded body arrives as a JSON *string*, not an object, and
    # data.get() then raises AttributeError -> 500. That is exactly how user 2's
    # cookie was lost: the UI double-stringified, the route 500'd, and the panel
    # reported success. Recover the object if we can, and refuse cleanly if not.
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            data = {}
    if not isinstance(data, dict):
        return jsonify({"error": "body must be a JSON object"}), 400
    domain = (data.get("domain") or "").strip().lower().lstrip(".")
    cookies = (data.get("cookies") or "").strip()
    if not domain or not cookies:
        return jsonify({"error": "domain and cookies are required"}), 400
    if "/" in domain or " " in domain:
        return jsonify({"error": "domain should be a bare host, e.g. nytimes.com"}), 400

    session = get_session()
    try:
        row = session.query(DomainCredential).filter(
            DomainCredential.domain == domain).first()
        if row is None:
            row = DomainCredential(domain=domain)
            session.add(row)
        row.cookies = cookies
        row.label = (data.get("label") or "").strip() or None
        row.added_by_user_id = data.get("user_id")
        row.enabled = True
        row.status = "untested"
        row.consecutive_failures = 0
        if data.get("daily_cap"):
            row.daily_cap = max(1, min(int(data["daily_cap"]), 500))
        session.commit()
        return jsonify({"ok": True, "domain": domain})
    finally:
        session.close()


@settings_bp.route("/api/site-credentials/<int:cred_id>", methods=["DELETE"])
@require_admin
def delete_site_credential(cred_id):
    from models.db import DomainCredential, get_session
    session = get_session()
    try:
        row = session.get(DomainCredential, cred_id)
        if row:
            session.delete(row)     # deleted outright, not just disabled
            session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@settings_bp.route("/api/site-credentials/<int:cred_id>/test", methods=["POST"])
@require_admin
def test_site_credential(cred_id):
    """Fetch one real article and report whether the session got past the wall.

    Uses a story we already have for that domain, so the test costs one request
    the pipeline would have made anyway.
    """
    from models.db import DomainCredential, Story, get_session
    from sources.site_auth import host_of
    from sources.web_search import fetch_article_text
    session = get_session()
    try:
        row = session.get(DomainCredential, cred_id)
        if not row:
            return jsonify({"error": "not found"}), 404
        candidates = session.query(Story).filter(
            Story.url.contains(row.domain)).order_by(Story.id.desc()).limit(25).all()
        story = next((s for s in candidates if host_of(s.url).endswith(row.domain)), None)
        if not story:
            return jsonify({"ok": False,
                            "error": f"no stored story from {row.domain} to test with"})
        text = fetch_article_text(story.url, max_chars=9000) or ""
        session.refresh(row)
        return jsonify({
            "ok": len(text) >= 1000,
            "chars": len(text),
            "status": row.status,
            "tested_url": story.url,
            "title": story.title,
            "note": ("Session works - the article came back in full."
                     if len(text) >= 1000 else
                     "Still short. The cookie may be expired, or this article "
                     "is not covered by the subscription."),
        })
    finally:
        session.close()
