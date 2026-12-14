"""Selection-time bookkeeping must never dirty the caller's session.

Measured 2026-10-01: get_article did `story.article_text = ...` on an ATTACHED
story, and the next lazy access on that session (story.source inside
get_segment) autoflushed it - acquiring the SQLite WRITER lock which then
stayed held through the whole LLM + TTS render (60-150s per story). Back-to-back
warm/presynth renders produced the 38-minute `database is locked` storms.

collapse_identical_titles and _text_dedup_stories had the same pattern on
`duplicate_of`/`cluster_id`/`cluster_best`. All three now write through
`__dict__`: the in-memory object stays consistent, the caller's unit of work
stays empty, and persistence remains the scorer's/_persist's job.
"""
import sys
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base, Story, StoryStatus, decompress_text  # noqa: E402
import pipeline.article_cache as ac  # noqa: E402
from pipeline.dedup import collapse_identical_titles, _text_dedup_stories  # noqa: E402


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def _story(session, title, score=0.8):
    st = Story(title=title, topic="ai_technology",
               episode_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
               status=StoryStatus.PENDING, llm_score=score, base_score=score,
               relevance_score=score,
               url="https://example.com/story",
               fetched_at=datetime.now(timezone.utc))
    session.add(st)
    session.flush()
    return st


def test_get_article_leaves_caller_session_clean(session, monkeypatch):
    body = "Real article prose. " * 50
    monkeypatch.setattr(ac, "fetch_only", lambda *a, **k: (body, False))
    monkeypatch.setattr(ac, "_persist", lambda *a, **k: None)
    st = _story(session, "Article body lands on a dirty-free object")
    session.commit()

    out = ac.get_article(st)
    assert out == body
    assert not session.dirty, "get_article dirtied the caller's session"
    # The in-memory object still carries the fresh body for this pass.
    assert decompress_text(st.article_text) == body


def test_collapse_identical_titles_leaves_session_clean(session):
    a = _story(session, "Same syndicated headline", score=0.9)
    b = _story(session, "Same syndicated headline", score=0.5)
    session.commit()

    kept = collapse_identical_titles([a, b])
    assert len(kept) == 1
    loser = b if kept[0] is a else a
    assert loser.duplicate_of == kept[0].id
    assert not session.dirty, "collapse dirtied the caller's session"


def test_text_dedup_leaves_session_clean(session):
    a = _story(session, "OpenAI hack story version A", score=0.9)
    b = _story(session, "OpenAI hack story version B", score=0.5)
    session.commit()

    kept = _text_dedup_stories([a, b])
    assert len(kept) == 1
    assert not session.dirty, "text dedup dirtied the caller's session"
