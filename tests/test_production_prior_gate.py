"""Balanced-set accuracy is not sufficient evidence to deploy a prompt.

The relevance candidate scored 73.5% -> 87.5% (+14pp at val=200, well past the
noise threshold) and yet wanted to exclude 33% of a real batch against the
baseline's 18.3%. A pool of 400 keep / 400 exclude teaches a 50% prior;
production is ~18%. Enabling on accuracy alone would have shortened episodes -
the exact problem the week was spent fixing.
"""
from pipeline.dspy_optimize import production_behaviour_warning, PRODUCTION_PRIORS


def test_the_observed_candidate_rate_is_flagged():
    w = production_behaviour_warning("relevance", 0.33)
    assert w and "33%" in w


def test_a_production_like_rate_passes():
    assert production_behaviour_warning("relevance", 0.18) is None
    assert production_behaviour_warning("relevance", 0.25) is None


def test_prompts_without_a_known_prior_are_not_gated():
    assert production_behaviour_warning("dedup", 0.9) is None


def test_missing_measurement_does_not_block():
    assert production_behaviour_warning("relevance", None) is None


def test_relevance_prior_matches_measured_production():
    expected, _ = PRODUCTION_PRIORS["relevance"]
    assert 0.10 <= expected <= 0.25, "measured baseline exclusion was 15-20%"
