"""Guard against rated-state styling that vanishes on the active story row.

The episode player tints the currently-playing story row with
`rgba(76,175,80,0.15)` - the same green hue used to mean "you rated this up".
A translucent rated-state fill composites with that tint into something
indistinguishable from the tint itself (contrast 1.35), so a rating made while
the story was being read looked like nothing had happened until playback moved
on. This bit the entity/topic chips first and the thumbs buttons second.

Rated states must therefore be OPAQUE, so they read the same on a highlighted
row as on a plain one.
"""
import re
from pathlib import Path

import pytest

INDEX = Path(__file__).resolve().parent.parent / "templates" / "index.html"
ACTIVE_ROW_TINT = "rgba(76,175,80,0.15)"


def _component(name):
    src = INDEX.read_text()
    start = src.index(f"function {name}(")
    # Components are top-level `function` declarations; stop at the next one.
    nxt = src.find("\n    function ", start + 1)
    return src[start: nxt if nxt != -1 else len(src)]


def test_active_row_tint_still_the_hue_we_guard_against():
    """If the highlight changes, this guard needs rethinking, not deleting."""
    assert ACTIVE_ROW_TINT in INDEX.read_text()


@pytest.mark.parametrize("component,state_exprs", [
    ("RatedChip", ["chipState === 1 ?"]),
])
def test_rated_backgrounds_are_opaque(component, state_exprs):
    src = _component(component)
    for expr in state_exprs:
        for m in re.finditer(re.escape(expr), src):
            # The value chosen when the state is active is the branch right after `?`.
            tail = src[m.end(): m.end() + 120]
            active_value = tail.split(":")[0].strip()
            assert "rgba(" not in active_value, (
                f"{component}: active state `{expr}` uses translucent {active_value!r}. "
                "Translucent fills composite with the active-story highlight and become "
                "invisible while the story is playing. Use an opaque colour."
            )


def test_feedback_buttons_clear_the_ua_appearance():
    """iOS Safari's default button rendering suppresses inline background-color.

    A rated thumb stayed grey on mobile while the rating had already persisted
    server-side, because the background never painted.
    """
    src = INDEX.read_text()
    assert "WebkitAppearance: 'none'" in src, \
        "feedback buttons must clear the UA appearance or the background will not paint on iOS"
    assert "appearance: 'none'" in src


def test_rated_state_uses_multiple_visual_channels():
    """No single rendering quirk should be able to hide the rated state."""
    start = INDEX.read_text().index("const fbBtnStyle")
    body = INDEX.read_text()[start:start + 1200]
    assert "backgroundColor:" in body
    assert "border:" in body
    assert "boxShadow:" in body


def test_feedback_button_colours_are_opaque():
    start = INDEX.read_text().index("const fbBtnStyle")
    body = INDEX.read_text()[start:start + 1200]
    assert "rgba(" not in body, "rated fills must be opaque (see module docstring)"


def test_no_inline_styled_button_sets_a_background_without_appearance_reset():
    """iOS Safari suppresses inline background-color on default-styled buttons.

    This is the bug class that made rated thumbs look untouched on mobile for
    three separate reports while the rating persisted correctly server-side.
    """
    import re
    src = INDEX.read_text()
    offenders = []
    for m in re.finditer(r'<button[^>]{0,700}?style=\{\{(.{0,500}?)\}\}', src, re.S):
        body = m.group(1)
        if re.search(r'background\s*:', body) and 'ppearance' not in body:
            offenders.append(re.sub(r'\s+', ' ', body)[:80])
    assert not offenders, (
        f"{len(offenders)} inline-styled button(s) set a background without "
        f"appearance:none - they may not paint on iOS: {offenders[:3]}")


def test_the_watched_toggle_uses_an_opaque_fill_and_a_visible_border():
    """The entity Watching toggle was the last place still using a translucent
    green fill, which is the pattern the rated-state work banned. On Dark GitHub
    over --surface2 it fell to 4.64 against 7.84 for white on #1a5e2a.

    The bigger defect was the UNWATCHED border: var(--border) against these
    surfaces is 1.25-1.55, so the control had no visible edge and did not read
    as a button at all."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent
           / "templates" / "index.html").read_text()
    block = src[src.index("selectedEntity.watched ? '1px solid var(--accent)'"):]
    block = block[:400]
    assert "rgba(76,175,80,0.15)" not in block, "translucent fill is banned here"
    assert "'#1a5e2a'" in block, "use the same opaque green as RatedChip"
    assert "var(--border)" not in block, (
        "var(--border) is 1.25-1.55 against these surfaces - invisible")
    assert "1px solid var(--text-dim)" in block
