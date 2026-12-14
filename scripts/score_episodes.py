#!/usr/bin/env python3
"""Score every narrated story over a window and surface the ones worth judging.

Reading 500 rows by hand does not happen, and skimming them finds whatever is at
the top. This computes the signals that have actually predicted a defect in this
project and ranks by them, so the hand review goes where the evidence is:

  STARVED   a short segment DESPITE a substantial stored body. The measured
            defect line is <=70 words with >=1500 chars of source; below 50
            words with <400 chars is a SOURCE problem, not a writing one, and
            is counted separately so the two never get conflated again.
  THIN      shipped on almost no material at all - under 400 chars of body and
            a summary too short to carry a segment.
  LOWSCORE  narrated at base_score <= 0.2. Not wrong on its own, but it is what
            "why was this in my episode" usually turns out to be.
  NEARDUP   two narrated stories in the SAME episode sharing >=4 title words.
            Zero of these existed when last measured; a non-zero count is a
            dedup regression.
  LONG      over 200 words, the ceiling that "too long" complaints clustered at.

Everything is computed from stored state - no LLM, no network - so it can be run
on every episode after every batch.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

STARVED_WORDS = 70
STARVED_BODY = 1500
THIN_BODY = 400
LONG_WORDS = 200
LOW_SCORE = 0.2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True, help="YYYY-MM-DD")
    ap.add_argument("--out", default="/app/data/episode_scores.jsonl")
    a = ap.parse_args()

    from models.db import (Episode, Source, Story, StorySegment, User,
                           decompress_text, get_session)
    from pipeline.dedup import _normalize_title

    s = get_session()
    try:
        eps = (s.query(Episode).filter(Episode.date >= a.since)
                .order_by(Episode.id).all())
        rows, per_ep = [], []
        for e in eps:
            u = s.get(User, e.user_id)
            ids = e.used_story_ids
            if isinstance(ids, str):
                try:
                    ids = json.loads(ids or "[]")
                except Exception:
                    ids = []
            ids = list(ids or [])
            segs = {x.story_id: x for x in s.query(StorySegment)
                    .filter(StorySegment.story_id.in_(ids)).all()} if ids else {}
            sts = {x.id: x for x in s.query(Story)
                   .filter(Story.id.in_(ids)).all()} if ids else {}
            items = []
            for sid in ids:
                st, sg = sts.get(sid), segs.get(sid)
                if not st or not sg:
                    continue
                body = len(decompress_text(st.article_text) or "")
                src = s.get(Source, st.source_id) if st.source_id else None
                w = sg.word_count or 0
                flags = []
                if w <= STARVED_WORDS and body >= STARVED_BODY:
                    flags.append("STARVED")
                if body < THIN_BODY and len((st.summary or "").split()) < 45:
                    flags.append("THIN")
                if (st.base_score or 0) <= LOW_SCORE:
                    flags.append("LOWSCORE")
                if w > LONG_WORDS:
                    flags.append("LONG")
                items.append({
                    "episode_id": e.id, "listener": u.name if u else e.user_id,
                    "date": e.date, "story_id": sid, "title": st.title,
                    "topic": st.topic, "source": src.name if src else None,
                    "words": w, "body": body, "score": st.base_score or 0,
                    "flags": flags})
            # near-duplicates WITHIN one episode
            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    wa = _normalize_title(items[i]["title"] or "")
                    wb = _normalize_title(items[j]["title"] or "")
                    if not wa or not wb:
                        continue
                    ov = len(wa & wb)
                    if ov >= 4 and ov / min(len(wa), len(wb)) >= 0.6:
                        items[i]["flags"].append("NEARDUP")
                        items[j]["flags"].append("NEARDUP")
            rows.extend(items)
            per_ep.append((e.id, u.name if u else e.user_id, e.date, len(items),
                           sum(x["words"] for x in items)))
    finally:
        s.close()

    with open(a.out, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    print(f"{len(eps)} episodes, {len(rows)} narrated stories since {a.since}\n")
    print(f"{'EP':>5s} {'listener':8s} {'date':10s} {'n':>4s} {'words':>6s}")
    for eid, who, d, n, w in per_ep:
        print(f"{eid:5d} {str(who):8s} {d:10s} {n:4d} {w:6d}")

    counts = collections.Counter(f for r in rows for f in r["flags"])
    print(f"\nflag counts over {len(rows)} stories: {dict(counts)}")
    for flag in ("NEARDUP", "STARVED", "LONG", "LOWSCORE", "THIN"):
        sel = [r for r in rows if flag in r["flags"]]
        if not sel:
            continue
        print(f"\n--- {flag} ({len(sel)}) "
              + ("- worth judging by hand" if flag in ("NEARDUP", "STARVED",
                                                       "LONG") else
                 "- expected; shown for context"))
        for r in sorted(sel, key=lambda x: -x["score"])[:14]:
            print(f"   EP{r['episode_id']} {r['words']:4d}w body={r['body']:5d} "
                  f"s={r['score']:.2f} [{(r['topic'] or '')[:16]:16s}] "
                  f"{(r['title'] or '')[:52]}")
    print(f"\ndetail -> {a.out}")


if __name__ == "__main__":
    main()
