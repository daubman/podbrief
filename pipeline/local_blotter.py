from pipeline.llm_usage import tagged
"""Demote routine-incident stories inside local_news.

Measured 2026-11-12 on 72 stories narrated in local_news over 11 days
(docs/experiments/2026-11-12-local-blotter-hand-labels.json): ~38% were
police-blotter or accident items by the listeners' own bar - "major news out
of a nearby town might be interesting, but crime-blotter from a nearby town
never is, and that dominates." The deterministic layer cannot see it:
_routine_crime catches 15% of the narrated pool because local feeds write
crime as "accused of", "dies after", "indicted for" - and every broader
regex tested eats the keeps (a WWII-hero obituary matches "dies", the
Farwell verdict matches "guilty", the troopers-suspension story matches
"charged").

WHY NOT A DROP. Two judges (production gemma 83.3% / 91.1% keep-recall, an
independent 27B referee 77.8% / 84.4%) disagree on exactly the stories at
the exceptional-scale boundary: a SWAT raid that freed hostages, a South
Station stabbing, a headline murder plea. Those are arguable calls, and a
hard drop loses them outright. A score demotion keeps the story when it is
the best local content available and only pushes it behind civic items.
The chapter still fills on slow days; on good days the blotter stops
leading.

WHY ITS OWN CALL. Geo_filter's measurement applies verbatim: a purely
additive field on the scorer's batch call moved better_topic on 18% of
stories, so this is asked separately. The verdict is listener-independent
(blotter is blotter for either listener), so the cache is story-keyed
rather than user-keyed.
"""
import json

from pipeline.llm import has_llm_key, llm_complete_json
from pipeline.progress import log

# local_news only. Geographic topics judge on place; this judges on
# content class inside the topic the listeners actually complain about.
LOCAL_TOPIC = "local_news"

# Same reasoning as GEO_PENALTY: large enough to order civic above
# blotter, small enough that a big story still outranks a thin one.
BLOTTER_PENALTY = 0.25

# One call, so a selection's local stories are judged together.
MAX_BATCH = 60

SCHEMA = {
    "type": "object",
    "properties": {
        "routine_incident_indices": {"type": "array",
                                     "items": {"type": "integer"}},
    },
    "required": ["routine_incident_indices"],
}

import os as _os

def _home_area():
    return _os.getenv("PODBRIEF_HOME_AREA", "the Boston, Massachusetts area")

PROMPT = """A listener in """ + _home_area() + """ follows local news for
stories with civic or practical consequence: town and state government,
schools, transit, roads, weather, ballot questions, courts of regional
significance, major employers and institutions.

Identify which stories are ROUTINE INCIDENT news - an everyday crime,
crash, fire, arrest or court item where nothing beyond the incident itself
is at stake for this listener.

A story is routine incident when ALL of these hold:
- it is a single crime, crash, fire, arrest, or court proceeding
- no policy, institution, or public body is involved or changed by it
- it does not affect how the listener travels, votes, pays, or is governed
- it is not part of a case of established regional significance

Do NOT mark a story when any of these hold:
- government, policy, labor, transit system changes, schools, weather,
  elections, or utilities are the subject
- a public institution's conduct is the story (police sued, an agency
  employee charged with corruption, a hospital system's decisions)
- the event is exceptional in scale or location (mass casualty, terrorism,
  an attack at a landmark or major transit hub)
- it is a feature, obituary, or human-interest piece
- it belongs to a major ongoing case with wide regional attention

Return the idx values of the routine-incident stories only.

Stories:
{stories}"""


