import sys
sys.path.insert(0, '/app')
APPLY = "--apply" in sys.argv
from models.db import Session, Entity, EntityAlias
# Hand-reviewed. Explicit rather than heuristic: a heuristic flagged
# "anthropologie" (the retailer) for merging into "anthropology" and spared
# "ovarie" and "commoditie", so the shape of the word is not enough.
TAILS = {
 "casualtie":"casualty","primarie":"primary","batterie":"battery",
 "universitie":"university","theorie":"theory","vulnerabilitie":"vulnerability",
 "utilitie":"utility","propertie":"property","agencie":"agency",
 "companie":"company","royaltie":"royalty","galaxie":"galaxy",
 "facilitie":"facility","libertie":"liberty","subsidie":"subsidy",
 "commoditie":"commodity","accessorie":"accessory","ovarie":"ovary",
 "industrie":"industry","categorie":"category","countrie":"country",
 "citie":"city","storie":"story","policie":"policy","familie":"family",
 "technologie":"technology","strategie":"strategy","injurie":"injury",
 "dutie":"duty","bodie":"body","babie":"baby","studie":"study",
 "entitie":"entity","abilitie":"ability","opportunitie":"opportunity",
 "communitie":"community","authoritie":"authority","anomalie":"anomaly",
 "therapie":"therapy","allergie":"allergy","surgerie":"surgery",
 "deliverie":"delivery","discoverie":"discovery",
 "recoverie":"recovery","territorie":"territory","factorie":"factory",
 "militarie":"military","penaltie":"penalty","treatie":"treaty",
 "boundarie":"boundary","emergencie":"emergency","currencie":"currency",
 "efficiencie":"efficiency","deficiencie":"deficiency","specie":"species",
}
s = Session()
plan = []
for e in s.query(Entity).filter(Entity.canonical.like('%ie')).all():
    parts = e.canonical.rsplit(" ", 1)
    last = parts[-1]
    if last not in TAILS:
        continue
    target = (parts[0] + " " + TAILS[last]) if len(parts) == 2 else TAILS[last]
    plan.append((e, target))
print(f"{len(plan)} corrupted entities to merge\n")
merged = renamed = 0
for e, target in sorted(plan, key=lambda x: -(x[0].mention_count or 0)):
    dst = s.query(Entity).filter(Entity.canonical == target).first()
    act = "MERGE into" if dst else "RENAME to"
    print(f"   {e.mention_count or 0:4d}  {e.canonical!r:40s} {act} {target!r}")
    if not APPLY:
        continue
    if not s.query(EntityAlias).filter(EntityAlias.variant == e.canonical).first():
        s.add(EntityAlias(variant=e.canonical, canonical=target,
                          source="manual", status="active"))
    if dst:
        dst.mention_count = (dst.mention_count or 0) + (e.mention_count or 0)
        if not dst.home_topic and e.home_topic:
            dst.home_topic = e.home_topic
        s.delete(e); merged += 1
    else:
        e.canonical = target; renamed += 1
if APPLY:
    s.commit(); print(f"\napplied: {merged} merged, {renamed} renamed")
else:
    print("\ndry run - pass --apply")
s.close()
