"""Flag category labels must be readable, not truncated or overflowing.

`[data-text-size] .feedback-btns button` was written to make the thumb and flag
ICONS big tap targets. But the flag popup renders INSIDE .feedback-btns, so the
descendant selector forced every category button to 18px with a 36px min-width
inside a 220px two-column grid. Labels like "Already heard this" and "Too
promotional" wrapped out of the popup or were cut off unreadably - at every
text-size setting, since the rule carries !important.
"""
import re
from pathlib import Path

INDEX = Path(__file__).resolve().parent.parent / "templates" / "index.html"
SRC = INDEX.read_text()


def test_the_icon_rule_targets_direct_children_only():
    assert "[data-text-size] .feedback-btns > button" in SRC, \
        "the descendant selector still reaches into the flag popup"
    assert not re.search(r"\[data-text-size\] \.feedback-btns button\s*\{", SRC), \
        "the old descendant rule is back"


def test_the_popup_has_its_own_scoped_sizing():
    m = re.search(r"\.flag-popup button\s*\{([^}]*)\}", SRC)
    assert m, "no scoped rule for popup buttons"
    block = m.group(1)
    assert "font-size: 15px" in block
    assert "white-space: normal" in block, "labels cannot wrap onto a second line"
    assert "overflow-wrap: anywhere" in block, "a long word can still overflow"


def test_the_popup_is_wide_enough_and_fits_a_phone():
    # Sliced, not regex-matched: the element carries an onClick containing `=>`,
    # which defeats any `[^>]*` attribute pattern.
    i = SRC.index('className="flag-popup"')
    style = SRC[i: SRC.index("}}>", i)]
    m = re.search(r"minWidth:\s*(\d+)", style)
    assert m, "popup has no minWidth"
    assert int(m.group(1)) >= 280, "220px cannot fit two columns of these labels"
    assert "min(94vw" in style, "popup can exceed the viewport on a phone"


def test_category_buttons_wrap_rather_than_clip():
    m = re.search(r"flagCategories\.map\(cat =>(.*?)\)\)\}", SRC, re.S)
    assert m, "category buttons not found"
    block = m.group(1)
    assert "whiteSpace: 'normal'" in block
    assert "overflowWrap: 'anywhere'" in block
    assert "textOverflow" not in block, "labels must not be truncated"
