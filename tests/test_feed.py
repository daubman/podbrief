"""Continuous-feed queue derivation and session semantics.

The queue is re-derived per delivery, so the tests exercise state through the
public surface (eligible_pool / derive_queue / next_item / record_item_event)
rather than asserting on internals: a story that lands between two deliveries
pre-empts, a served-but-never-played item stays eligible, and cooldown-expired
items resurface only when the fresh pool is thin.
"""
import sys
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import (Base, Episode, Story, StoryEvent, StoryStatus, TopicWeight, User,
                       UserStoryScore)
from pipeline import feed  # noqa: E402


@pytest.fixture(autouse=True)
def _seg_version(monkeypatch):
    # get_segment's version lives behind the prompt manager's own DB session;
    # pin it so tests never touch the real database.
    monkeypatch.setattr(feed, "_current_segment_version", lambda: "v-test")


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    s.add(User(id=1, name="user1", show_name="Show", voice="af_heart"))
    s.add(TopicWeight(user_id=1, topic="us_news", weight=1.2))
    s.add(TopicWeight(user_id=1, topic="finance", weight=0.5))
    s.add(TopicWeight(user_id=1, topic="ai_technology", weight=1.0))
    s.commit()
    yield s
    s.close()


def _story(session, title, topic="us_news", score=0.8, days_old=0,
           user_score=None, excl=None, dup=None, fetched_h=None):
    d = (datetime.now(timezone.utc).date() - timedelta(days=days_old)
         ).strftime("%Y-%m-%d")
    st = Story(title=title, topic=topic, episode_date=d,
               status=StoryStatus.PENDING, llm_score=score,
               base_score=score, duplicate_of=dup,
               fetched_at=(datetime.now(timezone.utc)
                           - timedelta(hours=fetched_h if fetched_h is not None else 6)))
    session.add(st)
    session.flush()
    if user_score is not None or excl:
        hist = {"2026-09-24#1": excl} if excl else {}
        session.add(UserStoryScore(user_id=1, story_id=st.id,
                                   relevance_score=user_score,
                                   exclusion_history=hist,
                                   exclusion_reason=excl))
    session.commit()
    return st


def _event(session, story_id, kind="listened", reason=None, hours_ago=1):
    ev = StoryEvent(user_id=1, story_id=story_id, kind=kind, reason=reason,
                    created_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago))
    session.add(ev)
    session.commit()
    return ev


def _queue_ids(session):
    return [s.id for s in feed.derive_queue(session, 1)]


def test_queue_orders_category_then_weight_then_score(session):
    low_news = _story(session, "news low", "us_news", score=0.5)
    hi_fin = _story(session, "finance high", "finance", score=0.99)
    hi_news = _story(session, "news high", "us_news", score=0.9)
    ai = _story(session, "ai mid", "ai_technology", score=0.95)
    ids = _queue_ids(session)
    # news (cat 0) precedes tech (cat 2) precedes business (cat 1)? No:
    # CATEGORY_ORDER is news, business, tech - so finance outranks ai.
    assert ids == [hi_news.id, low_news.id, hi_fin.id, ai.id]


def test_within_topic_sorted_by_score(session):
    a = _story(session, "a", "us_news", score=0.6)
    b = _story(session, "b", "us_news", score=0.9)
    c = _story(session, "c", "us_news", score=0.75)
    assert _queue_ids(session) == [b.id, c.id, a.id]


def test_unsubscribed_topic_never_served(session):
    _story(session, "nope", "sports", score=1.0)
    assert _queue_ids(session) == []


def test_duplicate_and_low_score_excluded(session):
    real = _story(session, "real", "us_news", score=0.9)
    _story(session, "dupe", "us_news", score=0.95, dup=real.id)
    _story(session, "weak", "us_news", score=0.3)
    assert _queue_ids(session) == [real.id]


def test_durable_exclusion_blocks_budget_does_not(session):
    kept = _story(session, "budgeted", "us_news", user_score=0.8, excl="budget")
    _story(session, "stale", "us_news", user_score=0.9, excl="llm_freshness")
    _story(session, "netted", "us_news", user_score=0.9, excl="entity_repeat")
    _story(session, "m5", "us_news", user_score=0.9, excl="m5_screen")
    assert _queue_ids(session) == [kept.id]


