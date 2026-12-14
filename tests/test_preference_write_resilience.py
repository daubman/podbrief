"""A deliberate preference change must survive transient write contention.

SQLite permits one writer at a time. A listener rating stories produces several
concurrent writes (chip, implicit listen, skip), and a contended commit waits
the full `busy_timeout` - 30 SECONDS - before giving up. On 2026-09-02
/api/preference returned a 500 to a live click for exactly this reason, and the
tri-state chips looked dead for 30s at a stretch because the UI only paints once
the server confirms.

Two halves to the fix, and both are needed:
  - server: retry a locked commit with short backoff instead of waiting out
    busy_timeout or losing the write
  - client: a `pending` state so the tap is acknowledged instantly (the same
    fix the thumbs got, which was never carried across to the chips)
"""
import re
import sys
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

sys.path.insert(0, ".")

from routes.helpers import commit_with_retry  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
INDEX = (ROOT / "templates" / "index.html").read_text()


class _Session:
    """Fails with 'database is locked' N times, then succeeds."""

    def __init__(self, fail_times=0, exc=None):
        self.fail_times = fail_times
        self.commits = 0
        self.rollbacks = 0
        self.exc = exc or OperationalError("stmt", {}, Exception("database is locked"))

    def commit(self):
        self.commits += 1
        if self.commits <= self.fail_times:
            raise self.exc

    def rollback(self):
        self.rollbacks += 1


def test_a_transient_lock_is_retried_and_succeeds():
    s = _Session(fail_times=2)
    assert commit_with_retry(s, base_delay=0) is True
    assert s.commits == 3


def test_an_uncontended_commit_does_not_retry():
    s = _Session(fail_times=0)
    assert commit_with_retry(s, base_delay=0) is True
    assert s.commits == 1 and s.rollbacks == 0


def test_persistent_locking_still_raises_rather_than_silently_dropping():
    """Losing a deliberate rating silently is worse than a visible error."""
    s = _Session(fail_times=99)
    with pytest.raises(OperationalError):
        commit_with_retry(s, attempts=3, base_delay=0)


def test_a_non_lock_error_is_not_retried():
    other = OperationalError("stmt", {}, Exception("no such column: bogus"))
    s = _Session(fail_times=99, exc=other)
    with pytest.raises(OperationalError):
        commit_with_retry(s, base_delay=0)
    assert s.commits == 1, "a schema error must fail fast, not retry"


def test_the_preference_endpoint_uses_the_retry():
    src = (ROOT / "routes" / "ratings.py").read_text()
    body = src[src.index("def adjust_preference"):]
    body = body[:body.index("\n@ratings_bp.route")]
    assert "commit_with_retry(" in body, "adjust_preference still uses a bare commit"


def test_the_chip_acknowledges_a_click_before_the_server_answers():
    chip = INDEX[INDEX.index("const cycle = async (e) => {"):]
    chip = chip[:chip.index("const RatedChips")]
    assert "setPending(" in chip, "the chip has no pending state"
    # And the rendered state must follow pending, not only the confirmed value.
    assert re.search(r"const shown = pending === null \? chipState : pending", chip)


def test_the_pending_chip_brightens_rather_than_dims():
    """Dimming reads as 'disabled' - that is why a registered tap looked dead."""
    chip = INDEX[INDEX.index("const cycle = async (e) => {"):]
    chip = chip[:chip.index("const RatedChips")]
    assert "boxShadow: pending !== null" in chip
    assert "scale(1.08)" in chip
    assert "opacity: 0.4" not in chip


def test_chip_fills_stay_opaque_on_the_active_row():
    """rgba() composites with the now-playing tint into invisibility."""
    chip = INDEX[INDEX.index("const cycle = async (e) => {"):]
    chip = chip[:chip.index("const RatedChips")]
    for m in re.finditer(r"background: shown === 1 \? '([^']+)'", chip):
        assert not m.group(1).startswith("rgba"), m.group(1)


# --- diagnostics must not compete for the write lock ----------------------
#
# The lock contention that broke a live preference write coincided with a burst
# of my own ad-hoc scripts against the production database. A read-only session
# cannot take SQLite's single write lock, so a diagnostic can never do that
# again - and the failure is loud (RuntimeError) rather than a silent write.

def test_readonly_session_refuses_every_write_path():
    from models.db import get_readonly_session
    s = get_readonly_session()
    try:
        for name in ("commit", "add", "add_all", "delete"):
            with pytest.raises(RuntimeError) as e:
                getattr(s, name)(object())
            assert "read-only" in str(e.value)
    finally:
        s.close()


def test_readonly_session_does_not_break_reading():
    """flush() must NOT be blocked: SQLAlchemy autoflushes before every query.

    Blocking it made the session refuse the one thing it exists for. Asserted
    without touching the database, so a stale local schema cannot mask it.
    """
    from models.db import get_readonly_session
    s = get_readonly_session()
    try:
        assert s.flush() is None, "flush must be a harmless no-op, not a refusal"
        assert s.autoflush is False, "autoflush would open a write transaction"
    finally:
        s.close()


def test_the_error_names_the_escape_hatch():
    """A diagnostic that genuinely needs to write should know what to call."""
    from models.db import get_readonly_session
    s = get_readonly_session()
    try:
        with pytest.raises(RuntimeError) as e:
            s.commit()
        assert "get_session()" in str(e.value)
    finally:
        s.close()
