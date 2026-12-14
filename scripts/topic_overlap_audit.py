import sys, json
sys.path.insert(0, '/app')
from collections import defaultdict, Counter
from models.db import Session, Story, TopicWeight
s = Session()
subs = {}
for t in s.query(TopicWeight).all():
    subs.setdefault(t.topic, {})[t.user_id] = t.weight
# entity fingerprint per topic
ents = defaultdict(Counter)
vol = Counter()
for st in s.query(Story).filter(Story.episode_date >= "2026-09-01",
                                Story.entities.isnot(None)).all():
    e = st.entities
    if isinstance(e, str):
        try: e = json.loads(e)
        except Exception: continue
    vol[st.topic] += 1
    for x in (e or []): ents[st.topic][str(x).lower()] += 1
def jac(a, b):
    A = {k for k, c in ents[a].items() if c >= 2}
    B = {k for k, c in ents[b].items() if c >= 2}
    if not A or not B: return 0.0
    return len(A & B) / len(A | B)
tops = [t for t in ents if vol[t] >= 20]
pairs = []
for i, a in enumerate(tops):
    for b in tops[i+1:]:
        j = jac(a, b)
        if j >= 0.05: pairs.append((j, a, b))
pairs.sort(reverse=True)
print("TOPIC PAIRS sharing the most entity vocabulary (Jaccard, entities seen 2+ times)")
print(f"{'jaccard':>8s}  {'topic A':24s} {'vol':>5s}  {'topic B':24s} {'vol':>5s}  subscribed")
for j, a, b in pairs[:16]:
    sa = "+".join(str(u) for u, w in sorted(subs.get(a, {}).items()) if w and w > 0) or "-"
    sb = "+".join(str(u) for u, w in sorted(subs.get(b, {}).items()) if w and w > 0) or "-"
    print(f"{j:8.3f}  {a:24s} {vol[a]:5d}  {b:24s} {vol[b]:5d}  u{sa} / u{sb}")
print("\nTHIN subscribed topics (under 30 stories since 09-01):")
for t, w in sorted(subs.items()):
    if vol[t] < 30 and any(x and x > 0 for x in w.values()):
        ws = ", ".join(f"u{u}={x}" for u, x in sorted(w.items()) if x and x > 0)
        print(f"   {t:26s} {vol[t]:4d} stories   {ws}")
s.close()
