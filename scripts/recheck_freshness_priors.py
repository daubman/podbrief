#!/usr/bin/env python3
"""Re-judge freshness suspects against the CORRECTED prior.

The first screen flagged 253 of 400 freshness calls as probably wrong, and 252
of them in one direction (production said stale, screen said fresh). A screen
that disagrees 63% of the time is either finding a catastrophe or is itself
broken - and there was a third possibility that had to be eliminated first:
the prompt may have been answering correctly about the WRONG PRIOR.

related_to picked the first passing candidate in arbitrary DB order, so
"Seattle Times and Newsday sue OpenAI" was handed "Tumbler Ridge mass shooting
victims file 30 new lawsuits" as its prior coverage. Asked whether that is the
same event, any judge says no - and the flag says nothing about freshness.

This recomputes the prior with the ranked rule and asks again. The split is the
finding:

  agrees with production once the prior is fixed -> the prompt was fine, the
      INPUT was broken; nothing to label, and optimising the prompt would have
      chased a defect that was never in it
  still disagrees                                -> a genuine candidate error,
      worth a human verifying and labelling

Runs on the M5. Writes NO labels.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib_endpoint import task_lm_headers, task_lm_model  # noqa: E402

SCHEMA = {
    "type": "object",
    "properties": {
        "same_event": {"type": "boolean"},
        "must_update": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["same_event", "must_update", "reason"],
}

PROMPT = """A podcast listener already heard the PRIOR coverage below. Decide \
two checkable things about the NEW story.

PRIOR COVERAGE:
{prior}

NEW STORY:
Title: {title}
Topic: {topic}
Days this thread has already run: {days}

1. same_event: does the NEW story describe THE SAME SPECIFIC EVENT as the prior? \
Sharing a country, a company or a subject area is NOT the same event.

