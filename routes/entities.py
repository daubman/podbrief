import json
from flask import Blueprint, jsonify, request
from models.db import get_session, Entity, EntityRelationship, Story, UserPreference
from routes.helpers import require_admin

entities_bp = Blueprint('entities', __name__)


@entities_bp.route("/api/entities", methods=["GET"])
def list_entities():
    """List entities with filtering, sorting, and pagination."""
    session = get_session()
    try:
        q = session.query(Entity)

        # Filter by type
        entity_type = request.args.get("type")
        if entity_type:
            q = q.filter(Entity.entity_type == entity_type)

        # Filter by minimum mentions
        min_mentions = request.args.get("min_mentions", type=int)
        if min_mentions:
            q = q.filter(Entity.mention_count >= min_mentions)

        # Filter by home_topic
        home_topic = request.args.get("home_topic")
        if home_topic:
            q = q.filter(Entity.home_topic == home_topic)

        # Search by name
        search = request.args.get("search", "").strip()
        if search:
            q = q.filter(Entity.canonical.like(f"%{search.lower()}%"))

        # Sort
        sort = request.args.get("sort", "mention_count")
        sort_dir = request.args.get("sort_dir", "desc")
        sort_cols = {
            "mention_count": Entity.mention_count,
            "first_seen": Entity.first_seen,
            "last_seen": Entity.last_seen,
            "canonical": Entity.canonical,
            "display_name": Entity.display_name,
        }
        col = sort_cols.get(sort, Entity.mention_count)
        if sort_dir == "asc":
            q = q.order_by(col.asc())
        else:
            q = q.order_by(col.desc())

        # Pagination
        limit = request.args.get("limit", 100, type=int)
        offset = request.args.get("offset", 0, type=int)
        total = q.count()
        entities = q.offset(offset).limit(limit).all()

        # Build parent display_name lookup for entities with parent_id
        parent_ids = {e.parent_id for e in entities if e.parent_id}
        parent_names = {}
        if parent_ids:
            parents = session.query(Entity).filter(Entity.id.in_(parent_ids)).all()
            parent_names = {p.id: p.display_name for p in parents}

        # Check which entities have children
        entity_ids = [e.id for e in entities]
        child_counts = {}
        if entity_ids:
            from sqlalchemy import func as db_func
            rows = session.query(Entity.parent_id, db_func.count(Entity.id)).filter(
                Entity.parent_id.in_(entity_ids)
            ).group_by(Entity.parent_id).all()
            child_counts = {pid: cnt for pid, cnt in rows}

        # Load per-user watched set
        user_id = request.args.get("user_id", type=int)
        watched_set = set()
        if user_id:
            watched_prefs = session.query(UserPreference).filter(
                UserPreference.user_id == user_id,
                UserPreference.dimension == "watched",
            ).all()
            watched_set = {wp.key for wp in watched_prefs}

        return jsonify({
            "total": total,
            "entities": [{
                "id": e.id,
                "canonical": e.canonical,
                "display_name": e.display_name,
                "entity_type": e.entity_type,
                "description": e.description,
                "first_seen": e.first_seen,
                "mention_count": e.mention_count,
                "last_seen": e.last_seen,
                "parent_id": e.parent_id,
                "home_topic": e.home_topic,
                "relationship_type": e.relationship_type,
                "watched": e.canonical in watched_set,
                "parent_display_name": parent_names.get(e.parent_id) if e.parent_id else None,
                "child_count": child_counts.get(e.id, 0),
            } for e in entities],
        })
    finally:
        session.close()


