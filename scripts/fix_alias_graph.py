#!/usr/bin/env python3
"""Make alias resolution consistent: no self-loops, no cycles, no chains.

`resolve_entity` does ONE lookup. So an alias graph with chains resolves two
spellings of the same subject to different canonicals, which splits entity
overlap - the quantity `_days_running` and `_cross_day_grouping` both threshold
on, and the key preferences are stored under.

Three defects, all measured on the live table (524 entries):

  chains     19. `secretary rubio -> rubio -> marco rubio` resolves to the
             MIDDLE, so "Senator Rubio" and "Rubio" land on different canonicals.
  cycles      3 genuine two-way pairs - `altman <-> sam altman`,
             `alexandria ocasio-cortez <-> aoc`, `ai music <-> ai-generated
             music`. Resolution is then order-dependent and incoherent.
  self-loops 10 entries mapping a name to itself (`fifa -> fifa`). Harmless but
             they hide real entries in review.

The two-way case is broken by keeping the direction that points at the canonical
with MORE mentions, which is the one the corpus actually uses.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    from models.db import Entity, EntityAlias, get_session
    s = get_session()
    ments = {e.canonical: (e.mention_count or 0) for e in s.query(Entity).all()}
    rows = [r for r in s.query(EntityAlias).all()
            if r.status in ("active", "approved")]
    tgt = {r.variant: r.canonical for r in rows}

    selfloop, broke, collapsed = [], [], []
    for r in rows:
        if r.variant == r.canonical:
            selfloop.append(r)

    # cycles: keep the arrow pointing at the better-attested name
    seen = set()
    for r in rows:
        if r in selfloop:
            continue
        back = tgt.get(r.canonical)
        if back == r.variant and (r.variant, r.canonical) not in seen:
            seen.add((r.variant, r.canonical))
            seen.add((r.canonical, r.variant))
            if ments.get(r.canonical, 0) >= ments.get(r.variant, 0):
                loser = next((x for x in rows if x.variant == r.canonical
                              and x.canonical == r.variant), None)
            else:
                loser = r
            if loser is not None:
                broke.append(loser)

    dead = {id(x) for x in selfloop} | {id(x) for x in broke}
    live = {r.variant: r.canonical for r in rows if id(r) not in dead}
    for r in rows:
        if id(r) in dead:
            continue
        end, hops = r.canonical, 0
        while end in live and live[end] != end and hops < 8:
            end = live[end]
            hops += 1
        if end != r.canonical:
            collapsed.append((r, end))

    print(f"{len(rows)} active/approved aliases")
    print(f"  self-loops to delete : {len(selfloop)}")
    print(f"  cycle arrows to drop : {len(broke)}")
    for x in broke:
        print(f"     {x.variant!r} -> {x.canonical!r} "
              f"(keeping the other direction)")
    print(f"  chains to collapse   : {len(collapsed)}")
    for r, end in collapsed[:12]:
        print(f"     {r.variant!r} -> {r.canonical!r}  becomes  -> {end!r}")

    if not a.apply:
        print("\ndry run - pass --apply to write")
        return
    for x in selfloop + broke:
        x.status = "rejected"
    for r, end in collapsed:
        r.canonical = end
    s.commit()
    print(f"\nrejected {len(selfloop)} self-loops and {len(broke)} cycle arrows, "
          f"collapsed {len(collapsed)} chains")


if __name__ == "__main__":
    main()
