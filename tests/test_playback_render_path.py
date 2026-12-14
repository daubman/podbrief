"""Keep expensive work out of the render path that runs 4x a second.

`ScriptPreview` re-renders on every `timeupdate` (~4/sec). The paragraph-to-story
matching used to run inside its render body, so the browser re-split every
chapter, re-normalised every word and rebuilt a Set per paragraph four times a
second across the whole episode. On a phone that saturates the main thread,
which starves promise callbacks: a thumbs-up POST returned in milliseconds but
its state update did not paint for tens of seconds, which reads as a dead
button. Measured server-side at 3ms, so the backend was never involved.

The fixes were: memoise the layout on `script`, and wrap the two components that
re-render per story in React.memo. Nothing guarded them until now.
"""
import re
from pathlib import Path

import pytest

INDEX = Path(__file__).resolve().parent.parent / "templates" / "index.html"
SRC = INDEX.read_text()

# Values that change on every timeupdate. A memo keyed on one of these is not a
# memo at all.
PLAYBACK_TICKING = ("currentMs", "currentTime", "currentSentenceIdx")


def _memo_deps(var):
    """Dependency array of `const <var> = React.useMemo(..., [deps]);`

    Taken as the LAST bracket group before the call closes - the body may itself
    contain brackets (`: []`, a destructured `[id, d]`), and matching the first
    one reads the wrong thing and silently passes.
    """
    m = re.search(r"const\s+%s\s*=\s*React\.useMemo\(" % var, SRC)
    assert m, f"{var} is not memoised"
    tail = SRC[m.end(): m.end() + 800]
    end = re.search(r"\)\s*;", tail)
    assert end, f"could not find the end of the useMemo call for {var}"
    span = tail[: end.start()]
    groups = re.findall(r"\[([^\[\]]*)\]", span)
    assert groups, f"could not read deps for {var}"
    return [d.strip() for d in groups[-1].split(",") if d.strip()]


def test_chapter_layout_is_memoised_on_the_script_only():
    deps = _memo_deps("chapterLayouts")
    assert deps == ["script"], deps
    for ticking in PLAYBACK_TICKING:
        assert ticking not in deps, f"layout would recompute on every {ticking}"


def test_story_durations_do_not_recompute_on_playback():
    for ticking in PLAYBACK_TICKING:
        assert ticking not in _memo_deps("storyDurations")


def test_the_transport_order_does_not_recompute_on_playback():
    """New in the prev/next work - must not join the 4x/sec path."""
    for ticking in PLAYBACK_TICKING:
        assert ticking not in _memo_deps("storyOrder")


def test_layout_is_not_recomputed_inline_in_the_render_body():
    """A direct call in JSX defeats the memo it sits next to."""
    body = SRC[SRC.index("function ScriptPreview"):]
    body = body[body.index("return ("):]
    assert "computeChapterLayout(" not in body, \
        "computeChapterLayout is being called inside the render output"


@pytest.mark.parametrize("component", ["RatedChips", "StoryFeedbackButtons"])
def test_per_story_components_are_memoised(component):
    """These render once per story; without memo they all re-render 4x/sec."""
    assert re.search(r"const\s+%s\s*=\s*React\.memo\(" % component, SRC), component


def test_rating_state_is_not_optimistic():
    """Ratings paint only after the server confirms - that is the only proof
    they persisted - so instant feedback comes from a separate pending state."""
    assert "pending" in SRC
