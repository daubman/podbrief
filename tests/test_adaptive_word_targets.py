"""Test adaptive word targets for chapter generation.

Verifies that chapter word budgets scale correctly with user interest,
story quality, desired depth, and story count.
"""
import sys
sys.path.insert(0, ".")


def _calc_target(weight, desired_min, top_score, n_stories, num_chapters):
    """Reproduce the adaptive word target logic from scriptwriter.py."""
    target_from_duration = desired_min * 150
    per_chapter_budget = max(200, min(550, 3750 // max(num_chapters, 1)))
    base_target = int(target_from_duration * 0.5 + per_chapter_budget * 0.5)
    interest_mult = 0.8 + (min(weight, 2.0) - 0.5) * 0.27
    quality_mult = 0.85 + (min(top_score, 1.0) - 0.5) * 0.5
    depth_mult = 1.0 + max(0, (3 - n_stories)) * 0.15
    target = int(base_target * interest_mult * quality_mult * depth_mult)
    return max(180, min(750, target))


def test_high_interest_topic_gets_more_words():
    high = _calc_target(weight=1.4, desired_min=5, top_score=0.8, n_stories=3, num_chapters=10)
    low = _calc_target(weight=0.6, desired_min=5, top_score=0.8, n_stories=3, num_chapters=10)
    assert high > low, f"High interest {high} should be > low interest {low}"


def test_desired_depth_influences_target():
    deep = _calc_target(weight=1.0, desired_min=5, top_score=0.8, n_stories=3, num_chapters=10)
    shallow = _calc_target(weight=1.0, desired_min=2, top_score=0.8, n_stories=3, num_chapters=10)
    assert deep > shallow, f"5min desired {deep} should be > 2min desired {shallow}"


def test_fewer_stories_gets_more_depth():
    one = _calc_target(weight=1.0, desired_min=4, top_score=0.8, n_stories=1, num_chapters=10)
    five = _calc_target(weight=1.0, desired_min=4, top_score=0.8, n_stories=5, num_chapters=10)
    assert one > five, f"1 story {one} should get more depth than 5 stories {five}"


def test_higher_quality_gets_more_words():
    high_q = _calc_target(weight=1.0, desired_min=4, top_score=1.0, n_stories=3, num_chapters=10)
    low_q = _calc_target(weight=1.0, desired_min=4, top_score=0.3, n_stories=3, num_chapters=10)
    assert high_q > low_q, f"High quality {high_q} should be > low quality {low_q}"


def test_target_within_bounds():
    target = _calc_target(weight=2.0, desired_min=5, top_score=1.0, n_stories=1, num_chapters=5)
    assert 180 <= target <= 750, f"Target {target} out of bounds"
    target = _calc_target(weight=0.5, desired_min=2, top_score=0.3, n_stories=5, num_chapters=20)
    assert 180 <= target <= 750, f"Target {target} out of bounds"


def test_omada_scenario():
    """User 2's health_tech with 1 Omada story should get substantial depth."""
    target = _calc_target(weight=1.2, desired_min=5, top_score=0.8, n_stories=1, num_chapters=9)
    assert target >= 600, f"Omada scenario should get 600+ words, got {target}"


def test_low_interest_world_news():
    """User 1's downvoted world_news should be shorter."""
    target = _calc_target(weight=0.7, desired_min=4, top_score=0.8, n_stories=5, num_chapters=12)
    assert target <= 450, f"Low interest world_news should be <= 450 words, got {target}"


def test_more_chapters_reduces_budget():
    many = _calc_target(weight=1.0, desired_min=4, top_score=0.8, n_stories=3, num_chapters=18)
    few = _calc_target(weight=1.0, desired_min=4, top_score=0.8, n_stories=3, num_chapters=6)
    assert few > many, f"6 chapters {few} should give more per-chapter than 18 chapters {many}"
