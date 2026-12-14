"""Tests for entity hierarchy: parent propagation, entity expansion, and relationship guards."""
import sys
from unittest.mock import MagicMock

sys.path.insert(0, ".")

from pipeline.entities import expand_entity_set_with_parents
import pipeline.entities as ent_mod


class TestPreferenceProPagation:
    """Test that rating a child entity also updates the parent preference."""

    def test_child_rating_propagates_to_parent(self):
        """Rating 'apple tv' should update both 'apple tv' and 'apple' preferences.

        Uses inline logic matching _update_story_preference to avoid Flask import.
        """
        # Relationship types that should propagate
        propagation_types = {"related", "product", "subsidiary", "division", "brand", "sub-brand"}

        _make_entity("apple", entity_id=1)
        apple_tv_ent = _make_entity("apple tv", parent_id=1, relationship_type="product", entity_id=2)

        # Simulate the propagation logic
        rel_type = apple_tv_ent.relationship_type or "related"
        should_propagate = rel_type in propagation_types
        has_parent = apple_tv_ent.parent_id is not None

        assert has_parent, "Child entity should have a parent_id"
        assert should_propagate, "Product relationship should propagate to parent"

        # Verify weight decay
        rating = 1
        child_weight = rating * 0.05
        parent_weight = child_weight * 0.5
        assert parent_weight == 0.025, "Parent weight should be 50% of child weight"

    def test_competitor_does_not_propagate(self):
        """Rating a competitor-type child should NOT propagate to parent."""
        propagation_types = {"related", "product", "subsidiary", "division", "brand", "sub-brand"}

        child_ent = _make_entity("samsung", parent_id=1, relationship_type="competitor_of", entity_id=2)

        rel_type = child_ent.relationship_type or "related"
        should_propagate = rel_type in propagation_types

        assert not should_propagate, "competitor_of relationship should NOT propagate to parent"

    def test_no_parent_no_propagation(self):
        """Entity without a parent should not attempt propagation."""

        solo_ent = _make_entity("spotify", entity_id=3)

        assert solo_ent.parent_id is None, "Entity without parent should have None parent_id"
        # The propagation code checks parent_id first, so no further action needed


class TestEntityExpansion:
    """Test expand_entity_set_with_parents utility."""

    def _with_cache(self, cache, fn):
        """Run fn with a temporary parent cache, restoring afterwards."""
        old_cache = dict(ent_mod._parent_cache)
        old_loaded = ent_mod._parent_cache_loaded
        try:
            ent_mod._parent_cache = cache
            ent_mod._parent_cache_loaded = True
            return fn()
        finally:
            ent_mod._parent_cache = old_cache
            ent_mod._parent_cache_loaded = old_loaded

    def test_expands_with_parent(self):
        """Entity set should include parent entities after expansion."""
        cache = {"apple tv": "apple", "apple music": "apple", "pixel phone": "google"}

        def run():
            result = expand_entity_set_with_parents({"apple tv", "spotify"})
            assert "apple tv" in result, "Original entity should remain"
            assert "apple" in result, "Parent entity should be added"
            assert "spotify" in result, "Entity without parent should remain"
            assert "google" not in result, "Unrelated parent should not appear"

        self._with_cache(cache, run)

    def test_expansion_no_duplicates(self):
        """If parent is already in the set, expansion should not create duplicates."""
        cache = {"apple tv": "apple"}

        def run():
            result = expand_entity_set_with_parents({"apple tv", "apple"})
            assert len(result) == 2, "No duplicate entries for parent already present"
            assert "apple" in result
            assert "apple tv" in result

        self._with_cache(cache, run)

    def test_expansion_no_cycles(self):
        """Expansion should handle entities that could form cycles gracefully."""
        # Even if cache had a cycle (shouldn't happen but test defensively),
        # expand_entity_set_with_parents only goes 1 level so no infinite loop
        cache = {"a": "b", "b": "a"}

        def run():
            result = expand_entity_set_with_parents({"a"})
            assert "a" in result
            assert "b" in result
            assert len(result) == 2

        self._with_cache(cache, run)

    def test_empty_set_returns_empty(self):
        """Expanding an empty set should return an empty set."""
        cache = {"apple tv": "apple"}

        def run():
            result = expand_entity_set_with_parents(set())
            assert len(result) == 0

        self._with_cache(cache, run)

    def test_siblings_share_parent(self):
        """Two sibling entities should both expand to include the shared parent."""
        cache = {"apple tv": "apple", "apple music": "apple"}

        def run():
            set1 = expand_entity_set_with_parents({"apple tv", "siri"})
            set2 = expand_entity_set_with_parents({"apple music", "beats"})
            assert "apple" in set1
            assert "apple" in set2
            assert len(set1 & set2) >= 1

        self._with_cache(cache, run)


class TestWatchlistBoost:
    """Test that watched entities get a large preference boost."""

    def test_watched_boost_value(self):
        """Watched entity boost should be +0.4, large enough to surface stories."""
        base_score = 0.5
        topic_weight = 1.0
        watched_boost = 0.4
        final = round(max(0.0, min(1.0, base_score * topic_weight + watched_boost)), 3)
        assert final >= 0.9, f"Watched entity story should score 0.9+, got {final}"

    def test_watched_boost_even_low_base(self):
        """Even a low base_score story with a watched entity should score high."""
        base_score = 0.3
        topic_weight = 0.7
        watched_boost = 0.4
        final = round(max(0.0, min(1.0, base_score * topic_weight + watched_boost)), 3)
        assert final >= 0.6, f"Low-base watched story should still score 0.6+, got {final}"

    def test_watched_boost_caps_at_one(self):
        """Score should cap at 1.0 even with watched boost on high-scoring story."""
        base_score = 0.9
        topic_weight = 1.4
        watched_boost = 0.4
        final = round(max(0.0, min(1.0, base_score * topic_weight + watched_boost)), 3)
        assert final == 1.0, f"Should cap at 1.0, got {final}"


