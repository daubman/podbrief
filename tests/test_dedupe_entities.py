"""One story, one entity per real-world thing.

Measured over 2590 stories: 241 (9.3%) carried entities resolving to the same
thing - the NYT enrichment deduped on exact lowercase so it appended "Daniel
McKee" beside "Dan McKee", and the scorer itself emits both a full name and a
short form (["Donald Trump", "Trump"], ["American Express", "Amex"]) and
sometimes the identical string twice.

This is not cosmetic: entity OVERLAP is what _days_running and
_cross_day_grouping threshold on, so one subject counted twice inflates overlap
and can manufacture a thread that is not there.
"""
from pipeline.entities import dedupe_entities


def test_an_exact_duplicate_collapses():
    assert dedupe_entities(["Hilton", "Hilton"]) == ["Hilton"]


def test_a_resolvable_pair_collapses_to_the_fuller_label():
    assert dedupe_entities(["Trump", "Donald Trump"]) == ["Donald Trump"]
    assert dedupe_entities(["Donald Trump", "Trump"]) == ["Donald Trump"]


def test_a_forename_prefix_collapses_within_one_story():
    """"Dan McKee" and "Daniel McKee" in the SAME story are one person."""
    out = dedupe_entities(["Dan McKee", "Rhode Island", "Daniel McKee"])
    assert out == ["Daniel McKee", "Rhode Island"]


def test_distinct_people_sharing_a_surname_are_kept():
    out = dedupe_entities(["Ivanka Trump", "Eric Trump", "Donald Trump"])
    assert len(out) == 3


def test_a_different_surname_never_merges():
    out = dedupe_entities(["Dan McKee", "Dan Smith"])
    assert len(out) == 2


def test_single_word_entities_are_not_prefix_merged():
    """"Sam" and "Samsung" share no surname and must not collapse."""
    out = dedupe_entities(["Sam", "Samsung"])
    assert len(out) == 2


def test_order_is_preserved():
    out = dedupe_entities(["Canada", "Donald Trump", "tariffs", "Trump"])
    assert out[0] == "Canada" and "tariffs" in out


def test_empty_and_blank_entries_are_dropped():
    assert dedupe_entities(["", "  ", None, "Israel"]) == ["Israel"]


def test_empty_input_is_safe():
    assert dedupe_entities([]) == []
    assert dedupe_entities(None) == []
