#!/usr/bin/env python3
"""How much of the freshness drain was judged against the WRONG prior?

Freshness is the single largest cut in the funnel - it dropped 145 of 249 on
2026-09-06 - and the field it turns on, `previously_covered_as`, was measured on
2026-09-10 to describe a SEPARATE story 58.8% of the time. This runs the shipped
gate (`pipeline.prior_gate`, same prompt and same batch size) over every story
that freshness actually excluded, so the rate is measured on the affected
population rather than on a stratified sample.

WHAT THIS DOES AND DOES NOT SHOW. A separate prior means the prompt was asked
about the wrong event. It does NOT prove the story would have survived without
it - freshness may well have called it stale on its own. So this BOUNDS the
affected population; it does not count recovered stories. Saying otherwise would
be the same overclaim as reading a metric win as a production win.

Runs on the M5 (DSPY_TASK_LM_BASE_URL), so it costs nothing and does not contend
with the pipeline. Verdicts are persisted to `Story.related_verified`, which is
the same judgement production would cache, so this is a pre-warm as well as a
measurement.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

OUT = "/app/data/freshness_prior_audit.jsonl"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-09-04")
    ap.add_argument("--limit", type=int, default=1000)
    a = ap.parse_args()

    import httpx

    from models.db import Story, UserStoryScore, get_session
    from pipeline.prior_gate import BATCH, PROMPT, SCHEMA, _render

    from lib_endpoint import task_lm_base, task_lm_headers, task_lm_model
    base = task_lm_base()
    if not base:
        sys.exit("DSPY_TASK_LM_BASE_URL unset - this must run on the M5")

    s = get_session()
    excluded = {x.story_id for x in s.query(UserStoryScore).filter(
        UserStoryScore.exclusion_reason == "llm_freshness").all()}
    rows = [x for x in s.query(Story).filter(
        Story.id.in_(list(excluded)), Story.episode_date >= a.since,
        Story.related_to.isnot(None)).all()][:a.limit]
    priors = {p.id: p for p in s.query(Story).filter(
        Story.id.in_([r.related_to for r in rows])).all()}
    pairs, owners = [], []
    for r in rows:
        p = priors.get(r.related_to)
        if not p:
            continue
        pairs.append({"title": r.title or "", "summary": r.summary or "",
                      "prior_title": p.title or "",
                      "prior_summary": p.summary or ""})
        owners.append((r, p))
    print(f"{len(owners)} freshness-excluded stories carrying a prior, "
          f"since {a.since}")

    sep = 0
    recs = []
    with open(OUT, "w") as f:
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
                print(f"   chunk {start} failed: {e}")
                continue
            for i in range(len(chunk)):
                r, p = owners[start + i]
                cont = i in keep
                r.related_verified = cont
                if not cont:
                    sep += 1
                rec = {"story_id": r.id, "topic": r.topic, "title": r.title,
                       "prior_title": p.title, "verdict":
                       "CONTINUES" if cont else "SEPARATE"}
                recs.append(rec)
                f.write(json.dumps(rec) + "\n")
            s.commit()
            if (start + BATCH) % 200 < BATCH:
                print(f"   {min(start+BATCH, len(pairs))}/{len(pairs)}")

    n = len(recs)
    print("=" * 68)
    print(f"judged {n}; prior was a SEPARATE story on {sep} ({100*sep/max(n,1):.1f}%)")
    print("\nThis BOUNDS the affected population. It does not count stories that")
    print("would have survived - freshness may have called them stale anyway.")
    by = collections.defaultdict(lambda: [0, 0])
    for r in recs:
        by[r["topic"]][0] += 1
        by[r["topic"]][1] += r["verdict"] == "SEPARATE"
    print(f"\n{'topic':24s} {'excluded':>8s} {'wrong prior':>12s} {'rate':>7s}")
    for t, (tot, sp) in sorted(by.items(), key=lambda kv: -kv[1][0])[:12]:
        print(f"{t or '?':24s} {tot:8d} {sp:12d} {100*sp/max(tot,1):6.1f}%")
    print(f"\ndetail -> {OUT}")


if __name__ == "__main__":
    main()
