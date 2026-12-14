"""Freshness examples must be per-candidate and carry the prior coverage.

Production runs freshness as a BATCH: 50 candidates in, a list of fresh indices
out. It logged one row per batch, which made the pool unusable as training data
in two independent ways: the DSPy signature is per-story, so `_load_examples`
read only `candidates[0]` while `output_text` held the verdict for all 50; and
the logged candidate dropped `previously_covered_as`, which is the single field
the task turns on. 748 of 1240 freshness rows had no usable candidate at all,
which is why the pool sat at 120 labelled examples while 1120 rows accumulated.
"""
import json
import random
import sys

sys.path.insert(0, ".")

from pipeline.scriptwriter import _freshness_example  # noqa: E402

COVERAGE = "Cursor launches Origin; Fed minutes land; Ceuta border surge"
ALWAYS = random.Random(0)


def _entry(idx=3, prior=None):
    e = {"idx": idx, "title": "Cursor capitalizes on GitHub frustration",
         "entities": ["Cursor", "GitHub"]}
    if prior:
        e["previously_covered_as"] = prior
    return e


def test_explicit_prior_is_always_kept_and_preserved():
    """These are the decisions the prompt exists to make; never sample them out."""
    for _ in range(50):
        out = _freshness_example(_entry(prior="Cursor launches Origin"),
                                 "technology", COVERAGE, {3})
        assert out is not None
        payload = json.loads(out[0])
        assert payload["previously_covered_as"] == "Cursor launches Origin"
        assert payload["had_explicit_prior"] is True


def test_verdict_is_per_candidate_not_per_batch():
    fresh_set = {3, 9}
    assert _freshness_example(_entry(idx=3, prior="p"), "t", COVERAGE, fresh_set)[1] == {"fresh": True}
    assert _freshness_example(_entry(idx=4, prior="p"), "t", COVERAGE, fresh_set)[1] == {"fresh": False}


def test_candidate_without_a_prior_still_gets_the_coverage_context():
    """Production judges against the coverage list, so the example must too."""
    out = _freshness_example(_entry(), "technology", COVERAGE, {3},
                             rng=random.Random(0))
    # seed 0 draws below the sampling threshold
    if out is None:
        out = _freshness_example(_entry(), "technology", COVERAGE, {3},
                                 rng=type("R", (), {"random": staticmethod(lambda: 0.0)})())
    payload = json.loads(out[0])
    assert payload["previously_covered_as"] == COVERAGE
    assert payload["had_explicit_prior"] is False


def test_unprimed_candidates_are_sampled_down():
    """Every story reaching freshness would otherwise log a row every day."""
    rng = random.Random(42)
    kept = sum(1 for _ in range(2000)
               if _freshness_example(_entry(), "t", COVERAGE, set(), rng=rng))
    assert 50 < kept < 300, f"sampling rate off: kept {kept}/2000"


def test_payload_is_the_json_shape_the_loader_parses_first():
    payload = json.loads(_freshness_example(_entry(prior="x"), "technology",
                                            COVERAGE, {3})[0])
    for field in ("title", "topic", "entities", "previously_covered_as"):
        assert field in payload, field
    assert isinstance(payload["entities"], list)


def test_the_example_carries_the_coverage_block_not_just_the_prior():
    """Production weighs BOTH; an example with only one asks a different question.

    Reviewing captured examples by hand, twelve of thirty looked like the model
    calling a story stale against a plainly unrelated prior - a black-hole X-ray
    study "repeating" a NASA telescope story, Canadian election results
    "repeating" a trade-war segment. It had not gone wrong: it had seen 40 more
    lines of recent coverage that the example never recorded. Labelling those
    would have manufactured a 53% error rate out of nothing.
    """
    out = _freshness_example(_entry(prior="Cursor launches Origin"),
                             "technology", COVERAGE, {3})
    payload = json.loads(out[0])
    assert payload["previously_covered_as"] == "Cursor launches Origin"
    assert payload["recent_coverage"] == COVERAGE, \
        "the coverage block the model actually saw is not recorded"


def test_the_loader_presents_both_to_the_candidate():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent
           / "pipeline" / "dspy_optimize.py").read_text()
    body = src[src.index('elif prompt_key == "freshness":'):]
    body = body[:body.index('elif prompt_key == "relevance":')]
    assert "recent_coverage" in body, "the loader drops the coverage block"
    assert "Other recent coverage" in body, "prior and coverage are not distinguished"