@entities_bp.route("/api/entities/<int:entity_id>", methods=["GET"])
def get_entity(entity_id):
    """Get a single entity with recent stories."""
    session = get_session()
    try:
        entity = session.get(Entity, entity_id)
        if not entity:
            return jsonify({"error": "Not found"}), 404

        # Find recent stories mentioning this entity
        stories = session.query(Story).filter(
            Story.entities.like(f'%"{entity.display_name}"%')
            | Story.entities.like(f'%"{entity.canonical}"%')
        ).order_by(Story.fetched_at.desc()).limit(20).all()

        # Get user preference score and watched status if user_id provided
        user_id = request.args.get("user_id", type=int)
        pref = None
        user_watched = False
        if user_id:
            p = session.query(UserPreference).filter(
                UserPreference.user_id == user_id,
                UserPreference.dimension == "entity",
                UserPreference.key == entity.canonical,
            ).first()
            if p:
                pref = {"score": round(p.score, 3), "count": p.count}
            wp = session.query(UserPreference).filter(
                UserPreference.user_id == user_id,
                UserPreference.dimension == "watched",
                UserPreference.key == entity.canonical,
            ).first()
            user_watched = wp is not None

        # Look up parent display name
        parent_display_name = None
        if entity.parent_id:
            parent = session.get(Entity, entity.parent_id)
            if parent:
                parent_display_name = parent.display_name

        # Get direct children
        children = session.query(Entity).filter(Entity.parent_id == entity_id).order_by(
            Entity.mention_count.desc()
        ).all()

        return jsonify({
            "id": entity.id,
            "canonical": entity.canonical,
            "display_name": entity.display_name,
            "entity_type": entity.entity_type,
            "description": entity.description,
            "first_seen": entity.first_seen,
            "mention_count": entity.mention_count,
            "last_seen": entity.last_seen,
            "parent_id": entity.parent_id,
            "home_topic": entity.home_topic,
            "relationship_type": entity.relationship_type,
            "watched": user_watched,
            "parent_display_name": parent_display_name,
            "preference": pref,
            "children": [{
                "id": c.id,
                "canonical": c.canonical,
                "display_name": c.display_name,
                "entity_type": c.entity_type,
                "mention_count": c.mention_count,
                "relationship_type": c.relationship_type,
            } for c in children],
            "stories": [{
                "id": s.id,
                "title": s.title,
                "url": s.url,
                "topic": s.topic,
                "summary": s.clean_summary or s.summary or "",
                "source": s.source.name if s.source else None,
                "episode_date": s.episode_date,
                "score": s.base_score,
            } for s in stories],
        })
    finally:
        session.close()


@entities_bp.route("/api/entities/<int:entity_id>", methods=["PUT"])
@require_admin
def update_entity(entity_id):
    """Edit display_name, entity_type, description, parent_id, home_topic, or relationship_type."""
    session = get_session()
    try:
        entity = session.get(Entity, entity_id)
        if not entity:
            return jsonify({"error": "Not found"}), 404

        data = request.json
        if "display_name" in data:
            entity.display_name = data["display_name"].strip()
        if "entity_type" in data:
            valid_types = {"person", "organization", "place", "event", "product", "concept", "other"}
            if data["entity_type"] in valid_types:
                entity.entity_type = data["entity_type"]
        if "description" in data:
            entity.description = data["description"].strip() if data["description"] else None
        if "parent_id" in data:
            new_parent_id = data["parent_id"]
            if new_parent_id is not None:
                # Cycle detection: walk up from proposed parent to ensure we don't reach entity_id
                if new_parent_id == entity_id:
                    return jsonify({"error": "An entity cannot be its own parent"}), 400
                visited = set()
                current_id = new_parent_id
                while current_id is not None:
                    if current_id == entity_id:
                        return jsonify({"error": "Setting this parent would create a cycle"}), 400
                    if current_id in visited:
                        break  # existing cycle in data, stop walking
                    visited.add(current_id)
                    ancestor = session.get(Entity, current_id)
                    current_id = ancestor.parent_id if ancestor else None
            entity.parent_id = new_parent_id
        if "home_topic" in data:
            entity.home_topic = data["home_topic"].strip() if data["home_topic"] else None
        if "relationship_type" in data:
            valid_rel_types = {"related", "product", "subsidiary", "executive", "division", "member", None, ""}
            val = data["relationship_type"]
            if val == "" or val is None:
                entity.relationship_type = None
            elif val in valid_rel_types:
                entity.relationship_type = val
        if "watched" in data:
            user_id = data.get("user_id")
            if user_id:
                existing = session.query(UserPreference).filter(
                    UserPreference.user_id == user_id,
                    UserPreference.dimension == "watched",
                    UserPreference.key == entity.canonical,
                ).first()
                if data["watched"] and not existing:
                    session.add(UserPreference(
                        user_id=user_id, dimension="watched",
                        key=entity.canonical, score=1.0, count=1,
                    ))
                elif not data["watched"] and existing:
                    session.delete(existing)
            else:
                entity.watched = bool(data["watched"])

        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@entities_bp.route("/api/entities", methods=["POST"])
