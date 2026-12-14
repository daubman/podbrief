#!/usr/bin/env python3
"""Is a cross-day prior actually the same THREAD, and do the link features say so?

THE DEFECT. `related_to` becomes `previously_covered_as`, the one field the
freshness decision turns on, so a prior that describes a DIFFERENT event does not
weaken the judgement - it asks a different question, and the story is dropped as
stale. The screen validated this at ~71% precision over 2871 suspects and found
the residual pattern is topical adjacency: Gemini 3.8 Flash judged against Gemini
3.5 Transcribe, ChatGPT Health against the ChatGPT Work Admin plugin. Ranking the
candidates (2026-09-06) fixed WRONG priors and did not fix ADJACENT ones.

THE QUESTION. `_cross_day_grouping` accepts a candidate on `shared_entities >= 2`
OR `title_overlap >= 1`, and ranks by those counts. If those counts predict
thread membership, the gate can be tightened deterministically - free, no LLM, no
prompt edit. A first look at the cross-tab is discouraging: the (3,0) bucket
contains "Trump's threat to push ahead on settlement fund" linked to "Vote on
Blanche in Doubt", so more shared entities plainly does not mean more related.
That is an eyeball, which is what this measures properly.

NOT "same event". The question is thread membership - "would a listener who heard
the earlier story recognise this as a continuation of it?" - because a developing
story SHOULD link ("Death toll rises to 93" is not the same event as the quake
but is the same thread) and that is the case the freshness stage exists to catch.
Asking "same event" would condemn the links we most want.

PRE-REGISTERED, before any judgement was run:

  SAMPLE     up to 25 real linked pairs from each of 8 feature buckets,
             sampled at random from all history, no filtering on outcome.
  JUDGE      M5 at temperature 0, one pair per question, framed as a checkable
             comparison (CONTINUES / SEPARATE) rather than a quality verdict -
             the framing that scored 0.64 untuned where a quality verdict scored
             0.26.
  VALIDATION 30 pairs are ALSO hand-labelled by me before the judge output for
             them is read. If judge-vs-hand agreement is under 75%, the judge is
             not measuring thread membership and the whole result is VOID. This
             is the guard that the screening tool lacked when it manufactured
             79.3% of its findings.
  DECISION   Adopt a deterministic gate only if some threshold over
             (shared_entities, title_overlap) removes >= 50% of the SEPARATE
             links while dropping < 15% of the CONTINUES links. Anything else is
             reported as "the features do not separate" and NOTHING changes.
             No threshold may be chosen after seeing which one wins on this
             sample without saying so explicitly in the output.

Run:  --sample   write the stratified pairs (no LLM)
      --judge    run the M5 over them
      --report   cross-tab and apply the decision rule
"""
import argparse
import collections
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PAIRS = "/app/data/prior_pairs.jsonl"
JUDGED = "/app/data/prior_judged.jsonl"
PER_BUCKET = 25
SEED = 42

BUCKETS = [(1, 0), (1, 1), (1, 2), (2, 0), (2, 1), (2, 2), (3, 0), (3, 1)]

SCHEMA = {"type": "object",
          "properties": {"verdict": {"type": "string",
                                     "enum": ["CONTINUES", "SEPARATE"]}},
          "required": ["verdict"]}

PROMPT = """Two news stories published on different days.

EARLIER:
{prior_title}
{prior_summary}

LATER:
{title}
{summary}

Would a listener who already heard the EARLIER story recognise the LATER one as \
a continuation of that same ongoing story - the same incident, case, negotiation, \
launch or disaster, developing further?

Answer CONTINUES if the later story reports on the same specific matter, even if \
it adds only a new detail, a casualty figure, a next procedural step or a \
reaction.

Answer SEPARATE if it is a different specific matter that merely shares a \
company, a country, a person or a subject area. Two different products from one \
company are SEPARATE. Two different incidents in one country are SEPARATE. Two \
different court cases involving one person are SEPARATE.

Answer with one word."""


def _bucket(sd, tov):
    return (min(sd, 3), min(tov, 2) if min(sd, 3) < 3 else min(tov, 1))


