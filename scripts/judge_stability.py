#!/usr/bin/env python3
"""Does the JUDGE agree with itself?

Every segment conclusion tonight rests on one number: how many load-bearing
facts a judge says a narration dropped. If that judge is noisy, the -0.80 mean
improvement it reported is not a measurement of anything.

This asks the SAME judge the SAME question about the SAME narration twice, at
temperature 0, and reports how often the two answers differ. It is the control
that should have come before the A/B, not after.

The judge runs at temperature 0 already, so a difference here is not sampling -
it would mean the task itself is underdetermined and the metric needs tightening.

Runs on the M5. Writes nothing to the database.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="/app/data/segab_cand.jsonl",
                    help="A/B output whose narrations get re-judged")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--out", default="/app/data/judge_stability.jsonl")
    a = ap.parse_args()

    from segment_ab import judge, probe  # same judge, same prompt, same schema

    ep = probe()
    print(f"endpoint {ep}", flush=True)

    rows = []
    with open(a.source) as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    rows = rows[:a.limit]
    print(f"re-judging {len(rows)} narrations", flush=True)

    done = set()
    if os.path.exists(a.out):
        with open(a.out) as f:
            for line in f:
                try:
                    done.add(json.loads(line)["story_id"])
                except Exception:
                    continue

    same = diff = 0
    deltas = []
    from models.db import Story, decompress_text, get_session
    from pipeline.article_cache import clean_body
    from pipeline.segments import context_budget
    s = get_session()
    try:
        for r in rows:
            sid = r.get("story_id")
            if sid in done or not r.get("a_text"):
                continue
            st = s.get(Story, sid)
            if not st:
                continue
            article = clean_body(
                decompress_text(st.article_text) or "")[:context_budget(st)]
            try:
                j1 = judge(ep, article, r["a_text"])
                j2 = judge(ep, article, r["a_text"])
            except Exception as e:
                print(f"  {sid} failed: {str(e)[:80]}", flush=True)
                continue
            d1, d2 = len(j1.get("dropped") or []), len(j2.get("dropped") or [])
            deltas.append(abs(d1 - d2))
            if d1 == d2:
                same += 1
            else:
                diff += 1
            with open(a.out, "a") as f:
                f.write(json.dumps({"story_id": sid, "dropped_1": d1,
                                    "dropped_2": d2,
                                    "set_1": j1.get("dropped"),
                                    "set_2": j2.get("dropped")}) + "\n")
                f.flush()
                os.fsync(f.fileno())
            n = same + diff
            if n % 10 == 0:
                print(f"  {n}  identical count {same} / differing {diff}",
                      flush=True)
    finally:
        s.close()

    n = max(same + diff, 1)
    mean_delta = sum(deltas) / max(len(deltas), 1)
    print("\n" + "=" * 60)
    print(f"n = {same + diff}")
    print(f"  same dropped-count: {same} ({100*same/n:.1f}%)")
    print(f"  differing:          {diff} ({100*diff/n:.1f}%)")
    print(f"  mean |delta|:       {mean_delta:.2f} facts")
    print("\nThe candidate moved the MEAN dropped count by 0.80. If mean |delta|")
    print("here is anywhere near that, the metric cannot carry the conclusion.")


if __name__ == "__main__":
    main()