def test_listened_story_excluded_recently(session):
    _story(session, "heard", "us_news", score=0.9)
    unheard = _story(session, "unheard", "us_news", score=0.7)
    st = session.query(Story).filter_by(title="heard").first()
    _event(session, st.id, "listened", hours_ago=3)
    assert _queue_ids(session) == [unheard.id]


def test_next_item_is_idempotent_until_event(session):
    _story(session, "top", "us_news", score=0.9)
    _story(session, "second", "us_news", score=0.8)
    sess = feed.open_session(session, 1)
    first = feed.next_item(session, sess)
    again = feed.next_item(session, sess)
    assert first["story_id"] == again["story_id"]


def test_new_story_prempts_unserved(session):
    _story(session, "served", "us_news", score=0.9)
    mid = _story(session, "mid", "us_news", score=0.8)
    sess = feed.open_session(session, 1)
    head = feed.next_item(session, sess)
    feed.record_item_event(session, sess, head["story_id"], "listened")
    # A better story lands before the next delivery.
    hot = _story(session, "breaking", "us_news", score=0.99, fetched_h=0)
    nxt = feed.next_item(session, sess)
    assert nxt["story_id"] == hot.id
    # The displaced item still comes up after it.
    feed.record_item_event(session, sess, hot.id, "listened")
    assert feed.next_item(session, sess)["story_id"] == mid.id


def test_unplayed_item_stays_eligible_next_session(session):
    st = _story(session, "unplayed", "us_news", score=0.9)
    sess = feed.open_session(session, 1)
    feed.next_item(session, sess)
    # Session goes idle past the TTL; the served item never got an event.
    sess.last_active_at = datetime.now(timezone.utc) - timedelta(
        minutes=feed.SESSION_TTL_MIN + 5)
    session.commit()
    sess2 = feed.open_session(session, 1)
    assert sess2.id != sess.id
    assert feed.next_item(session, sess2)["story_id"] == st.id


def test_skipped_story_cooldown_blocks(session):
    _story(session, "skipped", "us_news", score=0.9)
    ok = _story(session, "ok", "us_news", score=0.7)
    st = session.query(Story).filter_by(title="skipped").first()
    _event(session, st.id, "skipped", reason="button", hours_ago=2)
    assert _queue_ids(session) == [ok.id]


def test_resurface_after_cooldown_when_pool_thin(session):
    heard = _story(session, "heard old", "us_news", score=0.9)
    _event(session, heard.id, "listened", hours_ago=72)
    ids = _queue_ids(session)
    assert ids == [heard.id]
    st = feed.derive_queue(session, 1)[0]
    assert st.feed_tier == "resurface:heard"
    assert st.feed_score < 0.9 * feed.RESURFACE_PENALTY + 0.01


def test_no_resurface_while_fresh_pool_full(session):
    heard = _story(session, "heard old", "us_news", score=0.99)
    _event(session, heard.id, "listened", hours_ago=72)
    for i in range(feed.MIN_FRESH_ITEMS):
        _story(session, f"fresh {i}", "us_news", score=0.6)
    ids = _queue_ids(session)
    assert heard.id not in ids


def test_episode_delivered_blocked_then_unblocked(session):
    st = _story(session, "in ep", "us_news", score=0.9)
    ep = Episode(user_id=1, date=datetime.now().strftime("%Y-%m-%d"),
                 title="ep", used_story_ids=f"[{st.id}]",
                 created_at=datetime.now(timezone.utc) - timedelta(hours=2))
    session.add(ep)
    session.commit()
    assert st.id not in _queue_ids(session)
    # After the narrated cooldown it is a resurface candidate (never evented).
    ep.created_at = datetime.now(timezone.utc) - timedelta(
        hours=feed.NARRATED_COOLDOWN_H + 1)
    session.commit()
    assert _queue_ids(session) == [st.id]
    assert feed.derive_queue(session, 1)[0].feed_tier == "resurface:narrated"


