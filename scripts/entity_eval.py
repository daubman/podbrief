#!/usr/bin/env python3
"""Entity extraction measured against GROUND TRUTH, not against ourselves.

Every label pool in this project is circular in some degree: the `label` column
mostly restates what the model answered, which is why relevance scored +0.0pp
run after run. NYT's per/org/geo facets are the first exception - a newsroom
tagged those, not us, and they exist for ~66 of our stories a day.

Baseline measured 2026-09-08 over 65 matched stories: we extract 4.2 entities a
story against the newsroom's 3.8 and recall only 46% of theirs, missing the
Defense Department, the House, the Senate, Putin, Zelensky, Merz. That is
load-bearing rather than cosmetic - `_days_running` needs two shared distinct
entities to see a running thread and `_cross_day_grouping` needs two (or one
plus a shared title word), so a story we tag thinly cannot be linked at all.

METRIC: recall of the newsroom's named entities. Precision is NOT scored
against them - we deliberately extract subject concepts they do not tag, and
punishing that would train the extractor toward their taxonomy rather than ours.
Over-extraction is bounded separately by reporting the count.

Runs on the M5. Writes nothing to the database.

    python3 scripts/entity_eval.py --draws 3                 # baseline only
    python3 scripts/entity_eval.py --candidate cand.txt      # A/B
    python3 scripts/entity_eval.py --self-check              # noise floor first
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib_endpoint import task_lm_headers, task_lm_model  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REQUEST_TIMEOUT = 180

SCHEMA = {
    "type": "object",
    "properties": {"entities": {"type": "array", "items": {"type": "string"}}},
    "required": ["entities"],
}

BASELINE_INSTRUCTION = """Extract 4-6 key entities. Extract ALL named entities \
first (people, organizations, places, specific programs/products mentioned by \
name), then add 1-2 subject concepts in lowercase. Read the SUMMARY carefully \
for names not in the title.
CRITICAL: Do NOT stop at 2-3 generic entities. If the summary mentions specific \
people, organizations, places, or programs by name, include them. Country names \
alone ("Ukraine", "Russia") are insufficient when specific leaders, agencies, or \
locations are named."""

PROMPT = """{instruction}

