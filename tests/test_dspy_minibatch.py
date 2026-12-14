"""Minibatch sizing for production-shaped pools.

A prompt with a production prior is scored on balanced accuracy. At an 18%
minority rate DSPy's default minibatch of 35 holds about six minority examples,
so each is worth a twelfth of the score and trial ranking becomes sampling luck.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.dspy_optimize import PRODUCTION_PRIORS, _minibatch_size


def test_weighted_prompt_gets_enough_minority_examples():
    size = _minibatch_size("relevance", 174)
    prior, _ = PRODUCTION_PRIORS["relevance"]
    assert size * prior >= 10, f"minibatch {size} yields only {size * prior:.1f} minority"


def test_never_exceeds_the_valset():
    """DSPy raises when minibatch_size > len(valset)."""
    for val_size in (5, 20, 34, 35, 66, 174, 1000):
        assert _minibatch_size("relevance", val_size) <= val_size, val_size
        assert _minibatch_size("scorer", val_size) <= val_size, val_size


def test_unweighted_prompts_keep_the_dspy_default():
    assert _minibatch_size("scorer", 200) == 35


def test_size_is_always_positive():
    for val_size in (1, 2, 10):
        assert _minibatch_size("relevance", val_size) >= 1
