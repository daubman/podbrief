from pipeline.llm_usage import tagged
"""Demote foreign-domestic stories inside the geographic topics.

78 of the "irrelevant" flags were this one shape: a ferry sinking in Zimbabwe, a
mine collapse in the Central African Republic, a landslide in Guinea, an
Indonesian market fire. Al Jazeera alone accounts for 17 of them and world_news
for 38. The production rules contradict each other on exactly these stories -
EXCLUDE "foreign domestic issues with no global impact" against KEEP "stories
newsworthy even if disturbing (mass events, disasters)" - and the scorer rates
death tolls 0.90-0.95, so they arrive with a high score attached.

WHY THIS IS NOT IN THE RELEVANCE PROMPT. Two opposite edits were tested at
temperature 0 on ~880 real stories each. Adding a clarifying paragraph kept the
flagged disasters and newly excluded technology, wearables and homelab.
Narrowing the conflicting clause cut some right things and also beauty,
wearables, surrogacy and outdoor_activities. Both were disqualified by the same
criterion. Perturbing that prompt anywhere shifts attention off "the listener
chose these topics".

WHY IT IS ITS OWN CALL. The scorer already makes a batch call, so the flag could
have ridden along free. Measured at temperature 0 over 76 real stories, adding
that ONE output field left scores unchanged on only 73.7% and changed
better_topic on 14 of 76 (18%). A purely additive field moved routing it has no
business touching, so the flag is asked separately.

WHY A PENALTY AND NOT A FILTER. Measured on the M5 against a control of stories
the listeners rated +1: the flagged set is called foreign-domestic 53.9% of the
time against 12.5% for wanted stories (separation +0.414), and restricting to
the geographic topics lifts that to +0.467 while removing every animal_nature
error - a New Guinea snake is geographically foreign and topically WANTED. Even
gated it still misreads wanted geographic stories, including a Ukraine-war
strike that is plainly cross-border. A demotion survives that; a filter would
not.

AUDITED AFTER SHIPPING (2026-09-11, `scripts/geo_control_audit.py`). Re-measured
through this exact prompt at this exact temperature over ALL 216 stories either
listener rated +1: flagged 13 (6.0%) overall but only **2 of 32 (6.2%) inside
the geographic topics**, which is the only place the penalty is applied - half
the 12.5% this shipped on. The topic gate is carrying that: 11 of the 13 flags
land in animal_nature, science_discovery, finance, technology, music_tech and
longevity_health, where production never applies the penalty. The two that do
are foreign-domestic crime stories a listener liked ("the teenage hitmen
recruited to kill", "why Mexican cartels are increasingly using car bombs"), and
because this demotes rather than removes, a high-scoring one still ships.
"""
import json

from pipeline.llm import has_llm_key, llm_complete_json
from pipeline.progress import log

# Geography is the ONLY place this applies. A wildlife, science or industry
# story is judged on its subject, not its map position - that gate is what
# removed every animal_nature false positive in the measurement.
GEO_TOPICS = ("world_news", "us_news", "local_news")

# Subtracted from relevance_score, which is the ordering key both within a topic
# and for the topic's own ranking. Chosen to demote a story past its peers
# without removing it: at 1 in 8 wanted stories misread, removal is not safe.
GEO_PENALTY = 0.25

# One call, so a day's geographic stories are judged together and the cost is
# one request rather than one per story.
MAX_BATCH = 60

SCHEMA = {
    "type": "object",
    "properties": {
        "foreign_domestic_indices": {"type": "array",
                                     "items": {"type": "integer"}},
    },
    "required": ["foreign_domestic_indices"],
}

PROMPT = """A listener in the United States follows these topics: {topics}.

Identify which of the stories below are FOREIGN DOMESTIC - an event inside \
another country that does not reach this listener.

A story is foreign domestic only when ALL of these hold:
- it happened outside the United States
- it does not cross borders or change relations between countries
- it does not involve a company, institution, product or person the listener \
follows through the topics above
- its scale or cause is not exceptional; a casualty count alone is not exceptional
- it does not change a policy, a market, or how something is regulated

Anything inside the United States is NOT foreign domestic. Anything with \
cross-border consequence is NOT foreign domestic. When in doubt, leave it out.

Return the idx values of the foreign-domestic stories only.

Stories:
{stories}"""