def test_heard_story_ids_unions_feed_events(session):
    st = _story(session, "x", "us_news", score=0.9)
    _event(session, st.id, "listened", hours_ago=1)
    assert st.id in feed.heard_story_ids(session, 1)


def test_queue_payload_shape(session):
    st = _story(session, "x", "us_news", score=0.9)
    items = feed.queue_payload(session, 1)
    assert items[0]["story_id"] == st.id
    assert items[0]["category"] == "news"
    assert items[0]["tier"] == "fresh"
    assert "audio_url" not in items[0]  # queue is metadata; urls are per-item


def test_topic_cap_defers_overflow(session):
    for i in range(feed.TOPIC_CAP + 2):
        _story(session, f"news {i}", "us_news", score=0.9 - i * 0.01)
    other = _story(session, "ai", "ai_technology", score=0.5)
    ids = _queue_ids(session)
    assert ids[feed.TOPIC_CAP] == other.id  # capped overflow yields the slot


def test_queue_payload_entities_labels_preview(session):
    """The episode-style queue view needs chips + text, not just a title."""
    import json as _json
    st = _story(session, "x", "us_news", score=0.9)
    # Production stores a JSON string of the array - the JSON column
    # deserialises once, leaving a str for us to parse.
    st.entities = _json.dumps(["Boston", "MBTA"])
    st.clean_summary = "The MBTA announced service changes."
    session.commit()
    items = feed.queue_payload(session, 1)
    assert items[0]["entities"] == ["Boston", "MBTA"]
    assert items[0]["topic_label"]
    assert items[0]["preview"] == "The MBTA announced service changes."


def test_queue_payload_preview_prefers_segment(session):
    """When the narration paragraph exists it is the preview, not the
    clean summary."""
    from models.db import StorySegment
    st = _story(session, "x", "us_news", score=0.9)
    st.clean_summary = "summary text"
    session.add(StorySegment(story_id=st.id, prompt_version="v-test",
                             text="Narrated segment text.", word_count=60))
    session.commit()
    items = feed.queue_payload(session, 1)
    assert items[0]["preview"] == "Narrated segment text."


def test_has_audio_uses_full_tuned_voice_key(session, monkeypatch):
    """A tuned edge voice stores rows under 'name@+5%,+2Hz'; the readiness
    check used the bare remote name and therefore never matched - every
    queue item read cold after any rate/pitch tuning."""
    from models.db import StoryAudioFile
    st = _story(session, "x", "us_news", score=0.9)
    key = "en-US-JennyNeural@+5%,+2Hz"
    session.add(StoryAudioFile(story_id=st.id, voice=key,
                             prompt_version="v-test", path="/tmp/x.mp3"))
    session.commit()
    monkeypatch.setattr(feed, "_remote_key_voice_for",
                        lambda s, u: key)
    monkeypatch.setattr(feed, "_remote_voice_for",
                        lambda s, u: "en-US-JennyNeural")
    q = feed.derive_queue(session, 1)
    assert q[0].has_audio is True


def test_warm_queue_async_dedupes(monkeypatch):
    """One warm per user at a time; a second call inside the window is a
    no-op rather than a second rendering thread."""
    calls = []

    def fake_warm(uid):
        calls.append(uid)
        import time as _t
        _t.sleep(0.05)   # hold the RUNNING marker long enough to observe
        with feed._WARM_GUARD:
            feed._WARM_RUNNING.discard(uid)

    monkeypatch.setattr(feed, "_warm_queue", fake_warm)
    monkeypatch.setattr(feed, "_WARM_LAST", {})
    feed._WARM_RUNNING.clear()

    assert feed.warm_queue_async(1) is True
    assert feed.warm_queue_async(1) is False   # already running
    import time as _t
    _t.sleep(0.15)
    # Interval throttle still applies until it elapses.
    assert feed.warm_queue_async(1) is False
    assert feed.warm_queue_async(1, force=True) is True
    _t.sleep(0.15)
    assert calls == [1, 1]


