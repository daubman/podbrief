"""_display_entities swaps raw extraction casing for maintained display_name.

Stories stored whatever case the source used - chips rendered 'ivf' on one
story and 'IVF' on the next (flagged 2026-09-30). The canonical resolution and
preference dimensions are unchanged; only the stored display form normalizes.
"""
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base, Entity  # noqa: E402
from pipeline.scorer import _display_entities  # noqa: E402


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    s.add(Entity(canonical="ivf", display_name="IVF", entity_type="concept"))
    s.add(Entity(canonical="openai", display_name="OpenAI", entity_type="organization"))
    s.commit()
    yield s


def test_known_entities_take_display_name(session):
    out = _display_entities(session, ["ivf", "OpenAI"])
    assert out == ["IVF", "OpenAI"]


def test_unknown_entities_keep_raw_text(session):
    out = _display_entities(session, ["some new startup"])
    assert out == ["some new startup"]


def test_dict_entities_update_their_name(session):
    out = _display_entities(session, [{"name": "ivf", "type": "concept"}])
    assert out == [{"name": "IVF", "type": "concept"}]
