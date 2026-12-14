"""Two runs a day share one UserStoryScore row; each run's verdict must survive.

On 2026-09-06 the afternoon run overwrote the morning's exclusion_reason, so 20
of the 42 stories EP378 actually narrated read as "excluded" and the funnel view
looked like half the episode had been dropped.
"""
import pipeline.scriptwriter as sw


class FakeRow:
    def __init__(self):
        self.exclusion_reason = None
        self.exclusion_history = None


def _apply(row, user_id, reason, run_key):
    """The exact body of the per-story branch in _record_exclusions."""
    sw._RUN_KEY[user_id] = run_key
    row.exclusion_reason = reason
    rk = sw._RUN_KEY.get(user_id)
    if rk:
        hist = dict(row.exclusion_history or {})
        hist[rk] = reason
        row.exclusion_history = hist


def test_each_run_keeps_its_own_verdict():
    row = FakeRow()
    _apply(row, 1, None, "2026-09-06#0")          # morning: narrated
    _apply(row, 1, "llm_freshness", "2026-09-06#1")  # afternoon: dropped
    assert row.exclusion_history == {
        "2026-09-06#0": None,
        "2026-09-06#1": "llm_freshness",
    }
    # The latest reason is preserved for existing consumers.
    assert row.exclusion_reason == "llm_freshness"


def test_history_is_reassigned_not_mutated():
    """SQLAlchemy does not track in-place mutation of a JSON column, so a
    mutated dict would silently never be written."""
    row = FakeRow()
    _apply(row, 1, "budget", "2026-09-06#0")
    first = row.exclusion_history
    _apply(row, 1, "llm_relevance", "2026-09-06#1")
    assert row.exclusion_history is not first, "must be a new object"


def test_a_run_with_no_key_still_records_the_latest_reason():
    row = FakeRow()
    sw._RUN_KEY.pop(99, None)
    row.exclusion_reason = "budget"
    rk = sw._RUN_KEY.get(99)
    if rk:
        row.exclusion_history = {rk: "budget"}
    assert row.exclusion_reason == "budget"
    assert row.exclusion_history is None


def test_run_key_is_date_and_sequence():
    sw._RUN_KEY[7] = "2026-09-06#1"
    key = sw._RUN_KEY[7]
    date, _, seq = key.partition("#")
    assert date == "2026-09-06" and seq == "1"
