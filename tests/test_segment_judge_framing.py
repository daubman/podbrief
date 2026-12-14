"""The segment judge asks a checkable comparison, not a quality verdict.

Measured on the same 220 labelled segments:
  "is this GOOD or BAD"        0.26 untuned, 0.47 after MIPROv2  (below chance)
  "were the specifics USED"    0.64 untuned, no optimization at all

The value framing inverted the model: good paragraphs are the long ones, and it
reads brevity as quality, so it called detailed narration bad and headline
restatements good.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.dspy_optimize import _segment_metric


class _P:
    def __init__(self, v): self.quality_assessment = v


class _E:
    def __init__(self, label): self._label = label


def test_one_word_verdicts_score_correctly():
    assert _segment_metric(_E("good"), _P("USED"))
    assert _segment_metric(_E("bad"), _P("OMITTED"))
    assert not _segment_metric(_E("good"), _P("OMITTED"))
    assert not _segment_metric(_E("bad"), _P("USED"))


def test_last_verdict_wins_when_the_model_reasons_aloud():
    assert _segment_metric(_E("good"), _P("It could be OMITTED, but on balance USED"))
    assert _segment_metric(_E("bad"), _P("Some specifics are USED; overall OMITTED"))


def test_case_and_whitespace_are_tolerated():
    assert _segment_metric(_E("good"), _P("  used  "))
    assert _segment_metric(_E("bad"), _P("omitted\n"))


def test_signature_documents_the_framing_that_failed():
    src = (ROOT / "pipeline" / "dspy_optimize.py").read_text()
    assert "USED" in src and "OMITTED" in src
    assert "quality verdict" in src, "the reason for the framing must stay recorded"
