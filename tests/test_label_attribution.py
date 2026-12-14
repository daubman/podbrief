"""A label must describe the story the example actually shows.

`backfill_label(story_id, ...)` labels any example whose `story_ids` contains
the rated story. Scoring runs in batches of ~20, so ONE rating labelled a row
covering twenty stories - and `_load_examples` renders `stories[0]`. The chance
the label describes the story shown is 1 in 20.

An unattributable label is worse than no label: it reads as ground truth while
being essentially random, and no prompt can score better than chance against
it. Only one such row existed when this was found (325 of 326 labelled scorer
rows are single-story), but the mechanism was live and every future rating
would have produced more.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")

ROOT = Path(__file__).resolve().parent.parent


def test_backfill_refuses_multi_story_rows():
    src = (ROOT / "pipeline" / "llm_logger.py").read_text()
    body = src[src.index("def backfill_label("):]
    body = body[:body.index("\ndef ", 10)] if "\ndef " in body[10:] else body
    assert "len(sids) > 1" in body, "a batch row can still be labelled"
    guard = body.index("len(sids) > 1")
    assign = body.index("ex.label = label")
    assert guard < assign, "the guard must run before the label is written"


def test_the_loader_skips_batch_rows_it_cannot_attribute():
    """Batch scorer rows are now the intended shape - but only when at least
    one story in the batch carries a real label. A batch with no slice gold
    contributes nothing but unverifiable text."""
    src = (ROOT / "pipeline" / "dspy_optimize.py").read_text()
    body = src[src.index('if prompt_key == "scorer":'):]
    body = body[:body.index('elif prompt_key == "freshness":')]
    assert re.search(r'if not labeled:\s*\n\s*continue', body), \
        "a batch row with no labeled slice is still used"


def test_single_story_rows_are_still_labelled():
    """The fix must not throw away the 325 rows that ARE attributable."""
    src = (ROOT / "pipeline" / "llm_logger.py").read_text()
    body = src[src.index("def backfill_label("):]
    assert "ex.label = label" in body, "labelling was removed entirely"
    # The guard is on >1, so exactly-one still falls through.
    assert "len(sids) > 1" in body and "len(sids) == 0" not in body
