"""The shared enrichment tick picks the right date and yields to real runs.

A tick never starts while a pipeline is pending or running - that is the whole
safety contract, so it is pinned: a live thread in _pipeline_threads, a reason
from pipeline_active, or SHARED_ENRICHMENT=0 all refuse.
"""
import ast
import inspect
import sys
import threading
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base, User  # noqa: E402
from pipeline import enrichment, scorer  # noqa: E402


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    s = factory()
    monkeypatch.setattr(enrichment, "get_session", factory)
    yield s
    s.close()


def _user(session, uid, slots):
    u = User(id=uid, name=f"u{uid}", show_name="s",
             timezone="America/New_York", schedule=slots)
    session.add(u)
    session.commit()
    return u


def _two_users(session):
    _user(session, 1, [{"hour": 6, "minute": 15, "enabled": True},
                       {"hour": 18, "minute": 30, "enabled": True}])
    _user(session, 2, [{"hour": 8, "minute": 30, "enabled": True},
                       {"hour": 21, "minute": 30, "enabled": True}])


def test_next_date_after_all_slots_passed(session):
    """23:30 EDT on 09-21: every slot today has passed, so the pool belongs to
    tomorrow's earliest (06:15)."""
    _two_users(session)
    now = datetime(2026, 9, 22, 3, 30, tzinfo=timezone.utc)
    assert enrichment.next_episode_date(now) == "2026-09-22"


def test_next_date_midday(session):
    """10:00 EDT on 09-21: the 18:30 slot is the next desired-by, today."""
    _two_users(session)
    now = datetime(2026, 9, 21, 14, 0, tzinfo=timezone.utc)
    assert enrichment.next_episode_date(now) == "2026-09-21"


def test_next_date_evening(session):
    """20:00 EDT on 09-21: user 2's 21:30 is still ahead, so the date is still
    today even though UTC has rolled to the 22nd."""
    _two_users(session)
    now = datetime(2026, 9, 22, 0, 0, tzinfo=timezone.utc)
    assert enrichment.next_episode_date(now) == "2026-09-21"


@pytest.fixture
def _clean_enrichment_state():
    old_thread, old_ticks = enrichment._thread, enrichment._state["ticks"]
    enrichment._thread = None
    yield
    enrichment._thread = old_thread
    enrichment._state["ticks"] = old_ticks
    enrichment.clear_stop()


def test_tick_refuses_while_pipeline_thread_alive(monkeypatch, _clean_enrichment_state):
    import routes.helpers
    blocker = threading.Event()
    t = threading.Thread(target=blocker.wait, daemon=True)
    t.start()
    routes.helpers._pipeline_threads["test"] = t
    try:
        enrichment.maybe_start_tick()
        assert enrichment._thread is None
        assert enrichment._state["last_skip_reason"] == "pipeline thread alive"
    finally:
        blocker.set()
        t.join()
        routes.helpers._pipeline_threads.pop("test", None)


def test_tick_refuses_on_pipeline_active_reason(monkeypatch, _clean_enrichment_state):
    monkeypatch.setattr(enrichment, "pipeline_active", lambda: "scheduled run 7 pending")
    enrichment.maybe_start_tick()
    assert enrichment._thread is None
    assert enrichment._state["last_skip_reason"] == "scheduled run 7 pending"


def test_tick_disabled_means_no_attempt(monkeypatch, _clean_enrichment_state):
    monkeypatch.setattr(enrichment, "ENABLED", False)
    called = []
    monkeypatch.setattr(enrichment, "pipeline_active",
                        lambda: called.append(1) or None)
    enrichment.maybe_start_tick()
    assert enrichment._thread is None
    assert called == []


def test_load_gate_defers_then_forces(monkeypatch, _clean_enrichment_state):
    """Ambient load is half the box's sustained CPU; enrichment is
    opportunistic work and should not stack on it. The gate defers a tick
    while loadavg(1m) is over the bound, but never starves past
    MAX_LOAD_SKIPS - a busy host gets a tick anyway."""
    monkeypatch.setattr(enrichment, "pipeline_active", lambda: None)
    monkeypatch.setattr(enrichment, "is_running", lambda: False)
    monkeypatch.setattr(enrichment, "LOAD_GATE", 12.0)
    monkeypatch.setattr(enrichment, "MAX_LOAD_SKIPS", 2)
    monkeypatch.setattr(enrichment.os, "getloadavg", lambda: (14.0, 10.0, 8.0))
    class _FakeThread:
        def start(self):
            pass
    started = []
    monkeypatch.setattr(enrichment.threading, "Thread",
                        lambda *a, **k: started.append(1) or _FakeThread())
    enrichment._state["consecutive_load_skips"] = 0
    for _ in range(enrichment.MAX_LOAD_SKIPS):
        enrichment.maybe_start_tick()
        assert enrichment._thread is None
        assert "host load" in enrichment._state["last_skip_reason"]
    assert len(started) == 0
    # Third consecutive over-gate attempt forces a tick anyway.
    enrichment.maybe_start_tick()
    assert started == [1]
    assert enrichment._state["consecutive_load_skips"] == 0


def test_load_gate_off_by_env(monkeypatch, _clean_enrichment_state):
    monkeypatch.setattr(enrichment, "pipeline_active", lambda: None)
    monkeypatch.setattr(enrichment, "is_running", lambda: False)
    monkeypatch.setattr(enrichment, "LOAD_GATE", 0.0)
    monkeypatch.setattr(enrichment.os, "getloadavg", lambda: (99.0, 99.0, 99.0))

    class _FakeThread:
        def start(self):
            pass
    started = []
    monkeypatch.setattr(enrichment.threading, "Thread",
                        lambda *a, **k: started.append(1) or _FakeThread())
    enrichment._state["consecutive_load_skips"] = 0
    enrichment.maybe_start_tick()
    assert started == [1]


def test_score_stories_honours_stop_event():
    src = inspect.getsource(scorer.score_stories)
    assert "stop_event.is_set()" in src
    # The LLM entity steps are the expensive tail a yielding tick must skip.
    gate = src.index("if not stopped:")
    assert src.index("resolve_entities_batch") > gate
    assert src.index("classify_entities_batch") > gate


def test_tick_marks_scoring_as_shared_and_skips_health_report():
    """The source-health trio is a per-RUN report (~20 log lines); a tick must
    not run it ~96x a day."""
    tick_src = inspect.getsource(enrichment._tick)
    assert "shared_tick=True" in tick_src
    score_src = inspect.getsource(scorer.score_stories)
    gate = score_src.index("if not shared_tick:")
    assert score_src.index("check_body_yield") > gate
    assert score_src.index("check_stale_publishers") > gate


def test_scheduler_yields_the_tick_to_a_pending_run():
    with open("app.py") as f:
        tree = ast.parse(f.read())
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_check_schedules")
    src = ast.unparse(fn)
    assert "enrichment.is_running()" in src
    assert "enrichment.request_stop()" in src


def test_env_default_enabled(monkeypatch):
    import importlib
    monkeypatch.delenv("SHARED_ENRICHMENT", raising=False)
    importlib.reload(enrichment)
    assert enrichment.ENABLED is True
    monkeypatch.setenv("SHARED_ENRICHMENT", "0")
    importlib.reload(enrichment)
    assert enrichment.ENABLED is False
    monkeypatch.delenv("SHARED_ENRICHMENT", raising=False)
    importlib.reload(enrichment)
