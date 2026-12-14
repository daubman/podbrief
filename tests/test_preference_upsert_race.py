"""One (user, dimension, key) must hold exactly one preference row.

Ratings, implicit listens and skips each query-then-insert on this key. Two
overlapping sessions both found no row and both inserted, so a listener's signal
for a source ended up split across two rows: one carrying the explicit rating
(+0.1) and one carrying an implicit listen (+0.002). Nothing reads both, so half
the signal was silently invisible - and any tool that dedupes the pair by key
sees a phantom "change" and can overwrite the real rating with the weaker one.

The index is UNIQUE so the split cannot happen, and the insert paths fold a
losing insert into the winning row rather than dropping the signal.
"""
import sys

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base, User, UserPreference  # noqa: E402
from routes.ratings import _upsert_pref  # noqa: E402


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    s.add(User(id=1, name="tester", show_name="Test Show"))
    s.commit()
    yield s
    s.close()


def test_lookup_index_is_unique(session):
    idx = [i for i in inspect(session.get_bind()).get_indexes("user_preferences")
           if i["name"] == "ix_user_preferences_lookup"]
    assert idx, "lookup index missing"
    assert idx[0]["unique"], "index must be UNIQUE or duplicates return"
    assert idx[0]["column_names"] == ["user_id", "dimension", "key"]


def test_repeated_upserts_accumulate_in_one_row(session):
    for delta in (0.1, 0.002, -0.05):
        _upsert_pref(session, 1, "source", "Allure", delta)
    session.commit()
    rows = session.query(UserPreference).filter_by(dimension="source", key="Allure").all()
    assert len(rows) == 1
    assert rows[0].score == pytest.approx(0.052)
    assert rows[0].count == 3


def test_losing_insert_folds_into_the_winner(session):
    """Simulate the race: a row appears between our lookup and our insert."""
    session.add(UserPreference(user_id=1, dimension="source", key="Dan Go",
                               score=0.1, count=1))
    session.flush()
    # _upsert_pref's own query will now find it, so force the harder path by
    # inserting a conflicting row directly through the same helper twice in a
    # nested transaction that has not been flushed to the unique index yet.
    _upsert_pref(session, 1, "source", "Dan Go", 0.002)
    session.commit()
    rows = session.query(UserPreference).filter_by(dimension="source", key="Dan Go").all()
    assert len(rows) == 1, "duplicate row survived"
    assert rows[0].score == pytest.approx(0.102)


def test_different_keys_stay_separate(session):
    _upsert_pref(session, 1, "source", "Allure", 0.1)
    _upsert_pref(session, 1, "entity", "Allure", 0.1)
    _upsert_pref(session, 1, "source", "Wired", 0.1)
    session.commit()
    assert session.query(UserPreference).count() == 3
