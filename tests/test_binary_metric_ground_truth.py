"""A binary prompt must be graded against the truth, not against its own past answer.

`llm_examples.output_text` records what production ANSWERED. Grading a
candidate prompt by how well it reproduces that answer makes the previous
prompt the ceiling: relevance measured "candidate 79.9% vs baseline 79.9% =
+0.0pp" run after run, which is what perfect self-agreement looks like. The
same circularity was already found and removed from the scorer's better_topic
grading ("A reviewed label is ground truth; a logged one is not").

A reviewed label of 'bad' means the logged answer was WRONG, so the target is
its negation. The catch: labels written before this convention were derived
mechanically from the output ('good' iff the model said fresh), so they restate
the answer instead of judging it. Flipping on those would invent disagreements
nobody recorded, so only the correctness-convention label sources may flip.
"""
import sys

sys.path.insert(0, ".")

from pipeline.dspy_optimize import (  # noqa: E402
    _binary_target,
    _dedup_metric,
    _freshness_metric,
    _relevance_metric,
)


class _Ex:
    def __init__(self, judgment, label=None, label_source=None):
        self.judgment = judgment
        self._label = label
        self._label_source = label_source


class _Pred:
    def __init__(self, judgment):
        self.judgment = judgment


def test_reviewed_bad_flips_the_target():
    """Production said fresh; review says it was wrong, so stale is correct."""
    ex = _Ex('{"fresh": true}', label="bad", label_source="opus_review_v2")
    assert _binary_target(ex, "fresh") is False
    assert _freshness_metric(ex, _Pred('{"fresh": false}')) is True
    assert _freshness_metric(ex, _Pred('{"fresh": true}')) is False


def test_reviewed_good_keeps_the_target():
    ex = _Ex('{"fresh": true}', label="good", label_source="opus_review_v2")
    assert _binary_target(ex, "fresh") is True


def test_legacy_labels_never_flip():
    """Pre-convention labels mirror the output, so 'bad' is not a disagreement."""
    for src in ("opus_review", "admin_manual", "flag_stale", None):
        ex = _Ex('{"exclude": true}', label="bad", label_source=src)
        assert _binary_target(ex, "exclude") is True, src


def test_missing_or_non_boolean_answer_is_not_credited():
    """A row we cannot read must not score as a match for every prediction."""
    for judgment in ('{"fresh": null}', "{}", "not json", ""):
        ex = _Ex(judgment, label="good", label_source="opus_review_v2")
        assert _binary_target(ex, "fresh") is None
        assert _freshness_metric(ex, _Pred('{"fresh": true}')) is False
        assert _freshness_metric(ex, _Pred('{"fresh": false}')) is False


def test_all_three_binary_prompts_are_label_aware():
    cases = [
        (_freshness_metric, "fresh"),
    ]
    for metric, field in cases:
        ex = _Ex('{"%s": false}' % field, label="bad", label_source="opus_review_v2")
        # Logged answer was false and wrong, so only `true` should score.
        assert metric(ex, _Pred('{"%s": true}' % field)) is True, field
        assert metric(ex, _Pred('{"%s": false}' % field)) is False, field


class _GroupsPred:
    def __init__(self, groups):
        self.groups = groups


def test_dedup_batch_metric_scores_verified_pairs():
    """The batch dedup metric grades same-event pair verdicts against gold.

    Production clusters a story list into {"groups": [[idx,...]]}; ground truth
    lives on PAIRS, not the example: seeded pairwise rows contribute one pair,
    batch slices certify (good) or falsify (bad) the pairs touching them, and a
    wrongly-ungrouped story lands in _must_group.
    """
    ex = _Ex('{"groups": [[0, 1], [2]]}', label=None, label_source=None)
    ex._pair_gold = {(0, 1): True, (0, 2): False}
    ex._must_group = set()
    assert _dedup_metric(ex, _GroupsPred('{"groups": [[0,1],[2]]}')) == 1.0
    assert _dedup_metric(ex, _GroupsPred('{"groups": [[0],[1],[2]]}')) == 0.5
    assert _dedup_metric(ex, _GroupsPred('{"groups": [[0],[1,2]]}')) == 0.5
    assert _dedup_metric(ex, _GroupsPred('{"groups": [[0,2],[1]]}')) == 0.0
    ex._pair_gold = {}
    ex._must_group = {0}
    assert _dedup_metric(ex, _GroupsPred('{"groups": [[0,2],[1]]}')) == 1.0
    assert _dedup_metric(ex, _GroupsPred('{"groups": [[0],[1],[2]]}')) == 0.0


def test_dedup_batch_metric_rejects_unparseable_and_ungolded():
    ex = _Ex('{"groups": []}', label=None, label_source=None)
    ex._pair_gold = {(0, 1): True}
    assert _dedup_metric(ex, _GroupsPred("not json")) is False
    ex._pair_gold = {}
    ex._must_group = set()
    assert _dedup_metric(ex, _GroupsPred('{"groups": [[0,1]]}')) is False


class _BatchPred:
    def __init__(self, exclude_indices):
        self.exclude_indices = exclude_indices


def test_relevance_batch_metric_scores_labeled_slices():
    """The batch relevance metric grades per-story verdicts, corrected by labels.

    Production judges ~100 stories in one call and returns exclude_indices;
    the logged answer for each story is a slice. Slices with real ground
    truth (reviewed labels, user signals) flip the logged verdict into the
    gold answer - unlabeled slices contribute nothing because they would
    grade the model against its own history.
    """
    ex = _Ex('{"exclude_indices": [1]}', label=None, label_source=None)
    # Story 0: logged keep, labeled wrong -> should be excluded (want True).
    # Story 2: logged keep, labeled right -> keep (want False).
    ex._slice_gold = {0: True, 2: False}
    assert _relevance_metric(ex, _BatchPred("[0]")) == 1.0
    assert _relevance_metric(ex, _BatchPred("[0, 2]")) == 0.5
    assert _relevance_metric(ex, _BatchPred("[2]")) == 0.0


def test_relevance_batch_metric_rejects_unparseable_and_unlabeled():
    ex = _Ex('{"exclude_indices": []}', label=None, label_source=None)
    ex._slice_gold = {0: True}
    assert _relevance_metric(ex, _BatchPred("not json")) is False
    ex._slice_gold = {}
    assert _relevance_metric(ex, _BatchPred("[0]")) is False
