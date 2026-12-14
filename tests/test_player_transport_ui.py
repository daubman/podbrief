"""The prev/next transport must be usable on a phone at any text size.

Text scaling in this app is SCOPED: only `.episode-story-row` and
`.script-chapter` (plus a couple of explicit rules) respond to --text-scale. The
transport lives in the sticky header, outside those scopes, so an inline
fontSize would have stayed 13px while the rest of the page grew to 1.6x - small,
unscaled controls next to large text.

The other half is hit area. A skip control that is hard to tap produces exactly
the signal we least want: a mis-tap recorded as a deliberate "not this one".
"""
import re
from pathlib import Path

import pytest

INDEX = Path(__file__).resolve().parent.parent / "templates" / "index.html"
SRC = INDEX.read_text()

MIN_TOUCH_PX = 44          # smallest reliably tappable target
TEXT_SCALES = {"small": 1.0, "medium": 1.3, "large": 1.6}


def _css_block(selector):
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", SRC)
    assert m, f"missing CSS block for {selector}"
    return m.group(1)


def test_the_transport_row_is_rendered_with_its_class():
    assert 'className="player-transport"' in SRC


def test_touch_target_is_big_enough_on_a_phone():
    block = _css_block(".player-transport button")
    m = re.search(r"min-height:\s*(\d+)px", block)
    assert m and int(m.group(1)) >= MIN_TOUCH_PX, block


@pytest.mark.parametrize("size,scale", TEXT_SCALES.items())
def test_buttons_scale_with_the_text_size_setting(size, scale):
    """13px at 1.6x is 20.8px - the control must grow with the page."""
    block = _css_block(".player-transport button")
    m = re.search(r"font-size:\s*calc\((\d+)px\s*\*\s*var\(--text-scale\)\)", block)
    assert m, f"transport font does not use --text-scale: {block}"
    assert int(m.group(1)) * scale >= 13


def test_the_declared_text_scales_are_the_ones_we_tested_against():
    for size, scale in TEXT_SCALES.items():
        if size == "small":
            continue
        assert re.search(
            r'\[data-text-size="%s"\]\s*\{\s*--text-scale:\s*%s' % (size, scale), SRC
        ), size


def test_labels_cannot_overflow_a_narrow_screen():
    """At 1.6x on a 320px phone the two buttons are ~150px each."""
    block = _css_block(".player-transport button")
    assert "text-overflow: ellipsis" in block
    assert "white-space: nowrap" in block
    assert "min-width: 0" in block


def test_no_inline_font_size_overrides_the_scaled_rule():
    """An inline fontSize wins over a stylesheet rule and silently unscales it."""
    m = re.search(r'className="player-transport"[^>]*>(.*?)</div>', SRC, re.S)
    assert m, "transport row not found"
    assert "fontSize" not in m.group(1), "inline fontSize defeats --text-scale"


def test_prev_and_next_are_both_present_and_labelled():
    # The feed player gained its own transport row, so match the episode one
    # specifically: it is the row wired to jumpStory.
    rows = re.findall(r'className="player-transport"(.*?)</div>', SRC, re.S)
    row = next(r for r in rows if "jumpStory" in r)
    assert "jumpStory(-1)" in row and "jumpStory(1)" in row
    # A title attribute is what explains "prev restarts this one first".
    assert row.count("title=") == 2, "both controls need a tooltip"
