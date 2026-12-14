"""Read-only MCP server so another assistant can review PodBrief independently.

Every judgement in this project comes from one of two places: Gemma, which is
the model production itself runs, or Claude, which wrote the prompts being
graded. Both are self-agreement risks - the same defect class as grading a
candidate against `output_text`, which made relevance score +0.0pp run after
run. A second assistant with read access to the funnel is an independent check.

Deliberately narrow, and deliberately READ ONLY:

  - No writes. Nothing here can rate a story, change a source, enable a prompt
    or start a run. A reviewer that can edit the thing it reviews is not one.
  - No listener PII. Users are exposed by display name only, because the tools
    answer "why was there no us_news" and that needs a name, not an account.
  - Fails CLOSED. With MCP_BEARER_TOKEN unset every request is refused, so
    forgetting to configure the token cannot silently publish the database.

Transport is Streamable HTTP (JSON-RPC 2.0 over POST), which is what ChatGPT's
custom connectors speak. It mounts inside the existing Flask app so it rides the
Cloudflare tunnel that already fronts podbrief.ajd.us rather than opening a
second inbound listener - the handoff document's preferred shape.

`search` and `fetch` are present under those exact names because ChatGPT
connectors require them; the domain tools are the ones worth using.
"""
import hmac
import json
import os

from flask import Blueprint, Response, jsonify, request

mcp_bp = Blueprint("mcp", __name__)

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "podbrief", "version": "1.0.0"}

# Two different questions, and reporting only one of them is misleading.
# MarketWatch yields 1122-1305 chars per story - real narratable text - but sits
# under the teaser floor, so a single 1500-char threshold reported it as "0% body
# rate" across 87 stories and read as a fetch regression. It is not one.
_USABLE_BODY_CHARS = 400    # the floor article_cache will store at all
_TEASER_CHARS = 1500        # below this get_article tries once to do better


def _authorised():
    """Bearer check. Absent token means refuse everything, not allow everything."""
    expected = (os.getenv("MCP_BEARER_TOKEN") or "").strip()
    if not expected:
        return False
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[7:].strip(), expected)


# ---- tools -------------------------------------------------------------

def _t(name, description, properties, required=()):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(required),
        },
    }


TOOLS = [
    _t("get_funnel",
       "Where a day's stories went, per listener and per pipeline stage, with "
       "the topics each stage drained to zero. Answers 'why was there no "
       "us_news today'. Stages: llm_freshness, llm_relevance, budget, "
       "entity_repeat, scorer_duplicate, no_narratable_source and the stage-1 "
       "junk predicates.",
       {"date": {"type": "string", "description": "YYYY-MM-DD"}},
       ["date"]),
    _t("get_episode",
       "What an episode actually narrated: chapters in order, and per story the "
       "segment word count next to the stored article body and summary sizes. A "
       "short segment is only a defect when the source was there and went "
       "unused, so those numbers belong together.",
       {"episode_id": {"type": "integer"}}),
    _t("list_episodes",
       "Recent episodes with listener, duration and story count.",
       {"limit": {"type": "integer", "description": "default 10"}}),
    _t("get_story",
       "One story in full: title, source, topic, scores, entities, the stored "
       "article body length, its narration, and each listener's exclusion "
       "reason with the per-run history.",
       {"story_id": {"type": "integer"}}, ["story_id"]),
    _t("search_stories",
       "Find stories by title substring, optionally filtered by topic or date.",
       {"query": {"type": "string"},
        "topic": {"type": "string"},
        "date": {"type": "string", "description": "YYYY-MM-DD"},
        "limit": {"type": "integer", "description": "default 25, max 100"}},
       ["query"]),
    _t("get_source_health",
       "Per source: how many recent stories carried a usable article body. A "
       "source that yields items every run but no readable text produces "
       "headline-only segments, which is what a listener notices.",
       {"days": {"type": "integer", "description": "default 7"}}),
    _t("get_review_queue",
       "Freshness calls an independent screen flagged as probably wrong, with "
       "the story, the prior coverage it was judged against, and what each side "
       "said. These are CANDIDATES for review, not verified errors.",
       {"limit": {"type": "integer", "description": "default 25, max 100"}}),
    _t("search",
       "ChatGPT connector search. Same as search_stories, returning id/title/url.",
       {"query": {"type": "string"}}, ["query"]),
    _t("fetch",
       "ChatGPT connector fetch. Full record for one story id.",
       {"id": {"type": "string"}}, ["id"]),
]


