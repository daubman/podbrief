"""Subject concepts must get a chip, not be crowded out by proper nouns.

The scorer is told to return "4-6 key entities ... then add 1-2 subject concepts
in lowercase", so concepts are always LAST in the list. A flat slice(0, 6) in
RatedChips therefore cut them systematically - the broad interests that drive
concept preference learning were exactly the ones with no chip to vote on.

User 1 asked why there was no chip for "sports betting". It was the seventh
entity on that story, behind Supreme Court, New Jersey, Kalshi, a named
official, the 3rd Circuit and the CFTC.
"""
import re
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()

REAL_STORY = ["Supreme Court", "New Jersey", "Kalshi", "Jennifer Davenport",
              "US Court of Appeals for the 3rd Circuit", "CFTC", "sports betting"]


def _select(entities):
    """Mirror of the selection in RatedChips."""
    named = [e for e in entities if re.search(r"[A-Z]", e)]
    concepts = [e for e in entities if not re.search(r"[A-Z]", e)]
    return named[:5] + concepts[:3]


def test_the_concept_on_the_real_story_gets_a_chip():
    assert "sports betting" in _select(REAL_STORY)


def test_a_flat_slice_would_have_missed_it():
    assert "sports betting" not in REAL_STORY[:6], "fixture no longer exercises the bug"


def test_concepts_are_never_starved_by_a_long_list_of_proper_nouns():
    entities = [f"Named Org {i}" for i in range(9)] + ["climate policy", "gene therapy"]
    chosen = _select(entities)
    assert "climate policy" in chosen and "gene therapy" in chosen


def test_named_entities_are_still_shown():
    chosen = _select(REAL_STORY)
    assert "Supreme Court" in chosen and "Kalshi" in chosen


def test_the_chip_list_stays_bounded_for_mobile():
    entities = [f"Named Org {i}" for i in range(20)] + [f"concept {i}" for i in range(20)]
    assert len(_select(entities)) <= 8


def test_the_ui_no_longer_uses_a_flat_slice():
    assert "entities.slice(0, 6)" not in SRC, "the flat slice is back"
    assert "concepts.slice(0, 3)" in SRC
