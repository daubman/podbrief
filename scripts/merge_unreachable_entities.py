#!/usr/bin/env python3
"""Merge Entity rows that nothing can ever resolve to.

`normalize_entity` is the only way a mention reaches an Entity row. When it
changed - hyphens collapsed to spaces on 2026-09-03, aliases added since - rows
created under the OLD spelling became unreachable: nothing normalizes to them,
so their mentions stop accumulating, their home_topic never applies, and a
second row quietly accrues the same subject.

That is why "GLP-1" and "GLP-1 drugs" appear as two chips on one story, and why
`glp-1` holds `home_topic=glp1_weight_loss` with 20 mentions while the live row
`glp 1` holds 20 mentions and NO home topic.

REACHABILITY IS NOT `normalize_entity(canonical) == canonical`. Canonicals are
stored lowercase, and the plural stripper is deliberately case-sensitive -
`proper = e[:1].isupper()` - so feeding a stored canonical back in mangles names
the function protects when they arrive properly cased. Testing that way flagged
2264 rows including `massachusetts -> massachusett` and `los angeles -> los
angele`, which are perfectly reachable from "Massachusetts" and "Los Angeles".
A row is unreachable only when NO plausible casing normalizes back to it: 735
rows, of which 198 have a live row already holding the target.

Two causes, one fix:
  hyphen orphans      glp-1, covid-19, self-hosting, how-to geek, open-source
  alias-superseded    altman -> sam altman, american express -> amex

HOME TOPIC CONFLICTS ARE CLEARED, NOT PICKED. `covid-19` carries us_news and
`covid 19` carries longevity_health. A subject that two rows disagree about is
the multi-topic case this codebase already documents as needing NO home_topic -
picking the higher-mention side would force reclassification on a guess.

Dry run by default; --apply writes.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def target_of(canonical, N):
    """Where a mention of this name actually lands."""
    for cand in (canonical, canonical.title(), canonical.upper()):
        t = N(cand)
        if t == canonical:
            return None            # reachable, nothing to do
    return N(canonical.title()) if N(canonical.title()) != canonical else N(canonical)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    from models.db import Entity, UserPreference, get_session
    from pipeline.entities import normalize_entity as N

    s = get_session()
    ents = s.query(Entity).all()
    by = {e.canonical: e for e in ents}

    merges, renames, conflicts = [], [], []
    for e in ents:
        t = target_of(e.canonical, N)
        if not t or t == e.canonical:
            continue
        tgt = by.get(t)
        if tgt is None:
            renames.append((e, t))
        elif tgt.id != e.id:
            merges.append((e, tgt))
            if e.home_topic and tgt.home_topic and e.home_topic != tgt.home_topic:
                conflicts.append((e, tgt))

    print(f"{len(ents)} entities")
    print(f"  merge into an existing row : {len(merges)}")
    print(f"  rename (no target row yet) : {len(renames)}")
    print(f"  home_topic conflicts       : {len(conflicts)} (will be CLEARED)")
    for e, t in conflicts[:8]:
        print(f"     {e.canonical} ({e.home_topic}) vs {t.canonical} ({t.home_topic})")
    print("\n  largest merges:")
    for e, t in sorted(merges, key=lambda p: -(p[0].mention_count or 0))[:10]:
        print(f"     {e.canonical:28s} m={(e.mention_count or 0):4d} -> "
              f"{t.canonical:24s} m={(t.mention_count or 0):4d}")

    if not a.apply:
        print("\ndry run - pass --apply to write")
        return

    # Preferences follow the entity, or a listener's learned score is stranded
    # on a name nothing resolves to. 142 preference rows are keyed that way.
    pref_moved = 0
    for e, t in merges:
        for p in s.query(UserPreference).filter(
                UserPreference.dimension == "entity",
                UserPreference.key == e.canonical).all():
            existing = s.query(UserPreference).filter(
                UserPreference.user_id == p.user_id,
                UserPreference.dimension == "entity",
                UserPreference.key == t.canonical).first()
            if existing:
                existing.score = ((existing.score or 0) * (existing.mass or 1)
                                  + (p.score or 0) * (p.mass or 1)) / max(
                                      (existing.mass or 1) + (p.mass or 1), 1)
                existing.mass = (existing.mass or 0) + (p.mass or 0)
                existing.count = (existing.count or 0) + (p.count or 0)
                existing.explicit_count = ((existing.explicit_count or 0)
                                           + (p.explicit_count or 0))
                s.delete(p)
            else:
                p.key = t.canonical
            pref_moved += 1

    for e, t in merges:
        t.mention_count = (t.mention_count or 0) + (e.mention_count or 0)
        if e.home_topic and t.home_topic and e.home_topic != t.home_topic:
            t.home_topic = None
        elif e.home_topic and not t.home_topic:
            t.home_topic = e.home_topic
        if e.entity_type and not t.entity_type:
            t.entity_type = e.entity_type
        if getattr(e, "watched", False):
            t.watched = True
        if e.last_seen and (not t.last_seen or e.last_seen > t.last_seen):
            t.last_seen = e.last_seen

    # Two passes: SQLAlchemy flushes a rename before the deletes, which trips
    # the UNIQUE constraint on canonical when a rename targets a name still held
    # by a row queued for deletion.
    for e, _ in merges:
        s.delete(e)
    s.flush()
    for e, t in renames:
        e.canonical = t
    s.commit()
    print(f"\nmerged {len(merges)}, renamed {len(renames)}, "
          f"moved {pref_moved} preference rows")


if __name__ == "__main__":
    main()
