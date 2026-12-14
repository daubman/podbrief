"""Tests for _compute_preference_boost - extracted from scorer.py scoring loop."""
import sys
import json
from unittest.mock import MagicMock

sys.path.insert(0, ".")

from pipeline.scorer import _compute_preference_boost


def _story(topic="ai_artificial_intelligence", source_name="TechCrunch", entities=None):
    s = MagicMock()
    s.topic = topic
    s.source = MagicMock()
    s.source.name = source_name
    s.entities = json.dumps(entities) if entities else None
    return s


def test_no_prefs_returns_zero():
    s = _story()
    assert _compute_preference_boost(s, {}, set(), {}) == 0.0


def test_source_pref_applied():
    s = _story(source_name="Nature")
    pref_map = {("source", "nature"): 0.5}
    boost = _compute_preference_boost(s, pref_map, set(), {})
    assert abs(boost - 0.075) < 0.001  # 0.5 * 0.15


def test_topic_pref_applied():
    s = _story(topic="longevity_health")
    pref_map = {("topic", "longevity_health"): 0.3}
    boost = _compute_preference_boost(s, pref_map, set(), {})
    assert abs(boost - 0.03) < 0.001  # 0.3 * 0.1


def test_entity_pref_applied():
    s = _story(entities=["OpenAI"])
    pref_map = {("entity", "openai"): 0.4}
    boost = _compute_preference_boost(s, pref_map, set(), {})
    assert abs(boost - 0.04) < 0.001  # 0.4 * 0.1


def test_concept_pref_applied():
    s = _story(entities=["AI safety"])
    pref_map = {("concept", "ai safety"): 0.3}
    boost = _compute_preference_boost(s, pref_map, set(), {})
    assert abs(boost - 0.045) < 0.001  # 0.3 * 0.15


def test_watched_entity_boost():
    s = _story(entities=["BioNTech"])
    boost = _compute_preference_boost(s, {}, {"biontech"}, {})
    assert abs(boost - 0.4) < 0.001


def test_parent_pref_decay():
    s = _story(entities=["Apple TV"])
    pref_map = {("entity", "apple"): 0.6}
    parent_cache = {"apple tv": "apple"}
    boost = _compute_preference_boost(s, pref_map, set(), parent_cache)
    assert abs(boost - 0.03) < 0.001  # 0.6 * 0.05


def test_combined_boosts():
    s = _story(topic="ai_artificial_intelligence", source_name="Nature", entities=["OpenAI", "AI safety"])
    pref_map = {
        ("source", "nature"): 0.5,
        ("topic", "ai_artificial_intelligence"): 0.3,
        ("entity", "openai"): 0.4,
        ("concept", "ai safety"): 0.2,
    }
    boost = _compute_preference_boost(s, pref_map, set(), {})
    expected = 0.5 * 0.15 + 0.3 * 0.1 + 0.4 * 0.1 + 0.2 * 0.15
    assert abs(boost - expected) < 0.001


def test_no_source_no_crash():
    s = _story(entities=["OpenAI"])
    s.source = None
    boost = _compute_preference_boost(s, {("entity", "openai"): 0.5}, set(), {})
    assert abs(boost - 0.05) < 0.001


def test_malformed_entities_no_crash():
    s = _story()
    s.entities = "not valid json ["
    boost = _compute_preference_boost(s, {}, set(), {})
    assert boost == 0.0


def test_children_propagation():
    """Story about OpenAI should get boost from Altman preference (reverse direction)."""
    s = _story(entities=["OpenAI"])
    pref_map = {("entity", "altman"): 0.5}
    children_cache = {"openai": ["altman", "chatgpt"]}
    boost = _compute_preference_boost(s, pref_map, set(), {}, children_cache)
    assert abs(boost - 0.015) < 0.001  # 0.5 * 0.03


def test_bidirectional_propagation():
    """Both child->parent and parent->children should work together."""
    s = _story(entities=["ChatGPT"])
    pref_map = {("entity", "openai"): 0.6, ("entity", "altman"): 0.4}
    parent_cache = {"chatgpt": "openai"}
    children_cache = {"openai": ["chatgpt", "altman"]}
    boost = _compute_preference_boost(s, pref_map, set(), parent_cache, children_cache)
    # chatgpt -> parent openai: 0.6 * 0.05 = 0.03
    # No children boost because chatgpt has no children in cache
    assert abs(boost - 0.03) < 0.001
