"""Report-only summary-Jaccard gate on cross-topic entity merges.

Measured on 2026-10-02's 405 hand-labelled pairs (80 false / 325 true): the
entity-only cross-topic branch fired on 55 false vs 49 true pairs - every
other merge rule ran >=85% clean. A summary-Jaccard floor of 0.08 would have
blocked 53/80 false merges while losing 12/325 true ones (point estimates;
the 95% CI on the loss side tops at 6.3%, so the gate was report-only until
production labels accumulated). Graduated to blocking on 2026-12-01 - see the
scorer comment for what changed.
"""
import ast
import sys

sys.path.insert(0, ".")

import pipeline.scorer as scorer  # noqa: E402


def test_identical_summaries_score_one():
    assert scorer._xt_summary_jaccard(
        "Pilot arrested after trying to crash plane",
        "Pilot arrested after trying to crash plane") == 1.0


def test_same_event_rewording_stays_above_the_floor():
    # The shape of correct merges: wire rewordings share summary substance
    a = ("Dubai airline pilot arrested after allegedly trying to crash "
         "a plane carrying passengers to Israel")
    b = ("Israeli authorities say a Flydubai pilot attempted to down a "
         "passenger aircraft en route from Dubai")
    assert scorer._xt_summary_jaccard(a, b) >= 0.08


def test_unrelated_events_stay_below_the_floor():
    a = "Governor Healey defended the gas tax holiday proposal at a briefing"
    b = "Healey launched the Future Fest event alongside MIT's president"
    assert scorer._xt_summary_jaccard(a, b) < 0.08


def test_missing_summary_returns_none():
    assert scorer._xt_summary_jaccard("", "anything") is None
    assert scorer._xt_summary_jaccard("anything", None) is None


def test_gate_blocks_below_the_floor():
    """Graduated 2026-12-01: below the floor the merge must be suppressed
    (continue) rather than assigned. Pin the ordering: the blocked log and
    the continue come before any duplicate_of assignment in that branch."""
    src = open("pipeline/scorer.py").read()
    gate = src.index("blocked xt entity merge")
    cont = src.index("continue", gate)
    assign = src.index("s.duplicate_of = prev_s.id", gate)
    assert gate < cont < assign


def test_gate_uses_summary_not_title():
    """The measured variant floors summary overlap; a title-overlap floor on
    this branch blocked 63/80 false but lost 60/325 true - headlines reword
    too aggressively for title floors to be safe here."""
    tree = ast.parse(open("pipeline/scorer.py").read())
    names = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Attribute):
                names.add(n.func.attr)
            elif isinstance(n.func, ast.Name):
                names.add(n.func.id)
    assert "_xt_summary_jaccard" in names
