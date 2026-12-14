"""Tests for _cluster_pick_score - ensures richer stories are preferred in dedup clusters."""
import sys
from unittest.mock import MagicMock

sys.path.insert(0, ".")

from pipeline.dedup import _cluster_pick_score


def _story(base_score=0.5, summary="", clean_summary="", title="Test Story"):
    s = MagicMock()
    s.base_score = base_score
    s.relevance_score = base_score
    s.summary = summary
    s.clean_summary = clean_summary
    s.title = title
    return s


def test_higher_score_wins_with_similar_content():
    """When summaries are similar length, higher base_score should win."""
    high = _story(0.8, summary="Short summary here.", title="Story A")
    low = _story(0.5, summary="Short summary here.", title="Story B")
    assert _cluster_pick_score(high) > _cluster_pick_score(low)


def test_richer_content_can_overcome_small_score_gap():
    """A story with much richer content should overcome a small score gap."""
    thin = _story(0.75, summary="Bare fact.", title="Short")
    rich = _story(0.7, summary="A" * 500, title="Longer analytical title with context")
    assert _cluster_pick_score(rich) > _cluster_pick_score(thin)


def test_content_bonus_capped():
    """Content bonus should be capped at 0.2 even for very long summaries."""
    huge = _story(0.5, summary="A" * 5000, title="Very long title " * 10)
    assert _cluster_pick_score(huge) <= 0.5 + 0.2 + 0.001


def test_empty_content_no_bonus():
    """Stories with no summary or title get no content bonus."""
    empty = _story(0.6, summary="", clean_summary="", title="")
    assert _cluster_pick_score(empty) == 0.6


def test_wisconsin_scenario():
    """BBC analytical story should not lose to NYT bare-facts when scores are close."""
    nyt = _story(0.75, summary="The upset victory sets up a traditional matchup.",
                 title="Center-Left Candidate Defeats Democratic Socialist")
    bbc = _story(0.6, summary="Centrist projected to beat democratic socialist, breaking a recent nationwide trend.",
                 title="Wisconsin result halts winning streak for Democratic Party's left wing")
    guardian = _story(0.7, summary="Crowley pulls off last-minute victory in tight race " * 10,
                      title="David Crowley defeats Francesca Hong to win primary")
    # Guardian with long RSS summary should beat NYT
    assert _cluster_pick_score(guardian) >= _cluster_pick_score(nyt)
    # BBC should not be too far behind NYT despite lower base_score
    gap = _cluster_pick_score(nyt) - _cluster_pick_score(bbc)
    assert gap < 0.2, f"BBC analytical story too far behind NYT bare-facts: gap={gap:.3f}"


def test_score_uses_rss_summary_not_just_clean():
    """Should use the full RSS summary, not just the one-sentence clean_summary."""
    short_clean = _story(0.6, summary="Very long detailed RSS feed summary " * 20,
                         clean_summary="One sentence.", title="Test")
    assert _cluster_pick_score(short_clean) > 0.6 + 0.1