def _funnel(date):
    import collections

    from models.db import Story, User, UserStoryScore, get_session
    s = get_session()
    try:
        users = {u.id: u.name for u in s.query(User).all()}
        rows = (s.query(UserStoryScore.user_id, UserStoryScore.exclusion_reason,
                        Story.topic)
                 .join(Story, UserStoryScore.story_id == Story.id)
                 .filter(Story.episode_date == date).all())
        out = {"date": date,
               "fetched": s.query(Story).filter(Story.episode_date == date).count(),
               "listeners": []}
        by_user = collections.defaultdict(list)
        for uid, reason, topic in rows:
            by_user[uid].append((reason, topic))
        for uid, items in sorted(by_user.items()):
            stages = collections.Counter(r or "INCLUDED" for r, _ in items)
            shipped = collections.Counter(t for r, t in items if not r)
            entered = collections.Counter(t for _, t in items)
            out["listeners"].append({
                "listener": users.get(uid, str(uid)),
                "judged": len(items),
                "stages": [
                    {"stage": st, "count": n,
                     "pct": round(100 * n / max(len(items), 1), 1),
                     "top_topics": [f"{t}:{c}" for t, c in collections.Counter(
                         tp for r, tp in items
                         if (r or "INCLUDED") == st).most_common(5)]}
                    for st, n in stages.most_common()],
                "topics_drained_to_zero": [
                    {"topic": t, "candidates": n,
                     "dropped_by": [f"{k}:{v}" for k, v in collections.Counter(
                         r for r, tp in items if tp == t and r).most_common(3)]}
                    for t, n in sorted(entered.items(), key=lambda x: -x[1])
                    if n >= 3 and shipped.get(t, 0) == 0],
            })
        return out
    finally:
        s.close()


def _episode(episode_id=None):
    from models.db import (Episode, Source, Story, StorySegment, User,
                           decompress_text, get_session)
    s = get_session()
    try:
        e = (s.get(Episode, episode_id) if episode_id
             else s.query(Episode).order_by(Episode.id.desc()).first())
        if not e:
            return {"error": "no such episode"}
        u = s.get(User, e.user_id)
        ids = e.used_story_ids
        if isinstance(ids, str):
            ids = json.loads(ids or "[]")
        ids = list(ids or [])
        ch = e.chapters
        if isinstance(ch, str):
            ch = json.loads(ch)
        segs = {x.story_id: x for x in s.query(StorySegment)
                .filter(StorySegment.story_id.in_(ids)).all()} if ids else {}
        stories = {x.id: x for x in s.query(Story)
                   .filter(Story.id.in_(ids)).all()} if ids else {}
        items = []
        for sid in ids:
            st = stories.get(sid)
            if not st:
                continue
            seg = segs.get(sid)
            src = s.get(Source, st.source_id) if st.source_id else None
            body = len(decompress_text(st.article_text) or "")
            items.append({
                "story_id": sid, "title": st.title, "topic": st.topic,
                "source": src.name if src else None,
                "base_score": st.base_score,
                "segment_words": seg.word_count if seg else 0,
                "article_body_chars": body,
                "summary_chars": len(st.summary or ""),
                "source_was_available": body >= _USABLE_BODY_CHARS,
            })
        return {
            "episode_id": e.id, "date": e.date, "sequence": e.sequence,
            "listener": u.name if u else e.user_id,
            "minutes": round((e.duration_seconds or 0) / 60, 1),
            "narrated": len(items),
            "chapters": [c.get("topic") for c in (ch or [])],
            "stories": items,
        }
    finally:
        s.close()


def _list_episodes(limit=10):
    from models.db import Episode, User, get_session
    s = get_session()
    try:
        out = []
        for e in s.query(Episode).order_by(Episode.id.desc()).limit(
                max(1, min(int(limit or 10), 50))).all():
            u = s.get(User, e.user_id)
            ids = e.used_story_ids
            if isinstance(ids, str):
                try:
                    ids = json.loads(ids or "[]")
                except Exception:
                    ids = []
            out.append({"episode_id": e.id, "date": e.date,
                        "sequence": e.sequence,
                        "listener": u.name if u else e.user_id,
                        "minutes": round((e.duration_seconds or 0) / 60, 1),
                        "narrated": len(ids or [])})
        return {"episodes": out}
    finally:
        s.close()


