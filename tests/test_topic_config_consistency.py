"""A new topic must be added to FOUR config locations or it half-exists.

CLAUDE.md documents the four; nothing enforced it. A topic missing from
TOPIC_LABELS renders as a raw key in the UI chips ("running weightlifting"),
one missing from TOPIC_CATEGORY_DEFAULTS lands in no chapter group, and one
missing from DEFAULT_TOPIC_WEIGHTS is never offered to a new listener.
"""
from config import TOPIC_LABELS
from models.db import TOPIC_CATEGORY_DEFAULTS, TOPIC_TIER_DEFAULTS
from sources.seed import DEFAULT_SOURCES, DEFAULT_TOPIC_WEIGHTS

_LOCATIONS = {
    "TOPIC_LABELS": set(TOPIC_LABELS),
    "TOPIC_CATEGORY_DEFAULTS": set(TOPIC_CATEGORY_DEFAULTS),
    "TOPIC_TIER_DEFAULTS": set(TOPIC_TIER_DEFAULTS),
    "DEFAULT_TOPIC_WEIGHTS": set(DEFAULT_TOPIC_WEIGHTS),
}


def test_all_four_config_locations_hold_the_same_topics():
    union = set().union(*_LOCATIONS.values())
    missing = {name: sorted(union - keys)
               for name, keys in _LOCATIONS.items() if union - keys}
    assert not missing, f"topics absent from some config locations: {missing}"


def test_every_seeded_source_has_a_labelled_topic():
    """A source on an unlabelled topic yields stories that never reach a chapter."""
    orphans = sorted({s["topic"] for s in DEFAULT_SOURCES} - set(TOPIC_LABELS))
    assert not orphans, f"sources on unlabelled topics: {orphans}"


def test_every_topic_has_at_least_one_source():
    """A topic a listener can subscribe to with no source is a silent dead end."""
    covered = {s["topic"] for s in DEFAULT_SOURCES}
    empty = sorted(set(TOPIC_LABELS) - covered)
    assert not empty, f"topics with no seeded source: {empty}"


def test_every_topic_maps_to_a_known_category():
    """Categories drive chapter grouping and the spoken 'Now, in...' header."""
    known = {"news", "business", "tech", "industry",
             "energy", "health", "family", "nature"}
    bad = {t: c for t, c in TOPIC_CATEGORY_DEFAULTS.items() if c not in known}
    assert not bad, f"topics in an unknown category: {bad}"


def test_labels_are_display_strings_not_raw_keys():
    """The chip shows this text. A raw key reads as 'running weightlifting'."""
    raw = [k for k, v in TOPIC_LABELS.items()
           if v == k or (("_" not in v) and v == k.replace("_", " "))]
    assert not raw, f"topics whose label is just the key: {raw}"
