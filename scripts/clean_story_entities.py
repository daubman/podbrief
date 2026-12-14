#!/usr/bin/env python3
"""Re-apply the CURRENT entity rules to entity lists already stored on stories.

Same shape of gap as the stored article bodies: `_enrich_missed_entities` now
dedupes AFTER the word lookup appends and drops blocked names, but everything
written before that fix keeps what it was given. A stored entity list is what the
UI renders as chips, what a rating attaches a preference to, and one of the
inputs to entity overlap.

Measured over 15,207 stories since 2026-08-25: 2,522 (17%) carry a BLOCKED name
as a chip - led by "artificial intelligence" (400), "AI" (267), "cybersecurity"
(217), "finance" (111) - and 930 carry a duplicate that survives resolution,
such as the ["Taylor Haylett", "Taylor", "Taylor"] both episodes of 2026-09-11
shipped.

SCOPE, measured rather than assumed. This is a CHIP and PREFERENCE fix, not a
link-quality fix. `_cross_day_grouping` could in principle clear its two-distinct
-entity bar on a blocked name, which would manufacture false priors - but tested
against all 7,395 judged links, exactly ONE depends on a blocked entity to
qualify. So this does not measurably change cross-day linking and must not be
credited with doing so.

Dry run by default; --apply writes.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-08-01")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    from models.db import Story, get_session
    from pipeline.entities import (_get_blocked_entities, dedupe_entities,
                                   normalize_entity)

    s = get_session()
    blocked = _get_blocked_entities()
    rows = s.query(Story).filter(Story.entities.isnot(None),
                                 Story.episode_date >= a.since).all()
    changed, dropped = 0, collections.Counter()
    for st in rows:
        v = st.entities
        if isinstance(v, str):
            try:
                v = json.loads(v or "[]")
            except Exception:
                continue
        if not v:
            continue
        out = [e for e in dedupe_entities(v)
               if normalize_entity(e) not in blocked]
        if out == list(v):
            continue
        for e in v:
            if normalize_entity(e) in blocked:
                dropped[e] += 1
        changed += 1
        if a.apply:
            st.entities = json.dumps(out) if isinstance(st.entities, str) else out
    if a.apply:
        s.commit()

    print(f"{len(rows)} stories with entities since {a.since}")
    print(f"  {changed} would change" if not a.apply else f"  {changed} rewritten")
    print("  most-dropped blocked chips:", dropped.most_common(12))
    if not a.apply:
        print("\ndry run - pass --apply to write")


if __name__ == "__main__":
    main()
