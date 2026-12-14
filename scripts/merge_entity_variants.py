import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APPLY = "--apply" in sys.argv
from models.db import Session, Entity, EntityAlias
from pipeline.entities import resolve_entity
s = Session()
by = {e.canonical: e for e in s.query(Entity).all()}

plan = []          # (variant, canonical, why)
def add(v, c, why):
    if v == c or v not in by and not s.query(EntityAlias).filter(EntityAlias.variant==v).first():
        if v not in by: return
    if resolve_entity(v) == resolve_entity(c): return
    plan.append((v, c, why))

# 1. Leading "the" - the remainder is already a known entity. The existing strip
#    only fires when the remainder is a known ALIAS, which is why 34 survived.
# Words that mean something different with and without the article: "the Office"
# is a sitcom and an office is a room; "the West" is a geopolitical bloc.
THE_EXCLUDE = {"office", "park", "pit", "west", "crown", "voice", "wire",
               "bachelor", "circle", "view", "hill", "beach", "bay"}
for c, e in list(by.items()):
    if c.startswith("the ") and c[4:] in by and c[4:] not in THE_EXCLUDE:
        a, b = c, c[4:]
        # canonical = whichever the corpus uses more
        keep, drop = (a, b) if (by[a].mention_count or 0) > (by[b].mention_count or 0) else (b, a)
        add(drop, keep, "leading 'the'")

# 2. "X of Y" vs "Y X" - only when BOTH already exist, which is the signal that
#    they are the same thing rather than a coincidence of word order.
#
#    UNIVERSITIES ARE EXCLUDED. "X University" and "University of X" are
#    routinely DIFFERENT institutions: Washington University is in St Louis and
#    the University of Washington is in Seattle; Miami University is in Ohio and
#    the University of Miami is in Florida; York University is in Toronto and
#    the University of York is in England. The word-order rule is exactly wrong
#    for this class.
SWAP_EXCLUDE = {"university", "college", "school", "institute"}
for c, e in list(by.items()):
    w = c.split()
    if len(w) == 3 and w[1] == "of" and not SWAP_EXCLUDE & set(w):
        alt = f"{w[2]} {w[0]}"
        if alt in by:
            keep, drop = (c, alt) if (e.mention_count or 0) >= (by[alt].mention_count or 0) else (alt, c)
            add(drop, keep, "'X of Y' word order")

# 3. Ampersand
for c, e in list(by.items()):
    if " & " in c:
        alt = c.replace(" & ", " and ")
        if alt in by:
            keep, drop = (c, alt) if (e.mention_count or 0) >= (by[alt].mention_count or 0) else (alt, c)
            add(drop, keep, "ampersand")

# 4. UK, hand-decided: one country, four rows, 380 mentions.
for v in ("uk", "u.k.", "britain", "great britain"):
    add(v, "united kingdom", "UK variant (hand-decided)")

# 5. Domain TLD stripping: <brand>.<tld> when <brand> already exists as an entity.
# Standalone brands where the domain IS the primary company name are excluded.
DOMAIN_EXCLUDE = {"crypto.com", "phys.org", "cal.com", "booking.com", "hotels.com", "realtor.com"}
DOMAIN_TLDS = (".com", ".org", ".net", ".io", ".ai", ".co")
for c, e in list(by.items()):
    if c in DOMAIN_EXCLUDE:
        continue
    for tld in DOMAIN_TLDS:
        if c.endswith(tld):
            base = c[:-len(tld)].strip()
            if base in by and base != c:
                keep, drop = (base, c) if (by[base].mention_count or 0) >= (e.mention_count or 0) else (c, base)
                add(drop, keep, f"domain suffix ({tld})")
            break

print(f"{len(plan)} merges planned\n")
tot = 0
for v, c, why in sorted(plan, key=lambda x: -((by[x[0]].mention_count or 0) if x[0] in by else 0)):
    vm = by[v].mention_count if v in by else 0
    cm = by[c].mention_count if c in by else 0
    tot += vm or 0
    print(f"   [{why:26s}] {v!r} ({vm}) -> {c!r} ({cm})")
print(f"\n{tot} mentions would be reunited")
if not APPLY:
    print("dry run - pass --apply"); s.close(); sys.exit()
merged = 0
for v, c, why in plan:
    if not s.query(EntityAlias).filter(EntityAlias.variant == v).first():
        s.add(EntityAlias(variant=v, canonical=c, source="manual", status="active"))
    src, dst = by.get(v), by.get(c)
    if src and dst and src.id != dst.id:
        dst.mention_count = (dst.mention_count or 0) + (src.mention_count or 0)
        if not dst.home_topic and src.home_topic: dst.home_topic = src.home_topic
        s.delete(src); merged += 1
s.commit(); print(f"\napplied: {merged} entity rows merged, {len(plan)} aliases")
s.close()