def _story(story_id):
    from models.db import (Source, Story, StorySegment, User, UserStoryScore,
                           decompress_text, get_session)
    s = get_session()
    try:
        st = s.get(Story, story_id)
        if not st:
            return {"error": "no such story"}
        src = s.get(Source, st.source_id) if st.source_id else None
        seg = s.query(StorySegment).filter(
            StorySegment.story_id == st.id).first()
        body = decompress_text(st.article_text) or ""
        verdicts = []
        for r in s.query(UserStoryScore).filter(
                UserStoryScore.story_id == st.id).all():
            u = s.get(User, r.user_id)
            verdicts.append({
                "listener": u.name if u else r.user_id,
                "relevance_score": r.relevance_score,
                "exclusion_reason": r.exclusion_reason or "INCLUDED",
                "per_run": r.exclusion_history or {},
            })
        ents = st.entities
        if isinstance(ents, str):
            try:
                ents = json.loads(ents)
            except Exception:
                ents = []
        return {
            "story_id": st.id, "title": st.title, "url": st.url,
            "topic": st.topic, "source": src.name if src else None,
            "episode_date": st.episode_date, "base_score": st.base_score,
            "entities": ents or [], "summary": (st.summary or "")[:1200],
            "article_body_chars": len(body),
            "article_attempts": st.article_attempts,
            "duplicate_of": st.duplicate_of, "related_to": st.related_to,
            "narration": seg.text if seg else None,
            "narration_words": seg.word_count if seg else 0,
            "listener_verdicts": verdicts,
        }
    finally:
        s.close()


def _search(query, topic=None, date=None, limit=25):
    from models.db import Source, Story, get_session
    s = get_session()
    try:
        q = s.query(Story, Source.name).join(
            Source, Story.source_id == Source.id, isouter=True)
        if query:
            q = q.filter(Story.title.ilike(f"%{query}%"))
        if topic:
            q = q.filter(Story.topic == topic)
        if date:
            q = q.filter(Story.episode_date == date)
        rows = q.order_by(Story.id.desc()).limit(
            max(1, min(int(limit or 25), 100))).all()
        return {"results": [{
            "story_id": st.id, "title": st.title, "url": st.url,
            "topic": st.topic, "source": src, "episode_date": st.episode_date,
            "base_score": st.base_score} for st, src in rows]}
    finally:
        s.close()


def _source_health(days=7):
    import collections
    from datetime import datetime, timedelta

    from models.db import Source, Story, decompress_text, get_session
    s = get_session()
    try:
        cutoff = (datetime.utcnow() - timedelta(days=max(1, int(days or 7)))
                  ).strftime("%Y-%m-%d")
        rows = s.query(Story, Source.name).join(
            Source, Story.source_id == Source.id, isouter=True).filter(
            Story.episode_date >= cutoff).all()
        tot, usable, full, tried = (collections.Counter(), collections.Counter(),
                                    collections.Counter(), collections.Counter())
        for st, src in rows:
            name = src or "?"
            tot[name] += 1
            n = len(decompress_text(st.article_text) or "")
            attempted = (st.article_attempts or 0) > 0 or n > 0
            if attempted:
                tried[name] += 1
            if n >= _USABLE_BODY_CHARS:
                usable[name] += 1
            if n >= _TEASER_CHARS:
                full[name] += 1
        out = []
        for name, n in tot.items():
            if n < 5:
                continue
            out.append({
                "source": name, "stories": n,
                # A story filtered out before narration is never fetched, so
                # measuring body rate over ALL stories punishes a healthy source
                # whose items lose early. NPR World read as 0% of 37 that way,
                # and re-fetching those URLs returns 4748 and 5271 chars.
                "attempted": tried[name],
                "usable_body": usable[name],
                "usable_rate_of_attempted": (
                    round(100 * usable[name] / tried[name], 1)
                    if tried[name] else None),
                "full_body": full[name],
                "usable_rate_of_all": round(100 * usable[name] / n, 1),
            })
        # Rank by the honest signal: sources we actually TRIED and got nothing
        # from. Everything else is a selection effect, not a fetch problem.
        out.sort(key=lambda x: (x["usable_rate_of_attempted"]
                                if x["usable_rate_of_attempted"] is not None
                                else 999, -x["attempted"]))
        return {"since": cutoff, "sources": out,
                "note": ("usable_body is >=400 chars, the floor the pipeline "
                         "stores and narrates from; full_body is >=1500, above "
                         "which get_article stops trying to better it. Rank on "
                         "usable_rate_of_attempted: a source with attempted=0 "
                         "was never fetched because its stories lost earlier, "
                         "which is a selection effect and not a fetch problem.")}
    finally:
        s.close()


