"""Best-effort M5 quality screen for the story pool.

Screens the enriched pool with an independent judge ensemble on the M5 and
demotes unanimous verdicts before a listener's run curates it:

  A. local-news filler        - unanimous "filler" demotes
  A2. local-news locality     - unanimous "us"/"world" RETAGS out of
                                local_news: local sources carry wire
                                stories the scorer routes by source, not
                                content (~2% of local_news, 2026-10-16)
  B. cross-day repeat         - title-overlap candidates vs the 3-day used
                                ledger, unanimous "same" demotes, per-user
                                policy (only when the overlap partner is stale
                                for EVERY user whose topics include the topic)
  C. dedup over-merge audit   - unanimous-new + low title overlap
                                APPLIES unmerge (clears duplicate_of);
                                report-only otherwise
  D. dedup under-merge audit  - report only, never applied: title-overlap
                                pairs the scorer never linked, unanimous
                                "same" is logged as a suspect miss
  E. embedding under-merge    - APPLIED: different-title cross-topic pairs
                                at cosine >= 0.85 via Qwen3-Embedding-4B get
                                the same SAME_EVENT ensemble; unanimous
                                "same" writes duplicate_of (older story
                                canonical), capped at 30/pass. Closes the
                                never-shared-a-batch miss class measured in
                                docs/experiments/2026-11-12-embedding-dedup-spike.md

THE M5 IS NOT INFRASTRUCTURE. It is a laptop that is not guaranteed to be on
the LAN, so this module fails OPEN everywhere: unreachable host, timeout,
judge error, or a bad result means "skip", never "block" - the screen only
ever runs in a pre-run window on its own thread and can only LOWER scores
or retag misrouted local stories to their unanimous-vote topic (a routing
fix, not a promotion - the story's own score still governs serving).
Episode production must work identically with M5_BASE_URL unset.

All judging goes through the authenticated llama.cpp endpoint (:9931-class).
It never touches the unauthenticated Ollama endpoint - the pipeline must not
point at :11434 (see CLAUDE.md "The M5 Has TWO Endpoints").
"""
import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timedelta

from pipeline.progress import log

# M5_BASE_URL accepts a comma-separated failover list - the M5 is a laptop and
# its LAN address changes, so each is probed in order and the first reachable
# wins for the pass (same convention as DSPY_TASK_LM_BASE_URL).
BASE_URLS = [u.strip().rstrip("/") for u in
             os.getenv("M5_BASE_URL", "").split(",") if u.strip()]
ENABLED = os.getenv("M5_SCREEN", "1").strip() != "0" and bool(BASE_URLS)
MODELS = [m.strip() for m in os.getenv(
    "M5_SCREEN_MODELS", "gemma4-26b,qwen3.8-27b,gpt-oss-120b").split(",") if m.strip()]
# How far ahead of the estimated run start a pass may fire, and the minimum
# gap between retries when the M5 is unreachable mid-window.
LEAD_MIN = int(os.getenv("M5_SCREEN_LEAD_MIN", "90"))
RETRY_MIN = int(os.getenv("M5_SCREEN_RETRY_MIN", "15"))
# Demotion safety cap: a verdict set larger than this fraction of the pool is
# a screen bug, not a verdict - apply nothing and log it.
DEMOTE_MAX_FRAC = float(os.getenv("M5_DEMOTE_MAX_FRAC", "0.20"))
CALL_TIMEOUT = int(os.getenv("M5_SCREEN_TIMEOUT", "300"))

# Embedding-assisted under-merge candidates (pass E). Title overlap cannot
# see same-event pairs with different titles - the dominant cross-topic miss
# class measured in docs/experiments/2026-11-12-embedding-dedup-spike.md.
# Qwen3-Embedding-4B rides the same authenticated endpoint; cross-topic
# pairs at cosine >= EMBED_SIM with LOW title overlap go to the same
# SAME_EVENT ensemble, and unanimous "same" writes duplicate_of (the older
# story stays canonical). Candidates are restricted to different-title
# pairs deliberately: identical-title pairs are pass D's ground and are
# where the recurring-series false positives live (weekly shows embed ~1.0).
EMBED_MODEL = os.getenv("M5_EMBED_MODEL",
                        "Qwen/Qwen3-Embedding-4B-GGUF:Q4_K_M")
