#!/usr/bin/env python3
"""Can a foreign-domestic classifier separate the flagged stories from the good ones?

Both relevance PROMPT edits failed identically - adding a clarifying paragraph
and narrowing the conflicting clause each excluded more of a SUBSCRIBED topic
(wearables, homelab, surrogacy, beauty). Perturbing that prompt anywhere shifts
attention off "the listener chose these topics", so the foreign-disaster problem
has to move out of it.

Before building a rule anywhere else, this asks whether the distinction is even
learnable on this data. Two populations:

  FLAGGED   the 78 stories the listeners marked "irrelevant" (Al Jazeera 17,
            world_news 38 - ferry sinkings, mine collapses, landslides abroad)
  CONTROL   stories they RATED +1, which are by definition wanted

A useful classifier says "foreign domestic" far more often on the first than the
second. If the two rates are close, no geographic rule will work and the queue
item is dead - which is a decision, not a failure.

Runs on the M5. Writes nothing to the database.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib_endpoint import task_lm_headers, task_lm_model  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SCHEMA = {
    "type": "object",
    "properties": {
        "foreign_domestic": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["foreign_domestic", "reason"],
}

PROMPT = """A listener in the United States follows these topics: {topics}.

Story: {title}
Topic filed under: {topic}
Summary: {summary}

Is this a FOREIGN DOMESTIC story - an event inside another country that does not
reach this listener?

Answer true only when ALL of these hold:
- it happened outside the United States
- it does not cross borders or change relations between countries
- it does not involve a company, institution, product or person the listener
  follows through the topics above
- its scale or cause is not exceptional; a casualty count alone is not exceptional
- it does not change a policy, a market, or how something is regulated

Answer false for anything inside the United States, anything with cross-border
consequence, and anything about a subject the listener follows."""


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


def classify(ep, topics, title, topic, summary, temperature=0.0):
    import httpx
    body = {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": PROMPT.format(
            topics=topics, title=title, topic=topic,
            summary=(summary or "")[:600])}],
        "max_tokens": 200, "temperature": temperature, "reasoning_effort": "none",
        "response_format": {"type": "json_schema", "json_schema":
                            {"name": "r", "strict": True, "schema": SCHEMA}},
    }
    r = httpx.post(f"{ep}/v1/chat/completions", json=body, headers=task_lm_headers(), timeout=180)
    r.raise_for_status()
    m = r.json()["choices"][0]["message"]
    return json.loads(m.get("content") or m.get("reasoning_content") or "{}")


def populations(limit):
    """(flagged-irrelevant, rated-+1) - disjoint, newest first."""
    from models.db import Story, StoryFeedback, TopicWeight, get_session
    s = get_session()
    try:
        topics = sorted({t.topic for t in s.query(TopicWeight).all()})
        flagged, control, seen = [], [], set()
        for f in (s.query(StoryFeedback)
                   .filter(StoryFeedback.flagged == True,  # noqa: E712
                           StoryFeedback.flag_category.contains("irrelevant"))
                   .order_by(StoryFeedback.id.desc()).all()):
            st = s.get(Story, f.story_id)
            if st and st.id not in seen:
                seen.add(st.id)
                flagged.append(st)
            if len(flagged) >= limit:
                break
        for f in (s.query(StoryFeedback)
                   .filter(StoryFeedback.rating == 1)
                   .order_by(StoryFeedback.id.desc()).all()):
            st = s.get(Story, f.story_id)
            if st and st.id not in seen:
                seen.add(st.id)
                control.append(st)
            if len(control) >= limit:
                break
        return topics, flagged, control
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=80)
    ap.add_argument("--out", default="/app/data/geo_relevance.jsonl")
    a = ap.parse_args()

    ep = probe()
    print(f"endpoint {ep}", flush=True)
    topics, flagged, control = populations(a.limit)
    tstr = ", ".join(topics)
    print(f"flagged-irrelevant: {len(flagged)}   rated-+1 control: {len(control)}",
          flush=True)

    done = set()
    if os.path.exists(a.out):
        for line in open(a.out):
            try:
                done.add(json.loads(line)["story_id"])
            except Exception:
                pass

    counts = {"flagged": [0, 0], "control": [0, 0]}
    for label, rows in (("flagged", flagged), ("control", control)):
        for st in rows:
            if st.id in done:
                continue
            try:
                v = classify(ep, tstr, st.title or "", st.topic or "", st.summary)
            except Exception as e:
                print(f"  {st.id} failed: {str(e)[:70]}", flush=True)
                continue
            fd = bool(v.get("foreign_domestic"))
            counts[label][0] += 1 if fd else 0
            counts[label][1] += 1
            with open(a.out, "a") as f:
                f.write(json.dumps({
                    "story_id": st.id, "population": label, "title": st.title,
                    "topic": st.topic, "foreign_domestic": fd,
                    "reason": (v.get("reason") or "")[:200]}) + "\n")
                f.flush()
                os.fsync(f.fileno())
            n = counts[label][1]
            if n % 20 == 0:
                print(f"  {label} {n}: {counts[label][0]} foreign-domestic",
                      flush=True)

    fh, fn = counts["flagged"]
    ch, cn = counts["control"]
    print("\n" + "=" * 64)
    print(f"  FLAGGED as irrelevant : {fh}/{fn} called foreign-domestic "
          f"({100*fh/max(fn,1):.1f}%)")
    print(f"  CONTROL, rated +1     : {ch}/{cn} called foreign-domestic "
          f"({100*ch/max(cn,1):.1f}%)")
    sep = (fh / max(fn, 1)) - (ch / max(cn, 1))
    print(f"  separation            : {sep:+.3f}")
    print()
    if sep >= 0.30 and (ch / max(cn, 1)) <= 0.15:
        print("  VIABLE - the distinction is learnable and the control is clean.")
    else:
        print("  NOT VIABLE as a standalone rule. Either it does not separate,")
        print("  or it fires on stories the listeners explicitly wanted, which")
        print("  is the same collateral damage the prompt edits caused.")

    from lib_exp import manifest
    p = manifest(a.out, experiment="geo_relevance",
                 flagged_n=fn, flagged_rate=fh / max(fn, 1),
                 control_n=cn, control_rate=ch / max(cn, 1), separation=sep)
    if p:
        print(f"manifest -> {p}")


if __name__ == "__main__":
    main()
