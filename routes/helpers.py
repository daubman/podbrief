import threading
from datetime import datetime, timezone
from functools import wraps
from flask import request, jsonify

_pipeline_threads = {}
_scheduled_thread = None  # set by app.py scheduler, checked by routes


def require_admin(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        from models.db import get_session, User
        session = get_session()
        try:
            if session.query(User).count() == 0:
                return f(*args, **kwargs)
            admin_id = request.headers.get("X-Admin-User-Id") or request.args.get("admin_user_id")
            if not admin_id:
                return jsonify({"error": "Admin access required"}), 403
            user = session.get(User, int(admin_id))
            if not user or not user.is_admin:
                return jsonify({"error": "Admin access required"}), 403
        finally:
            session.close()
        return f(*args, **kwargs)
    return decorated


def _run_in_thread(user_id, date, func, *args):
    key = (user_id, date)
    # Clean up dead threads
    dead = [k for k, t in _pipeline_threads.items() if not t.is_alive()]
    for k in dead:
        del _pipeline_threads[k]
    if key in _pipeline_threads and _pipeline_threads[key].is_alive():
        return False
    t = threading.Thread(target=func, args=args, daemon=True)
    _pipeline_threads[key] = t
    t.start()
    return True


def _create_notification(category, title, detail=None, level="warning", source_id=None):
    """Raise a notification, or REFRESH the open one for the same thing.

    A recurring check fires every run, and creating a row each time buries the
    notifications that need a decision. `source_health` alone had produced 16 of
    the 44 open rows - "19 source(s) yielding no article text", then 17, 13, 13,
    14, 14, 10, 11, 11, 11, 8, 8, 10, 8, 7, 7 - which is one condition improving
    as fetch fixes landed, not sixteen problems. The count belongs in the title
    of a single row.

    Deduped on (category, source_id) among UNRESOLVED rows, so resolving one
    genuinely lets it fire again next time the condition recurs.
    """
    from models.db import Notification, get_session
    session = get_session()
    try:
        existing = session.query(Notification).filter(
            Notification.category == category,
            Notification.source_id == source_id,
            Notification.resolved == False,  # noqa: E712 - SQL, not Python
        ).order_by(Notification.created_at.desc()).first()
        if existing is not None:
            existing.title = title
            existing.detail = detail
            existing.level = level
            existing.created_at = datetime.now(timezone.utc)
        else:
            session.add(Notification(
                level=level, category=category, source_id=source_id,
                title=title, detail=detail,
            ))
        session.commit()
    finally:
        session.close()


def _resolve_notification(category, source_id=None):
    """Clear the open notification for a condition that no longer holds.

    `_create_notification` dedupes and refreshes, so a recurring problem stays
    one row - but NOTHING ever marked a row resolved except a human clicking
    dismiss, so a condition that fixed itself left a permanent warning.

    That is not cosmetic. On 2026-09-16 "Source 'r/homelab' has returned 0 items
    for 10 runs" was still open while the feed was serving 25 entries with 50
    stories in the last 14 days; it had recovered the day before and
    `consecutive_empty` was already back to 1. Two of the four open warnings were
    stale in exactly this way, and chasing them cost real time that the genuine
    one deserved. It is the same disease `StoryFeedback.reviewed` exists to treat
    - 203 open flags at once, burying the ones still needing a decision.

    Returns True if a row was actually resolved, so a caller can log it.
    """
    from models.db import Notification, get_session
    session = get_session()
    try:
        rows = session.query(Notification).filter(
            Notification.category == category,
            Notification.source_id == source_id,
            Notification.resolved == False,  # noqa: E712 - SQL, not Python
        ).all()
        for r in rows:
            r.resolved = True
        session.commit()
        return bool(rows)
    except Exception:
        return False
    finally:
        session.close()


def commit_with_retry(session, attempts=4, base_delay=0.05):
    """Commit, retrying briefly when SQLite reports the database is locked.

    SQLite allows one writer at a time. A listener rating stories generates
    several concurrent writes (chip, implicit listen, skip), and a contended
    commit otherwise waits the full busy_timeout - 30 SECONDS - before failing.
    That is not a hypothetical: /api/preference returned a 500 to a live click
    on 2026-09-02, and the tri-state chips appeared dead for 30s at a time
    because the UI paints only once the server confirms.

    Short backed-off retries turn a transient collision into a few milliseconds
    instead of half a minute or a lost preference.
    """
    import time
    from sqlalchemy.exc import OperationalError
    for attempt in range(attempts):
        try:
            session.commit()
            return True
        except OperationalError as e:
            if "locked" not in str(e).lower() or attempt == attempts - 1:
                session.rollback()
                raise
            session.rollback()
            time.sleep(base_delay * (2 ** attempt))
    return False
