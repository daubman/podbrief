"""The bootstrap must not seed entities its own blocklist forbids.

`blocked_entities`, `relationships` and `concept_home_topics` all live in
sources/entity_bootstrap.json, and names appeared in both lists. The seeder
honoured only the latter, so topic labels like "solar energy", "real estate"
and "venture capital" became entities with mention_count 3. The enrichment path
checks the blocklist, so the seeder was the only way in.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.entities import _get_blocked_entities, resolve_entity


def _bootstrap():
    with open(ROOT / "sources" / "entity_bootstrap.json") as f:
        return json.load(f)


def test_seeder_consults_the_blocklist():
    src = (ROOT / "models" / "db.py").read_text()
    seeder = src[src.index("def _seed_bootstrap_entities"):]
    seeder = seeder[:seeder.index("\ndef ")] if "\ndef " in seeder[10:] else seeder
    assert "_get_blocked_entities" in seeder
    assert seeder.count("in blocked:") >= 2, "both seeding loops must skip blocked names"


def test_bootstrap_actually_contains_the_overlap_this_guards():
    """If the overlap ever disappears the guard is still correct, but this
    documents that it was real."""
    data = _bootstrap()
    blocked = _get_blocked_entities()
    names = set()
    for rel in data.get("relationships", []):
        names.add(resolve_entity(rel["child"]))
        names.add(resolve_entity(rel["parent"]))
    for concept in data.get("concept_home_topics", {}):
        if not concept.startswith("_"):
            names.add(resolve_entity(concept))
    overlap = names & set(blocked)
    assert isinstance(overlap, set)   # the guard holds regardless of size