def _review_queue(limit=25):
    """The overnight screen's flagged freshness calls, newest first."""
    path = "/app/data/screen_freshness.jsonl"
    if not os.path.exists(path):
        return {"queue": [], "note": "no screening output on this host"}
    out = []
    with open(path) as f:
        for line in f:
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("verdict") == "suspect":
                out.append(r)
    out = out[-max(1, min(int(limit or 25), 100)):]
    return {"queue": out, "flagged_total": len(out),
            "note": "candidates from an automated screen, NOT verified errors"}


def _call(name, args):
    args = args or {}
    if name == "get_funnel":
        return _funnel(args.get("date"))
    if name == "get_episode":
        return _episode(args.get("episode_id"))
    if name == "list_episodes":
        return _list_episodes(args.get("limit", 10))
    if name == "get_story":
        return _story(int(args["story_id"]))
    if name == "search_stories":
        return _search(args.get("query"), args.get("topic"),
                       args.get("date"), args.get("limit", 25))
    if name == "get_source_health":
        return _source_health(args.get("days", 7))
    if name == "get_review_queue":
        return _review_queue(args.get("limit", 25))
    if name == "search":
        return _search(args.get("query"), limit=25)
    if name == "fetch":
        return _story(int(args["id"]))
    raise KeyError(name)


# ---- JSON-RPC ----------------------------------------------------------

def _result(rid, payload):
    return {"jsonrpc": "2.0", "id": rid, "result": payload}


def _error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": code, "message": message}}


@mcp_bp.route("/mcp", methods=["POST"])
def mcp_endpoint():
    if not _authorised():
        # 401 with WWW-Authenticate is what an MCP client expects, and it must
        # not leak whether a token is configured at all.
        return Response(json.dumps({"error": "unauthorized"}), status=401,
                        headers={"WWW-Authenticate": "Bearer",
                                 "Content-Type": "application/json"})
    try:
        body = request.get_json(force=True, silent=True) or {}
    except Exception:
        return jsonify(_error(None, -32700, "parse error")), 400

    rid = body.get("id")
    method = body.get("method")

    if method == "initialize":
        return jsonify(_result(rid, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        }))
    if method in ("notifications/initialized", "notifications/cancelled"):
        return Response("", status=202)
    if method == "ping":
        return jsonify(_result(rid, {}))
    if method == "tools/list":
        return jsonify(_result(rid, {"tools": TOOLS}))
    if method == "tools/call":
        params = body.get("params") or {}
        name = params.get("name")
        try:
            payload = _call(name, params.get("arguments"))
        except KeyError:
            return jsonify(_error(rid, -32601, f"unknown tool: {name}"))
        except Exception as e:
            # A tool failure is a RESULT with isError, not a transport error -
            # the client should see what went wrong rather than a dead call.
            return jsonify(_result(rid, {
                "content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}],
                "isError": True}))
        text = json.dumps(payload, indent=1, default=str)
        return jsonify(_result(rid, {
            "content": [{"type": "text", "text": text}],
            "structuredContent": payload,
            "isError": False}))
    return jsonify(_error(rid, -32601, f"unknown method: {method}"))


@mcp_bp.route("/mcp", methods=["GET"])
def mcp_probe():
    """Health probe. Says nothing about the data without a token."""
    return jsonify({"server": SERVER_INFO,
                    "protocolVersion": PROTOCOL_VERSION,
                    "transport": "streamable-http",
                    "configured": bool((os.getenv("MCP_BEARER_TOKEN") or "").strip())})