@tagged("local_blotter")
def flag_routine_incidents(stories):
    """Story ids judged routine-incident inside local_news. Empty on failure.

    Never raises: this is a ranking hint, and losing it must not fail a
    run. Verdicts persist in BlotterVerdict keyed on story_id alone - the
    judgment has no per-listener component.
    """
    if not stories or not has_llm_key():
        return set()
    candidates = [s for s in stories
                  if getattr(s, "topic", None) == LOCAL_TOPIC][:MAX_BATCH]
    if not candidates:
        return set()

    judged = {}
    try:
        from models.db import get_session as _gs, BlotterVerdict
        _vs = _gs()
        try:
            judged = {r.story_id: r.flagged
                      for r in _vs.query(BlotterVerdict).filter(
                          BlotterVerdict.story_id.in_(
                              [s.id for s in candidates]))}
        finally:
            _vs.close()
    except Exception as e:
        log(f"[Blotter] verdict cache read failed, judging all: {e}")

    flagged = {sid for sid, f in judged.items() if f}
    unjudged = [s for s in candidates if s.id not in judged]

    if unjudged:
        listing = [{"idx": s.id, "title": s.title,
                    "summary": (s.summary or "")[:200]}
                   for s in unjudged]
        try:
            result = llm_complete_json(
                PROMPT.format(stories=json.dumps(listing, indent=1)),
                schema=SCHEMA, max_tokens=800, temperature=0)
        except Exception as e:
            log(f"[Blotter] routine-incident pass failed, skipping: {e}")
            result = None

        if result is not None:
            idx = {i for i in (result.get("routine_incident_indices") or [])
                   if isinstance(i, int)}
            valid = {s.id for s in unjudged}
            flagged |= (idx & valid)
            try:
                from models.db import (get_session as _gs2, BlotterVerdict,
                                       run_with_lock_retry)

                def _write_verdicts():
                    vs = _gs2()
                    try:
                        _have = {r.story_id for r in vs.query(
                            BlotterVerdict.story_id).filter(
                                BlotterVerdict.story_id.in_(
                                    [s.id for s in unjudged]))}
                        for s in unjudged:
                            if s.id not in _have:
                                vs.add(BlotterVerdict(
                                    story_id=s.id, flagged=s.id in idx))
                        # Verdicts only matter while a story can surface.
                        from datetime import (datetime as _d,
                                              timedelta as _t, timezone as _z)
                        vs.query(BlotterVerdict).filter(
                            BlotterVerdict.created_at <
                            _d.now(_z.utc) - _t(days=4)
                        ).delete(synchronize_session=False)
                        vs.commit()
                    finally:
                        vs.close()
                run_with_lock_retry(_write_verdicts,
                                    log_label="blotter_verdicts")
            except Exception as e:
                log(f"[Blotter] verdict cache write skipped: {e}")

    # A pass that flags most of the local pool is miscalibrated, not
    # decisive. The measured flag rate on narrated local stories was ~38%;
    # above 60% the result is dropped rather than trusted.
    if len(flagged) > len(candidates) * 0.6:
        log(f"[Blotter] MISCALIBRATED: flagged {len(flagged)}"
            f"/{len(candidates)}, ignoring")
        return set()

    if flagged:
        log(f"[Blotter] {len(flagged)}/{len(candidates)} local stories "
            f"judged routine-incident; demoting by {BLOTTER_PENALTY}")
    return flagged


def apply_penalty(stories, flagged_ids):
    """Demote flagged local stories in place; persist a geo-style mark.

    Mirrors geo_filter.apply_penalty: __dict__ for the in-memory score so a
    caller-side session never marks the story dirty, and a durable row
    update through a session of our own so the demotion is auditable.
    Returns how many moved.
    """
    n = 0
    for s in stories:
        if s.id in flagged_ids:
            s.__dict__["relevance_score"] = max(
                0.0, (s.relevance_score or 0) - BLOTTER_PENALTY)
            s.__dict__["blotter_demoted"] = True
            n += 1
    if n:
        try:
            from models.db import Story as _S
            from models.db import get_session
            sess = get_session()
            try:
                for row in sess.query(_S).filter(
                        _S.id.in_(list(flagged_ids))).all():
                    row.blotter_demoted = True
                sess.commit()
            finally:
                sess.close()
        except Exception as e:
            log(f"[Blotter] could not persist demotion marks: {e}")
    return n