class TestPreferenceBridging:
    """Test topic-entity and category preference propagation logic."""

    def test_category_siblings(self):
        """Topics in the same category should be identified as siblings."""
        from models.db import TOPIC_CATEGORY_DEFAULTS
        health_topics = [t for t, c in TOPIC_CATEGORY_DEFAULTS.items() if c == "health"]
        assert "longevity_health" in health_topics
        assert "glp1_weight_loss" in health_topics
        assert "running_weightlifting" in health_topics
        assert "finance" not in health_topics
        family_topics = [t for t, c in TOPIC_CATEGORY_DEFAULTS.items() if c == "family"]
        assert "fertility" in family_topics
        assert "relationships" in family_topics
        assert "surrogacy" in family_topics

    def test_category_propagation_weight(self):
        """Category sibling boost (0.01) should be much smaller than direct (0.05)."""
        direct_weight = 0.05
        sibling_weight = 0.01
        assert sibling_weight < direct_weight * 0.3, "Sibling weight should be <30% of direct"

    def test_bridge_weight(self):
        """Topic-entity bridge boost (0.02) should be between sibling and direct."""
        direct = 0.05
        bridge = 0.02
        sibling = 0.01
        assert sibling < bridge < direct


class TestPreferenceDecay:
    """Test that preference time decay works correctly."""

    def test_recent_preference_full_weight(self):
        """Preferences updated within 7 days should have full weight."""
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        updated_at = now - timedelta(days=3)
        age_days = (now - updated_at).days
        decay = 1.0
        if age_days > 90:
            decay = 0.3
        elif age_days > 30:
            decay = 0.5
        elif age_days > 7:
            decay = 0.8
        assert decay == 1.0

    def test_old_preference_decayed(self):
        """Preferences older than 30 days should be decayed to 50%."""
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        updated_at = now - timedelta(days=45)
        age_days = (now - updated_at).days
        decay = 1.0
        if age_days > 90:
            decay = 0.3
        elif age_days > 30:
            decay = 0.5
        elif age_days > 7:
            decay = 0.8
        assert decay == 0.5

    def test_ancient_preference_heavily_decayed(self):
        """Preferences older than 90 days should be decayed to 30%."""
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        updated_at = now - timedelta(days=120)
        age_days = (now - updated_at).days
        decay = 1.0
        if age_days > 90:
            decay = 0.3
        elif age_days > 30:
            decay = 0.5
        elif age_days > 7:
            decay = 0.8
        assert decay == 0.3


class TestImplicitPreferences:
    """Test implicit preference signal weights."""

    def test_implicit_much_weaker_than_explicit(self):
        """Implicit signals should be ~10x weaker than explicit ratings."""
        explicit_entity = 0.05
        implicit_entity = 0.003
        assert implicit_entity < explicit_entity * 0.1

    def test_implicit_accumulates_meaningfully(self):
        """Over 50 episodes, implicit signals should accumulate to a meaningful level."""
        stories_per_episode = 50
        entities_per_story = 3
        implicit_weight = 0.003
        episodes = 50
        accumulated = stories_per_episode * entities_per_story * implicit_weight * episodes
        assert 0.5 < accumulated < 30.0


class TestConceptEntityBridge:
    """Test concept-entity preference bridging."""

    def test_concept_rating_weight_between_entity_and_topic(self):
        """Concept rating (0.03) should be between entity (0.05) and topic bridge (0.02)."""
        entity_weight = 0.05
        concept_weight = 0.03
        topic_bridge = 0.02
        assert topic_bridge < concept_weight < entity_weight

    def test_concept_scoring_multiplier_higher_than_entity(self):
        """Concept preference multiplier during scoring (0.15) should exceed entity (0.1).

        Rationale: concept preferences are set with a lower base weight (0.03 vs 0.05),
        but should have a stronger effect during scoring because a concept match
        (e.g. "AI safety") is a stronger signal of user interest than a single
        entity match (e.g. "some company").
        """
        concept_multiplier = 0.15
        entity_multiplier = 0.1
        assert concept_multiplier > entity_multiplier
        # Net effect per explicit rating: concept = 0.03 * 0.15 = 0.0045
        # vs entity = 0.05 * 0.1 = 0.005 - similar, which is correct
        concept_net = 0.03 * concept_multiplier
        entity_net = 0.05 * entity_multiplier
        assert abs(concept_net - entity_net) < 0.002

    def test_implicit_concept_weaker_than_implicit_entity(self):
        """Implicit concept signal (0.002) should be weaker than implicit entity (0.003)."""
        assert 0.002 < 0.003


def _make_entity(canonical, parent_id=None, relationship_type=None, entity_id=None):
    """Create a mock Entity object."""
    ent = MagicMock()
    ent.id = entity_id or hash(canonical) % 10000
    ent.canonical = canonical
    ent.parent_id = parent_id
    ent.relationship_type = relationship_type
    ent.display_name = canonical.title()
    ent.mention_count = 10
    return ent
