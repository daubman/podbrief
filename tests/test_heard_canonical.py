"""A story the listener consumed must stay canonical in a duplicate pair.

Dedup picks canonical by score, so a narrated or feed-played story can end
up marked duplicate_of a newer, higher-scored twin. The heard row is then
suppressed and the unheard twin re-serves the same event (the cross-topic
passport repeat user 1 flagged on 2026-10-01). _prefer_heard_canonical flips
those pairs.

"Consumed" means chapter story_ids or a `listened` feed event - NOT
used_story_ids, which also charges suppressed duplicates; flipping one of
those would wrongly suppress its correct canonical.
"""
import json
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base, Episode, EpisodeStatus, Source, Story, StoryEvent, User  # noqa: E402
from pipeline import scorer  # noqa: E402

DATE = "2026-10-02"


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    s = factory()
    monkeypatch.setattr(scorer, "get_session", factory)
    yield s
    s.close()


def _story(s, sid=None, dup=None, base=0.5):
    src = s.query(Source).first()
    if not src:
        src = Source(name="Wire", source_type="rss", url="http://w.example",
                     topic="us_news")
        s.add(src)
        s.flush()
    st = Story(title=f"story-{sid or 'x'}", url=f"http://x/{sid or 'x'}",
               topic="us_news", source_id=src.id, episode_date=DATE,
               base_score=base, llm_score=base, duplicate_of=dup)
    s.add(st)
    s.flush()
    return st


def _user(s):
    u = User(name="U", show_name="Show")
    s.add(u)
    s.flush()
    return u


def _episode(s, user, narrated_ids, charged_ids=None):
    ep = Episode(user_id=user.id, date=DATE, sequence=0, title="t",
                 status=EpisodeStatus.UPLOADED,
                 used_story_ids=charged_ids or [],
                 script=json.dumps({"chapters": [
                     {"title": "c", "story_ids": narrated_ids}]}))
    s.add(ep)
    s.flush()
    return ep


def test_narrated_story_marked_dup_flips_to_canonical(session):
    user = _user(session)
    heard = _story(session, base=0.4)
    newer = _story(session, base=0.9)
    heard.duplicate_of = newer.id
    _episode(session, user, narrated_ids=[heard.id])
    session.commit()

    scorer._prefer_heard_canonical(DATE)
    session.expire_all()

    assert session.get(Story, heard.id).duplicate_of is None
    assert session.get(Story, newer.id).duplicate_of == heard.id


def test_unheard_dup_of_heard_canonical_untouched(session):
    user = _user(session)
    heard = _story(session, base=0.9)
    newer = _story(session, base=0.4, dup=heard.id)
    _episode(session, user, narrated_ids=[heard.id])
    session.commit()

    scorer._prefer_heard_canonical(DATE)
    session.expire_all()

    assert session.get(Story, newer.id).duplicate_of == heard.id
    assert session.get(Story, heard.id).duplicate_of is None


def test_charged_but_suppressed_dup_is_not_heard(session):
    """used_story_ids charges suppressed dups - they were never delivered,
    so they must not steal canonical from the story that survived."""
    user = _user(session)
    suppressed = _story(session, base=0.4)
    canon = _story(session, base=0.9)
    suppressed.duplicate_of = canon.id
    _episode(session, user, narrated_ids=[canon.id],
             charged_ids=[suppressed.id, canon.id])
    session.commit()

    scorer._prefer_heard_canonical(DATE)
    session.expire_all()

    assert session.get(Story, suppressed.id).duplicate_of == canon.id
    assert session.get(Story, canon.id).duplicate_of is None


def test_feed_listened_event_counts_as_heard(session):
    user = _user(session)
    heard = _story(session, base=0.4)
    newer = _story(session, base=0.9)
    heard.duplicate_of = newer.id
    session.add(StoryEvent(user_id=user.id, story_id=heard.id,
                           kind="listened"))
    session.commit()

    scorer._prefer_heard_canonical(DATE)
    session.expire_all()

    assert session.get(Story, heard.id).duplicate_of is None
    assert session.get(Story, newer.id).duplicate_of == heard.id


def test_canonical_that_is_itself_a_dup_is_left_alone(session):
    """No chains: if the canonical side already points at a third story,
    the flip would orphan the pair - leave it."""
    user = _user(session)
    heard = _story(session, base=0.4)
    mid = _story(session, base=0.9)
    top = _story(session, base=0.95)
    heard.duplicate_of = mid.id
    mid.duplicate_of = top.id
    _episode(session, user, narrated_ids=[heard.id])
    session.commit()

    scorer._prefer_heard_canonical(DATE)
    session.expire_all()

    assert session.get(Story, heard.id).duplicate_of == mid.id
    assert session.get(Story, mid.id).duplicate_of == top.id


def test_both_heard_untouched(session):
    user = _user(session)
    a = _story(session, base=0.4)
    b = _story(session, base=0.9)
    a.duplicate_of = b.id
    _episode(session, user, narrated_ids=[a.id, b.id])
    session.commit()

    scorer._prefer_heard_canonical(DATE)
    session.expire_all()

    assert session.get(Story, a.id).duplicate_of == b.id
    assert session.get(Story, b.id).duplicate_of is None