@require_admin
def create_entity():
    """Create a new entity."""
    session = get_session()
    try:
        data = request.json
        canonical = (data.get("canonical") or "").strip().lower()
        if not canonical:
            return jsonify({"error": "canonical is required"}), 400

        existing = session.query(Entity).filter_by(canonical=canonical).first()
        if existing:
            return jsonify({"error": f"Entity '{canonical}' already exists", "id": existing.id}), 409

        entity = Entity(
            canonical=canonical,
            display_name=(data.get("display_name") or canonical).strip(),
            entity_type=data.get("entity_type", "other"),
            description=data.get("description"),
        )
        session.add(entity)
        session.commit()
        return jsonify({"ok": True, "id": entity.id})
    finally:
        session.close()


@entities_bp.route("/api/entities/<int:entity_id>/children", methods=["GET"])
def get_entity_children(entity_id):
    """Return direct children of an entity."""
    session = get_session()
    try:
        entity = session.get(Entity, entity_id)
        if not entity:
            return jsonify({"error": "Not found"}), 404

        children = session.query(Entity).filter(Entity.parent_id == entity_id).order_by(
            Entity.mention_count.desc()
        ).all()

        return jsonify([{
            "id": c.id,
            "canonical": c.canonical,
            "display_name": c.display_name,
            "entity_type": c.entity_type,
            "mention_count": c.mention_count,
            "home_topic": c.home_topic,
            "relationship_type": c.relationship_type,
        } for c in children])
    finally:
        session.close()


@entities_bp.route("/api/entities/<int:entity_id>/tree", methods=["GET"])
def get_entity_tree(entity_id):
    """Return the entity with its full subtree (max depth 3)."""
    session = get_session()
    try:
        entity = session.get(Entity, entity_id)
        if not entity:
            return jsonify({"error": "Not found"}), 404

        def build_node(ent, depth):
            node = {
                "id": ent.id,
                "canonical": ent.canonical,
                "display_name": ent.display_name,
                "entity_type": ent.entity_type,
                "mention_count": ent.mention_count,
                "home_topic": ent.home_topic,
                "relationship_type": ent.relationship_type,
            }
            if depth < 3:
                children = session.query(Entity).filter(Entity.parent_id == ent.id).order_by(
                    Entity.mention_count.desc()
                ).all()
                node["children"] = [build_node(c, depth + 1) for c in children]
            else:
                node["children"] = []
            return node

        return jsonify(build_node(entity, 0))
    finally:
        session.close()


@entities_bp.route("/api/entities/<int:entity_id>/relationships", methods=["GET"])
def get_entity_relationships(entity_id):
    """List all relationships for an entity (both as source and target)."""
    session = get_session()
    try:
        entity = session.get(Entity, entity_id)
        if not entity:
            return jsonify({"error": "Not found"}), 404

        rels = session.query(EntityRelationship).filter(
            (EntityRelationship.source_entity_id == entity_id)
            | (EntityRelationship.target_entity_id == entity_id)
        ).all()

        # Look up related entity display names
        related_ids = set()
        for r in rels:
            related_ids.add(r.source_entity_id)
            related_ids.add(r.target_entity_id)
        related_ids.discard(entity_id)
        name_lookup = {}
        if related_ids:
            related_entities = session.query(Entity).filter(Entity.id.in_(related_ids)).all()
            name_lookup = {e.id: {"display_name": e.display_name, "entity_type": e.entity_type} for e in related_entities}

        result = []
        for r in rels:
            other_id = r.target_entity_id if r.source_entity_id == entity_id else r.source_entity_id
            direction = "outgoing" if r.source_entity_id == entity_id else "incoming"
            other = name_lookup.get(other_id, {})
            result.append({
                "id": r.id,
                "relationship_type": r.relationship_type,
                "strength": r.strength,
                "source": r.source,
                "direction": direction,
                "other_entity_id": other_id,
                "other_display_name": other.get("display_name", "Unknown"),
                "other_entity_type": other.get("entity_type"),
            })

        return jsonify(result)
    finally:
        session.close()


