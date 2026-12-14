"""Logging many examples in a row must not hang the pipeline.

`log_llm_call` held `_log_lock` and then called `_flush_now()`, which acquires
the same non-reentrant Lock - a self-deadlock on the 10th queued entry, taken
*while still holding the lock*, so every other thread that logged anything
blocked behind it too.

It stayed latent for months because entries trickled in slowly enough for the 5s
timer to drain the queue first. Logging one training example per freshness
candidate writes 10+ rows in a tight loop and hit it immediately: the pipeline
sat at 0% CPU for 66 minutes with every thread in futex_do_wait, no error, no
log line, and the run row still marked "running".

These tests run the real function in a worker thread and FAIL on timeout rather
than hanging the suite.
"""
import sys
import threading

import pytest

sys.path.insert(0, ".")

import pipeline.llm_logger as logger  # noqa: E402


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    """Never touch the database; we are testing the locking, not the insert."""
    inserted = []
    monkeypatch.setattr(logger, "_insert_batch", lambda batch: inserted.append(batch))
    with logger._log_lock:
        logger._log_queue.clear()
    return inserted


def _log_many(n):
    for i in range(n):
        logger.log_llm_call("freshness", f"in-{i}", {"fresh": True})


def _run_with_timeout(fn, seconds=10):
    done = threading.Event()

    def target():
        fn()
        done.set()

    t = threading.Thread(target=target, daemon=True)
    t.start()
    finished = done.wait(seconds)
    assert finished, (
        "log_llm_call deadlocked - this is the 66-minute pipeline hang")


def test_logging_past_the_flush_threshold_does_not_deadlock():
    """The 10th call is the one that used to hang."""
    _run_with_timeout(lambda: _log_many(15))


def test_logging_a_whole_freshness_batch_does_not_deadlock():
    """A 50-candidate batch logs far past the threshold in a tight loop."""
    _run_with_timeout(lambda: _log_many(60))


def test_concurrent_loggers_do_not_deadlock_each_other():
    """The original bug blocked every OTHER thread, not just the caller."""
    def hammer():
        threads = [threading.Thread(target=_log_many, args=(20,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    _run_with_timeout(hammer, seconds=15)


def test_the_lock_is_reentrant_so_a_nested_call_cannot_hang():
    assert isinstance(logger._log_lock, type(threading.RLock())), \
        "a plain Lock here turns any nested acquire into a silent pipeline hang"


def test_entries_are_still_flushed_not_dropped(_no_db):
    _run_with_timeout(lambda: _log_many(12))
    # 12 entries: the 10th triggers a drain of 10; 2 remain queued for the timer.
    flushed = sum(len(b) for b in _no_db)
    assert flushed == 10, _no_db
    with logger._log_lock:
        assert len(logger._log_queue) == 2
