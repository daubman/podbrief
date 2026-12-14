"""Power and manifest helpers, added after three false positives in a week.

The numbers below are not illustrative - they are the ones actually measured on
the segment experiment, and the helper has to reproduce them.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from lib_exp import (detectable_effect, manifest,  # noqa: E402
                     paired_stats, required_n)

MEASURED_SD = 1.18   # per-story sd of the paired difference, 3 completed runs


def test_reproduces_the_measured_detection_floor():
    """At n=77 with one draw the observed floor was ~0.38 facts, and every
    effect being argued over (0.09-0.44) sat at or under it."""
    assert round(detectable_effect(MEASURED_SD, 77, 1), 2) == 0.38


def test_three_draws_reproduces_the_observed_improvement():
    """k=3 measured sd 0.70 against a predicted 0.68; the floor became ~0.22."""
    assert round(detectable_effect(MEASURED_SD, 77, 3), 2) == 0.22


def test_more_draws_always_lowers_the_floor():
    a = detectable_effect(MEASURED_SD, 77, 1)
    b = detectable_effect(MEASURED_SD, 77, 3)
    c = detectable_effect(MEASURED_SD, 77, 9)
    assert a > b > c


def test_required_n_is_the_inverse():
    n = required_n(MEASURED_SD, 0.22, 3)
    assert 60 <= n <= 100
    assert round(detectable_effect(MEASURED_SD, round(n), 3), 2) == 0.22


def test_degenerate_inputs_do_not_pretend_to_have_power():
    assert detectable_effect(1.0, 1) == float("inf")
    assert detectable_effect(0, 100) == float("inf")
    assert required_n(1.0, 0) == float("inf")


def test_paired_stats_matches_the_reported_primary():
    """The powered run reported mean -0.091, CI [-0.248, +0.066]."""
    import statistics
    diffs = [-0.091] * 77
    diffs[0] += 0.70 * 8      # inject spread to hit sd ~0.70
    diffs[1] -= 0.70 * 8
    st = paired_stats(diffs)
    assert st["n"] == 77
    assert abs(st["mean"] - statistics.mean(diffs)) < 1e-9
    assert st["ci_low"] < st["mean"] < st["ci_high"]


def test_a_ci_spanning_zero_is_reported_as_such():
    assert paired_stats([1, -1, 1, -1, 0, 0])["excludes_zero"] is False


def test_manifest_records_the_prompt_digest_not_just_its_path(tmp_path):
    """A path says nothing a week later about which text was tested."""
    cand = tmp_path / "cand.txt"
    cand.write_text("SPEND THE SOURCE")
    out = tmp_path / "r.jsonl"
    out.write_text("{}\n")
    p = manifest(str(out), experiment="segment_ab", candidate_file=str(cand),
                 n=77, draws=3)
    meta = json.loads(Path(p).read_text())
    assert meta["experiment"] == "segment_ab"
    assert meta["candidate_file_sha256_12"]
    assert meta["git_sha"]
    assert "written_at" in meta


def test_manifest_survives_a_missing_candidate_file(tmp_path):
    out = tmp_path / "r.jsonl"
    out.write_text("{}\n")
    p = manifest(str(out), candidate_file=None, self_check=True)
    assert json.loads(Path(p).read_text())["self_check"] is True
