"""A win smaller than sampling noise is not a win.

Relevance came back 53.8% -> 57.7% on a 26-example validation set. That is a
ONE example difference; the standard error there is ~9.8pp. Promoting it would
have shipped a coin flip.
"""
from pipeline.dspy_optimize import _required_margin


def test_small_validation_sets_demand_a_large_margin():
    assert _required_margin(26) > 0.15


def test_margin_shrinks_as_data_grows():
    assert _required_margin(26) > _required_margin(100) > _required_margin(600)


def test_the_relevance_result_would_not_have_qualified():
    observed = 0.577 - 0.538          # +3.9pp
    assert observed < _required_margin(26)


def test_a_large_effect_still_qualifies():
    assert (0.80 - 0.50) > _required_margin(26)


def test_degenerate_input_is_safe():
    assert _required_margin(0) == 1.0
