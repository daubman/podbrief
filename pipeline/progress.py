import threading
import time
from datetime import datetime, timezone
from threading import Lock

_lock = Lock()
_progress = {}
_local = threading.local()


class redirect:
    """Context manager: within THIS thread, update() writes to (user_id, date)
    instead of the caller's key.

    The shared enrichment loop calls fetch/score for every listener, but those
    functions stamp progress under each user's key. A background tick is not a
    listener's run - writing there would make the deploy gate and the UI read
    a tick as a live pipeline. Thread-local so other threads' keys are
    unaffected.
    """

    def __init__(self, user_id, date):
        self.user_id = user_id
        self.date = date

    def __enter__(self):
        _local.key = (self.user_id, self.date)

    def __exit__(self, *a):
        _local.key = None


def log(msg):
    """Print a timestamped log message (YYYY-MM-DD HH:MM:SS UTC)."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def update(user_id, date, step, detail="", pct=None):
    key = getattr(_local, "key", None) or (user_id, date)
    with _lock:
        _progress[key] = {
            "step": step,
            "detail": detail,
            "pct": pct,
            "updated_at": time.time(),
        }


def get(user_id, date):
    with _lock:
        return _progress.get((user_id, date), {"step": "idle", "detail": "", "pct": None})


def clear(user_id, date):
    with _lock:
        _progress.pop((user_id, date), None)


# A step that has not advanced in this long is stuck, not slow. The slowest
# legitimate step is scoring, which updates once per batch (~400s), so 20
# minutes is several missed heartbeats rather than a tight bound.
STALL_ALERT_MINUTES = 20


def stalled_minutes(progress, now=None):
    """Minutes since a RUNNING step last advanced, or None if not applicable.

    The scheduler's other check only fires when NO pipeline thread is alive, so
    a thread blocked on a lock is invisible to it: a logger self-deadlock held
    the pipeline at 0% CPU for 66 minutes with the run still marked "running",
    no error and no log line. Progress carries its own timestamp, which makes a
    stalled step detectable even when the process looks healthy.

    Returns None for an idle or absent step - a run between phases is not
    stalled, it just has nothing to report.
    """
    if not progress:
        return None
    step = progress.get("step")
    if not step or step == "idle":
        return None
    updated = progress.get("updated_at")
    if not updated:
        return None
    return max(0.0, ((now if now is not None else time.time()) - updated) / 60.0)
