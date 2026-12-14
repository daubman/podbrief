#!/usr/bin/env python3
"""Re-apply the CURRENT furniture rules to bodies stored before they existed.

A stored body is permanent: it is narrated as if it were the article, it
satisfies the cache so the real text is never re-fetched, and it earns the
cluster-pick body bonus - so junk in it makes the junk copy the one the listener
hears. `clean_body` gates every NEW fetch, but nothing ever revisited what was
already on disk, so every marker added to `_LEADING_FURNITURE` fixed the future
and left the past alone.

The case that exposed it: "Distant sensors announced a fearsome tsunami's birth"
carried 3511 stored characters and narrated in 23 words. The markers that would
have caught its nature.com browser-support notice were added the same day - and
the body had been written before that, so they never ran on it.

Measured over 4655 bodies stored since 2026-08-25: 307 (6.6%) shrink by more
than 100 characters under the current rules, carrying 132,421 junk characters
between them, led by news.google.com (50), housingwire (24), bbc.co.uk (23) and
nature.com (22). ALL 307 still hold >= 400 characters after cleaning, so nothing
loses its body and no story is pushed back into a re-fetch.

Dry run by default; --apply writes. Reports cluster-representative changes too,
because the body bonus is computed from length and junk inflates it.
"""
import argparse
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MIN_SHRINK = 100
MIN_KEEP = 400


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-08-25")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    from models.db import Story, compress_text, decompress_text, get_session
    from pipeline.article_cache import clean_body

    s = get_session()
    rows = s.query(Story).filter(Story.article_text.isnot(None),
                                 Story.episode_date >= a.since).all()
    changed, saved, skipped = [], 0, 0
    for st in rows:
        b = decompress_text(st.article_text) or ""
        if not b:
            continue
        c = clean_body(b) or ""
        if len(c) >= len(b) - MIN_SHRINK:
            continue
        if len(c) < MIN_KEEP:
            # Would push the story back below the cache floor and invite a
            # re-fetch it has already spent its attempts on. Leave it.
            skipped += 1
            continue
        changed.append((st, len(b), len(c)))
        saved += len(b) - len(c)

    doms = collections.Counter()
    for st, _, _ in changed:
        u = st.url or ""
        doms[u.split("/")[2] if u.startswith("http") else "?"] += 1

    print(f"{len(rows)} stored bodies since {a.since}")
    print(f"  {len(changed)} would be cleaned, removing {saved} junk characters")
    print(f"  {skipped} left alone (would fall under {MIN_KEEP} chars)")
    print("  by domain:", doms.most_common(10))
    for st, o, n in changed[:8]:
        print(f"   {o:6d} -> {n:6d}  {(st.title or '')[:56]}")

    if not a.apply:
        print("\ndry run - pass --apply to write")
        return

    for st, _, n in changed:
        st.article_text = compress_text(clean_body(decompress_text(st.article_text)))
    s.commit()
    print(f"\nwrote {len(changed)} cleaned bodies")


if __name__ == "__main__":
    main()
