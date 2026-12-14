"""The start-time estimate must be per SLOT, not per listener.

Morning and afternoon are different workloads - the afternoon run covers a
busier publication window, so it fetches and scores far more. Measured
2026-09-16 over the runs since EP396:

    user1   seq0 median 184 min, max 253      seq1 median 269 min, max 432
    user2   seq0 median  98 min, max 150      seq1 median 230 min, max 300

A single blended estimate is simultaneously too HIGH for the morning (wasting
headroom) and too LOW for the afternoon (shipping late). EP420 is the case in
hand: 432 minutes of actual work against an estimate capped at 300, so it
started 132 minutes too late and landed 2h11m after its desired-by.
"""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _source_without_comments(rel_path):
    """Strip comments AND docstrings.

    This file documents the defect it guards, and a raw-text search has matched
    the explanation instead of the code three separate times in this suite.
    """
    tree = ast.parse((ROOT / rel_path).read_text())
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body[0].value.value = ""
    return ast.unparse(tree)


def _app_source_without_comments():
    return _source_without_comments("app.py")


def test_the_scheduler_estimates_per_slot():
    src = _app_source_without_comments()
    assert "_estimate_pipeline_duration(user.id, sequence=idx)" in src, (
        "the scheduler must use the slot's own history; a blended estimate is "
        "too high for the morning and too low for the afternoon")
    assert "for idx, slot in enumerate(sched)" in src, (
        "the slot index IS the sequence - Episode.sequence is the per-day "
        "episode count, and the deadline coupling already keys off enumerate()")


def test_the_estimate_cap_clears_a_real_afternoon_run():
    """The cap is a runaway guard, not an assertion about how long a run may
    take. At 300 it truncated a correct 464-minute estimate for a 432-minute
    run. Any cap at or below the observed maximum re-creates that failure.
    """
    import re
    src = _source_without_comments("pipeline/run_estimate.py")
    m = re.search(r"min\((\d+),\s*round\(estimate\)\)", src)
    assert m, "the estimate cap is no longer in the expected form"
    cap = int(m.group(1))
    assert cap >= 500, (
        f"cap is {cap}; user1's afternoon runs have been measured at 432 min, "
        f"so the +15% estimate needs ~500 to avoid being truncated")
    assert cap <= 720, f"cap is {cap}; a runaway guard is still wanted"


def test_the_two_callers_agree_on_what_a_sequence_is():
    """The deadline coupling and the scheduler must index slots identically, or
    one reserves room for a slot the other is not running."""
    src = _app_source_without_comments()
    assert "_estimate_pipeline_duration(other.id, sequence=idx)" in src
    assert src.count("sequence=idx") == 2
