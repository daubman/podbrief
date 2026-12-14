"""Preference strength must grow with evidence, not shrink.

Signal magnitudes differ by design: an explicit thumbs moves an entity 0.05, an
implicit listen 0.001, a skip -0.002. The old aggregation was the MEAN delta, so
cheap volume beat expensive weight - one thumbs-up scored 0.05, and the same
thumbs-up plus twenty listens scored 0.0033. Acting on a recommendation made the
system believe in it 15x LESS, and skips/listens now fire several times per
episode, so that was about to become the dominant behaviour.

Strength is now direction x confidence:
    direction  = score / mass, in [-1, 1] - which way the evidence points
    confidence = mass / (mass + K)        - how much evidence there is
"""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, ".")

from pipeline.scorer import PREF_SCALE, _pref_strength  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
THUMBS, LISTEN, SKIP = 0.05, 0.001, -0.002


def _accumulate(deltas):
    return sum(deltas), sum(abs(d) for d in deltas)


def test_implicit_volume_never_dilutes_an_explicit_rating():
    """The exact regression: one thumbs-up, then twenty listens."""
    bare = _pref_strength(*_accumulate([THUMBS]))
    plus_listens = _pref_strength(*_accumulate([THUMBS] + [LISTEN] * 20))
    assert plus_listens > bare, (bare, plus_listens)
    # Under the old mean this collapsed to 0.0033 from 0.05.
    assert plus_listens > 0.04


def test_more_agreeing_evidence_increases_strength_monotonically():
    prev = 0
    for n in (1, 2, 5, 20, 100):
        cur = _pref_strength(*_accumulate([LISTEN] * n))
        assert cur > prev, n
        prev = cur


def test_conflicting_explicit_signals_cancel():
    """Up and down should read as "no opinion", not a confident small number."""
    assert _pref_strength(*_accumulate([THUMBS, -THUMBS])) == 0.0


def test_direction_survives_a_mix_but_is_damped():
    mostly_positive = _pref_strength(*_accumulate([THUMBS, THUMBS, -THUMBS]))
    unanimous = _pref_strength(*_accumulate([THUMBS, THUMBS]))
    assert 0 < mostly_positive < unanimous


def test_a_single_skip_stays_small():
    """One stray skip must not steer anything."""
    assert abs(_pref_strength(*_accumulate([SKIP]))) < 0.005


def test_accumulated_skips_reach_explicit_strength():
    """Forty skips on a source is a real statement and should read as one."""
    many = _pref_strength(*_accumulate([SKIP] * 40))
    assert many < -0.04


def test_output_is_bounded_so_no_dimension_runs_away():
    for score, mass in ((4.46, 4.46), (-4.46, 4.46), (1000, 1000)):
        assert abs(_pref_strength(score, mass)) <= PREF_SCALE + 1e-9


def test_zero_mass_is_neutral_not_a_crash():
    assert _pref_strength(0, 0) == 0.0
    assert _pref_strength(0.5, 0) == 0.0


@pytest.mark.parametrize("path", [
    "routes/ratings.py", "routes/preferences.py", "pipeline/scorer.py",
])
def test_every_preference_writer_maintains_mass(path):
    """A writer that forgets mass creates a row with zero strength forever.

    routes/preferences.py sets preferences directly and used to write count=0
    and no mass at all, which under this formula would have silently disabled
    every manually-set preference.
    """
    src = (ROOT / path).read_text()
    for m in re.finditer(r"UserPreference\(", src):
        tail = src[m.end(): m.end() + 400]
        block = tail.split("))")[0]
        if 'dimension="watched"' in block or "'watched'" in block:
            continue  # read by set membership, never through _pref_strength
        assert "mass" in block, f"{path}: a UserPreference is created without mass"


def test_the_ranking_reader_actually_uses_the_new_strength():
    """The formula is worthless if pref_map still divides by count.

    Testing _pref_strength alone passes happily while the reader is reverted,
    so this asserts the wiring itself.
    """
    src = (ROOT / "pipeline" / "scorer.py").read_text()
    block = src[src.index("pref_map = {}"): src.index("watched_entities = set()")]
    assert "_pref_strength(p.score, p.mass)" in block, "reader is not using mass"
    assert "p.score / p.count" not in block, "the diluting mean is back"


def test_an_explicit_rating_is_not_held_behind_the_noise_gate():
    """A deliberate thumbs-down should apply at once.

    count>=2 alone hid 71% of user 1's preferences, including every entity
    user 1 had rated exactly once.
    """
    src = (ROOT / "pipeline" / "scorer.py").read_text()
    block = src[src.index("pref_map = {}"): src.index("watched_entities = set()")]
    assert "explicit_count" in block, "explicit ratings are still gated by count>=2"
