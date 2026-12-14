"""The freshness prompt is a callable so experiments can run the REAL artifact.

Three attempts to reconstruct this prompt in a script VOIDED on their own
validity gate - 59.8%, then 67.2%, then 67.2% again after rebuilding the inputs.
The third changing nothing is what established that a replica was the wrong
approach, and justified touching the production path instead.

Extraction was verified byte-identical against the inline f-string it replaced
(2575 characters, exact match) before shipping.
"""
import json

from pipeline.scriptwriter import build_freshness_prompt


def _render():
    return build_freshness_prompt("PREAMBLE", "COVERAGE",
                                  [{"idx": 0, "title": "T"}])


def test_the_preamble_and_coverage_are_interpolated():
    p = _render()
    assert p.startswith("PREAMBLE")
    assert "COVERAGE" in p


def test_the_candidates_are_serialised_as_indented_json():
    p = _render()
    assert json.dumps([{"idx": 0, "title": "T"}], indent=1) in p


def test_the_load_bearing_clauses_survive():
    """These are the instructions the decision actually turns on. A silent edit
    to any of them changes what ships, so they are pinned here."""
    p = _render()
    for clause in (
        "would a listener who already heard the earlier coverage have to UPDATE",
        "previously_covered_as",
        "days_covered",
        "Return the idx values of FRESH stories only.",
        "A bigger number is new information but not a new story",
    ):
        assert clause in p, clause


def test_it_asks_for_fresh_not_stale_indices():
    """Inverting this would silently keep exactly the stories it should drop."""
    p = _render()
    assert "FRESH stories only" in p
    assert "Return the idx values of STALE" not in p