def sample():
    from models.db import Story, get_session
    from pipeline.dedup import _normalize_title_strict as nts
    from pipeline.entities import normalize_common
    from pipeline.entities import resolve_entity as R
    s = get_session()
    common = normalize_common()

    def ents(x):
        try:
            v = json.loads(x.entities) if isinstance(x.entities, str) else x.entities
            return {R(e) for e in (v or [])}
        except Exception:
            return set()

    rows = s.query(Story).filter(Story.related_to.isnot(None)).all()
    by_bucket = collections.defaultdict(list)
    for t in rows:
        p = s.get(Story, t.related_to)
        if not p or not (t.title and p.title):
            continue
        sd = len((ents(t) - common) & (ents(p) - common))
        tov = len(nts(t.title) & nts(p.title))
        by_bucket[_bucket(sd, tov)].append({
            "story_id": t.id, "prior_id": p.id, "shared_entities": sd,
            "title_overlap": tov, "bucket": list(_bucket(sd, tov)),
            "title": t.title, "summary": (t.summary or "")[:300],
            "prior_title": p.title, "prior_summary": (p.summary or "")[:300],
            "topic": t.topic})
    rnd = random.Random(SEED)
    out = []
    for b in BUCKETS:
        pool = by_bucket.get(b, [])
        rnd.shuffle(pool)
        out.extend(pool[:PER_BUCKET])
    rnd.shuffle(out)
    with open(PAIRS, "w") as f:
        for r in out:
            f.write(json.dumps(r) + "\n")
    print(f"{len(rows)} linked stories in history")
    for b in BUCKETS:
        print(f"   bucket ent={b[0]} title={b[1]}: pool {len(by_bucket.get(b,[])):5d}"
              f"  sampled {min(len(by_bucket.get(b,[])), PER_BUCKET)}")
    print(f"\n{len(out)} pairs -> {PAIRS}")


def judge():
    import httpx
    from lib_endpoint import task_lm_base, task_lm_headers, task_lm_model
    base = task_lm_base()
    if not base:
        sys.exit("DSPY_TASK_LM_BASE_URL unset - this must run on the M5")
    rows = [json.loads(x) for x in open(PAIRS)]
    done = {}
    if os.path.exists(JUDGED):
        for x in open(JUDGED):
            r = json.loads(x)
            done[r["story_id"]] = r
    with open(JUDGED, "a") as f:
        for i, r in enumerate(rows):
            if r["story_id"] in done:
                continue
            body = {"model": task_lm_model(), "temperature": 0, "max_tokens": 16,
                    "reasoning_effort": "none",
                    "messages": [{"role": "user", "content": PROMPT.format(**r)}],
                    "response_format": {"type": "json_schema", "json_schema": {
                        "name": "v", "strict": True, "schema": SCHEMA}}}
            try:
                resp = httpx.post(f"{base}/v1/chat/completions", json=body, headers=task_lm_headers(),
                                  timeout=180)
                m = resp.json()["choices"][0]["message"]
                v = json.loads(m.get("content") or m.get("reasoning_content")
                               or "{}").get("verdict")
            except Exception as e:
                print(f"   pair {i} failed: {e}")
                continue
            if v:
                r["verdict"] = v
                f.write(json.dumps(r) + "\n")
                f.flush()
            if (i + 1) % 25 == 0:
                print(f"   {i+1}/{len(rows)}")
    print(f"judged -> {JUDGED}")


# Production pool size per bucket, from the --sample run over all 7117 links.
# The sample is STRATIFIED (25 per bucket), so raw rates over it are NOT
# production rates - the (3,0) bucket holds 81 links in reality and 25 here,
# a 32x over-representation. Every aggregate below is reweighted by these.
POOL = {(1, 0): 560, (1, 1): 1161, (1, 2): 837, (2, 0): 821,
        (2, 1): 1094, (2, 2): 1759, (3, 0): 81, (3, 1): 648}