Title: {title}
Summary: {summary}"""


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


def extract(ep, instruction, title, summary, temperature=0.7):
    import httpx
    body = {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": PROMPT.format(
            instruction=instruction, title=title, summary=(summary or "")[:1200])}],
        "max_tokens": 300, "temperature": temperature, "reasoning_effort": "none",
        "response_format": {"type": "json_schema", "json_schema":
                            {"name": "r", "strict": True, "schema": SCHEMA}},
    }
    r = httpx.post(f"{ep}/v1/chat/completions", json=body, headers=task_lm_headers(), timeout=REQUEST_TIMEOUT)
    r.raise_for_status()
    m = r.json()["choices"][0]["message"]
    out = json.loads(m.get("content") or m.get("reasoning_content") or "{}")
    return [str(e) for e in (out.get("entities") or []) if e]


def recall(extracted, truth):
    """Fraction of the newsroom's entities we also found, after resolution.

    Matching resolves through the alias table and accepts containment, because
    "Donald Trump" and "Trump" are the same entity and a scoring rule that says
    otherwise measures string formatting rather than extraction.
    """
    if not truth:
        return None
    from pipeline.entities import resolve_entity as R
    ours = {R(e) for e in extracted}
    ours_raw = [R(e) for e in extracted]
    hit = 0
    for t in truth:
        rt = R(t)
        if rt in ours or any(rt in o or o in rt for o in ours_raw if o and rt):
            hit += 1
    return hit / len(truth)


def load_truth(limit):
    """Stories where NYT told us the answer. Cached facets, no API call here."""
    from models.db import Story, get_session
    path = "/app/data/nyt_facets.json"
    if not os.path.exists(path):
        sys.exit(f"no cached facets at {path} - run with --refresh first")
    facets = json.load(open(path))
    s = get_session()
    try:
        rows = s.query(Story).filter(Story.url.in_(list(facets))).limit(limit * 3).all()
        out = []
        for st in rows:
            truth = facets.get(st.url) or []
            if len(truth) >= 2 and (st.title or ""):
                out.append((st.id, st.title, st.summary, truth))
            if len(out) >= limit:
                break
        return out
    finally:
        s.close()


def refresh_facets():
    """Pull current front pages and cache per/org/geo by url."""
    from sources.nyt_api import collect
    path = "/app/data/nyt_facets.json"
    existing = {}
    if os.path.exists(path):
        try:
            existing = json.load(open(path))
        except Exception:
            existing = {}
    fresh = collect()
    existing.update(fresh)
    with open(path, "w") as f:
        json.dump(existing, f)
    print(f"cached {len(fresh)} new, {len(existing)} total -> {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate", help="file with a replacement instruction")
    ap.add_argument("--self-check", action="store_true",
                    help="baseline against itself, to establish the noise floor "
                         "BEFORE any candidate is believed")
    ap.add_argument("--draws", type=int, default=3)
    ap.add_argument("--limit", type=int, default=120)
    ap.add_argument("--temp", type=float, default=0.7)
    ap.add_argument("--refresh", action="store_true",
                    help="pull current NYT front pages into the facet cache")
    ap.add_argument("--out", default="/app/data/entity_eval.jsonl")
    a = ap.parse_args()

    if a.refresh:
        refresh_facets()
        return

    ep = probe()
    print(f"endpoint {ep}", flush=True)
    cand = (BASELINE_INSTRUCTION if a.self_check
            else (open(a.candidate).read().strip() if a.candidate else None))

    rows = load_truth(a.limit)
    print(f"{len(rows)} stories with newsroom ground truth", flush=True)
    if not rows:
        return

    from lib_exp import manifest, paired_stats, report_power
    # Recall is a proportion, so its per-story sd is much smaller than the
    # segment metric's. 0.25 is a conservative placeholder until this run
    # measures the real one, which the manifest then records.
    report_power(0.25, len(rows), a.draws, label="entity recall")

    done = set()
    if os.path.exists(a.out):
        for line in open(a.out):
            try:
                done.add(json.loads(line)["story_id"])
            except Exception:
                pass

    diffs, base_recalls, cand_recalls, counts = [], [], [], []
    for sid, title, summary, truth in rows:
        if sid in done:
            continue
        try:
            b = [recall(extract(ep, BASELINE_INSTRUCTION, title, summary, a.temp),
                        truth) for _ in range(a.draws)]
            nb = [len(extract(ep, BASELINE_INSTRUCTION, title, summary, a.temp))
                  for _ in range(1)]
            c = ([recall(extract(ep, cand, title, summary, a.temp), truth)
                  for _ in range(a.draws)] if cand else None)
        except Exception as e:
            print(f"  {sid} failed: {str(e)[:80]}", flush=True)
            continue
        bm = sum(b) / len(b)
        base_recalls.append(bm)
        counts.append(nb[0])
        rec = {"story_id": sid, "title": title, "truth": truth,
               "baseline_recall": bm, "baseline_count": nb[0], "draws": a.draws}
        if c is not None:
            cm = sum(c) / len(c)
            cand_recalls.append(cm)
            diffs.append(cm - bm)
            rec["candidate_recall"] = cm
        with open(a.out, "a") as f:
            f.write(json.dumps(rec) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if len(base_recalls) % 20 == 0:
            print(f"  {len(base_recalls)}/{len(rows)} "
                  f"baseline recall {sum(base_recalls)/len(base_recalls):.3f}",
                  flush=True)

    n = len(base_recalls)
    if not n:
        print("nothing new to score")
        return
    print("\n" + "=" * 64)
    print(f"n = {n}   draws = {a.draws}")
    print(f"  BASELINE recall of newsroom entities: "
          f"{sum(base_recalls)/n:.3f}   (entities extracted: "
          f"{sum(counts)/len(counts):.1f}/story)")
    st = None
    if cand_recalls:
        print(f"  CANDIDATE recall: {sum(cand_recalls)/len(cand_recalls):.3f}")
        st = paired_stats(diffs)
        if st:
            print(f"  paired difference  mean {st['mean']:+.4f}  "
                  f"95% CI [{st['ci_low']:+.4f}, {st['ci_high']:+.4f}]")
            print(f"     -> {'EXCLUDES' if st['excludes_zero'] else 'INCLUDES'} zero")
    p = manifest(a.out, experiment="entity_eval", draws=a.draws,
                 temperature=a.temp, n=n,
                 candidate_file=a.candidate, self_check=bool(a.self_check),
                 baseline_recall=sum(base_recalls) / n,
                 mean_diff=(st or {}).get("mean"),
                 ci_low=(st or {}).get("ci_low"),
                 ci_high=(st or {}).get("ci_high"))
    if p:
        print(f"manifest -> {p}")


if __name__ == "__main__":
    main()
