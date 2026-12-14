"""Entities found by the scorer must be registered, not just stored.

`register_entities_from_story` sat inside the `elif` branch, so it ran only
when the extracted list was EMPTY - registering nothing - and never ran when
entities were actually found. The Entity table stopped growing on 2026-08-28:
Markiplier, MediaTek, NeoVolta, Smackover Lithium, Fire Ant and Airwars were
all absent after appearing in shipped episodes, and mention_count/last_seen
stopped updating, so preference propagation and home topics ran on a frozen
corpus of 11,500 rows.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SRC = (ROOT / "pipeline" / "scorer.py").read_text()


def _registration_block():
    """The scoring call site, not the unrelated `if entities:` in the helper
    near the top of the file."""
    anchor = SRC.index("elif story.entities is None:")
    start = SRC.rindex("from pipeline.entities import register_entities_from_story", 0, anchor)
    end = SRC.index("clean_sum = enrichment.get", anchor)
    return SRC[start:end]


def test_registration_happens_when_entities_are_found():
    block = _registration_block()
    call = block.index("register_entities_from_story(\n")
    elif_at = block.index("elif story.entities is None:")
    assert call < elif_at, "registration must run in the `if entities:` branch, not the elif"


def test_registration_is_not_called_with_an_empty_list():
    block = _registration_block()
    tail = block[block.index("elif story.entities is None:"):]
    assert "register_entities_from_story(" not in tail, \
        "the empty-list branch must not register anything"


def test_the_call_passes_the_extracted_entities():
    block = _registration_block()
    m = re.search(r"register_entities_from_story\(\s*\n?\s*entities,", block)
    assert m, "registration must receive the extracted entity list"