EMBED_SIM = float(os.getenv("M5_EMBED_SIM", "0.85"))
EMBED_MAX_PAIRS = int(os.getenv("M5_EMBED_MAX_PAIRS", "60"))
EMBED_DAYS = int(os.getenv("M5_EMBED_DAYS", "3"))

_thread = None
_lock = threading.Lock()
_done = set()       # keys whose pass completed
_attempts = {}      # key -> monotonic ts of last try (retry throttle)
_state = {"last_result": None, "last_error": None, "last_finished": None}

FILLER_PROMPT = """You are reviewing stories that were narrated in a daily local-news podcast for a listener who lives near Boston. Classify each story as exactly one of:
- substantive: real news with civic consequence - crime, safety, courts, government decisions, elections, infrastructure, housing/development, labor, public health, significant local business
- filler: announcements, event listings, PR releases, slideshows, business open/close notices, rankings/listicles, soft human-interest with no civic consequence
- borderline: defensible either way
Answer with ONLY the single word: substantive, filler, or borderline.

Title: %s
Summary: %s

Label:"""

import os as _os_geo

def _home_area():
    return _os_geo.getenv("PODBRIEF_HOME_AREA", "the Boston, Massachusetts area")

SAME_EVENT_PROMPT = """Two headlines are below. Do they report the SAME underlying news event (including a republish of substantially the same story days later), or genuinely DIFFERENT events/developments? A real new development (arrest, verdict, new policy) about the same people counts as DIFFERENT.
Answer with ONLY the single word: same or different.

Headline A: %s
Headline B: %s

Answer:"""

LOCAL_PROMPT = """A podcast listener lives in """ + _home_area() + """. A story was filed under local news, but local outlets also carry national and international wire stories. Where does this story belong?
- local: primarily about the listener's home area or close enough to matter to them
- us: a United States national story, or local to somewhere else in the US
- world: an international story
Answer with ONLY the single word: local, us, or world.

Title: %s
Summary: %s

Answer:"""

NEWDEV_PROMPT = """Story A was automatically marked as a duplicate of Story B for a news podcast. Read both.
- If A reports a genuinely NEW development (new event, update, or distinct angle worth separate coverage) answer: new
- If A is substantially the same story as B (same event, same facts) answer: same
Answer with ONLY the single word: new or same.

Story A: %s
Story B: %s

Answer:"""

_STOP = set("the a an and or of to in for on at with after before over as is are "
            "was were be been by from into about its it his her their our your we "
            "you they he she this that these those new says say said will would "
            "could has have had not no but up out more one two".split())
_SOURCE_TAIL = re.compile(r"\s*[-|–—]\s*[A-Z][^-|–—]{2,40}$")


def _words(title):
    # Strip the source tail before lowercasing - the pattern needs capitals.
    t = _SOURCE_TAIL.sub("", title or "").lower()
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    return {w for w in t.split() if len(w) > 2 and w not in _STOP}


def _label(ans, vocab):
    a = (ans or "").strip().lower().split()
    w = a[0].rstrip(".,") if a else ""
    if w in vocab:
        return w
    # gpt-oss ignores enable_thinking and answers at the END of a reasoning
    # preamble. The first word of that is never the label, which is where
    # the screen's "unparseable" noise came from. Reasoning conclusions put
    # the verdict last, so a vocab word in final position wins over any
    # mentions mid-reasoning ("the same event is... so: different").
    if a and a[-1].rstrip(".,") in vocab:
        return a[-1].rstrip(".,")
    hits = [x for x in (t.rstrip(".,") for t in a) if x in vocab]
    return hits[-1] if len(hits) == 1 else "unparseable"


def _api_key():
    key = os.getenv("M5_API_KEY", "").strip()
    if key:
        return key
    for path in ("/app/secrets/m5-api-key.txt", "secrets/m5-api-key.txt"):
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError:
            continue
    return ""


_active_base = None


def m5_available(timeout=5):
    """Resolve the first reachable M5 endpoint, or None. Any failure means
    unavailable - never block, never raise."""
    global _active_base
    if _active_base:
        try:
            urllib.request.urlopen(_active_base + "/health", timeout=timeout)
            return _active_base
        except Exception:
            _active_base = None
    for base in BASE_URLS:
        try:
            urllib.request.urlopen(base + "/health", timeout=timeout)
            _active_base = base
            return base
        except Exception:
            continue
    return None


