#!/usr/bin/env python3
"""Does adding one output field to the scorer disturb the scores it already gives?

The geographic penalty needs a foreign_domestic flag per story. The scorer
already makes a batch call, so the flag belongs in ITS output schema rather than
a second pass - that is free.

But adding to a prompt has backfired three times running (dedup rules, segment
worked examples, both relevance edits), and the failure was never in the thing
added: it was collateral movement everywhere else. So this measures the
collateral directly. Same batch, same stories, same temperature:

  arm A   the production scorer schema
  arm B   the same schema plus foreign_domestic

and compares the SCORES, which arm B is not supposed to touch. If they move,
the field ships as a separate call instead, and that is a real cost worth
knowing about rather than discovering in an episode.

Runs on the M5. Writes nothing to the database.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib_endpoint import task_lm_headers, task_lm_model  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

GEO_TOPICS = {"world_news", "us_news", "local_news"}

FIELD_INSTRUCTION = """
6. **foreign_domestic**: ONLY for stories filed under world_news, us_news or
   local_news, and null otherwise. True when the event happened outside the
   United States AND does not cross borders, does not involve a subject the
   listener follows, is not exceptional in scale or cause beyond its casualty
   count, and does not change a policy, market or regulation. A wildlife,
   science or industry story is judged on its subject, not its map position."""


def probe():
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


def ask(ep, prompt, schema, temperature=0.0):
    import httpx
    body = {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 2500, "temperature": temperature,
        "reasoning_effort": "none",
        "response_format": {"type": "json_schema", "json_schema":
                            {"name": "r", "strict": True, "schema": schema}},
    }
    r = httpx.post(f"{ep}/v1/chat/completions", json=body, headers=task_lm_headers(), timeout=600)
    r.raise_for_status()
    m = r.json()["choices"][0]["message"]
    return json.loads(m.get("content") or m.get("reasoning_content") or "{}")


def load_batches(n):
    """Real logged scorer calls: the full prompt plus what it answered."""
    from models.db import LLMExample, get_session
    s = get_session()
    try:
        out = []
        for r in (s.query(LLMExample).filter(LLMExample.prompt_key == "scorer")
                   .order_by(LLMExample.id.desc()).limit(400).all()):
            if not r.input_text or "Stories:" not in r.input_text:
                continue
            out.append(r.input_text)
            if len(out) >= n:
                break
        return out
    finally:
        s.close()


ITEM = {
    "type": "object",
    "properties": {
        "id": {"type": "integer"},
        "score": {"type": "number"},
        "entities": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "duplicate_of": {"type": ["integer", "null"]},
        "better_topic": {"type": ["string", "null"]},
        "secondary_topic": {"type": ["string", "null"]},
    },
    "required": ["id", "score", "entities", "summary", "duplicate_of",
                 "better_topic", "secondary_topic"],
}


def schema_for(with_field):
    item = json.loads(json.dumps(ITEM))
    if with_field:
        item["properties"]["foreign_domestic"] = {"type": ["boolean", "null"]}
        item["required"].append("foreign_domestic")
    return {"type": "object",
            "properties": {"stories": {"type": "array", "items": item}},
            "required": ["stories"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=6)
    ap.add_argument("--temp", type=float, default=0.0)
    ap.add_argument("--out", default="/app/data/scorer_field_probe.jsonl")
    a = ap.parse_args()

    ep = probe()
    print(f"endpoint {ep}  temperature {a.temp}", flush=True)
    batches = load_batches(a.n)
    print(f"{len(batches)} real scorer batches", flush=True)

    moved = same = 0
    deltas, topic_changes, geo_calls = [], 0, 0
    for k, prompt in enumerate(batches, 1):
        # Splice the new field in just before the Stories block, exactly where
        # production numbers its instructions.
        i = prompt.rfind("\nStories:")
        prompt_b = prompt[:i] + FIELD_INSTRUCTION + prompt[i:]
        try:
            a_out = ask(ep, prompt, schema_for(False), a.temp)
            b_out = ask(ep, prompt_b, schema_for(True), a.temp)
        except Exception as e:
            print(f"  batch {k} failed: {str(e)[:90]}", flush=True)
            continue
        ai = {x["id"]: x for x in a_out.get("stories", [])}
        bi = {x["id"]: x for x in b_out.get("stories", [])}
        for sid in set(ai) & set(bi):
            sa, sb = ai[sid], bi[sid]
            d = float(sb.get("score") or 0) - float(sa.get("score") or 0)
            deltas.append(d)
            if abs(d) > 1e-9:
                moved += 1
            else:
                same += 1
            if (sa.get("better_topic") or None) != (sb.get("better_topic") or None):
                topic_changes += 1
            if sb.get("foreign_domestic") is not None:
                geo_calls += 1
        print(f"  [{k}/{len(batches)}] compared {len(set(ai) & set(bi))} stories",
              flush=True)

    n = len(deltas)
    if not n:
        print("no comparable stories")
        return
    import statistics as st
    mean = st.mean(deltas)
    sd = st.stdev(deltas) if n > 1 else 0.0
    print("\n" + "=" * 64)
    print(f"stories compared: {n}")
    print(f"  score UNCHANGED: {same} ({100*same/n:.1f}%)   moved: {moved}")
    print(f"  mean score delta {mean:+.4f}   sd {sd:.4f}   "
          f"max |delta| {max(abs(d) for d in deltas):.2f}")
    print(f"  better_topic changed on {topic_changes} stories")
    print(f"  foreign_domestic answered (non-null) on {geo_calls}")
    print()
    if same / n >= 0.95 and topic_changes <= max(1, int(0.02 * n)):
        print("  SAFE to add in-place: the existing judgements barely move.")
    else:
        print("  NOT SAFE in-place. The field disturbs scores or topics it has")
        print("  no business touching; run it as a separate call instead.")

    from lib_exp import manifest
    p = manifest(a.out, experiment="scorer_field_probe", n=n,
                 unchanged_frac=same / n, mean_delta=mean, sd=sd,
                 topic_changes=topic_changes, temperature=a.temp)
    if p:
        print(f"manifest -> {p}")


if __name__ == "__main__":
    main()
