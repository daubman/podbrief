#!/usr/bin/env python3
"""Ask the M5 what a stage ACTUALLY dropped, so a catch-all shows up as one.

`llm_freshness` cut 50% of both listeners' candidates on 2026-09-06 and drained
relationships, running_weightlifting and food_cooking to zero. Reading the
titles by hand, most were not stale developing stories at all - they were a
QUIZ, three Runner's World training guides, a recipe listicle, a link roundup
and a targeted card promo. Those are stage-1 junk, and freshness was absorbing
them silently.

That matters because the stage a story dies at is the only signal we have about
WHICH rule to fix. A junk story dying at freshness makes freshness look
aggressive and leaves the junk predicate looking complete.

Runs on the M5 (DSPY_TASK_LM_BASE_URL), free and off the pipeline's LLM. The
verdicts are a SCREEN, not labels: they say where to look, and a human still
decides. Nothing here writes to the label pool.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib_endpoint import task_lm_headers, task_lm_model  # noqa: E402

CATEGORIES = {
    "developing": "a real news event we have plausibly already covered - the "
                  "story progressed as expected (bigger toll, rescue ongoing, "
                  "'what we know so far')",
    "fresh_news": "a real news event that became KNOWN or SETTLED, or is simply "
                  "a first report - a listener would want this",
    "service": "advice, how-to, guide, listicle, quiz, recipe roundup, link "
               "roundup, promo or deal - not news at all",
    "opinion": "a column, essay or personal anecdote rather than reporting",
}

SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": sorted(CATEGORIES)},
        "reason": {"type": "string"},
    },
    "required": ["category", "reason"],
}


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


def classify(ep, title, topic, source, summary):
    import httpx
    cats = "\n".join(f"- {k}: {v}" for k, v in CATEGORIES.items())
    prompt = (f"Classify this news item into exactly one category.\n\n{cats}\n\n"
              f"Title: {title}\nTopic: {topic}\nSource: {source}\n"
              f"Summary: {(summary or '')[:400]}\n")
    body = {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 200, "temperature": 0, "reasoning_effort": "none",
        "response_format": {"type": "json_schema", "json_schema":
                            {"name": "r", "strict": True, "schema": SCHEMA}},
    }
    try:
        r = httpx.post(f"{ep}/v1/chat/completions", json=body, headers=task_lm_headers(), timeout=180)
        r.raise_for_status()
        m = r.json()["choices"][0]["message"]
        return json.loads(m.get("content") or m.get("reasoning_content") or "{}")
    except Exception as e:
        return {"category": "ERROR", "reason": str(e)[:80]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--reason", default="llm_freshness")
    ap.add_argument("--user", type=int, default=1)
    ap.add_argument("--limit", type=int, default=80)
    a = ap.parse_args()

    from models.db import Source, Story, UserStoryScore, get_session
    ep = endpoint()
    print(f"endpoint {ep}\nstage under test: {a.reason}\n")

    s = get_session()
    try:
        rows = (s.query(Story.id, Story.title, Story.topic, Story.summary,
                        Story.base_score, Source.name)
                 .join(UserStoryScore, UserStoryScore.story_id == Story.id)
                 .outerjoin(Source, Story.source_id == Source.id)
                 .filter(Story.episode_date == a.date,
                         UserStoryScore.user_id == a.user,
                         UserStoryScore.exclusion_reason == a.reason)
                 .limit(a.limit).all())
    finally:
        s.close()

    counts = collections.Counter()
    misfiled = []
    for sid, title, topic, summary, score, src in rows:
        v = classify(ep, title, topic, src, summary)
        cat = v.get("category", "ERROR")
        counts[cat] += 1
        # service/opinion dying at a FRESHNESS stage means the junk predicate
        # missed it and freshness is acting as a catch-all.
        if a.reason == "llm_freshness" and cat in ("service", "opinion"):
            misfiled.append((cat, score or 0, topic, src, title))
        elif a.reason == "llm_freshness" and cat == "fresh_news":
            misfiled.append((cat, score or 0, topic, src, title))

    n = sum(counts.values())
    print(f"{n} stories dropped by {a.reason}:")
    for k, v in counts.most_common():
        print(f"  {v:4d} ({100*v/max(n,1):4.1f}%)  {k}")

    if misfiled:
        print(f"\nNOT actually a staleness call ({len(misfiled)}):")
        for cat, score, topic, src, title in sorted(misfiled)[:40]:
            print(f"  {cat:10s} {score:.2f} [{topic[:18]:18s}] "
                  f"{(src or '?')[:16]:16s} {title[:56]}")
        print("\nservice/opinion here = the stage-1 junk predicate missed it.")
        print("fresh_news here = a real loss; the listener wanted that story.")


if __name__ == "__main__":
    main()
