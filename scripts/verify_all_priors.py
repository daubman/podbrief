#!/usr/bin/env python3
"""Judge every unverified cross-day link, so production never waits on one.

The gate verifies lazily - only stories that reach the freshness stage, capped at
MAX_VERIFY per run - which is right for a live pipeline and leaves a backlog. A
verdict is stable (the pair never changes), so judging the backlog once on the M5
costs nothing and makes every future run's verification a cache hit.

It also produces the definitive full-population rate to sit beside the 58.8%
measured on a 179-pair stratified sample and the 70.4% measured on the stories
freshness actually excluded.

Runs on the M5, so it does not contend with the pipeline. Stops immediately if a
pipeline starts.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CHUNK = 500


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100000)
    a = ap.parse_args()

    import httpx

    from models.db import ScheduledRun, Story, get_session
    from pipeline.prior_gate import BATCH, PROMPT, SCHEMA, _render

    from lib_endpoint import task_lm_base, task_lm_headers, task_lm_model
    base = task_lm_base()
    if not base:
        sys.exit("DSPY_TASK_LM_BASE_URL unset - run on the M5")

    s = get_session()
    done = sep = 0
    by_topic = collections.defaultdict(lambda: [0, 0])
    while done < a.limit:
        if s.query(ScheduledRun).filter(ScheduledRun.status == "running").count():
            print("a pipeline started - stopping cleanly")
            break
        rows = s.query(Story).filter(
            Story.related_to.isnot(None),
            Story.related_verified.is_(None)).limit(CHUNK).all()
        if not rows:
            break
        priors = {p.id: p for p in s.query(Story).filter(
            Story.id.in_([r.related_to for r in rows])).all()}
        pairs, owners = [], []
        for r in rows:
            p = priors.get(r.related_to)
            if not p:
                r.related_verified = True   # nothing to judge against
                continue
            pairs.append({"title": r.title or "", "summary": r.summary or "",
                          "prior_title": p.title or "",
                          "prior_summary": p.summary or ""})
            owners.append(r)
        for start in range(0, len(pairs), BATCH):
            chunk = pairs[start:start + BATCH]
            body = {"model": task_lm_model(), "temperature": 0, "max_tokens": 600,
                    "reasoning_effort": "none",
                    "messages": [{"role": "user",
                                  "content": PROMPT.format(pairs=_render(chunk))}],
                    "response_format": {"type": "json_schema", "json_schema": {
                        "name": "v", "strict": True, "schema": SCHEMA}}}
            try:
                m = httpx.post(f"{base}/v1/chat/completions", json=body, headers=task_lm_headers(),
                               timeout=600).json()["choices"][0]["message"]
                keep = set(json.loads(m.get("content")
                                      or m.get("reasoning_content")
                                      or "{}").get("continues_indices") or [])
            except Exception as e:
                print(f"   chunk failed, leaving unjudged: {e}")
                continue
            for i in range(len(chunk)):
                r = owners[start + i]
                cont = i in keep
                r.related_verified = cont
                by_topic[r.topic][0] += 1
                if not cont:
                    sep += 1
                    by_topic[r.topic][1] += 1
                done += 1
        s.commit()
        print(f"   judged {done} so far; SEPARATE {sep} "
              f"({100*sep/max(done,1):.1f}%)", flush=True)

    print("=" * 62)
    print(f"judged {done}; prior was a SEPARATE story on {sep} "
          f"({100*sep/max(done,1):.1f}%)")
    print(f"\n{'topic':24s} {'links':>6s} {'separate':>9s} {'rate':>7s}")
    for t, (tot, sp) in sorted(by_topic.items(), key=lambda kv: -kv[1][0])[:15]:
        print(f"{t or '?':24s} {tot:6d} {sp:9d} {100*sp/max(tot,1):6.1f}%")


if __name__ == "__main__":
    main()
