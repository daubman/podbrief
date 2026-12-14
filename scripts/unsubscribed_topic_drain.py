import sys
sys.path.insert(0, '/app')
from collections import Counter
from models.db import Session, Story, Source, TopicWeight
s = Session()
subs = {t.topic for t in s.query(TopicWeight).filter(TopicWeight.weight > 0).all()}
srct = {r.id: r.topic for r in s.query(Source).all()}
moved = Counter(); kept = 0; lost = 0
for st in s.query(Story).filter(Story.episode_date >= "2026-09-01").all():
    origin = srct.get(st.source_id)
    if origin not in subs:      # source topic nobody wants - never fetched anyway
        continue
    if st.topic in subs:
        kept += 1
    else:
        lost += 1
        moved[(origin, st.topic)] += 1
print("Stories fetched from a SUBSCRIBED source topic since 2026-09-01:")
print(f"   {kept} stayed in a subscribed topic")
print(f"   {lost} were reclassified INTO a topic nobody subscribes to -> never narrated\n")
print("biggest drains:")
for (a, b), n in moved.most_common(14):
    print(f"   {n:5d}  {a:24s} -> {b}")
print("\nunsubscribed destination totals:")
dest = Counter()
for (a, b), n in moved.items(): dest[b] += n
for b, n in dest.most_common(10): print(f"   {n:5d}  {b}")
s.close()