def _judge(model, text, max_tokens=12):
    base = m5_available()
    if not base:
        raise RuntimeError("M5 unreachable")
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": text}],
        "temperature": 0,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
        "reasoning_effort": "none",
    }).encode()
    req = urllib.request.Request(
        base + "/v1/chat/completions", data=body,
        headers={"Authorization": "Bearer " + _api_key(),
                 "Content-Type": "application/json"})
    msg = json.load(urllib.request.urlopen(req, timeout=CALL_TIMEOUT))["choices"][0]["message"]
    return msg.get("content") or msg.get("reasoning_content") or ""


def _votes(prompt, vocab):
    out = {}
    for model in MODELS:
        try:
            out[model] = _label(_judge(model, prompt,
                                       max_tokens=512 if "gpt-oss" in model else 12),
                                vocab)
        except Exception as e:
            out[model] = "error:" + str(e)[:60]
    return out


def _votes_many(items, vocab):
    """items: [(key, prompt), ...] -> {key: {model: label}}.

    Model-major iteration is load-bearing: llama serve runs --models-max 2
    while MODELS lists three, so rotating models per ITEM evicts and
    reloads a 14-60GB model on every request. Measured 2026-09-29: a
    402-judgment pass took 232 min, nearly all of it model loads (~1,200
    reloads). Batched by model the same pass needs ~9 loads total.
    """
    out = {k: {} for k, _ in items}
    for model in MODELS:
        for k, prompt in items:
            try:
                out[k][model] = _label(
                    _judge(model, prompt,
                           max_tokens=512 if "gpt-oss" in model else 12),
                    vocab)
            except Exception as e:
                out[k][model] = "error:" + str(e)[:60]
    return out


def _export_pool(episode_date):
    """Pool, per-user used ledgers, per-user topic sets, and dup pairs."""
    from models.db import get_session, Story, Episode, TopicWeight, User
    session = get_session()
    try:
        pool = [{
            "id": s.id, "title": s.title, "summary": s.summary,
            "topic": s.topic, "llm_score": s.llm_score,
            "base_score": s.base_score, "duplicate_of": s.duplicate_of,
            "url": s.url,
        } for s in session.query(Story).filter(
            Story.episode_date == episode_date).order_by(Story.id)]

        ep_date = datetime.strptime(episode_date, "%Y-%m-%d")
        recent_dates = [(ep_date - timedelta(days=d)).strftime("%Y-%m-%d")
                        for d in range(4)]
        used_by_user, topics_by_user = {}, {}
        for u in session.query(User).all():
            ids = set()
            for ep in session.query(Episode).filter(
                    Episode.user_id == u.id,
                    Episode.date.in_(recent_dates)):
                raw = ep.used_story_ids
                if not raw:
                    continue
                try:
                    v = json.loads(raw) if isinstance(raw, str) else raw
                    if isinstance(v, str):
                        v = json.loads(v)
                    ids.update(int(x) for x in v)
                except Exception:
                    pass
            used_by_user[u.id] = ids
            topics_by_user[u.id] = {
                r.topic for r in session.query(TopicWeight).filter(
                    TopicWeight.user_id == u.id)}

        used_ids = set().union(*used_by_user.values()) if used_by_user else set()
        used = {s.id: {"title": s.title, "topic": s.topic}
                for s in session.query(Story).filter(Story.id.in_(used_ids))} \
            if used_ids else {}

        dups = _dup_pairs(session, episode_date)
        return pool, used, used_by_user, topics_by_user, dups
    finally:
        session.close()


def _dup_pairs(session, episode_date):
    from models.db import Story
    from sqlalchemy.orm import aliased
    Canon = aliased(Story)
    rows = session.query(Story, Canon).join(
        Canon, Story.duplicate_of == Canon.id).filter(
        Story.episode_date == episode_date).all()
    return [{"id": s.id, "title": s.title, "summary": s.summary,
             "duplicate_of": s.duplicate_of,
             "dup_title": c.title, "dup_summary": c.summary}
            for s, c in rows]


