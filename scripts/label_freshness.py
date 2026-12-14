#!/usr/bin/env python3
"""Find freshness decisions that are probably WRONG, so a human can verify them.

Preflight gates freshness on HAND-VERIFIED errors, not pool size, because a
label derived from the model's own output measures self-agreement: relevance
returned +0.0pp against a 79.9% baseline run after run for exactly that reason.
freshness holds 4431 examples and only 60 verified errors.

Reading 3852 unlabelled rows by hand is not going to happen, so the M5 does the
SCREENING and a human does the deciding. The screen is deliberately built to
surface the documented dominant failure - a STALE call against a merely
ADJACENT prior (a food-science appointment ruled stale against spekboom
restoration because both mention South Africa) - by asking the judge the
narrow, checkable question "do these describe the SAME event?" rather than the
vague "is this fresh?".

Framing beats optimizing: a signature that asks for a quality verdict scored
below the trivial baseline, and the same task rewritten as a checkable
comparison scored 0.64 with no optimization.

Nothing here writes a label. It writes a REVIEW QUEUE ordered by how likely the
production answer is wrong; `--emit` prints it as JSON for the verifying pass.

    python3 scripts/label_freshness.py --limit 300
    python3 scripts/label_freshness.py --limit 300 --emit queue.json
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
Entities: {entities}
Days this thread has already run: {days}

1. same_event: does the NEW story describe THE SAME SPECIFIC EVENT as something \
in the prior coverage? Sharing a country, a company or a subject area is NOT \
the same event. Answer false unless a specific event matches.

2. must_update: would a listener who heard the prior coverage have to UPDATE \
what they understand? True when something became KNOWN or SETTLED - a suspect \
identified, a cause determined, a verdict, a resignation, a reversal, findings \
that contradict the earlier account. False when the story merely progressed as \
expected - a bigger casualty figure, rescue operations under way, "what we know \
so far", a photo essay, one survivor's story."""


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


def judge(ep, inp):
    import httpx
    prior = (inp.get("previously_covered_as") or "").strip() or "(none)"
    body = {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": PROMPT.format(
            prior=prior[:1500], title=inp.get("title", ""),
            topic=inp.get("topic", ""),
            entities=", ".join(inp.get("entities") or [])[:300],
            days=inp.get("days_covered", 0))}],
        # temperature 0: two runs of an identical prompt at 0.7 flipped 18% of
        # 373 selection decisions, which would make this screen unrepeatable.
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
        return {"error": str(e)[:100]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--emit", help="write the review queue as JSON")
    ap.add_argument("--priors-only", action="store_true", default=True)
    a = ap.parse_args()

    from models.db import LLMExample, get_session
    ep = endpoint()
    print(f"endpoint {ep}")

    s = get_session()
    try:
        q = (s.query(LLMExample)
              .filter(LLMExample.prompt_key == "freshness",
                      LLMExample.label.is_(None))
              .order_by(LLMExample.id.desc()).limit(a.limit * 3).all())
    finally:
        s.close()

    rows = []
    for r in q:
        try:
            inp = json.loads(r.input_text)
            out = json.loads(r.output_text)
        except Exception:
            continue
        # Only rows carrying an EXPLICIT prior are decidable: without one the
        # question "was calling this stale correct" has no evidence either way.
        if a.priors_only and not inp.get("had_explicit_prior"):
            continue
        rows.append((r.id, inp, bool(out.get("fresh"))))
        if len(rows) >= a.limit:
            break

    print(f"{len(rows)} decidable unlabelled rows (explicit prior)\n")
    suspects, agree, errs = [], 0, 0
    for i, (rid, inp, prod_fresh) in enumerate(rows, 1):
        v = judge(ep, inp)
        if "error" in v:
            errs += 1
            continue
        # The screen's own verdict: a story is FRESH unless it is the same event
        # AND does not force an update.
        screen_fresh = (not v["same_event"]) or v["must_update"]
        if screen_fresh == prod_fresh:
            agree += 1
        else:
            suspects.append({
                "example_id": rid,
                "title": inp.get("title"),
                "topic": inp.get("topic"),
                "days_covered": inp.get("days_covered", 0),
                "prior": (inp.get("previously_covered_as") or "")[:400],
                "production_said_fresh": prod_fresh,
                "screen_says_fresh": screen_fresh,
                "same_event": v["same_event"],
                "must_update": v["must_update"],
                "reason": v.get("reason", "")[:220],
            })
        if i % 25 == 0:
            print(f"  {i}/{len(rows)}  agree={agree} suspect={len(suspects)} err={errs}")

    n = agree + len(suspects)
    print(f"\n{'='*66}\njudged {n}   agree {agree} ({100*agree/max(n,1):.1f}%)   "
          f"SUSPECT {len(suspects)}   transport errors {errs}")
    stale_wrong = [x for x in suspects if not x["production_said_fresh"]]
    print(f"  production said STALE, screen says fresh: {len(stale_wrong)} "
          f"<- the documented dominant error")
    print(f"  production said FRESH, screen says stale: "
          f"{len(suspects)-len(stale_wrong)}")

    if a.emit:
        with open(a.emit, "w") as f:
            json.dump(suspects, f, indent=1)
        print(f"\nreview queue -> {a.emit}")
    for x in stale_wrong[:20]:
        print(f"\n  [{x['example_id']}] days={x['days_covered']} "
              f"[{x['topic']}] {x['title'][:66]}")
        print(f"      prior: {x['prior'][:110]}")
        print(f"      why:   {x['reason'][:110]}")


if __name__ == "__main__":
    main()
