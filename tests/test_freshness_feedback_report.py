"""Tests for freshness listener feedback audit and insights endpoint.

Verifies:
1. Wilson score confidence interval calculation.
2. Lineage partitioning (has_prior vs novel).
3. Leak identification (follow-up stories flagged dupe/stale or skipped).
4. Topic starvation aggregation.
5. Flask endpoint /api/insights/freshness-health.
6. CLI script execution.
"""
from datetime import datetime, timedelta, timezone
import json
import subprocess
import sys

from flask import Flask
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from models.db import Base, Story, StoryEvent, StoryFeedback, User, UserStoryScore
from routes.insights import compute_freshness_health, insights_bp, wilson_interval


@pytest.fixture
def mem_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    # Seed users
    u1 = User(id=1, name="user1", show_name="user1's Brief")
    u2 = User(id=2, name="user2", show_name="user2's Brief")
    session.add_all([u1, u2])
    session.commit()

    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def app_client(mem_session, monkeypatch):
    app = Flask(__name__)
    app.register_blueprint(insights_bp)
    # Monkeypatch get_session in routes.insights to return mem_session
    monkeypatch.setattr("routes.insights.get_session", lambda: mem_session)
    return app.test_client()


def test_wilson_interval():
    # Empty
    low, high = wilson_interval(0, 0)
    assert low == 0.0 and high == 0.0

    # 0 successes in 100
    low, high = wilson_interval(0, 100)
    assert low == 0.0
    assert 0.03 < high < 0.05

    # 50 in 100
    low, high = wilson_interval(50, 100)
    assert 0.40 < low < 0.41
    assert 0.59 < high < 0.61

    # 100 in 100
    low, high = wilson_interval(100, 100)
    assert 0.95 < low < 0.97
    assert high == 1.0


def test_compute_freshness_health_empty(mem_session):
    data = compute_freshness_health(mem_session, days=30)
    assert data["period_days"] == 30
    assert data["health_status"] == "healthy"
    assert data["diff_pp"] == 0.0
    assert data["leaks"] == []
    assert data["lineage_events"]["novel"]["total"] == 0
    assert data["lineage_events"]["has_prior"]["total"] == 0


def test_compute_freshness_health_with_events_and_leaks(mem_session):
    now = datetime.now(timezone.utc)
    # Relative dates: hardcoded 2026-09-xx fixtures aged out of the 30-day
    # `since_date_str` window and the test went stale on 2026-10-12.
    _d = lambda n: (now - timedelta(days=n)).strftime("%Y-%m-%d")

    # Prior story (yesterday)
    prior = Story(id=10, title="Initial EV Battery Breakthrough", topic="clean_energy", episode_date=_d(3))
    # Novel story (no prior)
    novel_st = Story(id=11, title="New Park Opens in Seattle", topic="us_news", episode_date=_d(2))
    # Follow-up story (has prior)
    follow_st1 = Story(id=12, title="EV Battery Factory Secures Permit", topic="clean_energy",
                       episode_date=_d(2), related_to=10)
    # Another follow-up story
    follow_st2 = Story(id=13, title="EV Battery Factory Groundbreaking", topic="clean_energy",
                       episode_date=_d(1), related_to=10)

    mem_session.add_all([prior, novel_st, follow_st1, follow_st2])
    mem_session.commit()

    # Events:
    # Novel story was listened
    e1 = StoryEvent(user_id=1, story_id=11, kind="listened", created_at=now)
    # Follow-up 1 was listened
    e2 = StoryEvent(user_id=1, story_id=12, kind="listened", created_at=now)
    # Follow-up 2 was skipped (bailout)
    e3 = StoryEvent(user_id=1, story_id=13, kind="skipped", reason="bailout", created_at=now)
    mem_session.add_all([e1, e2, e3])

    # Feedback:
    # Follow-up 1 was flagged as dupe
    f1 = StoryFeedback(user_id=1, story_id=12, flagged=True, flag_category="dupe",
                       flag_note="Heard this yesterday", created_at=now)
    mem_session.add(f1)

    # Exclusions for topic starvation check
    mem_session.add(UserStoryScore(user_id=1, story_id=10, exclusion_reason="llm_freshness", created_at=now))
    mem_session.commit()

    data = compute_freshness_health(mem_session, days=30)

    # Check lineage counts
    assert data["lineage_events"]["novel"]["total"] == 1
    assert data["lineage_events"]["novel"]["listened"] == 1
    assert data["lineage_events"]["novel"]["skipped"] == 0
    assert data["lineage_events"]["novel"]["skip_rate"] == 0.0

    assert data["lineage_events"]["has_prior"]["total"] == 2
    assert data["lineage_events"]["has_prior"]["listened"] == 1
    assert data["lineage_events"]["has_prior"]["skipped"] == 1
    assert data["lineage_events"]["has_prior"]["skip_rate"] == 0.5

    # Check flags
    assert data["lineage_flags"]["has_prior"]["dupe_stale"] == 1
    assert data["lineage_flags"]["novel"]["dupe_stale"] == 0

    # Check leaks
    leaks = data["leaks"]
    assert len(leaks) == 2
    leak_titles = {l["title"] for l in leaks}
    assert "EV Battery Factory Secures Permit" in leak_titles
    assert "EV Battery Factory Groundbreaking" in leak_titles

    # Prior metadata must be enriched
    for l in leaks:
        assert l["prior_id"] == 10
        assert l["prior_title"] == "Initial EV Battery Breakthrough"

    # Topic starvation
    assert "clean_energy" in data["starvation_by_topic"]
    assert data["starvation_by_topic"]["clean_energy"]["freshness_excluded"] == 1


def test_api_freshness_health_route(app_client):
    res = app_client.get("/api/insights/freshness-health?days=7")
    assert res.status_code == 200
    payload = res.get_json()
    assert "lineage_events" in payload
    assert "health_status" in payload
    assert "leaks" in payload
    assert "starvation_by_topic" in payload
    assert payload["period_days"] == 7


def test_api_label_leak_route(app_client, mem_session):
    # Missing parameters returns 400
    res = app_client.post("/api/insights/label-leak", json={})
    assert res.status_code == 400

    # Add label for story 12, user 1
    res = app_client.post("/api/insights/label-leak", json={
        "story_id": 12,
        "user_id": 1,
        "verdict": "true_leak",
        "note": "Exact repeat of permit filing",
    })
    assert res.status_code == 200
    data = res.get_json()
    assert data["ok"] is True
    assert data["review_label"] == "[true_leak] Exact repeat of permit filing"

    # Verify StoryFeedback was updated in database
    fb = mem_session.query(StoryFeedback).filter_by(user_id=1, story_id=12).first()
    assert fb is not None
    assert fb.reviewed is True
    assert fb.reviewed_note == "[true_leak] Exact repeat of permit filing"

    # Clear label
    res = app_client.post("/api/insights/label-leak", json={
        "story_id": 12,
        "user_id": 1,
        "verdict": None,
    })
    assert res.status_code == 200
    fb = mem_session.query(StoryFeedback).filter_by(user_id=1, story_id=12).first()
    assert fb.reviewed is False
    assert fb.reviewed_note is None


def test_cli_report_json():
    res = subprocess.run([sys.executable, "scripts/freshness_feedback_report.py", "--json"],
                         capture_output=True, text=True, check=True)
    data = json.loads(res.stdout)
    assert "lineage_events" in data
    assert "health_status" in data

