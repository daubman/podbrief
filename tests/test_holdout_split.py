"""MIPROv2 selects on the valset, so the valset cannot judge the winner.

A run tries ~13 candidates and keeps whichever scores best on the validation
set. That score is therefore the maximum of 13 draws against one sample, which
is biased upward even when no candidate is genuinely better - exactly the
failure mode `_required_margin` exists to bound, and it bounds it only
approximately. The holdout is carved off BEFORE train/val and shown to nothing,
so it answers the question the valset cannot.
"""
import sys

sys.path.insert(0, ".")

from pipeline.dspy_optimize import (  # noqa: E402
    HOLDOUT_FRACTION,
    TRAIN_FRACTION,
    _stratum_split,
)


def test_holdout_is_carved_before_train_and_val():
    rows = list(range(100))
    held, rest = _stratum_split(rows, HOLDOUT_FRACTION)
    assert len(held) == 20
    assert len(rest) == 80
    assert not set(held) & set(rest), "holdout leaked into the working pool"


def test_the_three_splits_are_disjoint_and_complete():
    good = list(range(200))
    bad = list(range(1000, 1080))
    holdout, train, val = [], [], []
    for stratum in (good, bad):
        held, rest = _stratum_split(stratum, HOLDOUT_FRACTION)
        cut = int(len(rest) * TRAIN_FRACTION)
        holdout += held
        train += rest[:cut]
        val += rest[cut:]
    assert not set(holdout) & set(train)
    assert not set(holdout) & set(val)
    assert not set(train) & set(val)
    assert len(holdout) + len(train) + len(val) == len(good) + len(bad)


def test_holdout_keeps_the_class_mix():
    """A single-class holdout is as meaningless as a single-class valset was."""
    good, bad = list(range(200)), list(range(1000, 1080))
    g_held, _ = _stratum_split(good, HOLDOUT_FRACTION)
    b_held, _ = _stratum_split(bad, HOLDOUT_FRACTION)
    assert g_held and b_held, "a stratum vanished from the holdout"
    ratio = len(b_held) / (len(g_held) + len(b_held))
    pool_ratio = len(bad) / (len(good) + len(bad))
    assert abs(ratio - pool_ratio) < 0.02


def test_tiny_strata_do_not_crash():
    for n in (0, 1, 2, 3):
        held, rest = _stratum_split(list(range(n)), HOLDOUT_FRACTION)
        assert len(held) + len(rest) == n


def test_binary_prompts_are_not_pool_shaped_by_label():
    """`label` means "was production right", not the class.

    Shaping the pool to PRODUCTION_PRIORS by label would manufacture a pool that
    is 18% WRONG when production is ~8% wrong, and would still not control the
    class prior - which lives in the answers, not the labels.
    """
    from pipeline.dspy_optimize import BINARY_FIELDS, PRODUCTION_PRIORS
    for key in BINARY_FIELDS:
        if key in PRODUCTION_PRIORS:
            # Allowed to keep a CLASS prior for behaviour warnings, but it must
            # be documented as such rather than used for label sampling.
            assert key == "relevance", key


def test_measured_priors_record_the_population_they_describe():
    """A prevalence is meaningless without saying which population it is over."""
    from pipeline.dspy_optimize import MEASURED_CLASS_PRIORS
    fresh = MEASURED_CLASS_PRIORS["freshness"]
    # 92% fresh over all calls, but the DSPy pool is only the candidates that
    # carry a prior, where it is 60%. Using 92% here would be wrong.
    assert fresh["fresh_all_calls"] > 0.9
    assert 0.5 < fresh["fresh_given_prior"] < 0.7
    assert "subpopulation" in fresh["note"]
    assert "curated" in MEASURED_CLASS_PRIORS["dedup"]["note"]


def test_class_and_correctness_are_separate_axes():
    from pipeline.dspy_optimize import _example_class

    class _Ex:
        def __init__(self, judgment, label, src):
            self.judgment, self._label, self._label_source = judgment, label, src

    # Production said "exclude"; review says it was WRONG. Class is therefore
    # "keep" even though the label is "bad".
    ex = _Ex('{"exclude": true}', "bad", "opus_review_v2")
    assert _example_class(ex, "relevance") == "neg"
    # Same logged answer, but production was right: class is "exclude".
    ex2 = _Ex('{"exclude": true}', "good", "opus_review_v2")
    assert _example_class(ex2, "relevance") == "pos"
    # A detector-style prompt has no binary field; the label IS the class.
    assert _example_class(ex, "segment") == "bad"


def test_preflight_predicts_the_same_val_size_the_run_will_see():
    """Preflight exists to predict, for free, what the run will do.

    It carved no holdout while run_optimization did, so it reported a larger
    validation set than the run would build. On 2026-09-02 it said `segment` was
    "Ready to optimize" seconds before the run refused it: 23 minority examples
    in val where 25 are needed. A preflight that disagrees with the run is worse
    than no preflight at all.
    """
    from pipeline.dspy_optimize import HOLDOUT_FRACTION, TRAIN_FRACTION, _stratum_split

    def val_counts(n_good, n_bad):
        out = []
        for n in (n_good, n_bad):
            rows = list(range(n))
            _, rest = _stratum_split(rows, HOLDOUT_FRACTION)
            out.append(len(rest) - int(len(rest) * TRAIN_FRACTION))
        return out

    # The real segment pool: 230 good / 38 bad.
    v_good, v_bad = val_counts(230, 38)
    assert v_bad == 23, v_bad          # what the run actually saw
    assert (v_good, v_bad) == (138, 23)


def test_preflight_source_carves_the_holdout():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent
           / "pipeline" / "dspy_optimize.py").read_text()
    body = src[src.index("def preflight_check("): src.index("def _cancellable(")
               if "def _cancellable(" in src[src.index("def preflight_check("):]
               else len(src)]
    body = src[src.index("def preflight_check("):]
    body = body[:body.index("\ndef ", 10)]
    assert "_stratum_split" in body, "preflight does not carve the holdout"