@entities_bp.route("/api/entities/<int:entity_id>/relationships", methods=["POST"])
@require_admin
def add_entity_relationship(entity_id):
    """Add a relationship between this entity and another."""
    session = get_session()
    try:
        entity = session.get(Entity, entity_id)
        if not entity:
            return jsonify({"error": "Not found"}), 404

        data = request.json
        target_id = data.get("target_entity_id")
        rel_type = data.get("relationship_type", "related")
        strength = data.get("strength", 1.0)

        if not target_id:
            return jsonify({"error": "target_entity_id is required"}), 400
        if target_id == entity_id:
            return jsonify({"error": "Cannot create relationship to self"}), 400

        target = session.get(Entity, target_id)
        if not target:
            return jsonify({"error": "Target entity not found"}), 404

        valid_types = {"related", "product", "subsidiary", "executive", "division", "member",
                       "competitor", "partner", "acquired", "founded"}
        if rel_type not in valid_types:
            return jsonify({"error": f"Invalid relationship type: {rel_type}"}), 400

        # Check if relationship already exists in either direction
        existing = session.query(EntityRelationship).filter(
            ((EntityRelationship.source_entity_id == entity_id) & (EntityRelationship.target_entity_id == target_id))
            | ((EntityRelationship.source_entity_id == target_id) & (EntityRelationship.target_entity_id == entity_id))
        ).first()
        if existing:
            return jsonify({"error": "Relationship already exists", "id": existing.id}), 409

        rel = EntityRelationship(
            source_entity_id=entity_id,
            target_entity_id=target_id,
            relationship_type=rel_type,
            strength=strength,
            source="manual",
        )
        session.add(rel)
        session.commit()
        return jsonify({"ok": True, "id": rel.id})
    finally:
        session.close()


@entities_bp.route("/api/entity-relationships/<int:rel_id>", methods=["DELETE"])
@require_admin
def delete_entity_relationship(rel_id):
    """Remove a relationship."""
    session = get_session()
    try:
        rel = session.get(EntityRelationship, rel_id)
        if not rel:
            return jsonify({"error": "Not found"}), 404

        session.delete(rel)
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@entities_bp.route("/api/entities/trends", methods=["GET"])
def entity_trends():
    """Entities with biggest mention count increase in last 7 days vs prior 7 days."""
    from datetime import datetime, timedelta
    session = get_session()
    try:
        today = datetime.now()
        recent_end = today.strftime("%Y-%m-%d")
        recent_start = (today - timedelta(days=7)).strftime("%Y-%m-%d")
        prior_start = (today - timedelta(days=14)).strftime("%Y-%m-%d")

        # Get stories from last 7 days and prior 7 days
        recent_stories = session.query(Story).filter(
            Story.episode_date >= recent_start,
            Story.episode_date <= recent_end,
            Story.entities.isnot(None),
        ).all()

        prior_stories = session.query(Story).filter(
            Story.episode_date >= prior_start,
            Story.episode_date < recent_start,
            Story.entities.isnot(None),
        ).all()

        from pipeline.entities import resolve_entity

        def count_entities(stories):
            counts = {}
            for s in stories:
                try:
                    ents = json.loads(s.entities) if isinstance(s.entities, str) else s.entities
                    for e in (ents or []):
                        key = resolve_entity(e)
                        counts[key] = counts.get(key, 0) + 1
                except Exception:
                    pass
            return counts

        recent_counts = count_entities(recent_stories)
        prior_counts = count_entities(prior_stories)

        # Calculate trends
        trends = []
        all_keys = set(recent_counts.keys()) | set(prior_counts.keys())
        for key in all_keys:
            recent = recent_counts.get(key, 0)
            prior = prior_counts.get(key, 0)
            change = recent - prior
            if recent >= 2:  # Only include entities with at least 2 recent mentions
                # Look up display name from Entity table
                entity = session.query(Entity).filter_by(canonical=key).first()
                display = entity.display_name if entity else key
                etype = entity.entity_type if entity else None
                trends.append({
                    "canonical": key,
                    "display_name": display,
                    "entity_type": etype,
                    "recent_count": recent,
                    "prior_count": prior,
                    "change": change,
                    "entity_id": entity.id if entity else None,
                })

        # Sort by change (biggest increase first)
        trends.sort(key=lambda t: t["change"], reverse=True)
        return jsonify(trends[:30])
    finally:
        session.close()