def _under_merge_candidates(pool, cap=200):
    """Title-overlap pairs among unsuppressed stories. A story with
    duplicate_of set already cannot serve, so the audit's risk is two
    unlinked same-event stories both reaching the pool. Sorted by overlap
    strength and capped so a pathological day cannot turn the pass into
    hours of model calls."""
    live = [s for s in pool if not s["duplicate_of"]]
    cands = []
    for i, a in enumerate(live):
        aw = _words(a["title"])
        if not aw:
            continue
        for b in live[i + 1:]:
            bw = _words(b["title"])
            if not bw:
                continue
            inter = len(aw & bw)
            if inter >= 4 or (inter and inter / min(len(aw), len(bw)) >= 0.5):
                cands.append((a["id"], a["title"],
                              b["id"], b["title"], inter))
    cands.sort(key=lambda c: -c[4])
    return cands[:cap]


def _embed(texts):
    """POST /v1/embeddings in batches of 64. Returns vectors or [] - any
    failure means "no candidates this pass", never a block."""
    base = m5_available()
    if not base or not texts:
        return []
    out = []
    for k in range(0, len(texts), 64):
        part = texts[k:k + 64]
        body = json.dumps({"model": EMBED_MODEL, "input": part}).encode()
        req = urllib.request.Request(
            base + "/v1/embeddings", data=body,
            headers={"Authorization": "Bearer " + _api_key(),
                     "Content-Type": "application/json"})
        try:
            d = json.load(urllib.request.urlopen(req, timeout=CALL_TIMEOUT))
            got = [x["embedding"] for x in
                   sorted(d["data"], key=lambda x: x["index"])]
        except Exception as e:
            log(f"[M5 screen] embedding batch failed: {e}")
            return []
        if len(got) != len(part):
            return []
        out.extend(got)
    return out


def _embed_under_merge_candidates(episode_date):
    """Cosine >= EMBED_SIM pairs across topics with DIFFERENT titles, over
    the pool plus the prior EMBED_DAYS days (re-feeds arrive days late).
    Returns [(a_id, a_title, b_id, b_title, sim)] with a the older story."""
    from models.db import get_session, Story
    session = get_session()
    try:
        ep_date = datetime.strptime(episode_date, "%Y-%m-%d")
        dates = [(ep_date - timedelta(days=d)).strftime("%Y-%m-%d")
                 for d in range(EMBED_DAYS + 1)]
        rows = session.query(Story).filter(
            Story.episode_date.in_(dates),
            Story.duplicate_of.is_(None)).all()
        items = [(s.id, s.title or "", s.summary or "", s.topic or "")
                 for s in rows]
    finally:
        session.close()
    if len(items) < 2:
        return []
    embs = _embed([f"{t} {s[:300]}".strip() for _, t, s, _ in items])
    if len(embs) != len(items):
        return []
    import numpy as np
    m = np.asarray(embs, dtype=np.float32)
    m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
    sims = m @ m.T
    cands = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if items[i][3] == items[j][3] or not items[i][3] or not items[j][3]:
                continue
            s = float(sims[i, j])
            if s < EMBED_SIM:
                continue
            iw, jw = _words(items[i][1]), _words(items[j][1])
            if iw and jw and len(iw & jw) / min(len(iw), len(jw)) >= 0.5:
                continue  # title-overlap class - pass D's ground
            a, b = (items[i], items[j]) if items[i][0] < items[j][0] \
                else (items[j], items[i])
            cands.append((a[0], a[1], b[0], b[1], s))
    cands.sort(key=lambda c: -c[4])
    return cands[:EMBED_MAX_PAIRS]


def _apply_merges(merge_pairs):
    """Write duplicate_of = the older story id for confirmed pairs. Capped
    like demotions - a large verdict set is a screen bug, not a verdict."""
    if not merge_pairs:
        return 0
    if len(merge_pairs) > 30:
        log(f"[M5 screen] REFUSING {len(merge_pairs)} merges - above the "
            f"safety cap, treating as a screen bug")
        return 0
    from models.db import get_session, Story
    session = get_session()
    try:
        n = 0
        for canon, dup in merge_pairs:
            story = session.query(Story).filter(Story.id == dup).first()
            if story is not None and story.duplicate_of is None:
                story.duplicate_of = canon
                n += 1
        session.commit()
        return n
    except Exception as e:
        session.rollback()
        log(f"[M5 screen] merge apply failed: {e}")
        return 0
    finally:
        session.close()


