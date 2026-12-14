"""A feed that succeeds but returns nothing must not look healthy.

`_record_fetch_failure` only fires on an EXCEPTION. A source returning HTTP 200
with zero items - dead URL behind a soft 404, a feed whose entries are all
older than the dedup window, a Google News query that matches nothing - raises
nothing, keeps `consecutive_failures` at 0, and reads as perfectly healthy while
contributing zero stories forever.

Measured 2026-09-02: 147 of 271 enabled sources produced no stories in two days.
A hand-fetched sample of 18 of them found 11 returning literally zero items -
roughly a third of the whole feed list was dead, and nothing anywhere said so.
The visible symptom was an episode that came in at 23 minutes instead of 41.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")

ROOT = Path(__file__).resolve().parent.parent
SRC = (ROOT / "pipeline" / "aggregator.py").read_text()


def test_success_is_recorded_with_the_yield():
    """Recording "it worked" without "it returned N" is what hid this."""
    assert re.search(r"_record_fetch_success\(sid,\s*yielded=", SRC), \
        "fetch success is recorded without the item count"


def test_zero_yield_increments_and_nonzero_resets():
    body = SRC[SRC.index("def _record_fetch_success("):]
    body = body[:body.index("\ndef ", 10)]
    assert "consecutive_empty = 0" in body, "a productive fetch must clear the counter"
    assert "consecutive_empty or 0) + 1" in body, "an empty fetch must increment"


def test_an_alert_fires_before_a_topic_starves_for_long():
    from pipeline.aggregator import EMPTY_YIELD_ALERT
    # Two runs a day: must notice within about a week, but tolerate a weekly blog.
    assert 5 <= EMPTY_YIELD_ALERT <= 20, EMPTY_YIELD_ALERT
    body = SRC[SRC.index("def _record_fetch_success("):]
    body = body[:body.index("\ndef ", 10)]
    assert "source_empty" in body, "no notification category for a silent feed"


def test_the_alert_says_it_is_not_a_fetch_failure():
    """The whole trap is that this looks like success; say so explicitly."""
    body = SRC[SRC.index("def _record_fetch_success("):]
    body = body[:body.index("\ndef ", 10)]
    assert "SUCCEEDS" in body and "starving" in body


def test_the_empty_alert_is_time_based_not_count_based():
    """The enrichment loop fetches every 30 min, so "0 items for 10 fetches"
    fires in 5 hours, not ~5 days - 19 alerts appeared overnight. The count
    threshold stays, but the streak must also be 48h old."""
    from pipeline.aggregator import EMPTY_YIELD_MIN_AGE_H
    assert EMPTY_YIELD_MIN_AGE_H >= 48
    body = SRC[SRC.index("def _record_fetch_success("):]
    body = body[:body.index("\ndef ", 10)]
    assert "empty_since" in body, "the alert must read the streak's age"
    assert "consecutive_empty >= EMPTY_YIELD_ALERT" in body
    assert "EMPTY_YIELD_MIN_AGE_H" in body


def test_the_source_model_carries_the_counters():
    from models.db import Source
    for col in ("consecutive_empty", "last_yield"):
        assert hasattr(Source, col), col


# --- 304 is not starvation ------------------------------------------------
#
# The first version of this detector could not tell a "304 Not Modified" from a
# genuinely empty feed, so every stable source would eventually have read as
# starving. That ambiguity is exactly what fooled ME on 2026-09-02: probing the
# feeds populated the ETag cache, every later probe got 304s, and I reported
# "107 of 265 feeds are dead" when almost all of them were healthy.

def test_fetch_rss_reports_why_the_result_is_empty():
    src = (ROOT / "sources" / "rss.py").read_text()
    body = src[src.index("def fetch_rss("):]
    assert "stats=None" in body, "fetch_rss cannot report why it returned nothing"
    assert 'stats["not_modified"] = True' in body, "304 is not reported"
    assert 'stats["entries"]' in body, "entry count is not reported"


def test_a_304_does_not_count_as_an_empty_feed():
    body = SRC[SRC.index("def _fetch_one("):]
    body = body[:body.index("filter_keywords")]
    assert "not_modified" in body, "the aggregator ignores the 304 signal"
    assert "count_empty=" in body, "the empty counter is not conditioned on it"


def test_the_counter_skips_when_told_to():
    body = SRC[SRC.index("def _record_fetch_success("):]
    body = body[:body.index("\ndef ", 10)]
    assert "elif not count_empty:" in body, \
        "a 304 would still increment consecutive_empty"
    # And the increment must remain for the genuine case.
    assert "consecutive_empty or 0) + 1" in body


def test_a_recovered_feed_clears_its_own_warning():
    """`consecutive_empty` was reset on a good yield and the NOTIFICATION was not.

    Measured 2026-09-16: "Source 'r/homelab' has returned 0 items for 10 runs"
    was still open while that feed served 25 entries and had produced 50 stories
    in 14 days. Two of four open warnings were stale the same way, which buries
    the one that is real - the same failure `StoryFeedback.reviewed` exists to
    prevent.
    """
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    agg = (root / "pipeline" / "aggregator.py").read_text()
    helpers = (root / "routes" / "helpers.py").read_text()

    assert "def _resolve_notification" in helpers, (
        "nothing can mark a notification resolved except a human dismissing it")

    # Strip comments and DOCSTRINGS only: this file documents its own defect,
    # and a raw-text search has three times in this repo matched the
    # documentation rather than the code. Blanking every string constant is too
    # blunt - it erases the "source_empty" category argument being asserted on.
    import ast
    tree = ast.parse(agg)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body[0].value.value = ""
    code = ast.unparse(tree)
    assert "_resolve_notification" in code, (
        "aggregator resets consecutive_empty but never clears the notification")
    assert "source_empty" in code
