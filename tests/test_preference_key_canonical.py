"""One thing, one chip, one preference row.

Entity preference keys were stored as whatever the UI chip said - the raw string
the scorer extracted - so "Trump" and "Donald Trump" wrote to DIFFERENT rows.
Measured 2026-09-10: 49 (user, entity) groups split across spellings, Trump
among them at 93 ratings on one row and 1 on the other, and the listener saw the
same person as two chips with different states.
"""
from routes.ratings import canonical_pref_key


def test_spellings_of_one_entity_share_a_key():
    keys = {canonical_pref_key("entity", k)
            for k in ("Trump", "Donald Trump", "President Trump",
                      "Donald J. Trump", "Trump administration")}
    assert len(keys) == 1, keys


def test_distinct_entities_keep_distinct_keys():
    a = canonical_pref_key("entity", "Donald Trump")
    for other in ("Ivanka Trump", "Eric Trump", "Donald Trump Jr"):
        assert canonical_pref_key("entity", other) != a, other


def test_non_entity_dimensions_are_untouched():
    """Topic and source keys are already canonical; resolving them would map a
    topic name onto an entity."""
    assert canonical_pref_key("topic", "world_news") == "world_news"
    assert canonical_pref_key("source", "Al Jazeera") == "Al Jazeera"


def test_blank_and_whitespace_keys_are_safe():
    assert canonical_pref_key("entity", "") == ""
    assert canonical_pref_key("entity", None) == ""
    assert canonical_pref_key("entity", "  Trump  ") == canonical_pref_key(
        "entity", "Trump")
