"""A flagged story whose SOURCE is world_news goes back to world_news.

Measured since 2026-09-08: 4 flagged stories came from a world_news source but
had been reclassified into us_news; 3 were narrated, all wrong (Australian
stories read to user 1 in US News). The source's own topic breaks the tie
between the scorer's reclassification and the geo flag.
"""
import sys
import types

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base, Source, Story  # noqa: E402
from pipeline import geo_filter  # noqa: E402


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    s = factory()
    monkeypatch.setattr("models.db.get_session", factory)
    yield s
    s.close()


def _story(session, sid, topic, source_topic):
    src = Source(name=f"src{sid}", source_type="rss", url=f"http://{sid}",
                 topic=source_topic)
    session.add(src)
    session.flush()
    st = Story(id=sid, title=f"t{sid}", url=f"http://u{sid}", topic=topic,
               source_id=src.id, episode_date="2099-01-01")
    session.add(st)
    session.commit()
    # reroute_reclassified reads .source; hand it detached objects like the
    # caller's get_curated_stories list
    story = types.SimpleNamespace(id=st.id, topic=topic,
                                  source=types.SimpleNamespace(topic=source_topic))
    return story


def _by_topic(*stories):
    out = {}
    for s in stories:
        out.setdefault(s.topic, []).append(s)
    return out


def test_flagged_us_news_story_from_world_news_source_moves(session):
    s = _story(session, 1, "us_news", "world_news")
    bt = _by_topic(s)
    n = geo_filter.reroute_reclassified([s], {1}, bt)
    assert n == 1
    assert s.topic == "world_news"
    assert bt.get("us_news") == []
    assert bt["world_news"] == [s]
    # persisted too
    assert session.get(Story, 1).topic == "world_news"


def test_flagged_us_news_story_from_us_news_source_stays(session):
    s = _story(session, 2, "us_news", "us_news")
    bt = _by_topic(s)
    assert geo_filter.reroute_reclassified([s], {2}, bt) == 0
    assert s.topic == "us_news"
    assert bt["us_news"] == [s]
    assert session.get(Story, 2).topic == "us_news"


def test_unflagged_story_does_not_move(session):
    s = _story(session, 3, "us_news", "world_news")
    bt = _by_topic(s)
    assert geo_filter.reroute_reclassified([s], set(), bt) == 0
    assert s.topic == "us_news"


def test_flagged_local_news_story_from_world_news_source_moves(session):
    s = _story(session, 4, "local_news", "world_news")
    bt = _by_topic(s)
    assert geo_filter.reroute_reclassified([s], {4}, bt) == 1
    assert s.topic == "world_news"
    assert bt["world_news"] == [s]
