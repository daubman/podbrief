"""A background thread's progress must not land on a listener's key.

The shared enrichment loop calls the same fetch/score functions a real run
does; without the thread-local redirect every tick would paint itself as a
listener's live pipeline - to the UI and to the deploy gate.
"""
import threading

from pipeline import progress


def setup_function():
    progress._progress.clear()


def test_redirect_reroutes_updates_in_this_thread():
    with progress.redirect(0, "2026-01-01"):
        progress.update(1, "2026-01-01", "scoring")
    assert progress.get(0, "2026-01-01")["step"] == "scoring"
    assert progress.get(1, "2026-01-01")["step"] == "idle"


def test_redirect_does_not_leak_after_exit():
    with progress.redirect(0, "2026-01-01"):
        pass
    progress.update(1, "2026-01-01", "scoring")
    assert progress.get(1, "2026-01-01")["step"] == "scoring"
    assert progress.get(0, "2026-01-01")["step"] == "idle"


def test_other_threads_are_unaffected():
    done = threading.Event()

    def worker():
        progress.update(2, "2026-01-01", "scoring")
        done.set()

    with progress.redirect(0, "2026-01-01"):
        t = threading.Thread(target=worker)
        t.start()
        t.join()
        progress.update(1, "2026-01-01", "scoring")
    assert done.is_set()
    assert progress.get(2, "2026-01-01")["step"] == "scoring"
    assert progress.get(0, "2026-01-01")["step"] == "scoring"
    assert progress.get(1, "2026-01-01")["step"] == "idle"