@entities_bp.route("/api/entities/backfill-concepts", methods=["POST"])
@require_admin
def backfill_concepts():
    """Extract subject concepts from recent stories (runs in background)."""
    import threading
    days = request.json.get("days", 7) if request.json else 7

    def _run():
        from pipeline.entities import backfill_subject_concepts
        backfill_subject_concepts(days=days)

    threading.Thread(target=_run, daemon=True).start()
    return jsonify({"ok": True, "message": f"Concept backfill started for last {days} days"})


@entities_bp.route("/api/entities/blocked", methods=["GET"])
def list_blocked_entities():
    from pipeline.entities import _load_bootstrap
    bootstrap = _load_bootstrap()
    blocked = [b for b in bootstrap.get("blocked_entities", []) if not b.startswith("_comment")]
    blocked.sort()
    return jsonify(blocked)


@entities_bp.route("/api/entities/blocked", methods=["POST"])
@require_admin
def add_blocked_entity():
    data = request.json
    name = data.get("name", "").strip().lower()
    if not name:
        return jsonify({"error": "name required"}), 400
    import os
    bootstrap_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sources", "entity_bootstrap.json")
    with open(bootstrap_path) as f:
        bootstrap = json.load(f)
    blocked = bootstrap.get("blocked_entities", [])
    if name not in blocked:
        blocked.append(name)
        bootstrap["blocked_entities"] = blocked
        with open(bootstrap_path, "w") as f:
            json.dump(bootstrap, f, indent=2, ensure_ascii=False)
        f.close()
        # Clear caches
        from pipeline import entities as _ent_mod
        _ent_mod._blocked_entities_cache = None
        _ent_mod._bootstrap_data = None
    # Also delete the entity from DB if it exists
    session = get_session()
    try:
        from pipeline.entities import resolve_entity
        canonical = resolve_entity(name)
        ent = session.query(Entity).filter_by(canonical=canonical).first()
        if ent:
            session.delete(ent)
            session.commit()
    finally:
        session.close()
    return jsonify({"ok": True})


@entities_bp.route("/api/entities/blocked", methods=["DELETE"])
@require_admin
def remove_blocked_entity():
    data = request.json
    name = data.get("name", "").strip().lower()
    if not name:
        return jsonify({"error": "name required"}), 400
    import os
    bootstrap_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sources", "entity_bootstrap.json")
    with open(bootstrap_path) as f:
        bootstrap = json.load(f)
    blocked = bootstrap.get("blocked_entities", [])
    if name in blocked:
        blocked.remove(name)
        bootstrap["blocked_entities"] = blocked
        with open(bootstrap_path, "w") as f:
            json.dump(bootstrap, f, indent=2, ensure_ascii=False)
        from pipeline import entities as _ent_mod
        _ent_mod._blocked_entities_cache = None
        _ent_mod._bootstrap_data = None
    return jsonify({"ok": True})
