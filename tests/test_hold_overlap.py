"""A scheduled run in a freshness hold must release the scheduler gate.

Measured 2026-10-06: user 2's run entered its ~95min late-refresh hold at
10:26 UTC while user 1's run sat pending - the model was idle, but the gate
keyed on "any thread alive", so user 1's episode landed ~3h late. A sleeping
pipeline must not block a pending run.

These are source-level checks on app.py in the style of
test_schedule_estimate_per_slot.py: a raw-text search has repeatedly
matched the explanation of a rule instead of the rule, so the source is
parsed and docstrings stripped first.
"""
import ast
import pathlib
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _source_without_comments(rel_path):
    tree = ast.parse((ROOT / rel_path).read_text())
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body[0].value.value = ""
    return ast.unparse(tree)


def test_run_holds_marks_and_releases():
    from pipeline.run_holds import hold, release, is_holding
    assert not is_holding(1)
    hold(1)
    assert is_holding(1)
    assert not is_holding(2)
    release(1)
    assert not is_holding(1)


def test_sleep_with_progress_holds_and_releases():
    """The freshness wait must publish its hold even when it exits early."""
    from pipeline import run_holds
    from pipeline.orchestrator import _sleep_with_progress
    _sleep_with_progress(0.05, user_id=77, episode_date="2026-10-06",
                         deadline=None)
    assert not run_holds.is_holding(77)
    # and during the sleep it is marked - prove via a concurrent observer
    seen = []
    t = threading.Thread(
        target=_sleep_with_progress,
        args=(0.4, 78, "2026-10-06", None))
    def watch():
        time.sleep(0.1)
        seen.append(run_holds.is_holding(78))
    w = threading.Thread(target=watch)
    t.start(); w.start(); t.join(); w.join()
    assert seen == [True]
    assert not run_holds.is_holding(78)


def test_pending_pickup_uses_hold_aware_gate():
    src = _source_without_comments("app.py")
    # pending pickup must gate on _generation_blocking, not "any thread alive"
    before_pending = src.split("ScheduledRun.status == 'pending'", 1)
    assert len(before_pending) == 2
    assert "_generation_blocking()" in before_pending[0]


def test_scheduled_threads_tracked_per_run():
    """One "_scheduled" slot cannot hold two overlapping runs."""
    src = _source_without_comments("app.py")
    assert '_pipeline_threads["_scheduled"]' not in src
    assert '_pipeline_threads.get("_scheduled")' not in src
    assert "_gen_run_id" not in src


def test_same_user_second_run_stays_pending():
    """Hold-release must never start a second pipeline for one listener."""
    src = _source_without_comments("app.py")
    assert 'already has a live run' in src


def test_pending_picked_by_deadline_not_creation():
    src = _source_without_comments("app.py")
    assert "order_by(ScheduledRun.scheduled_for)" in src


def test_clamped_slot_starts_restores_deadline_order():
    """A later deadline must never be created before an earlier one.

    The 2026-10-06 inversion: user 2's est (inflated by hold time) gave user 2
    an 05:05 start while user 1's earlier-deadline run computed 05:16, so
    user 2's row existed first and took the LLM. The clamp lifts user 2's start to
    user 1's, and pending pickup then orders by scheduled_for.
    """
    from datetime import datetime, timezone
    from pipeline.run_estimate import clamped_slot_starts
    base = datetime(2026, 10, 7, tzinfo=timezone.utc)
    user2 = {"deadline": base.replace(hour=13), "start": base.replace(hour=9, minute=5)}
    user1 = {"deadline": base.replace(hour=11), "start": base.replace(hour=9, minute=16)}
    starts = clamped_slot_starts([user2, user1])
    assert starts[0] == base.replace(hour=9, minute=16)  # user 2 clamped up
    assert starts[1] == base.replace(hour=9, minute=16)  # user 1 unchanged
    # No inversion -> no change
    c2 = {"deadline": base.replace(hour=13), "start": base.replace(hour=11, minute=45)}
    starts = clamped_slot_starts([c2, user1])
    assert starts[0] == base.replace(hour=11, minute=45)
    # Single slot -> no change
    starts = clamped_slot_starts([user1])
    assert starts[0] == user1["start"]


def test_estimate_ignores_pre_schema_and_idle_time():
    """timing["total"] folds deliberate waits in; the estimate must see
    compute only, and only rows from the current schema."""
    src = _source_without_comments("pipeline/run_estimate.py")
    assert "TIMING_SCHEMA" in src
    assert "hold_min" in src and "waited_min" in src
    # rows whose schema does not match are skipped before reading totals
    body = src.split("def _estimate_pipeline_duration", 1)[1]
    assert "t.get('schema')" in body or 't.get("schema")' in body
