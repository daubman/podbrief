#!/usr/bin/env python3
"""Full accounting of an episode: what shipped, what did not, and why.

Every story that reaches the funnel gets a UserStoryScore row, and
`exclusion_reason` carries the stage that dropped it. Before that column
existed the only record of an exclusion was the story's absence, and a whole
section could vanish with nothing to read afterwards.

This prints the two views that answer different questions:

  --funnel   where the day's stories went, per stage, with the topics each
             stage drained. Answers "why was there no us_news this morning".
  --episode  what actually shipped, per chapter, per story, with segment word
             counts and the source material each segment had to work with.
             Answers "why was that story three sentences long".

A short segment is only a defect when the source was there and went unused, so
the length column is printed NEXT TO the body/summary sizes rather than alone.

    python3 scripts/review_episodes.py --date 2026-09-06 --funnel
    python3 scripts/review_episodes.py --episode 380
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Under this many words a segment is worth looking at - measured: of 600 shipped
# segments 212 came in under 50 words and merely restated the headline.
SHORT_SEGMENT_WORDS = 50
# Below this a stored body is a teaser, not the article (see article_cache).
THIN_BODY_CHARS = 400


def funnel(date):
    from models.db import (Story, User, UserStoryScore,
                           get_session)
    s = get_session()
    try:
        total = s.query(Story).filter(Story.episode_date == date).count()
        print(f"\n=== FUNNEL {date} - {total} stories fetched ===")
        users = {u.id: u.name for u in s.query(User).all()}
        rows = (s.query(UserStoryScore.user_id, UserStoryScore.exclusion_reason,
                        Story.topic, Story.title, Story.base_score,
                        Story.article_text, Story.summary, Story.id)
                 .join(Story, UserStoryScore.story_id == Story.id)
                 .filter(Story.episode_date == date).all())
        by_user = collections.defaultdict(list)
        for r in rows:
            by_user[r[0]].append(r)

        for uid, urows in sorted(by_user.items()):
            print(f"\n-- {users.get(uid, uid)} ({len(urows)} judged) --")
            stages = collections.Counter(r[1] or "INCLUDED" for r in urows)
            for stage, n in stages.most_common():
                pct = 100 * n / max(len(urows), 1)
                topics = collections.Counter(
                    r[2] for r in urows if (r[1] or "INCLUDED") == stage)
                top = ", ".join(f"{t}:{c}" for t, c in topics.most_common(5))
                print(f"  {n:5d} ({pct:4.1f}%)  {stage:22s} {top}")

            # A topic that entered the day with material and shipped NOTHING is
            # the failure the listener actually notices.
            shipped = collections.Counter(
                r[2] for r in urows if not r[1])
            entered = collections.Counter(r[2] for r in urows)
            empty = [(t, n) for t, n in entered.items()
                     if n >= 3 and shipped.get(t, 0) == 0]
            if empty:
                print("  TOPICS DRAINED TO ZERO (had >=3 candidates, shipped 0):")
                for t, n in sorted(empty, key=lambda x: -x[1]):
                    who = collections.Counter(
                        r[1] for r in urows if r[2] == t and r[1])
                    print(f"      {t:26s} {n:3d} candidates -> "
                          + ", ".join(f"{k}:{v}" for k, v in who.most_common(3)))
    finally:
        s.close()


def episode(ep_id):
    from models.db import (Episode, Source, Story, StorySegment, User,
                           decompress_text, get_session)
    s = get_session()
    try:
        e = s.get(Episode, ep_id)
        if not e:
            sys.exit(f"No episode {ep_id}")
        u = s.get(User, e.user_id)
        ch = e.chapters
        if isinstance(ch, str):
            ch = json.loads(ch)
        # `used_story_ids` IS the narrated set - but it is stored as a JSON
        # STRING, so len() on it returns a character count (357 for a 51-story
        # episode). Parse it. UserStoryScore cannot stand in for this: it is
        # keyed (user_id, story_id) with no episode dimension, so on a two-run
        # day the later run's verdict overwrites the earlier one.
        ids = e.used_story_ids
        if isinstance(ids, str):
            ids = json.loads(ids or "[]")
        ids = list(ids or [])
        print(f"\n=== EP{e.id} {e.date} seq={e.sequence} "
              f"{u.name if u else e.user_id} "
              f"{(e.duration_seconds or 0)/60:.1f}min  {len(ids)} narrated ===")

        segs = {x.story_id: x for x in s.query(StorySegment)
                .filter(StorySegment.story_id.in_(ids)).all()} if ids else {}
        stories = {x.id: x for x in s.query(Story)
                   .filter(Story.id.in_(ids)).all()} if ids else {}

        by_topic = collections.defaultdict(list)
        for sid in ids:
            st = stories.get(sid)
            if st:
                by_topic[st.topic].append(st)

        order = [c.get("topic") for c in (ch or [])
                 if c.get("topic") not in (None, "intro", "signoff")]
        for t in list(by_topic):
            if t not in order:
                order.append(t)

        short, total_words = [], 0
        for t in order:
            items = by_topic.get(t) or []
            if not items:
                continue
            print(f"\n  [{t}]  {len(items)} stories")
            for st in items:
                seg = segs.get(st.id)
                w = seg.word_count if seg else 0
                total_words += w or 0
                body = len(decompress_text(st.article_text) or "")
                summ = len(st.summary or "")
                src = s.get(Source, st.source_id) if st.source_id else None
                flag = ""
                if w and w < SHORT_SEGMENT_WORDS:
                    flag = " <-SHORT+SOURCE" if body > 1500 else " <-short"
                    short.append((st, w, body, src.name if src else "?"))
                print(f"    {w:4d}w  body={body:5d} sum={summ:4d} "
                      f"score={st.base_score or 0:.2f} "
                      f"[{(src.name if src else '?')[:20]:20s}] "
                      f"{(st.title or '')[:58]}{flag}")

        print(f"\n  total narrated words: {total_words}")
        if short:
            print(f"\n  SHORT SEGMENTS ({len(short)}):")
            for st, w, body, srcname in sorted(short, key=lambda x: x[1]):
                verdict = ("SOURCE WAS AVAILABLE - prompt/segment defect"
                           if body > 1500 else
                           "no source - fetch/publisher problem"
                           if body < THIN_BODY_CHARS else "teaser only")
                print(f"    {w:3d}w body={body:5d} [{srcname[:18]:18s}] "
                      f"{(st.title or '')[:44]} :: {verdict}")
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--funnel", action="store_true")
    ap.add_argument("--episode", type=int)
    a = ap.parse_args()
    if a.funnel:
        if not a.date:
            sys.exit("--funnel needs --date")
        funnel(a.date)
    if a.episode:
        episode(a.episode)
    if not a.funnel and not a.episode:
        ap.print_help()


if __name__ == "__main__":
    main()
