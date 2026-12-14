"""Continuous-enrichment verdict caches and the tick prepass.

The shared tick pre-judges the pool a run will see: relevance and geo
verdicts persist per (user, story, context signature), dedup pair-judgments
per day, and freshness verdicts per (story, coverage signature). A run then
replays them and only pays LLM calls for stories scored since.
"""
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import (Base, DedupBatch, Episode, GeoVerdict,  # noqa: E402
                       RelevanceVerdict)
from pipeline import dedup, geo_filter  # noqa: E402


class FakeStory:
    def __init__(self, id, title, topic="us_news", score=0.5, entities=None):
        self.id = id
        self.title = title
        self.topic = topic
        self.source = None
        self.duplicate_of = None
        self.relevance_score = score
        self.base_score = score
        self.summary = "A substantive summary of the event."
        self.entities = entities


@pytest.fixture
def mem_session(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr("models.db.get_session", lambda: maker())
    return maker


# --- DedupBatch ---------------------------------------------------------------

def test_dedup_skips_fully_judged_batch(mem_session, monkeypatch):
    """Every pair in the batch co-occurred in a recorded batch - nothing to
    ask the model."""
    s1 = FakeStory(1, "Boeing wins Navy contract")
    s2 = FakeStory(2, "Boeing awarded Navy fighter deal")
    ps = mem_session()
    ps.add(DedupBatch(episode_date="2026-10-01", member_ids="[1, 2]"))
    ps.commit()
    ps.close()

    monkeypatch.setattr(dedup, "has_llm_key", lambda: True)
    calls = []
    monkeypatch.setattr(dedup, "llm_complete_json",
                        lambda *a, **k: calls.append(1) or {"groups": []})
    out = dedup.llm_dedup_stories([s1, s2], skip_text_dedup=True,
                                  episode_date="2026-10-01")
    assert calls == []
    assert {s.id for s in out} == {1, 2}


def test_dedup_resends_batch_with_unjudged_pair(mem_session, monkeypatch):
    """A recorded batch proves only the pairs inside it: a batch carrying a
    new member still has undecided pairs and goes to the model, which then
    records the new judged batch."""
    s1 = FakeStory(1, "Boeing wins Navy contract")
    s2 = FakeStory(2, "Boeing awarded Navy fighter deal")
    s3 = FakeStory(3, "Boeing shares rise on Navy order")
    ps = mem_session()
    ps.add(DedupBatch(episode_date="2026-10-01", member_ids="[1, 2]"))
    ps.commit()
    ps.close()

    monkeypatch.setattr(dedup, "has_llm_key", lambda: True)
    calls = []
    monkeypatch.setattr(dedup, "llm_complete_json",
                        lambda *a, **k: calls.append(1) or {"groups": []})
    dedup.llm_dedup_stories([s1, s2, s3], skip_text_dedup=True,
                            episode_date="2026-10-01")
    assert len(calls) == 1

    rows = mem_session().query(DedupBatch).filter_by(
        episode_date="2026-10-01").all()
    assert len(rows) == 2
    assert {1, 2, 3} == set(
        __import__("json").loads(rows[-1].member_ids))


def test_dedup_stop_check_breaks_before_calls(mem_session, monkeypatch):
    s1 = FakeStory(1, "A", topic="us_news")
    s2 = FakeStory(2, "B", topic="us_news")
    monkeypatch.setattr(dedup, "has_llm_key", lambda: True)
    calls = []
    monkeypatch.setattr(dedup, "llm_complete_json",
                        lambda *a, **k: calls.append(1) or {"groups": []})
    out = dedup.llm_dedup_stories([s1, s2], skip_text_dedup=True,
                                  episode_date="2026-10-01",
                                  stop_check=lambda: True)
    assert calls == []
    assert {s.id for s in out} == {1, 2}


def test_dedup_max_calls_bounds_work(mem_session, monkeypatch):
    """Two topic batches, budget one: the second batch is left for a later
    pass rather than judged now."""
    s1 = FakeStory(1, "A", topic="us_news")
    s2 = FakeStory(2, "B", topic="us_news")
    s3 = FakeStory(3, "C", topic="technology")
    s4 = FakeStory(4, "D", topic="technology")
    monkeypatch.setattr(dedup, "has_llm_key", lambda: True)
    calls = []
    monkeypatch.setattr(dedup, "llm_complete_json",
                        lambda *a, **k: calls.append(1) or {"groups": []})
    dedup.llm_dedup_stories([s1, s2, s3, s4], skip_text_dedup=True,
                            episode_date="2026-10-01", max_llm_calls=1)
    assert len(calls) == 1


# --- GeoVerdict ---------------------------------------------------------------

def test_geo_verdict_cache_reuse_and_persist(mem_session, monkeypatch):
    """A cached flagged verdict demotes without an LLM call; unjudged stories
    are judged once and stored."""
    flagged = FakeStory(1, "Ferry sinks in harbour", topic="world_news")
    new1 = FakeStory(2, "Mine collapses in valley", topic="world_news")
    new2 = FakeStory(3, "Regional election held", topic="world_news")
    monkeypatch.setattr(geo_filter, "has_llm_key", lambda: True)
    monkeypatch.setattr(geo_filter, "_subscribed_topics", lambda uid: "us_news")

    ps = mem_session()
    import hashlib
    sig = hashlib.sha1("us_news".encode()).hexdigest()
    ps.add(GeoVerdict(user_id=1, story_id=1, context_sig=sig, flagged=True))
    ps.commit()
    ps.close()

    calls = []
    monkeypatch.setattr(
        geo_filter, "llm_complete_json",
        lambda *a, **k: calls.append(1) or {"foreign_domestic_indices": []})
    out = geo_filter.flag_foreign_domestic([flagged, new1, new2], user_id=1)
    # One call for the two unjudged stories; neither flagged there.
    assert len(calls) == 1
    assert out == {1}

    rows = mem_session().query(GeoVerdict).filter_by(user_id=1).all()
    assert len(rows) == 3
    assert {r.story_id for r in rows} == {1, 2, 3}
    assert sum(1 for r in rows if r.flagged) == 1


def test_geo_verdict_invalidates_on_topic_change(mem_session, monkeypatch):
    """The signature embeds subscribed topics: a subscription change rejudges
    rather than replaying the old context's answer."""
    st = FakeStory(1, "Ferry sinks in harbour", topic="world_news")
    monkeypatch.setattr(geo_filter, "has_llm_key", lambda: True)
    monkeypatch.setattr(geo_filter, "_subscribed_topics",
                        lambda uid: "us_news,technology")
    import hashlib
    old_sig = hashlib.sha1("us_news".encode()).hexdigest()
    ps = mem_session()
    ps.add(GeoVerdict(user_id=1, story_id=1, context_sig=old_sig,
                      flagged=True))
    ps.commit()
    ps.close()

    calls = []
    monkeypatch.setattr(
        geo_filter, "llm_complete_json",
        lambda *a, **k: calls.append(1) or {"foreign_domestic_indices": []})
    out = geo_filter.flag_foreign_domestic([st], user_id=1)
    assert len(calls) == 1
    assert out == set()


# --- RelevanceVerdict ---------------------------------------------------------

def _patch_relevance_env(monkeypatch, mem_maker):
    import pipeline.scriptwriter as sw
    import pipeline.llm as llm
    import pipeline.prompt_manager as pm
    monkeypatch.setattr(llm, "has_llm_key", lambda: True)
    monkeypatch.setattr(llm, "llm_complete_json",
                        lambda *a, **k: {"exclude_indices": []})
    monkeypatch.setattr(pm, "get_prompt",
                        lambda name, default, bucket=None: (default, {}, "baseline"))
    monkeypatch.setattr(sw, "get_session", lambda: mem_maker())
    return sw, llm


def test_relevance_verdict_cache_hit_skips_llm(mem_session, monkeypatch):
    sw, llm = _patch_relevance_env(monkeypatch, mem_session)
    stories = [FakeStory(i, f"Story {i}") for i in range(1, 11)]

    ps = mem_session()
    import hashlib
    # Same contexts the filter builds for a bare user: empty pref/geo/topic.
    sig = hashlib.sha1("baseline|||".encode()).hexdigest()
    for i, s in enumerate(stories):
        ps.add(RelevanceVerdict(user_id=1, story_id=s.id, context_sig=sig,
                                prompt_variant="baseline",
                                excluded=(i == 0)))
    ps.commit()
    ps.close()

    calls = []
    monkeypatch.setattr(llm, "llm_complete_json",
                        lambda *a, **k: calls.append(1) or {"exclude_indices": []})
    out = sw._llm_relevance_filter(stories, user_id=1)
    assert calls == []
    assert [s.id for s in out] == list(range(2, 11))


def test_relevance_verdict_persisted_for_new_stories(mem_session, monkeypatch):
    sw, llm = _patch_relevance_env(monkeypatch, mem_session)
    stories = [FakeStory(i, f"Story {i}") for i in range(1, 11)]

    calls = []
    monkeypatch.setattr(
        llm, "llm_complete_json",
        lambda *a, **k: calls.append(1) or {"exclude_indices": [0]})
    out = sw._llm_relevance_filter(stories, user_id=1)
    assert len(calls) == 1
    assert [s.id for s in out] == list(range(2, 11))

    rows = mem_session().query(RelevanceVerdict).filter_by(user_id=1).all()
    assert len(rows) == 10
    assert sum(1 for r in rows if r.excluded) == 1
    assert next(r for r in rows if r.excluded).story_id == 1

    # Second call replays the verdicts - no LLM.
    calls.clear()
    out = sw._llm_relevance_filter(stories, user_id=1)
    assert calls == []
    assert [s.id for s in out] == list(range(2, 11))


# --- evaluate_freshness -------------------------------------------------------

def test_evaluate_freshness_no_coverage_passes_all(mem_session, monkeypatch):
    """A listener with no recent episodes has nothing a story could rehash."""
    import pipeline.scriptwriter as sw
    monkeypatch.setattr(sw, "has_llm_key", lambda: True)
    session = mem_session()
    stories = [FakeStory(1, "Senate passes bill"), FakeStory(2, "Stocks rally")]
    fresh_ids, coverage = sw.evaluate_freshness(
        1, stories, session, "2026-10-01", prog_user=0)
    assert fresh_ids == {1, 2}
    assert coverage == []


def test_evaluate_freshness_autofresh_without_related_coverage(
        mem_session, monkeypatch):
    """Coverage exists but shares no entity/title link: candidates auto-pass
    with zero LLM calls - the gate that removed the 29% spurious-stale rate."""
    import pipeline.scriptwriter as sw
    import pipeline.llm as llm
    import json
    monkeypatch.setattr(sw, "has_llm_key", lambda: True)
    monkeypatch.setattr(sw, "_verify_priors", lambda stories, session: 0)
    calls = []
    monkeypatch.setattr(llm, "llm_complete_json",
                        lambda *a, **k: calls.append(1) or {"fresh_indices": []})

    session = mem_session()
    ep = Episode(user_id=1, date="2026-09-30", title="t",
                 script=json.dumps({"chapters": [{
                     "topic": "us_news",
                     "story_titles": ["Unrelated congressional story"],
                     "story_entities": [["United States Senate"]],
                 }]}))
    session.add(ep)
    session.commit()

    stories = [FakeStory(1, "Totally different tech story",
                         topic="technology", entities=["Some Startup"])]
    fresh_ids, coverage = sw.evaluate_freshness(
        1, stories, session, "2026-10-01", prog_user=0)
    assert calls == []
    assert fresh_ids == {1}
    assert len(coverage) == 1


# --- _prepass_judgments -------------------------------------------------------

def test_prepass_runs_stages_in_order(mem_session, monkeypatch):
    """The tick prepass mirrors the run: freshness, relevance, dedup, geo,
    then presegmentation - with dedup bounded and dated."""
    import pipeline.enrichment as enr
    import pipeline.aggregator as agg
    import pipeline.scriptwriter as sw
    import pipeline.dedup as dd
    import pipeline.geo_filter as gf
    import pipeline.segments as seg

    stories = [FakeStory(1, "Senate passes infrastructure bill",
                         topic="us_news", score=0.9)]
    order = []

    monkeypatch.setattr(agg, "get_curated_stories",
                        lambda uid, date, exclude_story_ids=None: list(stories))
    monkeypatch.setattr(sw, "recent_used_story_ids",
                        lambda session, uid, date: set())
    monkeypatch.setattr(
        sw, "evaluate_freshness",
        lambda uid, s, sess, date, **kw: order.append("freshness")
        or ({x.id for x in s}, []))
    monkeypatch.setattr(
        sw, "_llm_relevance_filter",
        lambda s, user_id=None: order.append("relevance") or s)
    monkeypatch.setattr(
        sw, "_junk_reason", lambda s, exempt: None)
    monkeypatch.setattr(sw, "_no_narratable_source", lambda s: False)
    monkeypatch.setattr(
        dd, "llm_dedup_stories",
        lambda s, **kw: order.append(("dedup", kw.get("episode_date"),
                                      kw.get("max_llm_calls"))) or s)
    monkeypatch.setattr(dd, "collapse_identical_titles", lambda s: s)
    monkeypatch.setattr(dd, "get_dropped_ids", lambda: [])
    monkeypatch.setattr(
        gf, "flag_foreign_domestic",
        lambda s, uid: order.append("geo") or set())
    monkeypatch.setattr(
        seg, "get_segment",
        lambda s: order.append("segment") or ("text", True))
    monkeypatch.setattr(enr, "_stop", _AlwaysClear())

    enr._prepass_judgments([1], "2026-10-01")
    kinds = [x if isinstance(x, str) else x[0] for x in order]
    assert kinds == ["freshness", "relevance", "dedup", "geo", "segment"]
    dedup_call = next(x for x in order if isinstance(x, tuple))
    assert dedup_call[1] == "2026-10-01"
    assert dedup_call[2] == enr.PREPASS_DEDUP_CALLS


class _AlwaysClear:
    def is_set(self):
        return False


# --- followed_source boost -----------------------------------------------------

def test_followed_source_boost_applies():
    """A positive followed_source preference lifts that publisher's stories
    flat; an unrated or negatively-rated source gets nothing."""
    from pipeline.scorer import _compute_preference_boost

    class _Src:
        def __init__(self, name):
            self.name = name
    s = FakeStory(1, "T")
    s.source = _Src("XDA Developers")
    s.entities = None

    pref = {("followed_source", "xda developers"): 0.08}
    assert _compute_preference_boost(s, pref, set(), {}) == pytest.approx(0.20)

    # negative direction (a downvote-set follow) must not boost
    neg = {("followed_source", "xda developers"): -0.08}
    assert _compute_preference_boost(s, neg, set(), {}) == 0.0

    # different source -> nothing
    s.source = _Src("Reuters")
    assert _compute_preference_boost(s, pref, set(), {}) == 0.0
