"""A story we cannot narrate is only worth keeping if it is important.

User 1 flagged three segments in EP368 as "too short": Swiss Inflation (WSJ),
"August jobs report ... Haitian refugees are a wild card" (MarketWatch) and the
JPMorgan midterm trades (MarketWatch). All three had ZERO stored article text
and a summary that was a headline restatement, so the writer had nothing to say
- the note on the jobs report was "what's the title mention of Haitians about,
story doesn't mention", which is exactly that.

Measured across the four episodes of 2026-09-03, base_score separates them
cleanly: every flagged story sat at <= 0.5, while Gloria Steinem's obituary
(1.00), Bessent on energy prices (0.60), the Trump drone tariffs (0.60) and the
Nature/GLP-1 science (0.80) all sat at >= 0.6. User 1 has said they want timely
obituaries of significant figures, so the gate must not take them.
"""
from models.db import compress_text
from pipeline.scriptwriter import NARRATABLE_MIN_SCORE, _no_narratable_source


class St:
    def __init__(self, attempts=1, body=None, summary="", score=0.4):
        self.article_attempts = attempts
        self.article_text = compress_text(body) if body else None
        self.content = None
        self.summary = summary
        self.base_score = score
        self.relevance_score = 0.0


THIN = "Wall Street expects only a small increase in new jobs in August."


def test_a_tried_and_failed_low_value_story_is_gated():
    assert _no_narratable_source(St(attempts=1, body=None, summary=THIN, score=0.4))


def test_an_important_story_survives_even_with_no_text():
    """Gloria Steinem's obituary scored 1.00 with no fetchable body. User 1
    explicitly wants timely obituaries of significant figures."""
    assert not _no_narratable_source(St(attempts=1, body=None, summary=THIN, score=1.0))
    assert not _no_narratable_source(
        St(attempts=1, body=None, summary=THIN, score=NARRATABLE_MIN_SCORE))


def test_a_story_nobody_tried_to_fetch_is_never_gated():
    """Predicting that a fetch would fail is how a working publisher gets
    silently dropped. Only evidence counts."""
    assert not _no_narratable_source(St(attempts=0, body=None, summary=THIN, score=0.1))
    assert not _no_narratable_source(St(attempts=None, body=None, summary=THIN, score=0.1))


def test_a_story_with_real_text_is_never_gated():
    assert not _no_narratable_source(
        St(attempts=2, body="x" * 900, summary=THIN, score=0.1))


def test_a_rich_summary_can_carry_a_segment_without_the_article():
    rich = " ".join(["word"] * 60)
    assert not _no_narratable_source(St(attempts=2, body=None, summary=rich, score=0.1))


def test_legacy_content_column_counts_as_text():
    st = St(attempts=2, body=None, summary=THIN, score=0.1)
    st.content = "y" * 900
    assert not _no_narratable_source(st)


def test_the_gate_runs_in_selection_and_records_a_reason():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "scriptwriter.py").read_text()
    assert '"no_narratable_source"' in src
    assert "_no_narratable_source(st)" in src, "the gate is defined but never applied"
