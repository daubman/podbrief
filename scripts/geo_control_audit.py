#!/usr/bin/env python3
"""Standing audit of the geographic filter against stories the listeners LIKED.

`pipeline/geo_filter.py` shipped 2026-09-10 on a separation of +0.467 measured
over a small control: the flagged-irrelevant set was called foreign-domestic
53.9% of the time against 12.5% for stories rated +1. 12.5% is the number that
matters - it is the rate at which the filter demotes something WANTED - and it
was measured on a handful of stories.

This re-measures it on every +1-rated story in the database, through the SHIPPED
prompt at the SHIPPED temperature, so the false-positive rate is known on a real
control rather than a sample. A demotion is survivable (a high-scoring foreign
story still outranks a mediocre domestic one), which is why the filter subtracts
0.25 rather than removing - but if this rate is materially above 12.5% the
penalty is too blunt and should be revisited.

Reports the rate overall and restricted to the GEOGRAPHIC topics, since that
gate is what production applies.

Runs on the M5. Read-only: writes nothing to the database.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OUT = "/app/data/geo_control_audit.jsonl"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=40)
    a = ap.parse_args()

    import httpx

    from models.db import Story, StoryFeedback, TopicWeight, get_session
    from pipeline.geo_filter import GEO_TOPICS, PROMPT, SCHEMA

    from lib_endpoint import task_lm_base, task_lm_headers, task_lm_model
    base = task_lm_base()
    if not base:
        sys.exit("DSPY_TASK_LM_BASE_URL unset - run on the M5")

    s = get_session()
    liked = {f.story_id for f in s.query(StoryFeedback).filter(
        StoryFeedback.rating == 1).all()}
    rows = s.query(Story).filter(Story.id.in_(list(liked))).all() if liked else []
    topics = ", ".join(sorted({t.topic for t in s.query(TopicWeight).all()}))
    print(f"{len(rows)} stories rated +1 by either listener")

    flagged, recs = 0, []
    for start in range(0, len(rows), a.batch):
        chunk = rows[start:start + a.batch]
        listing = [{"idx": i, "title": x.title,
                    "summary": (x.summary or "")[:200]}
                   for i, x in enumerate(chunk)]
        body = {"model": task_lm_model(), "temperature": 0, "max_tokens": 800,
                "reasoning_effort": "none",
                "messages": [{"role": "user", "content": PROMPT.format(
                    topics=topics, stories=json.dumps(listing, indent=1))}],
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": "r", "strict": True, "schema": SCHEMA}}}
        try:
            m = httpx.post(f"{base}/v1/chat/completions", json=body, headers=task_lm_headers(),
                           timeout=600).json()["choices"][0]["message"]
            idx = {i for i in json.loads(m.get("content")
                                         or m.get("reasoning_content")
                                         or "{}").get(
                       "foreign_domestic_indices") or []
                   if isinstance(i, int) and 0 <= i < len(chunk)}
        except Exception as e:
            print(f"   chunk {start} failed: {e}")
            continue
        for i, x in enumerate(chunk):
            hit = i in idx
            if hit:
                flagged += 1
            recs.append({"story_id": x.id, "topic": x.topic, "title": x.title,
                         "flagged": hit,
                         "geographic": x.topic in GEO_TOPICS})
        print(f"   {min(start+a.batch, len(rows))}/{len(rows)}", flush=True)

    with open(OUT, "w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")

    n = len(recs)
    geo = [r for r in recs if r["geographic"]]
    gflag = sum(1 for r in geo if r["flagged"])
    print("=" * 64)
    print(f"judged {n} liked stories")
    print(f"  flagged foreign-domestic overall:   {flagged} "
          f"({100*flagged/max(n,1):.1f}%)")
    print(f"  within the GEOGRAPHIC topics only:  {gflag}/{len(geo)} "
          f"({100*gflag/max(len(geo),1):.1f}%)  <- the rate production applies")
    print("\n  (shipped on a measured 12.5% false-positive rate; materially "
          "above that means the 0.25 penalty is too blunt)")
    by = collections.Counter(r["topic"] for r in recs if r["flagged"])
    print("\n  liked-but-flagged by topic:", by.most_common(10))
    print("\n  examples (these are stories a listener gave a thumbs up):")
    for r in [x for x in recs if x["flagged"] and x["geographic"]][:10]:
        print(f"    [{(r['topic'] or '')[:14]:14s}] {(r['title'] or '')[:58]}")


if __name__ == "__main__":
    main()
