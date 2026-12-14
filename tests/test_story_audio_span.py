"""Story -> audio span, the basis of per-story playback and share links.

Verified against production: 101/101 stories in the 2026-08-31 episodes had a
span whose spoken sentences matched that story's own narration.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.story_audio import _chapter_span


def _sentences(paras_with_times):
    """[(para_idx, start, end), ...] -> sentence dicts."""
    return [{"para": p, "start_ms": a, "end_ms": b} for p, a, b in paras_with_times]


CHAPTER = {"story_ids": [10, 11, 12], "story_para_counts": [1, 1, 1]}


def test_span_without_a_spoken_header():
    sents = _sentences([(0, 0, 1000), (0, 1000, 2000),
                        (1, 2000, 3000),
                        (2, 3000, 4500)])
    assert _chapter_span(CHAPTER, sents, 0) == (0, 2000)
    assert _chapter_span(CHAPTER, sents, 1) == (2000, 3000)
    assert _chapter_span(CHAPTER, sents, 2) == (3000, 4500)


def test_span_when_the_spoken_header_survived_as_paragraph_zero():
    """TTS preprocesses before splitting, so a long header can become para 0.

    The offset must come from the stamped indices; assuming zero would hand
    every story the paragraph before its own.
    """
    sents = _sentences([(0, 0, 500),          # "Now, in G.L.P.-1 & Weight Loss."
                        (1, 500, 1500),
                        (2, 1500, 2500),
                        (3, 2500, 3500)])
    assert _chapter_span(CHAPTER, sents, 0) == (500, 1500)
    assert _chapter_span(CHAPTER, sents, 1) == (1500, 2500)
    assert _chapter_span(CHAPTER, sents, 2) == (2500, 3500)


def test_multi_paragraph_story_spans_all_its_paragraphs():
    chapter = {"story_ids": [10, 11], "story_para_counts": [2, 1]}
    sents = _sentences([(0, 0, 1000), (1, 1000, 2000), (2, 2000, 3000)])
    assert _chapter_span(chapter, sents, 0) == (0, 2000)
    assert _chapter_span(chapter, sents, 1) == (2000, 3000)


def test_no_span_without_an_exact_map():
    sents = _sentences([(0, 0, 1000)])
    assert _chapter_span({"story_ids": [1, 2]}, sents, 0) is None
    assert _chapter_span({"story_ids": [1, 2], "story_para_counts": [1]}, sents, 0) is None


def test_no_span_when_sentences_are_unstamped():
    """Episodes generated before TTS recorded paragraph indices."""
    sents = [{"start_ms": 0, "end_ms": 1000}]
    assert _chapter_span(CHAPTER, sents, 0) is None


def test_implausible_offset_is_refused_rather_than_guessed():
    """Three spare paragraphs means the map does not describe this audio."""
    sents = _sentences([(0, 0, 500), (1, 500, 1000), (2, 1000, 1500),
                        (3, 1500, 2000), (4, 2000, 2500), (5, 2500, 3000)])
    assert _chapter_span(CHAPTER, sents, 0) is None