def _apply_unmerges(story_ids):
    """Clear duplicate_of on wrongly-merged stories AND pin force_separate.
    The pin is not optional: the scorer's deterministic same-topic text
    dedup and cross-topic entity dedup re-run every tick over duplicate_of
    IS NULL stories, so a bare unmerge is re-merged on the next enrichment
    tick - measured 2026-11-27, story 168534 re-merged to a different
    target within hours. force_separate is honored by every dedup pass.
    Recoverable: clear the flag and the pair re-links naturally."""
    if not story_ids:
        return 0
    if len(story_ids) > 30:
        log(f"[M5 screen] REFUSING {len(story_ids)} unmerges - above the "
            "safety cap, treating as a screen bug")
        return 0
    from models.db import get_session, Story
    session = get_session()
    try:
        n = 0
        for sid in story_ids:
            updated = session.query(Story).filter(
                Story.id == sid).update(
                {"duplicate_of": None, "force_separate": True},
                synchronize_session=False)
            n += updated
        session.commit()
        log(f"[M5 screen] unmerged {n} over-merge stories: {sorted(story_ids)}")
        return n
    except Exception as e:
        session.rollback()
        log(f"[M5 screen] unmerge failed: {e}")
        return 0
    finally:
        session.close()


def _title_overlap(a, b):
    import re as _re
    stop = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "is",
            "as", "at", "by", "with", "from"}
    wa = set(_re.findall(r"[a-z0-9]+", (a or "").lower())) - stop
    wb = set(_re.findall(r"[a-z0-9]+", (b or "").lower())) - stop
    return len(wa & wb) / max(1, min(len(wa), len(wb)))


def _apply_retags(retags, pool_size):
    """Move misrouted stories to the voted topic. Same cap logic as
    demotions - a verdict set larger than the fraction is a screen bug."""
    if not retags:
        return 0
    if len(retags) > max(10, DEMOTE_MAX_FRAC * pool_size):
        log(f"[M5 screen] REFUSING {len(retags)} retags on a pool of "
            f"{pool_size} - above the safety cap, treating as a screen bug")
        return 0
    from models.db import get_session, Story
    session = get_session()
    try:
        for sid, topic in retags:
            session.query(Story).filter(Story.id == sid).update(
                {"topic": topic}, synchronize_session=False)
        session.commit()
        return len(retags)
    except Exception as e:
        session.rollback()
        log(f"[M5 screen] retag failed: {e}")
        return 0
    finally:
        session.close()


def _apply_demotions(demote_ids, pool_size):
    """Lower the demoted stories' scores for everyone. Returns count applied."""
    if not demote_ids:
        return 0
    if len(demote_ids) > max(30, DEMOTE_MAX_FRAC * pool_size):
        log(f"[M5 screen] REFUSING {len(demote_ids)} demotions on a pool of "
            f"{pool_size} - above the {DEMOTE_MAX_FRAC:.0%} safety cap, "
            f"treating as a screen bug")
        return 0
    from models.db import get_session, Story, UserStoryScore
    session = get_session()
    try:
        session.query(Story).filter(Story.id.in_(demote_ids)).update(
            {"llm_score": 0.01, "base_score": 0.01, "relevance_score": 0.01},
            synchronize_session=False)
        # The carryover/backfill outer-joins fall back to per-user relevance, so
        # a story-level demotion alone would be bypassed for any listener with
        # a high user_story_scores row. Demote the per-user rows too, and stamp
        # the scalar reason so a 0.01 is explainable until the next run clears it.
        session.query(UserStoryScore).filter(
            UserStoryScore.story_id.in_(demote_ids)).update(
            {"relevance_score": 0.01, "exclusion_reason": "m5_screen"},
            synchronize_session=False)
        session.commit()
        log(f"[M5 screen] demoted {len(demote_ids)} stories: {sorted(demote_ids)}")
        return len(demote_ids)
    except Exception as e:
        session.rollback()
        log(f"[M5 screen] demotion failed: {e}")
        return 0
    finally:
        session.close()


