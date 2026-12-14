"""The late-refresh pass splices post-freeze arrivals into the episode.

Selection freezes when generate_script loads the pool, hours before upload on
a conservative start. The refresh pass re-fetches and re-scores, then appends
a closing chapter of stories that literally arrived after the freeze. This
pins the gating (post-freeze fetch, score floor, same-event exclusion) and the
splice (before the sign-off chapter, used_story_ids updated).
"""
import sys
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import (Base, Story, Episode, EpisodeStatus, UserStoryScore,  # noqa: E402
                       DedupPair, StoryStatus)
import pipeline.late_refresh as lr  # noqa: E402

DATE = "2026-10-02"


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr("models.db.get_session", lambda: maker())
    # The gates a candidate runs must not need real infrastructure.
    monkeypatch.setattr(
        "pipeline.scriptwriter._junk_reason", lambda s, ex: None)
    monkeypatch.setattr(
        "pipeline.scriptwriter._no_narratable_source", lambda s: False)
    monkeypatch.setattr(
        "pipeline.geo_scope.drop_reason", lambda *a, **k: None)
    monkeypatch.setattr(
        "pipeline.scriptwriter.evaluate_freshness",
        lambda uid, stories, session, date, **k: ({s.id for s in stories}, []))
    monkeypatch.setattr(
        "pipeline.scriptwriter._llm_relevance_filter",
        lambda stories, **k: stories)
    monkeypatch.setattr(
        "pipeline.aggregator.fetch_all_stories", lambda *a, **k: [])
    monkeypatch.setattr(
        "pipeline.scorer.score_stories", lambda *a, **k: [])
    return maker


def _episode(maker, user_id=1):
    s = maker()
    script = {"title": "t", "_used_story_ids": [10, 11],
              "chapters": [
                  {"title": "Intro", "topic": "intro", "script": "hello"},
                  {"title": "World News", "topic": "world_news",
                   "script": "para", "story_ids": [10, 11],
                   "story_titles": ["A", "B"]},
                  {"title": "That's a Wrap", "topic": "signoff",
                   "script": "bye"}]}
    ep = Episode(user_id=user_id, date=DATE, title="t", status=EpisodeStatus.SCRIPT_READY,
                 script=json.dumps(script), chapters=script["chapters"],
                 used_story_ids=json.dumps([10, 11]))
    s.add(ep)
    s.commit()
    s.close()


def _story(maker, title, score, fetched_at, user_id=1):
    s = maker()
    st = Story(title=title, topic="us_news", episode_date=DATE,
               status=StoryStatus.PENDING, base_score=score,
               url="https://example.com/" + title[:10],
               fetched_at=fetched_at)
    s.add(st)
    s.flush()
    s.add(UserStoryScore(user_id=user_id, story_id=st.id,
                         relevance_score=score))
    s.commit()
    sid = st.id
    s.close()
    return sid


def test_requires_fetch_after_freeze(db):
    frozen = datetime(2026, 10, 2, 7, 0, tzinfo=timezone.utc)
    _story(db, "Fetched before the freeze", 0.9,
           frozen - timedelta(minutes=5))
    out = lr._late_candidates(1, DATE, frozen, set(), set())
    assert out == []


def test_requires_the_score_floor(db):
    frozen = datetime(2026, 10, 2, 7, 0, tzinfo=timezone.utc)
    _story(db, "Fresh but weak", 0.4, frozen + timedelta(minutes=5))
    out = lr._late_candidates(1, DATE, frozen, set(), set())
    assert out == []


def test_same_event_pair_blocks(db):
    frozen = datetime(2026, 10, 2, 7, 0, tzinfo=timezone.utc)
    sid = _story(db, "Passport rules change again", 0.9,
                 frozen + timedelta(minutes=5))
    s = db()
    s.add(DedupPair(episode_date=DATE, story_a=sid, story_b=10))
    s.commit()
    s.close()
    out = lr._late_candidates(1, DATE, frozen, set(), {10})
    assert out == []


def test_chapter_splices_before_signoff(db, monkeypatch):
    frozen = datetime(2026, 10, 2, 7, 0, tzinfo=timezone.utc)
    sid = _story(db, "Brand new breaking thing", 0.9,
                 frozen + timedelta(minutes=5))
    _episode(db)

    seg_text = "A substantial paragraph of narration about the new story."
    s = db()
    story = s.get(Story, sid)
    s.expunge(story)
    s.close()
    monkeypatch.setattr("pipeline.segments.select_for_budget",
                        lambda cands, wmax, mmax, fetch=None:
                        ([seg_text], [story], len(seg_text.split()), 0))
    monkeypatch.setattr("pipeline.scriptwriter._parse_story_entities",
                        lambda s: [])

    added = lr.late_refresh_episode(1, DATE, "Tester", frozen_at=frozen,
                                  deadline=None)
    assert added["added"] == 1
    assert added["held_min"] == 0.0

    s = db()
    ep = s.query(Episode).filter_by(user_id=1, date=DATE).first()
    data = json.loads(ep.script)
    topics = [c["topic"] for c in data["chapters"]]
    assert topics == ["intro", "world_news", "late_breaking", "signoff"]
    ch = data["chapters"][2]
    assert ch["story_ids"] == [sid]
    assert lr.LATE_CHAPTER_HEADER.split("\n")[0] in ch["script"]
    assert sid in data["_used_story_ids"]
    assert sid in json.loads(ep.used_story_ids)
    s.close()


def test_fails_open_when_no_candidates(db):
    _episode(db)
    frozen = datetime(2026, 10, 2, 7, 0, tzinfo=timezone.utc)
    assert lr.late_refresh_episode(1, DATE, "Tester", frozen_at=frozen)["added"] == 0


def test_fails_open_when_no_episode(db):
    frozen = datetime(2026, 10, 2, 7, 0, tzinfo=timezone.utc)
    assert lr.late_refresh_episode(1, DATE, "Tester", frozen_at=frozen)["added"] == 0