def _subscribed_topics(user_id):
    from models.db import TopicWeight, get_session
    s = get_session()
    try:
        return ", ".join(sorted(
            t.topic for t in s.query(TopicWeight).filter(
                TopicWeight.user_id == user_id).all())) or "general news"
    finally:
        s.close()


@tagged("geo_filter")
def flag_foreign_domestic(stories, user_id):
    """Story ids judged foreign-domestic. Returns an empty set on any failure.

    Never raises: this is a ranking hint, and losing it must not fail an
    episode.

    Verdicts persist in GeoVerdict keyed (user_id, story_id, context_sig of
    the subscribed-topic list the prompt embeds), so a background tick can
    pre-judge the pool and a run only pays for stories scored since.
    """
    if not stories or not has_llm_key():
        return set()
    candidates = [s for s in stories if s.topic in GEO_TOPICS][:MAX_BATCH]
    if not candidates:
        return set()

    topics = _subscribed_topics(user_id)
    import hashlib as _hl
    context_sig = _hl.sha1(topics.encode()).hexdigest()

    judged = {}
    try:
        from models.db import get_session as _gs, GeoVerdict
        _vs = _gs()
        try:
            judged = {r.story_id: r.flagged
                      for r in _vs.query(GeoVerdict).filter(
                          GeoVerdict.user_id == user_id,
                          GeoVerdict.context_sig == context_sig,
                          GeoVerdict.story_id.in_(
                              [s.id for s in candidates]))}
        finally:
            _vs.close()
    except Exception as e:
        log(f"[Geo] verdict cache read failed, judging all: {e}")

    flagged = {sid for sid, f in judged.items() if f}
    unjudged = [s for s in candidates if s.id not in judged]

    if unjudged:
        listing = [{"idx": i, "title": s.title,
                    "summary": (s.summary or "")[:200]}
                   for i, s in enumerate(unjudged)]
        try:
            result = llm_complete_json(
                PROMPT.format(topics=topics,
                              stories=json.dumps(listing, indent=1)),
                schema=SCHEMA, max_tokens=800, temperature=0)
        except Exception as e:
            log(f"[Geo] foreign-domestic pass failed, skipping: {e}")
            result = None

        if result is not None:
            idx = {i for i in (result.get("foreign_domestic_indices") or [])
                   if isinstance(i, int) and 0 <= i < len(unjudged)}
            flagged |= {unjudged[i].id for i in idx}
            try:
                from models.db import (get_session as _gs2, GeoVerdict,
                                       run_with_lock_retry)
                new_rows = [(s.id, s.id in {unjudged[i].id for i in idx})
                            for s in unjudged]

                def _write_geo_verdicts():
                    vs = _gs2()
                    try:
                        _keys = {(r.story_id,) for r in vs.query(
                            GeoVerdict.story_id).filter(
                                GeoVerdict.user_id == user_id,
                                GeoVerdict.context_sig == context_sig,
                                GeoVerdict.story_id.in_(
                                    [k for k, _ in new_rows]))}
                        for sid, f in new_rows:
                            if (sid,) not in _keys:
                                vs.add(GeoVerdict(user_id=user_id,
                                                  story_id=sid,
                                                  context_sig=context_sig,
                                                  flagged=f))
                        # Verdicts only matter while the story could surface.
                        from datetime import (datetime as _d,
                                              timedelta as _t, timezone as _z)
                        vs.query(GeoVerdict).filter(
                            GeoVerdict.created_at <
                            _d.now(_z.utc) - _t(days=4)
                        ).delete(synchronize_session=False)
                        vs.commit()
                    finally:
                        vs.close()
                run_with_lock_retry(_write_geo_verdicts,
                                    log_label="geo_verdicts")
            except Exception as e:
                log(f"[Geo] verdict cache write skipped: {e}")

    # A pass that flags most of the pool is miscalibrated, not decisive. The
    # measured rate on stories the listeners actually disliked was 54%, so half
    # the geographic pool is already an outlier; above that, drop the result
    # rather than demote most of the world. Checked on the merged verdict set
    # so cached flags cannot exceed the guard by accumulation either.
    if len(flagged) > len(candidates) * 0.6:
        log(f"[Geo] MISCALIBRATED: flagged {len(flagged)}/{len(candidates)}, ignoring")
        return set()

    if flagged:
        log(f"[Geo] {len(flagged)}/{len(candidates)} geographic stories judged "
            f"foreign-domestic; demoting by {GEO_PENALTY}")
    return flagged