def run_screen(episode_date):
    """One pass over the pool. Never raises."""
    t0 = time.time()
    result = {"date": episode_date, "demote_ids": [], "retags": [], "unmerged": 0,
              "filler": {}, "locality": {},
              "repeat": {}, "dedup_audit": {}, "under_merge": {},
              "skipped_already_used": 0,
              "skipped_partial_user": [], "errors": []}
    try:
        pool, used, used_by_user, topics_by_user, dups = _export_pool(episode_date)
    except Exception as e:
        log(f"[M5 screen] export failed: {e}")
        return result
    if not m5_available():
        log("[M5 screen] M5 unreachable - pass skipped (best-effort)")
        result["errors"].append("m5 unreachable")
        return result
    any_ledger = set().union(*used_by_user.values()) if used_by_user else set()

    # A. filler ensemble over local_news
    items = [(s["id"], FILLER_PROMPT % (s["title"], (s["summary"] or "")[:300]))
             for s in pool if s["topic"] == "local_news"]
    for sid, v in _votes_many(items, ("substantive", "filler", "borderline")).items():
        result["filler"][sid] = v
        if all(x == "filler" for x in v.values()):
            result["demote_ids"].append(sid)

    # A2. locality retag on the same local_news items. Unanimous us/world
    # means the tagger routed by source, not content - retag to the voted
    # topic (a fix, not a demotion; the story's own score still governs
    # whether it serves). Split votes only log.
    loc_votes = _votes_many(
        [(s["id"], LOCAL_PROMPT % (s["title"], (s["summary"] or "")[:300]))
         for s in pool if s["topic"] == "local_news"],
        ("local", "us", "world"))
    retags = []
    for s in pool:
        if s["topic"] != "local_news":
            continue
        v = loc_votes[s["id"]]
        result["locality"][str(s["id"])] = v
        if len(set(v.values())) == 1:
            tgt = next(iter(v.values()))
            if tgt in ("us", "world"):
                retags.append((s["id"], tgt + "_news"))
                log(f"[M5 screen] misrouted local {s['id']} -> {tgt}_news: "
                    f"'{(s['title'] or '')[:70]}'")

    # B. cross-day repeat candidates -> unanimous judge confirm, per-user policy
    used_w = {uid: _words(u["title"]) for uid, u in used.items()}
    cands = []
    for s in pool:
        if s["id"] in result["demote_ids"] or s["id"] in any_ledger:
            if s["id"] in any_ledger:
                result["skipped_already_used"] += 1
            continue
        sw = _words(s["title"])
        if not sw:
            continue
        best = None
        for uid, uw in used_w.items():
            if uid == s["id"]:
                continue
            inter = len(sw & uw)
            if inter >= 4 or (len(uw) and inter / min(len(sw), len(uw)) >= 0.5):
                if best is None or inter > best[2]:
                    best = (uid, used[uid]["title"], inter)
        if best:
            cands.append((s["id"], s["title"], s["topic"], best[0], best[1], best[2]))
    same_votes = _votes_many(
        [(sid, SAME_EVENT_PROMPT % (st, ut))
         for sid, st, _, _, ut, _ in cands],
        ("same", "different"))
    for sid, st, stopic, uid, ut, inter in cands:
        stale_for = {u for u, led in used_by_user.items() if uid in led}
        relevant = {u for u, tops in topics_by_user.items() if stopic in tops}
        v = same_votes[sid]
        rec = {"vs": uid, "overlap": inter, "votes": v,
               "stale_for": sorted(stale_for), "relevant_to": sorted(relevant),
               "titles": [st, ut]}
        if not (stale_for and relevant and stale_for == relevant):
            result["skipped_partial_user"].append({"id": sid, **rec})
            continue
        result["repeat"][str(sid)] = rec
        if all(x == "same" for x in v.values()):
            result["demote_ids"].append(sid)

    # C. dedup over-merge audit (report only - applied nowhere)
    dedup_votes = _votes_many(
        [(p["id"], NEWDEV_PROMPT % (
            "%s -- %s" % (p["title"], (p["summary"] or "")[:200]),
            "%s -- %s" % (p["dup_title"], (p["dup_summary"] or "")[:200])))
         for p in dups],
        ("new", "same"))
    unmerge_ids = []
    for p in dups:
        v = dedup_votes[p["id"]]
        result["dedup_audit"][str(p["id"])] = {
            "dup_of": p["duplicate_of"], "votes": v,
            "a": p["title"][:80], "b": p["dup_title"][:80]}
        parseable = [x for x in v.values() if x != "unparseable"]
        if len(parseable) >= 2 and all(x == "new" for x in parseable):
            log(f"[M5 screen] suspect over-merge {p['id']} -> "
                f"{p['duplicate_of']}: '{(p['title'] or '')[:60]}' vs "
                f"'{(p['dup_title'] or '')[:60]}'")
            # Title-overlap guard: same-event developing stories (crash
            # toll updates, shutdown facets) share most title words and
            # are legitimately merged even when judges vote 'new' on the
            # angle difference. Measured 2026-11-25 on a week of unanimous-
            # new verdicts: 104/104 pairs below 0.5 overlap were genuinely
            # distinct; the 5 real same-event cases all sat above it.
            if _title_overlap(p["title"], p["dup_title"]) < 0.5:
                unmerge_ids.append(p["id"])
    result["unmerged"] = _apply_unmerges(unmerge_ids)

    # D. dedup under-merge audit (report only - applied nowhere): same-event
    # pairs the scorer's dedup never linked. Candidate generation is title
    # overlap only; entity overlap was tried as a one-off scan and hub
    # entities ('donald trump', 'florida') flooded it with false pairs.
    under_cands = _under_merge_candidates(pool)
    under_votes = _votes_many(
        [(f"{a}:{b}", SAME_EVENT_PROMPT % (ta, tb))
         for a, ta, b, tb, _ in under_cands],
        ("same", "different"))
    for a, ta, b, tb, inter in under_cands:
        v = under_votes[f"{a}:{b}"]
        result["under_merge"][f"{a}:{b}"] = {
            "overlap": inter, "votes": v, "a": ta[:80], "b": tb[:80]}
        if all(x == "same" for x in v.values()):
            log(f"[M5 screen] suspect under-merge {a} <-> {b}: "
                f"'{(ta or '')[:60]}' vs '{(tb or '')[:60]}'")

    # E. embedding-assisted under-merge: different-title cross-topic pairs
    # the scorer's dedup batches never compared. Unlike pass D this one
    # APPLIES unanimous-same verdicts as real merges - the spike showed the
    # class is real duplicates, and a wrong merge is recoverable (clear
    # duplicate_of) while a missed one narrates the event twice.
    result["embed_under_merge"] = {}
    result["merged"] = 0
    try:
        ecands = _embed_under_merge_candidates(episode_date)
    except Exception as e:
        log(f"[M5 screen] embedding candidate pass failed: {e}")
        ecands = []
    if ecands:
        evotes = _votes_many(
            [(f"{a}:{b}", SAME_EVENT_PROMPT % (ta[:200], tb[:200]))
             for a, ta, b, tb, _ in ecands],
            ("same", "different"))
        merge_pairs = []
        for a, ta, b, tb, sim in ecands:
            v = evotes[f"{a}:{b}"]
            result["embed_under_merge"][f"{a}:{b}"] = {
                "sim": round(sim, 3), "votes": v,
                "a": ta[:80], "b": tb[:80]}
            if all(x == "same" for x in v.values()):
                merge_pairs.append((a, b))
                log(f"[M5 screen] embedding under-merge {b} -> {a} "
                    f"(sim {sim:.2f}): '{(tb or '')[:60]}' ~ '{(ta or '')[:60]}'")
        result["merged"] = _apply_merges(merge_pairs)

    result["demote_ids"] = sorted(set(result["demote_ids"]))
    applied = _apply_demotions(result["demote_ids"], len(pool))
    result["applied"] = applied
    result["retags"] = retags
    result["retagged"] = _apply_retags(retags, len(pool))
    result["elapsed_min"] = round((time.time() - t0) / 60, 1)
    log(f"[M5 screen] {episode_date}: pool {len(pool)}, "
        f"{len(result['filler'])} local judged, {len(cands)} repeat candidates "
        f"({result['skipped_already_used']} already-used, "
        f"{len(result['skipped_partial_user'])} partial-user), "
        f"{len(dups)} dup pairs, {len(under_cands)} under-merge candidates, "
        f"{len(ecands)} embedding candidates ({result['merged']} merged), "
        f"{applied} demoted, {result['retagged']} retagged, "
        f"{result.get('unmerged', 0)} unmerged, {result['elapsed_min']}min")
    try:
        out_dir = "/app/data/m5_screen"
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir,
                  f"{episode_date}-{int(time.time())}.json"), "w") as f:
            json.dump(result, f, indent=1)
    except Exception:
        pass
    return result


