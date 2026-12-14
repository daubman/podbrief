"""run_with_lock_retry must ride out writer contention, not pass it through.

SQLite WAL serializes writers; during a run there is always a commit in
flight, and a one-shot best-effort writer (llm_examples, metrics, segment
cache) was dropping rows whenever it lost the 30s busy-timeout race.
"""
import sys

import pytest

sys.path.insert(0, ".")

from models.db import is_lock_error, run_with_lock_retry  # noqa: E402


def test_retries_through_lock_errors():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("(sqlite3.OperationalError) database is locked")
        return "ok"

    assert run_with_lock_retry(flaky, base_delay=0.01) == "ok"
    assert len(calls) == 3


def test_non_lock_errors_do_not_retry():
    calls = []

    def broken():
        calls.append(1)
        raise ValueError("column does not exist")

    with pytest.raises(ValueError):
        run_with_lock_retry(broken, base_delay=0.01)
    assert len(calls) == 1


def test_gives_up_after_attempts():
    calls = []

    def always_locked():
        calls.append(1)
        raise RuntimeError("database is locked")

    with pytest.raises(RuntimeError):
        run_with_lock_retry(always_locked, attempts=3, base_delay=0.01)
    assert len(calls) == 3


def test_is_lock_error_matches_only_contention():
    assert is_lock_error(Exception("database is locked"))
    assert is_lock_error(Exception("Database is Locked"))
    assert not is_lock_error(Exception("no such table: foo"))
