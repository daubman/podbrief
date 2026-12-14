#!/usr/bin/env python3
"""Does naming the listeners' home region fix local_news routing?

Pre-registered in docs/experiments/2026-09-25-local-routing.md. The scorer's
better_topic instruction defines what is NOT us_news but never says where
local IS, and `no_reclassify_into` blocks the fix-up path - so stories the
Local News (auto) source fetches get stranded in us_news (town-level attacks,
a city shooting and a city fire, all observed 2026-09-25).

Same shape as scorer_field_probe.py: replay the REAL production prompt on
real stories, arm A verbatim / arm B plus one bullet, and read only the
field under test (better_topic). Everything else in the output is
collateral-churn telemetry.

Runs on the M5 (DSPY_TASK_LM_BASE_URL), never the pipeline LLM. The sample
file is produced on the server:

  docker compose exec -T podbrief python3 -c '<sample query>'   # see the
  # experiment doc for the population definition

and hand labels live in docs/experiments/2026-09-25-local-routing-hand-labels.json
"""
import argparse
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib_endpoint import task_lm_headers, task_lm_model  # noqa: E402

# Spliced verbatim into the production better_topic block, immediately after
# the "Geography matters." bullet. The wording under test - identical to the
# pre-registration.
LOCAL_BULLET = (
    "   - Local News means the listeners' home region: Massachusetts and New\n"
    "     England, especially greater Boston and the Merrimack Valley. A story\n"
    "     whose events happen there - crime, courts, fires, schools, town\n"
    "     development, state politics - belongs in Local News even when a\n"
    "     general feed files it under US News.\n"
)

# Anchor: the production bullet ends "...belongs in Science & Discovery or
# Outdoor Activities, not US News."
ANCHOR = "not US News.\n"


def probe_endpoint():
    raw = os.getenv("DSPY_TASK_LM_BASE_URL", "").strip()
    if not raw:
        sys.exit("DSPY_TASK_LM_BASE_URL unset - refusing to use the pipeline LLM.")
    import httpx
    for c in [x.strip().rstrip("/") for x in raw.split(",") if x.strip()]:
        try:
            if httpx.get(f"{c}/health", timeout=10).status_code == 200:
                return c
        except Exception:
            continue
    sys.exit(f"no endpoint in {raw!r} answered /health")


def ask(ep, prompt, temperature=0.0):
    from pipeline.scorer import ENRICHMENT_SCHEMA
    import httpx
    body = {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 7000, "temperature": temperature,
        "reasoning_effort": "none",
        "response_format": {"type": "json_schema", "json_schema":
                            {"name": "r", "strict": True,
                             "schema": ENRICHMENT_SCHEMA}},
    }
    r = httpx.post(f"{ep}/v1/chat/completions", json=body,
                   headers=task_lm_headers(), timeout=900)
    r.raise_for_status()
    m = r.json()["choices"][0]["message"]
    return json.loads(m.get("content") or m.get("reasoning_content") or "{}")


def production_header():
    """The instruction half of a real logged scorer call, verbatim."""
    from models.db import LLMExample, get_session
    s = get_session()
    try:
        r = (s.query(LLMExample)
             .filter(LLMExample.prompt_key == "scorer")
             .order_by(LLMExample.id.desc()).first())
        if not r or "Stories:" not in (r.input_text or ""):
            sys.exit("no logged scorer prompt found")
        i = r.input_text.rfind("\nStories:")
        return r.input_text[:i]
    finally:
        s.close()


def story_entry(story, topic_labels):
    """Replicates _score_batch_enriched's per-story entry exactly."""
    from pipeline.scorer import THIN_SUMMARY_WORDS
    title = story["title"]
    clean = re.sub(r'\s+[-–]\s+[A-Z][A-Za-z\s.&\']+$', '', title).strip()
    if len(clean) < 15:
        clean = title
    body = story.get("content") or story.get("summary") or ""
    limit = 1200 if len(body.split()) > THIN_SUMMARY_WORDS else 200
    e = {"id": story["id"], "title": clean, "summary": body[:limit],
         "topic": topic_labels.get(story["topic"], story["topic"])}
    if story.get("src"):
        e["source"] = story["src"]
    return e


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default="/app/data/local_routing_sample.json")
    ap.add_argument("--batch-size", type=int, default=20)
    ap.add_argument("--temp", type=float, default=0.0)
    ap.add_argument("--out", default="/app/data/local_route_probe.jsonl")
    a = ap.parse_args()

    ep = probe_endpoint()
    print(f"endpoint {ep}  model {task_lm_model()}  temp {a.temp}", flush=True)

    from pipeline.scorer import _get_topic_labels
    topic_labels = _get_topic_labels()
    header = production_header()
    if ANCHOR not in header:
        sys.exit("anchor bullet not found in logged production prompt - "
                 "the wording drifted; re-check the splice")
    header_b = header.replace(ANCHOR, ANCHOR + LOCAL_BULLET, 1)

    sample = json.load(open(a.sample))
    stories = sample["local"] + sample["control"]
    random.Random(20260925).shuffle(stories)
    batches = [stories[i:i + a.batch_size]
               for i in range(0, len(stories), a.batch_size)]
    print(f"{len(stories)} stories in {len(batches)} batches", flush=True)

    out = open(a.out, "w")
    for k, batch in enumerate(batches, 1):
        block = "\nStories:\n" + json.dumps(
            [story_entry(s, topic_labels) for s in batch], indent=1)
        try:
            a_out = ask(ep, header + block, a.temp)
            b_out = ask(ep, header_b + block, a.temp)
        except Exception as e:
            print(f"  batch {k} failed: {str(e)[:90]}", flush=True)
            continue
        ai = {x["id"]: x for x in a_out.get("stories", [])}
        bi = {x["id"]: x for x in b_out.get("stories", [])}
        for s in batch:
            sa, sb = ai.get(s["id"]), bi.get(s["id"])
            out.write(json.dumps({
                "id": s["id"], "topic": s["topic"], "src": s["src"],
                "title": s["title"],
                "a_better": (sa or {}).get("better_topic"),
                "b_better": (sb or {}).get("better_topic"),
                "a_score": (sa or {}).get("score"),
                "b_score": (sb or {}).get("score"),
                "a_present": sa is not None, "b_present": sb is not None,
            }) + "\n")
        out.flush()
        print(f"  [{k}/{len(batches)}] compared {len(set(ai) & set(bi))}",
              flush=True)
    out.close()

    from lib_exp import manifest
    p = manifest(a.out, experiment="local_route_probe", n=len(stories),
                 batch_size=a.batch_size, temperature=a.temp)
    if p:
        print(f"manifest -> {p}")


if __name__ == "__main__":
    main()
