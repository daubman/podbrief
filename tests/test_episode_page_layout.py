"""Two rendering bugs reported from screenshots on 2026-08-31.

1. The flag button rendered OUTSIDE the story card when the title was long.
   Cause: the title's flex child had no `min-width: 0`, and a flex item's
   default `min-width: auto` prevents it shrinking below its content - so a
   three-line title pushed the feedback buttons past the card border.

2. The first story in a chapter had no play button and no highlight while its
   own narration played, and the SECOND story was highlighted instead.
   Cause: the sentence matcher could switch away from story 0 on the very first
   sentence, leaving story 0 with no sentences, hence no duration entry.
"""
from pathlib import Path

INDEX = Path(__file__).resolve().parent.parent / "templates" / "index.html"
SRC = INDEX.read_text()


def test_story_row_title_can_shrink():
    assert "flex: 1, minWidth: 0" in SRC, \
        "a flex child without min-width:0 pushes siblings outside the container"


def test_feedback_buttons_do_not_shrink():
    idx = SRC.index('className="feedback-btns"')
    assert "flexShrink: 0" in SRC[idx:idx + 300]


def test_first_sentence_is_anchored_to_the_first_story():
    assert "sentAssignments[0] = 0" in SRC, \
        "story 0 must not be skippable, or it gets no duration entry"


def test_stories_matching_no_sentences_still_get_a_range():
    """Otherwise a story whose title shares no vocabulary with its narration is
    unseekable and never highlights."""
    assert "inferred from its" in SRC or "prevEnd" in SRC
    idx = SRC.index("const storyRanges")
    block = SRC[idx:idx + 1800]
    assert "nextStart" in block and "prevEnd" in block


def test_duration_lookup_still_guards_missing_entries():
    # Even with the fix, a missing entry must not throw.
    assert "storyDurations && item.story.id ? storyDurations[item.story.id] : null" in SRC
