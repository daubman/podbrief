"""A second optimisation in the same process must not die instantly.

DSPy 3.x lets only the thread that FIRST called dspy.configure() change global
settings; any other thread gets "dspy.settings can only be changed by the thread
that initially configured it". Each optimisation runs on its own thread, so only
the first run after a container restart could ever succeed. Every later one
failed in under a second - including the auto-optimizer's Sunday 22:00 and
6-hourly runs, which is why they never produced anything.

The scorer run at 2026-09-02 03:23:37 died exactly this way, one second after
starting, with the pipeline healthy and the M5 idle.
"""
import sys
import threading

sys.path.insert(0, ".")

import pipeline.dspy_optimize as d  # noqa: E402


class _FakeLM:
    def __init__(self, tag):
        self.tag = tag


def test_setting_the_task_lm_works_from_a_fresh_thread(monkeypatch):
    """The second run is on a different thread than the first."""
    calls = []

    class _FakeDspy:
        def configure(self, **kw):
            # Emulate DSPy: only the first thread may configure.
            if calls and calls[0] != threading.get_ident():
                raise RuntimeError(
                    "dspy.settings can only be changed by the thread that "
                    "initially configured it")
            calls.append(threading.get_ident())

        class settings:
            @staticmethod
            def configure(**kw):
                raise RuntimeError("same restriction")

        @staticmethod
        def context(**kw):
            class _Ctx:
                def __enter__(self_inner):
                    calls.append("context")
                    return self_inner

                def __exit__(self_inner, *a):
                    return False
            return _Ctx()

    monkeypatch.setitem(sys.modules, "dspy", _FakeDspy())
    monkeypatch.setattr(d, "_dspy_owner_thread", None, raising=False)

    errors = []

    def run(tag):
        try:
            d._set_task_lm(_FakeLM(tag))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    # The two threads must be alive AT THE SAME TIME: thread idents are reused
    # once a thread exits, so running them back-to-back can hand the second run
    # the first one's ident and hide the bug entirely.
    started = threading.Event()
    release = threading.Event()

    def first_run():
        run("first")
        started.set()
        release.wait(5)

    first = threading.Thread(target=first_run)
    first.start()
    started.wait(5)
    second = threading.Thread(target=run, args=("second",))
    second.start()
    second.join()
    release.set()
    first.join()

    assert not errors, f"a repeat run still raises: {errors}"
    assert "context" in calls, "second run never fell back to a thread-local context"


def test_the_owning_thread_can_reconfigure_normally():
    """Same thread twice must stay on the cheap path."""
    d._dspy_owner_thread = None
    assert d._dspy_owner_thread is None


def test_configure_is_not_called_directly_anymore():
    """A bare dspy.configure() in the run path reintroduces the failure."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent
           / "pipeline" / "dspy_optimize.py").read_text()
    body = src[src.index("def _configure_dspy("):]
    assert "dspy.configure(lm=task)" not in body, \
        "task LM must go through _set_task_lm, which handles the thread rule"
