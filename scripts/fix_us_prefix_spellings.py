"""Merge entities that differ ONLY in how the US qualifier is spelled.

"U.S. Military", "US Military" and "United States Military" are one institution
spelled three ways, and each became its own entity row. Measured 2026-09-16:
**54 concepts split across 121 prefixed spellings holding 622 mentions** -
military (37/33/12), treasury (67/3), navy (46/13), postal service (19/14/9),
house of representatives (16/12/3), government (22/10/6), us open (32/4).

The listener flagged the visible symptom ("United States Senate vs Senate topic
chips?") but the cost is not cosmetic: mentions never accumulate, `_days_running`
sees no overlap between two outlets covering one thread, and preference learning
keys off whichever spelling that outlet happened to use.

SAFE BY CONSTRUCTION, and this is the only reason it can run in bulk. Every
spelling in a group already carries the SAME qualifier, so rewriting the
spelling cannot change the referent. The sibling idea - stripping the qualifier
so "us military" joins bare "military" - is NOT done here and must not be: it
would merge "us inflation" into "inflation" (111 mentions, a different claim)
and "us mexico border" into "mexico border". That set needs hand review.

This is the same defect class as `scripts/fix_ies_plurals.py` and the
hyphenation collapse in `normalize_entity`, and the same remedy: fix the
resolution layer (`_US_SPELLING`) so new extractions converge, then backfill the
rows that predate it.
"""
import re
import sys

sys.path.insert(0, '/app')
APPLY = "--apply" in sys.argv

from models.db import Entity, EntityAlias, Session  # noqa: E402
from pipeline.entities import _get_all_aliases  # noqa: E402


def _resolve_target(name):
    """Alias lookup ONLY - deliberately not normalize_entity.

    normalize_entity singularises when its input looks like a common noun, and
    these canonicals are lowercase, so it inferred one: "us house of
    representatives" came out "us house of representative" and "u.s. stocks"
    came out "us stock". Names are not plurals. The alias table is the only
    mapping wanted here.
    """
    al = _get_all_aliases()
    seen = set()
    while name in al and name not in seen:
        seen.add(name)
        name = al[name]
    return name

# Mirrors pipeline.entities._US_SPELLING. Bare "usa " is excluded on purpose:
# it would turn "USA Today" into "Today".
PREF = re.compile(r"^(?:united\s+states|u\.\s*s\.?)\s+")

s = Session()
plan = []
for e in s.query(Entity).all():
    m = PREF.match(e.canonical or "")
    if not m:
        continue
    rest = (e.canonical[m.end():]).strip()
    if not rest:
        continue
    # Run the target through the alias table. "us senate" is itself a VARIANT
    # pointing at "senate", so renaming to it would strand the 19 mentions a
    # second time - the row would exist at a name nothing resolves to.
    target = _resolve_target("us " + rest)
    if target and target != e.canonical:
        plan.append((e, target))

print(f"{len(plan)} entities carry a non-canonical US spelling\n")
merged = renamed = 0
moved = 0
for e, target in sorted(plan, key=lambda x: -(x[0].mention_count or 0)):
    dst = s.query(Entity).filter(Entity.canonical == target).first()
    if dst is not None and dst.id == e.id:
        continue
    act = f"MERGE into {target!r}" if dst else f"RENAME to {target!r}"
    print(f"   {e.mention_count or 0:4d}  {e.canonical!r:46s} {act}")
    if not APPLY:
        continue
    # The alias makes the old spelling resolve even where it is still stored on
    # a Story.entities list, so no story row has to be rewritten.
    if not s.query(EntityAlias).filter(EntityAlias.variant == e.canonical).first():
        s.add(EntityAlias(variant=e.canonical, canonical=target,
                          source="manual", status="active"))
    if dst:
        dst.mention_count = (dst.mention_count or 0) + (e.mention_count or 0)
        if not dst.home_topic and e.home_topic:
            dst.home_topic = e.home_topic
        if not dst.description and e.description:
            dst.description = e.description
        # A watched entity must not lose its watch by being merged away.
        if getattr(e, "watched", False):
            dst.watched = True
        moved += e.mention_count or 0
        s.delete(e)
        merged += 1
    else:
        e.canonical = target
        renamed += 1

if APPLY:
    s.commit()
    print(f"\napplied: {merged} merged ({moved} mentions consolidated), "
          f"{renamed} renamed")
else:
    print("\ndry run - pass --apply")
s.close()
