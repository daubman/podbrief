"""Freshness related-coverage gate.

A story can only be a rehash of coverage it relates to. Candidates with no
entity or title link to any coverage item are auto-fresh - measured
2026-09-30: the LLM was dropping 29% of no-coverage candidates on unrelated
evidence (a cooking guide judged stale against Trump/Venezuela coverage).
"""
import sys

sys.path.insert(0, ".")

from pipeline.scriptwriter import (  # noqa: E402
    _coverage_match_index, _match_ents_for, _related_cov_idxs)


def _cov(items):
    return _coverage_match_index(items)


def test_shared_entity_marks_related():
    cov = _cov([{"title": "NASA launches lunar probe", "entities": ["NASA", "lunar probe"], "topic": "science_discovery"}])
    rel = _related_cov_idxs(_match_ents_for(["NASA", "Artemis program"]),
                            frozenset(), cov)
    assert rel == [0]


def test_title_overlap_marks_related():
    cov = _cov([{"title": "White House hosts tech CEOs for dinner", "entities": [], "topic": "us_news"}])
    words = frozenset({"white", "house", "hosts", "tech", "ceos", "dinner"})
    rel = _related_cov_idxs(set(), words, cov)
    assert rel == [0]


def test_no_relation_returns_empty():
    cov = _cov([{"title": "Trump meets Venezuelan president", "entities": ["trump", "venezuela"], "topic": "world_news"}])
    rel = _related_cov_idxs(_match_ents_for(["veggie skewers", "grilling"]),
                            frozenset({"stop", "skewering", "meat"}), cov)
    assert rel == []


def test_generic_entity_alone_not_related():
    """'trump' is in the hyper-common list - sharing it alone cannot link two
    stories, or every US politics story would be 'related' to all coverage."""
    cov = _cov([{"title": "Trump signs executive order", "entities": ["trump"], "topic": "us_news"}])
    rel = _related_cov_idxs(_match_ents_for(["trump"]),
                            frozenset({"x"}), cov)
    assert rel == []