def report():
    rows = [json.loads(x) for x in open(JUDGED)]
    n = len(rows)
    sep = [r for r in rows if r["verdict"] == "SEPARATE"]
    print("=" * 68)
    print(f"{n} judged pairs; SEPARATE {len(sep)} ({100*len(sep)/max(n,1):.1f}%)")
    print()
    print(f"{'shared_ents':>11s} {'title_ov':>8s} {'n':>5s} {'SEPARATE':>9s} {'rate':>7s}")
    tab = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        b = tuple(r["bucket"])
        tab[b][0] += 1
        tab[b][1] += r["verdict"] == "SEPARATE"
    for b in sorted(tab):
        t, s_ = tab[b]
        print(f"{b[0]:11d} {b[1]:8d} {t:5d} {s_:9d} {100*s_/max(t,1):6.1f}%")

    # Reweight: each judged pair stands for POOL[bucket]/n_sampled real links.
    wt = {b: POOL[b] / max(tab[b][0], 1) for b in tab if b in POOL}
    W = sum(POOL[b] for b in tab if b in POOL)
    wsep = sum(wt[tuple(r["bucket"])] for r in sep if tuple(r["bucket"]) in wt)
    print(f"\nreweighted to production mix ({W} real links): "
          f"SEPARATE {100*wsep/max(W,1):.1f}%")

    print("\ncandidate gates (pre-registered rule: remove >=50% of SEPARATE while "
          "dropping <15% of CONTINUES; all figures reweighted to the "
          "production mix)")
    cont = [r for r in rows if r["verdict"] == "CONTINUES"]
    gates = {
        "require title_overlap >= 1": lambda r: r["title_overlap"] >= 1,
        "require title_overlap >= 2": lambda r: r["title_overlap"] >= 2,
        "require shared_entities >= 2": lambda r: r["shared_entities"] >= 2,
        "require ents>=2 AND title>=1": lambda r: r["shared_entities"] >= 2 and r["title_overlap"] >= 1,
        "require ents>=2 OR title>=2": lambda r: r["shared_entities"] >= 2 or r["title_overlap"] >= 2,
        "require ents+title >= 3": lambda r: r["shared_entities"] + r["title_overlap"] >= 3,
    }
    print(f"\n{'gate':30s} {'SEP removed':>12s} {'CONT lost':>11s}  verdict")
    def w(rs, pred):
        num = sum(wt[tuple(r["bucket"])] for r in rs
                  if tuple(r["bucket"]) in wt and pred(r))
        den = sum(wt[tuple(r["bucket"])] for r in rs if tuple(r["bucket"]) in wt)
        return num / max(den, 1e-9)

    for name, fn in gates.items():
        sr = w(sep, lambda r: not fn(r))
        cl = w(cont, lambda r: not fn(r))
        ok = "ADOPT" if sr >= 0.50 and cl < 0.15 else "no"
        print(f"{name:30s} {100*sr:11.1f}% {100*cl:10.1f}%  {ok}")
    print("\nSEPARATE examples (the defect this would remove):")
    for r in sep[:10]:
        print(f"   e={r['shared_entities']} t={r['title_overlap']}  "
              f"{r['title'][:46]}\n        prior: {r['prior_title'][:46]}")
    # Judge validation: 30 pairs hand-labelled BEFORE any judge output was read.
    # Under 75% agreement the judge is not measuring thread membership and this
    # whole result is void.
    hp = "/app/data/prior_hand_labels.json"
    if os.path.exists(hp):
        hand = json.load(open(hp))
        both = [r for r in rows if str(r["story_id"]) in hand]
        agree = sum(1 for r in both if r["verdict"] == hand[str(r["story_id"])])
        rate = agree / max(len(both), 1)
        print(f"\nJUDGE VALIDATION: {agree}/{len(both)} agree with hand labels "
              f"({100*rate:.1f}%) - "
              + ("judge usable" if rate >= 0.75 else "VOID, judge unusable"))
        for r in both:
            h = hand[str(r["story_id"])]
            if h != r["verdict"]:
                print(f"   hand={h:9s} judge={r['verdict']:9s} "
                      f"e={r['shared_entities']} t={r['title_overlap']}  "
                      f"{r['title'][:44]} || {r['prior_title'][:44]}")

    try:
        from lib_exp import manifest
        manifest(JUDGED, experiment="prior_quality", n=n, separate=len(sep))
    except Exception:
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    if a.sample:
        sample()
    if a.judge:
        judge()
    if a.report:
        report()
