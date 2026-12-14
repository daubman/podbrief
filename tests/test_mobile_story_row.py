"""The episode story row must stack on a phone, and the flag popup must not clip.

The row was two columns: title + chips on the left, action buttons pinned right.
On a phone that gave the title roughly half the width while the button column
held a fixed gutter, so titles wrapped to several lines beside mostly-empty
space and the chips were squeezed into what was left.

The flag popup was anchored with `right: 0`, pinning its right edge to the flag
button so it grew LEFTWARDS - and was clipped off the left of the screen while
empty space sat on the right.
"""
import re
from pathlib import Path

INDEX = Path(__file__).resolve().parent.parent / "templates" / "index.html"
SRC = INDEX.read_text()


def _row():
    i = SRC.index('className="episode-story-row"')
    return SRC[i: i + 4200]


def test_the_row_stacks_rather_than_splitting_into_columns():
    row = _row()
    assert "flexDirection: 'column'" in row, "the row is still two columns"
    assert "justifyContent: 'space-between'" not in row.split("story-actions")[0], \
        "title and actions are still pushed to opposite edges"


def test_the_actions_form_a_full_width_wrapping_row():
    row = _row()
    m = re.search(r'className="story-actions"[^>]*style=\{\{([^}]*)\}\}', row, re.S)
    assert m, "no dedicated action row"
    style = m.group(1)
    assert "width: '100%'" in style, "actions do not span the row"
    assert "flexWrap: 'wrap'" in style, "a control can be pushed off the card"
    assert "flexShrink: 0" not in style, "a fixed gutter still competes with the title"


def _popup_style():
    """Text of the popup's style block.

    Matched by slicing, not a regex: the element carries an onClick containing
    `=>`, which defeats any `[^>]*` attribute pattern.
    """
    i = SRC.index('className="flag-popup"')
    return SRC[i: SRC.index("}}>", i)]


def test_the_popup_is_viewport_centred_not_button_anchored():
    style = _popup_style()
    assert "position: 'fixed'" in style, "still absolutely positioned against the button"
    assert "left: '50%'" in style and "translate(-50%, -50%)" in style
    assert "right: 0" not in style, "the right-anchor that caused left clipping is back"


def test_the_popup_cannot_exceed_the_screen():
    style = _popup_style()
    assert "min(94vw" in style, "popup can be wider than a phone"
    assert "maxHeight: '85vh'" in style, "a long list can run off the bottom"
    assert "overflowY: 'auto'" in style


def test_there_is_a_way_out_without_choosing_a_category():
    """Previously the only exit was picking a flag."""
    i = SRC.index('className="flag-popup"')
    start = SRC.rindex('ReactDOM.createPortal(', 0, i)
    before = SRC[start:i]
    assert "setShowFlag(false)" in before, "no backdrop dismiss"
    assert "position: 'fixed', inset: 0" in before, "backdrop does not cover the screen"
