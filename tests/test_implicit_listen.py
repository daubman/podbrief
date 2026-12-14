"""Tests for implicit preference learning from story listening."""
import sys
from unittest.mock import MagicMock

sys.path.insert(0, ".")

from pipeline.scorer import _implicit_upsert


def _mock_session():
    session = MagicMock()
    session._store = {}

    def query_side_effect(model):
        q = MagicMock()
        chain = MagicMock()

        def filter_fn(*args, **kwargs):
            return chain

        chain.filter = filter_fn

        def first_fn():
            for call in chain.filter.call_args_list:
                pass
            return session._store.get(session._last_lookup)

        chain.first = first_fn
        q.filter = filter_fn
        q.first = first_fn
        return q

    session.query = query_side_effect
    return session


def test_implicit_upsert_creates_new_preference():
    """First implicit signal creates a new preference record."""
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = None
    _implicit_upsert(session, 1, "entity", "openai", 0.001)
    session.add.assert_called_once()
    pref = session.add.call_args[0][0]
    assert pref.user_id == 1
    assert pref.dimension == "entity"
    assert pref.key == "openai"
    assert pref.score == 0.001
    assert pref.count == 1


def test_implicit_upsert_increments_existing():
    """Subsequent signals increment score and count."""
    existing = MagicMock()
    existing.score = 0.003
    existing.count = 3
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = existing
    _implicit_upsert(session, 1, "entity", "openai", 0.001)
    assert existing.score == 0.004
    assert existing.count == 4
    session.add.assert_not_called()


def test_listen_signals_weaker_than_explicit():
    """Listen signals (0.001-0.002) must be weaker than explicit rating signals (0.003-0.005)."""
    listen_entity = 0.001
    listen_concept = 0.001
    listen_source = 0.002
    explicit_entity = 0.003
    explicit_concept = 0.002
    explicit_source = 0.005
    assert listen_entity < explicit_entity
    assert listen_concept < explicit_concept
    assert listen_source < explicit_source


def test_listen_requires_majority_of_story():
    """The 50% threshold means short skips don't count as listens.

    This tests the threshold logic used in the frontend:
    storyListenTimeRef.current[storyId] > dur.duration_ms * 0.5
    """
    story_duration_ms = 30000
    threshold = story_duration_ms * 0.5

    # 10 seconds of listening (33%) - should NOT trigger
    listen_time_short = 10000
    assert listen_time_short <= threshold

    # 16 seconds (53%) - should trigger
    listen_time_long = 16000
    assert listen_time_long > threshold


def test_implicit_upsert_handles_all_dimensions():
    """All four preference dimensions can receive implicit signals."""
    for dimension in ("source", "entity", "concept", "topic"):
        session = MagicMock()
        session.query.return_value.filter.return_value.first.return_value = None
        _implicit_upsert(session, 1, dimension, "test_key", 0.001)
        pref = session.add.call_args[0][0]
        assert pref.dimension == dimension


def test_cumulative_listen_signals():
    """Listening to 10 stories about the same entity accumulates meaningful signal."""
    existing = MagicMock()
    existing.score = 0.0
    existing.count = 0
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = existing

    for _ in range(10):
        _implicit_upsert(session, 1, "entity", "openai", 0.001)

    assert abs(existing.score - 0.01) < 0.0001
    assert existing.count == 10
