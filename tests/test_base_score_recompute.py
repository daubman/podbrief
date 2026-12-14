"""base_score must be a pure function of llm_score, not of run count.

The stock-pick demotion and the source-consensus boost used to mutate
base_score in place, so every scoring pass compounded them: a continuous
shared-enrichment loop would have pushed every multi-source story to 1.0.
`_recompute_base_scores` rebuilds base_score from the raw llm_score each time,
which makes N calls equal one call.
"""
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base, Source, Story  # noqa: E402
from pipeline import scorer  # noqa: E402

DATE = "2026-09-22"


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    s = factory()
    monkeypatch.setattr(scorer, "get_session", factory)
    yield s
    s.close()


def _source(s, name, topic="finance"):
    src = Source(name=name, source_type="rss", url=f"http://{name}.example", topic=topic)
    s.add(src)
    s.flush()
    return src


def _story(s, source, llm, dup=None, topic="us_news", title="t", base=None):
    st = Story(title=title, url="http://x", topic=topic, source_id=source.id,
               episode_date=DATE, base_score=llm if base is None else base,
               llm_score=llm, duplicate_of=dup)
    s.add(st)
    s.flush()
    return st


def test_consensus_boost_is_idempotent(session):
    canonical_src = _source(session, "Wire A")
    canonical = _story(session, canonical_src, 0.6)
    for i in range(3):
        _story(session, _source(session, f"Wire {i}"), 0.5, dup=canonical.id)
    session.commit()

    assert scorer._recompute_base_scores(DATE) == 1
    session.expire_all()
    assert session.get(Story, canonical.id).base_score == pytest.approx(0.70)
    for _ in range(3):
        scorer._recompute_base_scores(DATE)
    session.expire_all()
    assert session.get(Story, canonical.id).base_score == pytest.approx(0.70)


def test_stock_pick_demotion_compounds_into_boost(session):
    fool = _source(session, "Motley Fool")
    canonical = _story(session, fool, 0.5, topic="finance")
    _story(session, _source(session, "Other Wire"), 0.5, dup=canonical.id)
    session.commit()

    scorer._recompute_base_scores(DATE)
    session.expire_all()
    # 0.5 * 0.4 (stock pick) + 0.05 (two sources)
    assert session.get(Story, canonical.id).base_score == pytest.approx(0.25)
    for _ in range(3):
        scorer._recompute_base_scores(DATE)
    session.expire_all()
    assert session.get(Story, canonical.id).base_score == pytest.approx(0.25)


def test_pre_migration_rows_are_untouched(session):
    src = _source(session, "Wire A")
    st = _story(session, src, None, base=0.55)
    session.commit()

    scorer._recompute_base_scores(DATE)
    session.expire_all()
    assert session.get(Story, st.id).base_score == pytest.approx(0.55)


def test_duplicate_rows_get_no_boost(session):
    canonical_src = _source(session, "Wire A")
    canonical = _story(session, canonical_src, 0.6)
    dup = _story(session, _source(session, "Wire B"), 0.5, dup=canonical.id)
    session.commit()

    scorer._recompute_base_scores(DATE)
    session.expire_all()
    # The dup's two-source group earns no boost; its base is just its llm_score.
    assert session.get(Story, dup.id).base_score == pytest.approx(0.5)
    assert session.get(Story, canonical.id).base_score == pytest.approx(0.65)