def reroute_reclassified(stories, flagged_ids, by_topic):
    """Send a flagged story back to world_news when its SOURCE belongs there.

    Measured since 2026-09-08: stories from a world_news SOURCE that the scorer
    reclassified INTO us_news and the geo filter then flagged foreign-domestic:
    4 flagged, 3 narrated, all 3 wrong (a Sydney sentencing, "Man rearrested
    after missing mum's remains found", a NSW ICAC hearing - all narrated in US
    News). The scorer's topic and the geo flag contradict each other on exactly
    these stories, and the source's own topic is the tiebreaker. The penalty
    alone does not save them because us_news chapters are thin.

    The story still takes GEO_PENALTY - it IS foreign-domestic; in world_news
    it competes on that footing. Returns how many moved.
    """
    moved_ids = []
    for s in stories:
        if s.id not in flagged_ids:
            continue
        if s.topic not in ("us_news", "local_news"):
            continue
        src = getattr(s, "source", None)
        if src is None or getattr(src, "topic", None) != "world_news":
            continue
        if s.topic in by_topic and s in by_topic[s.topic]:
            by_topic[s.topic].remove(s)
        # __dict__, not the ORM setter: if this object is ever attached to a
        # caller's session a plain assignment marks it dirty and the next
        # query autoflushes into a write transaction. The durable reroute is
        # written by id through our own session below.
        s.__dict__["topic"] = "world_news"
        by_topic.setdefault("world_news", []).append(s)
        moved_ids.append(s.id)
    if moved_ids:
        # Persist through a session of our own, exactly as apply_penalty does
        # for geo_demoted - the caller's objects are detached, so assigning to
        # them alone would never be committed.
        try:
            from models.db import Story as _S
            from models.db import get_session
            sess = get_session()
            try:
                for row in sess.query(_S).filter(_S.id.in_(moved_ids)).all():
                    row.topic = "world_news"
                sess.commit()
            finally:
                sess.close()
        except Exception as e:
            log(f"[Geo] could not persist topic reroutes: {e}")
        log(f"[Geo] moved {len(moved_ids)} reclassified foreign-domestic "
            f"stories back to world_news")
    return len(moved_ids)


def apply_penalty(stories, flagged_ids):
    """Demote the flagged stories in place. Returns how many moved.

    Also MARKS them, because the penalty alone leaves no trace: the firing rate
    lived only in container logs, so when it appeared to climb from 13-26% to
    43-48% there was no series to check it against. Marked, the rate is a query.
    """
    n = 0
    for s in stories:
        if s.id in flagged_ids:
            # __dict__ for the same reason as reroute() above - in-memory
            # demotion for this pass; the row update goes through our own
            # session below and must never leak into a caller's unit of work.
            s.__dict__["relevance_score"] = max(
                0.0, (s.relevance_score or 0) - GEO_PENALTY)
            s.__dict__["geo_demoted"] = True
            n += 1
    # Persist through a session of our own. The caller's `stories` come from
    # `get_curated_stories`, which opens its OWN Session, so assigning to those
    # objects marks them dirty in a session nobody here commits - the same defect
    # that left every prior-gate verdict unwritten for two days.
    if n:
        try:
            from models.db import Story as _S
            from models.db import get_session
            sess = get_session()
            try:
                for row in sess.query(_S).filter(_S.id.in_(list(flagged_ids))).all():
                    row.geo_demoted = True
                sess.commit()
            finally:
                sess.close()
        except Exception as e:
            log(f"[Geo] could not persist demotion marks: {e}")
    return n
