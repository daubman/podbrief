"""Stories with headline-only feeds must be scored on real content.

22 of 125 sources are majority-thin. Hacker News alone contributed 582 stories
with a MEDIAN summary of zero words, and the scorer was asked to produce a
"15+ word clean summary" plus entities from the headline alone - so it invented
them.
"""
from pipeline.scorer import _backfill_thin_summaries, THIN_SUMMARY_WORDS


def test_threshold_is_meaningful():
    assert 10 <= THIN_SUMMARY_WORDS <= 40


def test_batch_with_rich_summaries_is_untouched():
    rich = " ".join(["word"] * 60)
    batch = [(1, "A title", rich, "technology")]
    assert _backfill_thin_summaries(batch) == batch


def test_empty_batch_is_safe():
    assert _backfill_thin_summaries([]) == []


def test_thin_story_without_a_url_is_left_alone():
    # No URL means nothing to fetch; it must not raise or drop the story.
    batch = [(999999, "Headline only", "", "technology")]
    out = _backfill_thin_summaries(batch)
    assert len(out) == 1 and out[0][0] == 999999
