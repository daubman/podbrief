"""The rounds reserve is per SLOT, because across slots it never fired.

`_reserve_minutes` predicts the finishing work from `max(last 3 runs)`. Taken
across sequences that charged a MORNING run with an AFTERNOON outlier:

    2026-09-16 EP418  predicted 147 used stories, actually used 51
                      reserve 277 min against 70 min of real finishing work
                      -> slack computed as -83, round declined
                      -> the run then finished 124 minutes EARLY

Per slot the same history gives 182 min for user 1's morning and 151 for user 2's,
against 194 and 219 minutes to deadline - so the loop can finally fire where the
slack actually is, and the afternoon (277 either way) is unchanged.
"""
import ast
import inspect
import pathlib

from pipeline import orchestrator as orch


def test_the_reserve_takes_a_sequence():
    assert "episode_date" in inspect.signature(orch._reserve_minutes).parameters
    assert "episode_date" in inspect.signature(orch._expected_used_stories).parameters


def test_the_caller_passes_it():
    src = inspect.getsource(orch.run_daily_pipeline)
    assert "_reserve_minutes(user_id, episode_date" in src, (
        "the round-control loop must pass the date so the slot can be derived")
    assert "pool_size=len(scored)" in src, (
        "the pool is known at reserve time and a jump day must not wait for history")


def test_a_slot_with_no_history_falls_back_to_the_wider_pool():
    """Narrowing makes the reserve SMALLER. That is safe only where there is
    evidence; with fewer than two same-slot runs it must widen again, because an
    under-reserve is a missed episode."""
    tree = ast.parse((pathlib.Path(orch.__file__)).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_expected_used_stories":
            body = ast.unparse(node)
            assert "len(counts) < 2" in body, "no fallback for a slot without history"
            assert body.count("limit(3)") >= 2, "the wider fallback query is missing"
            return
    raise AssertionError("_expected_used_stories not found")