def test_restart_session_loops_back_to_served_items(session):
    """The perpetual feed: when the queue runs dry the client restarts the
    session so served-but-never-played items are eligible again. Listened
    stories still honour their cooldowns - only unplayed items come back.
    """
    a = _story(session, "a", "us_news", score=0.9)
    b = _story(session, "b", "us_news", score=0.8)
    sess = feed.open_session(session, 1)
    first = feed.next_item(session, sess)
    assert first["story_id"] == a.id
    feed.record_item_event(session, sess, a.id, "skipped", reason="button")
    second = feed.next_item(session, sess)
    assert second["story_id"] == b.id
    # b is served but never evented; a restart makes it head again.
    sess2 = feed.open_session(session, 1, restart=True)
    assert sess2.id != sess.id
    assert feed.next_item(session, sess2)["story_id"] == b.id


def test_record_item_event_is_idempotent(session):
    """The client reports 'listened' at >50% AND at ended; a repeat terminal
    event must not write a second StoryEvent or a second signal - a double
    'listened' would burn both RESURFACE_MAX_PLAYS in one hearing.
    """
    st = _story(session, "x", "us_news", score=0.9)
    sess = feed.open_session(session, 1)
    feed.next_item(session, sess)
    feed.record_item_event(session, sess, st.id, "listened")
    feed.record_item_event(session, sess, st.id, "listened")
    events = session.query(StoryEvent).filter_by(
        story_id=st.id, kind="listened").all()
    assert len(events) == 1


def test_terminal_item_survives_late_progress_ticks(session):
    """A trailing 'in_progress' tick must not resurrect a terminal item.

    The audio element fires position ticks every 5s and a 'pause' on track
    end, so an in_progress state can arrive AFTER the listened/skipped event
    closed the item. Prod showed four items stuck served/in_progress despite
    terminal events - next_item's pending query re-served them and the feed
    could not advance.
    """
    st = _story(session, "x", "us_news", score=0.9)
    sess = feed.open_session(session, 1)
    feed.next_item(session, sess)
    feed.record_item_event(session, sess, st.id, "listened")
    feed.mark_item(session, sess, st.id, "in_progress", position_ms=9000)
    from models.db import SessionItem
    item = (session.query(SessionItem)
            .filter_by(session_id=sess.id, story_id=st.id)
            .order_by(SessionItem.id.desc()).first())
    assert item.state == "listened"
    assert item.position_ms == 9000


def test_next_item_advances_past_heard_story(session):
    """Heard-story skip semantics: closing the item (not just the event) is
    what lets next_item move on - the pending query only sees non-terminal
    states.
    """
    a = _story(session, "a", "us_news", score=0.9)
    b = _story(session, "b", "us_news", score=0.8)
    sess = feed.open_session(session, 1)
    feed.next_item(session, sess)
    feed.record_item_event(session, sess, a.id, "listened")
    # A story already counted heard gets no skip event - the client closes
    # the item via a plain 'skipped' state update.
    feed.mark_item(session, sess, a.id, "skipped")
    nxt = feed.next_item(session, sess)
    assert nxt["story_id"] == b.id
    assert not session.query(StoryEvent).filter_by(
        story_id=a.id, kind="skipped").all()
    # The close must not overwrite the terminal 'listened' either - a heard
    # story stays heard even when the client closes it with an item-state.
    from models.db import SessionItem
    item = (session.query(SessionItem)
            .filter_by(session_id=sess.id, story_id=a.id)
            .order_by(SessionItem.id.desc()).first())
    assert item.state == "listened"


def test_skipped_item_upgrades_on_later_listen(session):
    """Skip-then-replay: a story skipped early that later resurfaces and is
    played through should end 'listened' - the stronger signal wins."""
    st = _story(session, "x", "us_news", score=0.9)
    sess = feed.open_session(session, 1)
    feed.next_item(session, sess)
    feed.record_item_event(session, sess, st.id, "skipped", reason="button")
    feed.record_item_event(session, sess, st.id, "listened")
    from models.db import SessionItem
    item = (session.query(SessionItem)
            .filter_by(session_id=sess.id, story_id=st.id)
            .order_by(SessionItem.id.desc()).first())
    assert item.state == "listened"
