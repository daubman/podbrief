"""Accuracy is not permission to ship. Behaviour on a real batch is the last gate.

On 2026-09-02 a relevance candidate scored +11.3pp on 160 HOLDOUT examples that
neither training nor candidate selection had seen - a genuinely unbiased win -
and then excluded 40% of a live 40-story batch against an expected ~18%. It
dropped Massachusetts primary coverage, music-industry lawsuits and housing
policy. The holdout was necessary and still not sufficient.

`production_behaviour_warning` existed for exactly this case and was NEVER
CALLED from the run path - a guard that lives only in its own unit test. This is
the second time that pattern has bitten: the stall watchdog nearly shipped the
same way.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")

from pipeline.dspy_optimize import (  # noqa: E402
    PRODUCTION_PRIORS,
    production_behaviour_warning,
)

ROOT = Path(__file__).resolve().parent.parent
SRC = (ROOT / "pipeline" / "dspy_optimize.py").read_text()


def test_the_gate_is_actually_called_in_the_run_path():
    """The whole failure was a guard nothing invoked."""
    body = SRC[SRC.index("def run_optimization("):]
    assert "production_behaviour_warning(" in body, \
        "the behaviour gate is never called during a run"


def test_a_wild_candidate_blocks_promotion():
    body = SRC[SRC.index("def run_optimization("):]
    assert re.search(r"elif behaviour_note:\s*\n\s*log\(", body), \
        "a fired behaviour warning must set promote = False"
    seg = body[body.index("elif behaviour_note:"):]
    assert "promote = False" in seg[:300]


def test_the_real_incident_would_have_been_caught():
    """40% observed against an 18% prior, tolerance 1.6x -> 28.8% ceiling."""
    warn = production_behaviour_warning("relevance", 0.40)
    assert warn and "40%" in warn


def test_a_normal_rate_passes():
    for rate in (0.05, 0.15, 0.18, 0.25):
        assert production_behaviour_warning("relevance", rate) is None, rate


def test_the_ceiling_matches_the_recorded_prior():
    expected, tol = PRODUCTION_PRIORS["relevance"]
    assert production_behaviour_warning("relevance", expected * tol + 0.01)
    assert production_behaviour_warning("relevance", expected * tol - 0.01) is None


def test_a_prompt_without_a_prior_is_not_gated():
    assert production_behaviour_warning("freshness", 0.99) is None