2. must_update: would a listener who heard the prior have to UPDATE what they \
understand? True when something became KNOWN or SETTLED - a suspect identified, \
a cause determined, a verdict, a resignation, a reversal, findings that \
contradict the earlier account. False when it merely progressed as expected - a \
bigger casualty figure, rescue operations under way, "what we know so far"."""


def endpoint():
    raw = os.getenv("DSPY_TASK_LM_BASE_URL", "").strip()
    if not raw:
        sys.exit("DSPY_TASK_LM_BASE_URL unset - refusing to use the pipeline LLM.")
    import httpx
    for c in [x.strip().rstrip("/") for x in raw.split(",") if x.strip()]:
        try:
            if httpx.get(f"{c}/health", timeout=6).status_code == 200:
                return c
        except Exception:
            continue
    sys.exit(f"no endpoint in {raw!r} answered /health")


def judge(ep, prior, title, topic, days):
    import httpx
    body = {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": PROMPT.format(
            prior=prior[:1200], title=title, topic=topic, days=days)}],
        "max_tokens": 300, "temperature": 0, "reasoning_effort": "none",
        "response_format": {"type": "json_schema", "json_schema":
                            {"name": "r", "strict": True, "schema": SCHEMA}},
    }
    try:
        r = httpx.post(f"{ep}/v1/chat/completions", json=body, headers=task_lm_headers(), timeout=180)
        r.raise_for_status()
        m = r.json()["choices"][0]["message"]
        return json.loads(m.get("content") or m.get("reasoning_content") or "{}")
    except Exception as e:
        return {"error": str(e)[:90]}


def best_prior(story, recent, ent_cache, title_cache, common):
    """The ranked rule now in scorer._cross_day_grouping."""
    t_ents = ent_cache.get(story.id) or set()
    t_dist = t_ents - common
    if not t_dist:
        return None
    t_title = title_cache.get(story.id) or set()
    best, best_key = None, None
    for rs in recent:
        r_ents = ent_cache.get(rs.id) or set()
        sd = t_dist & (r_ents - common)
        if not sd:
            continue
        tw = len(t_title & (title_cache.get(rs.id) or set()))
        if len(sd) < 2 and tw < 1:
            continue
        key = (len(sd), tw, len(t_ents & r_ents & common))
        if best_key is None or key > best_key:
            best, best_key = rs, key
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--queue", default="/app/data/fresh_queue.json")
    ap.add_argument("--limit", type=int, default=120)
    ap.add_argument("--emit", help="write still-disagreeing cases as JSON")
    a = ap.parse_args()

    from datetime import datetime, timedelta

    from models.db import LLMExample, Story, get_session
    from pipeline.dedup import _normalize_title_strict as nts
    from pipeline.entities import normalize_common
    from pipeline.entities import resolve_entity as R

    ep = endpoint()
    print(f"endpoint {ep}")
    suspects = json.load(open(a.queue))[:a.limit]
    print(f"{len(suspects)} suspects from the first screen\n")

    s = get_session()
    common = normalize_common()
    try:
        ex_ids = [x["example_id"] for x in suspects]
        exs = {e.id: e for e in s.query(LLMExample)
               .filter(LLMExample.id.in_(ex_ids)).all()}
        story_ids = []
        for e in exs.values():
            sid = (e.story_ids or [None])[0] if e.story_ids else None
            if sid:
                story_ids.append(sid)
        stories = {x.id: x for x in s.query(Story)
                   .filter(Story.id.in_(story_ids)).all()}
        dates = sorted({x.episode_date for x in stories.values() if x.episode_date})
        prior_dates = set()
        for d in dates:
            base = datetime.strptime(d, "%Y-%m-%d")
            for k in range(1, 4):
                prior_dates.add((base - timedelta(days=k)).strftime("%Y-%m-%d"))
        recent = s.query(Story).filter(
            Story.episode_date.in_(sorted(prior_dates)),
            Story.base_score > 0.01, Story.entities.isnot(None)).all()

        ent_cache, title_cache = {}, {}
        for st in list(stories.values()) + recent:
            if st.id in ent_cache:
                continue
            try:
                v = json.loads(st.entities) if isinstance(st.entities, str) else st.entities
                ent_cache[st.id] = {R(e) for e in (v or [])}
            except Exception:
                ent_cache[st.id] = set()
            title_cache[st.id] = nts(st.title or "")

        fixed_input, still_wrong, no_prior, errs = 0, [], 0, 0
        for x in suspects:
            e = exs.get(x["example_id"])
            if not e or not e.story_ids:
                continue
            st = stories.get(e.story_ids[0])
            if st is None:
                continue
            bp = best_prior(st, recent, ent_cache, title_cache, common)
            if bp is None:
                no_prior += 1
                continue
            v = judge(ep, bp.title or "", st.title or "", st.topic or "",
                      x.get("days_covered", 0))
            if "error" in v:
                errs += 1
                continue
            screen_fresh = (not v["same_event"]) or v["must_update"]
            if screen_fresh == x["production_said_fresh"]:
                fixed_input += 1
            else:
                still_wrong.append((st.title, bp.title, x["prior"],
                                    v.get("reason", ""), x["example_id"],
                                    bool(v["same_event"]), bool(v["must_update"]),
                                    st.topic, x.get("days_covered", 0)))
    finally:
        s.close()

    n = fixed_input + len(still_wrong)
    print("=" * 68)
    print(f"re-judged {n}   (no prior under the new rule: {no_prior}, errors: {errs})")
    print(f"  AGREES with production once the prior is corrected: {fixed_input} "
          f"({100*fixed_input/max(n,1):.1f}%)")
    print("     -> the prompt was fine; the INPUT was broken")
    print(f"  still disagrees: {len(still_wrong)} "
          f"({100*len(still_wrong)/max(n,1):.1f}%)")
    print("     -> genuine candidate errors, worth verifying and labelling")
    if a.emit:
        with open(a.emit, "w") as f:
            json.dump([{"example_id": r[4], "title": r[0], "new_prior": r[1],
                        "old_prior": r[2], "reason": r[3], "same_event": r[5],
                        "must_update": r[6], "topic": r[7], "days": r[8]}
                       for r in still_wrong], f, indent=1)
        print(f"\nstill-disagreeing -> {a.emit}")
    for t, newp, oldp, why, _i, _se, _mu, _tp, _d in still_wrong[:15]:
        print(f"\n  NEW:       {t[:66]}")
        print(f"  old prior: {oldp[:66]}")
        print(f"  new prior: {newp[:66]}")
        print(f"  why:       {why[:100]}")


if __name__ == "__main__":
    main()