def _due_slots():
    """(key, episode_date) for slots whose estimated run start is inside the
    window [start-LEAD, start]. Same arithmetic as the scheduler: start =
    desired_by - estimated duration, per user per slot."""
    from zoneinfo import ZoneInfo
    from models.db import get_session, User
    session = get_session()
    try:
        users = session.query(User).all()
        keys = []
        for user in users:
            sched = user.schedule
            if isinstance(sched, str):
                try:
                    sched = json.loads(sched) if sched else []
                except Exception:
                    sched = []
            try:
                tz = ZoneInfo(user.timezone or "America/New_York")
            except Exception:
                tz = ZoneInfo("America/New_York")
            now_local = datetime.now(tz)
            episode_date = now_local.strftime("%Y-%m-%d")
            for idx, slot in enumerate(sched):
                if not slot.get("enabled", True):
                    continue
                try:
                    from pipeline.run_estimate import _estimate_pipeline_duration
                    est = _estimate_pipeline_duration(user.id, sequence=idx)
                except Exception:
                    est = 120
                start = max(0, (slot["hour"] * 60 + slot["minute"]) - est)
                now_m = now_local.hour * 60 + now_local.minute
                if start - LEAD_MIN <= now_m <= start:
                    keys.append((f"{episode_date}:u{user.id}s{idx}",
                                 episode_date, user.id, slot))
        return keys
    finally:
        session.close()


