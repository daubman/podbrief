"""A topic with one story still earns a chapter.

Requiring two candidates silently discarded any topic that had exactly one
story that day. Measured on 2026-08-30: four of user 1's subscribed topics and
five of user 2's, with surrogacy losing its only story every single day. Those
stories had passed every filter and were dropped for having no company.

Story count is a proxy for "is there enough to say". The real check is applied
after assembly, on the narration that actually got written.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.scriptwriter import MIN_CHAPTER_WORDS

SRC = (ROOT / "pipeline" / "scriptwriter.py").read_text()


def test_one_story_is_enough_to_be_viable():
    m = re.search(r"viable_topics = \[t for t in ranked_topics if len\(by_topic\.get\(t, \[\]\)\) >= (\d+)\]", SRC)
    assert m, "viability filter not found"
    assert int(m.group(1)) == 1


def test_chapters_are_judged_after_assembly():
    assert "len(cleaned.split()) < MIN_CHAPTER_WORDS" in SRC


def test_floor_is_small_enough_for_a_real_one_story_chapter():
    """A single well-sourced segment runs 60-120 words; the floor must not eat it."""
    assert 20 <= MIN_CHAPTER_WORDS <= 50


def test_quick_hits_stays_gone():
    """The merge that used to absorb these chapters must not come back."""
    assert '"topic": "quick_hits"' not in SRC
