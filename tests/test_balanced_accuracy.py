"""Production-shaped pools scored with balanced accuracy.

The trap: a BALANCED pool is measurable but teaches a 50% prior, and production
relevance is ~18% - which is how a candidate scoring +14pp came to want 33% of a
real batch excluded. A PRODUCTION-SHAPED pool teaches the right boundary but
makes plain accuracy useless ("always keep" scores 82%).

Weighting each example by 1/(n_classes * class_size) fixes both: the average
becomes balanced accuracy, whose trivial baseline is 0.5 at any skew.
"""
import pytest
from pipeline.dspy_optimize import make_class_weights, weighted_metric, PRODUCTION_PRIORS


class _Ex:
    def __init__(self, label):
        self._label = label


def _score(good, bad, strategy):
    exs = [_Ex("good")] * good + [_Ex("bad")] * bad
    m = weighted_metric(strategy, make_class_weights(exs))
    return sum(m(e, None) for e in exs) / len(exs)


ALWAYS_KEEP = lambda e, p, t=None: e._label == "good"      # noqa: E731
ALWAYS_EXCLUDE = lambda e, p, t=None: e._label == "bad"    # noqa: E731
PERFECT = lambda e, p, t=None: True                        # noqa: E731


@pytest.mark.parametrize("good,bad", [(82, 18), (50, 50), (95, 5), (18, 82)])
def test_trivial_strategies_score_half_at_any_skew(good, bad):
    assert _score(good, bad, ALWAYS_KEEP) == pytest.approx(0.5, abs=1e-6)
    assert _score(good, bad, ALWAYS_EXCLUDE) == pytest.approx(0.5, abs=1e-6)


@pytest.mark.parametrize("good,bad", [(82, 18), (50, 50), (95, 5)])
def test_a_perfect_model_scores_one(good, bad):
    assert _score(good, bad, PERFECT) == pytest.approx(1.0, abs=1e-6)


def test_plain_accuracy_would_have_been_misleading():
    # The whole reason for weighting: unweighted, "always keep" looks excellent.
    good, bad = 82, 18
    assert good / (good + bad) > 0.8
    assert _score(good, bad, ALWAYS_KEEP) == pytest.approx(0.5, abs=1e-6)


def test_relevance_is_sampled_to_production_shape():
    assert "relevance" in PRODUCTION_PRIORS
    expected, _ = PRODUCTION_PRIORS["relevance"]
    assert 0.10 <= expected <= 0.25


def test_single_class_input_does_not_divide_by_zero():
    assert _score(10, 0, ALWAYS_KEEP) == pytest.approx(1.0, abs=1e-6)


# --- keying: make_class_weights and weighted_metric must agree -------------
#
# They did not. make_class_weights was changed to key by CLASS ("pos"/"neg",
# derived from the logged answer) while weighted_metric still looked up by
# LABEL ("good"/"bad"). Every lookup missed, the 0.0 default applied, and every
# correct answer scored zero: a live run reported "Baseline accuracy: 0.0%",
# which balanced accuracy cannot produce. The existing tests above missed it
# because their fake examples carry no `judgment`, so _example_class falls
# through to _label and the two keyings coincide.

class _BinaryEx:
    """Shaped like a real binary-prompt example: it has a logged answer."""

    def __init__(self, exclude, label, source="opus_review_v2"):
        self.judgment = '{"exclude": %s}' % ("true" if exclude else "false")
        self._label = label
        self._label_source = source


def test_weights_and_metric_agree_on_keys_for_a_binary_prompt():
    from pipeline.dspy_optimize import _example_class
    exs = [_BinaryEx(True, "good"), _BinaryEx(False, "good"),
           _BinaryEx(True, "bad"), _BinaryEx(False, "bad")]
    weights = make_class_weights(exs, "relevance")
    for e in exs:
        assert _example_class(e, "relevance") in weights, (
            "weighted_metric will miss every lookup and score 0")


def test_a_perfect_model_scores_one_not_zero():
    """The exact regression: everything correct must not average to 0.0."""
    exs = [_BinaryEx(True, "good")] * 60 + [_BinaryEx(False, "good")] * 40
    m = weighted_metric(PERFECT, make_class_weights(exs, "relevance"), "relevance")
    assert sum(m(e, None) for e in exs) / len(exs) == pytest.approx(1.0)


def test_balanced_accuracy_still_holds_at_skew_for_a_binary_prompt():
    """82/18 skew, always-majority: must be 0.5, not the 0.82 plain accuracy."""
    exs = [_BinaryEx(False, "good")] * 82 + [_BinaryEx(True, "good")] * 18
    weights = make_class_weights(exs, "relevance")
    always_keep = lambda e, p, t=None: "false" in e.judgment  # noqa: E731
    m = weighted_metric(always_keep, weights, "relevance")
    assert sum(m(e, None) for e in exs) / len(exs) == pytest.approx(0.5)


def test_an_unweightable_key_does_not_score_as_wrong():
    """A missing key must not be indistinguishable from a wrong answer."""
    weights = {"pos": 1.0, "neg": 1.0}
    m = weighted_metric(PERFECT, weights, "relevance")

    class _Odd:
        judgment = "{}"          # unparseable target -> class falls through
        _label = "mystery"
        _label_source = ""

    assert m(_Odd(), None) > 0.0
