"""NYT collect() costs ~2 min of HTTP; it must not run per scoring pass.

The shared enrichment loop calls _enrich_nyt_entities once per listener per
tick - ~96 calls a day for data that changes far slower. A 25-minute in-process
cache makes the second listener's pass, and a listener run right after a tick,
free.
"""
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base  # noqa: E402
from pipeline import scorer  # noqa: E402
import sources.nyt_api  # noqa: E402


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    s = factory()
    monkeypatch.setattr(scorer, "get_session", factory)
    yield s
    s.close()


@pytest.fixture
def collect_counter(monkeypatch):
    calls = {"n": 0}

    def fake_collect():
        calls["n"] += 1
        return {"http://nyt.example/bogus": ["Tag"]}

    monkeypatch.setattr(sources.nyt_api, "collect", fake_collect)
    scorer._NYT_COLLECT_CACHE["ts"] = 0.0
    scorer._NYT_COLLECT_CACHE["data"] = None
    yield calls
    scorer._NYT_COLLECT_CACHE["ts"] = 0.0
    scorer._NYT_COLLECT_CACHE["data"] = None


def test_second_pass_within_ttl_reuses_collect(session, collect_counter):
    scorer._enrich_nyt_entities("2099-01-01")
    scorer._enrich_nyt_entities("2099-01-01")
    assert collect_counter["n"] == 1


def test_expired_cache_collects_again(session, collect_counter):
    scorer._enrich_nyt_entities("2099-01-01")
    assert collect_counter["n"] == 1
    scorer._NYT_COLLECT_CACHE["ts"] -= 2000
    scorer._enrich_nyt_entities("2099-01-01")
    assert collect_counter["n"] == 2
