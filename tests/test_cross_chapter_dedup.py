"""Tests for _is_story_covered - cross-chapter dedup extracted from scriptwriter.py."""
import sys
import json
from unittest.mock import MagicMock

sys.path.insert(0, ".")

from pipeline.scriptwriter import _is_story_covered


def _story(title, topic="ai", url=None, entities=None):
    s = MagicMock()
    s.title = title
    s.topic = topic
    s.url = url
    s.entities = json.dumps(entities) if entities else None
    s.duplicate_of = None
    s.id = hash(title) % 100000
    return s


def test_title_match_covered():
    s = _story("OpenAI launches GPT-5")
    covered_titles = {"openai launches gpt-5"}
    assert _is_story_covered(s, [], covered_titles, set())


def test_url_match_covered():
    s = _story("Some story", url="https://example.com/article")
    covered_urls = {"https://example.com/article"}
    assert _is_story_covered(s, [], set(), covered_urls)


def test_entity_overlap_covered():
    s1 = _story("OpenAI releases GPT-5 with reasoning", entities=["OpenAI", "GPT-5"])
    s2 = _story("GPT-5 from OpenAI sets new benchmarks", entities=["OpenAI", "GPT-5"])
    assert _is_story_covered(s1, [s2], set(), set())


def test_no_overlap_not_covered():
    s1 = _story("Apple launches Vision Pro", entities=["Apple", "Vision Pro"])
    s2 = _story("Google announces Gemini 3", entities=["Google", "Gemini 3"])
    assert not _is_story_covered(s1, [s2], set(), set())


def test_title_similarity_covered():
    s1 = _story("Trump signs executive order on AI regulation")
    s2 = _story("Trump signs AI regulation executive order")
    assert _is_story_covered(s1, [s2], set(), set())


def test_empty_covered_not_matched():
    s = _story("Any story at all")
    assert not _is_story_covered(s, [], set(), set())


def test_no_entities_no_crash():
    s1 = _story("Story without entities")
    s2 = _story("Another story without entities")
    # Should not crash, falls through to title matching
    _is_story_covered(s1, [s2], set(), set())
