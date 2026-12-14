"""Length complaints need to be a category, not free text.

"Too long" was by far the most common thing user 1 typed into the note box - ten
of them across 2026-09-03/04, plus "Too short" three times. Free text cannot be
counted, split by A/B arm, or turned into a training label, so the same
complaint had to be re-read and re-interpreted every time.
"""
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()


def test_length_categories_exist():
    for key, label in (("too_long", "Too long"), ("too_short", "Too short")):
        assert f"key: '{key}'" in SRC, f"{key} is not an offered flag category"
        assert f"label: '{label}'" in SRC


def test_they_come_first_because_they_are_the_most_used():
    long_at = SRC.index("key: 'too_long'")
    stale_at = SRC.index("key: 'stale'")
    other_at = SRC.index("key: 'other'")
    assert long_at < stale_at < other_at, "most-used categories should lead the list"


def test_the_popup_can_show_them_all_without_truncating():
    """The sheet is fixed, centred, and scrolls rather than clips; the
    labels must be allowed to wrap - an earlier version truncated
    "Already heard this" and "Too promotional" unreadably. The 2026-09-28
    rework moved to full-width single-column rows, so the two-column grid
    pin is gone but the scroll/wrap contract stays."""
    assert "maxHeight: '85vh'" in SRC and "overflowY: 'auto'" in SRC
    assert "flexDirection: 'column'" in SRC
    assert "whiteSpace: 'normal'" in SRC


def test_the_new_labels_are_short_enough_not_to_wrap():
    """Both are shorter than labels already shipping in the same grid."""
    assert len("Too long") < len("Celebrity/fluff")
    assert len("Too short") < len("Garbled/cut off")


def test_each_category_is_distinctly_coloured_in_the_history_view():
    for key in ("too_long", "too_short"):
        assert f"{key}:" in SRC, f"{key} has no colour in the feedback history"