def _run_already_started(user_id, slot, episode_date):
    """True when the ScheduledRun for this slot already exists (too late to
    help it - its pool is already curated or being curated)."""
    from models.db import get_session, ScheduledRun
    session = get_session()
    try:
        slot_time = f"{episode_date} {slot['hour']:02d}:{slot['minute']:02d}"
        return session.query(ScheduledRun).filter(
            ScheduledRun.user_id == user_id,
            ScheduledRun.scheduled_for == slot_time).first() is not None
    finally:
        session.close()


def _screen_thread(key, episode_date):
    try:
        result = run_screen(episode_date)
        with _lock:
            _state["last_result"] = {
                "key": key, "demoted": result.get("applied", 0),
                "errors": result["errors"][:5],
                "elapsed_min": result.get("elapsed_min")}
    except Exception as e:
        log(f"[M5 screen] pass failed: {type(e).__name__}: {e}")
        with _lock:
            _state["last_error"] = f"{type(e).__name__}: {e}"
    finally:
        with _lock:
            _done.add(key)
            _state["last_finished"] = datetime.utcnow().isoformat()


def maybe_start_screen():
    """Scheduler entry point (every minute). Best-effort: any check that can't
    be answered means 'not now', and the screen runs on its own thread so it
    can never hold up a tick or a run."""
    global _thread
    if not ENABLED:
        return
    if _thread is not None and _thread.is_alive():
        return
    try:
        for key, episode_date, uid, slot in _due_slots():
            if key in _done:
                continue
            last = _attempts.get(key, 0)
            if time.monotonic() - last < RETRY_MIN * 60:
                continue
            if _run_already_started(uid, slot, episode_date):
                _done.add(key)
                continue
            _attempts[key] = time.monotonic()
            if not m5_available():
                log(f"[M5 screen] {key}: M5 unreachable, will retry in window")
                continue
            log(f"[M5 screen] {key}: starting pre-run pass")
            _thread = threading.Thread(
                target=_screen_thread, args=(key, episode_date), daemon=True)
            _thread.start()
            return
    except Exception as e:
        log(f"[M5 screen] scheduler check failed: {e}")


def status():
    with _lock:
        return {"enabled": ENABLED, "base_urls": BASE_URLS,
                "active_base": _active_base,
                "models": MODELS, "running": _thread is not None and _thread.is_alive(),
                "done": sorted(_done), **_state}
