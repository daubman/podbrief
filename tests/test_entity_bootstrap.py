"""Validate entity_bootstrap.json structure and data quality."""
import sys
import json
import os

sys.path.insert(0, ".")

BOOTSTRAP_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sources", "entity_bootstrap.json")


def _load():
    with open(BOOTSTRAP_PATH) as f:
        return json.load(f)


def test_file_is_valid_json():
    data = _load()
    assert isinstance(data, dict)


def test_has_required_sections():
    data = _load()
    assert "aliases" in data
    assert "case_sensitive_acronyms" in data
    assert "relationships" in data


def test_aliases_structure():
    """Each alias category maps variant strings to canonical strings."""
    data = _load()
    for category, aliases in data["aliases"].items():
        assert isinstance(aliases, dict), f"Category {category} should be a dict"
        for variant, canonical in aliases.items():
            assert isinstance(variant, str), f"Variant should be string: {variant}"
            assert isinstance(canonical, str), f"Canonical should be string: {canonical}"
            assert len(variant) > 0, f"Empty variant in {category}"
            assert len(canonical) > 0, f"Empty canonical for {variant}"
            assert variant == variant.lower(), f"Variant should be lowercase: {variant}"
            assert canonical == canonical.lower(), f"Canonical should be lowercase: {canonical}"


def test_no_self_referencing_aliases():
    """No alias should map to itself."""
    data = _load()
    for category, aliases in data["aliases"].items():
        for variant, canonical in aliases.items():
            assert variant != canonical, f"Self-referencing alias in {category}: {variant}"


def test_no_duplicate_variants_across_categories():
    """No variant should appear in multiple categories with different canonicals."""
    data = _load()
    all_variants = {}
    for category, aliases in data["aliases"].items():
        for variant, canonical in aliases.items():
            if variant in all_variants:
                prev_cat, prev_canon = all_variants[variant]
                assert canonical == prev_canon, (
                    f"Duplicate variant '{variant}' maps to '{prev_canon}' in {prev_cat} "
                    f"but '{canonical}' in {category}"
                )
            all_variants[variant] = (category, canonical)


def test_case_sensitive_acronyms_are_uppercase():
    """Case-sensitive acronym keys should be uppercase."""
    data = _load()
    for key, value in data["case_sensitive_acronyms"].items():
        assert key == key.upper(), f"Acronym key should be uppercase: {key}"
        assert isinstance(value, str), f"Acronym value should be string: {value}"


def test_relationships_structure():
    """Each relationship has child, parent, and type."""
    data = _load()
    for rel in data["relationships"]:
        assert "child" in rel, f"Relationship missing 'child': {rel}"
        assert "parent" in rel, f"Relationship missing 'parent': {rel}"
        assert "type" in rel, f"Relationship missing 'type': {rel}"
        assert isinstance(rel["child"], str)
        assert isinstance(rel["parent"], str)
        assert rel["type"] in ("subsidiary", "division", "product", "brand",
                               "sub-brand", "related", "competitor_of", "family",
                               "executive")


def test_no_circular_relationships():
    """No entity should be both a parent and child of another."""
    data = _load()
    pairs = set()
    for rel in data["relationships"]:
        reverse = (rel["parent"], rel["child"])
        assert reverse not in pairs, f"Circular relationship: {rel['child']} <-> {rel['parent']}"
        pairs.add((rel["child"], rel["parent"]))


def test_aliases_loaded_by_entities_module():
    """The entities module should load aliases from the JSON file."""
    from pipeline.entities import ENTITY_ALIASES, CASE_SENSITIVE_ACRONYMS
    assert len(ENTITY_ALIASES) > 50, f"Expected 50+ aliases, got {len(ENTITY_ALIASES)}"
    assert "donald trump" in ENTITY_ALIASES
    assert ENTITY_ALIASES["donald trump"] == "trump"
    assert len(CASE_SENSITIVE_ACRONYMS) >= 3
    assert "ICE" in CASE_SENSITIVE_ACRONYMS


def test_minimum_alias_coverage():
    """Bootstrap should cover key categories."""
    data = _load()
    categories = set(data["aliases"].keys())
    assert "us_politics" in categories
    assert "international_leaders" in categories
    assert "us_institutions" in categories
    assert "companies" in categories


def test_minimum_relationship_count():
    """Should have at least 10 relationships for common entity hierarchies."""
    data = _load()
    assert len(data["relationships"]) >= 10


def test_concept_home_topics_exist():
    """Bootstrap should include concept_home_topics for common concepts."""
    data = _load()
    homes = data.get("concept_home_topics", {})
    assert len(homes) >= 20, f"Expected 20+ concept home_topics, got {len(homes)}"
    assert "battery storage" in homes
    assert "ransomware" in homes
    assert "climate change" in homes


def test_concept_home_topics_valid():
    """All concept_home_topics values should be non-empty strings."""
    data = _load()
    for concept, topic in data.get("concept_home_topics", {}).items():
        if concept.startswith("_"):
            continue
        assert isinstance(topic, str) and len(topic) > 0, f"Bad home_topic for {concept}: {topic}"


def test_every_alias_target_is_reachable():
    """An alias target that `normalize_entity` rewrites is dead on arrival -
    nothing ever resolves to it, so its Entity row never accumulates mentions and
    its home_topic never applies. `alexandria ocasio-cortez` was exactly that
    after hyphens began collapsing to spaces: the row sat at 0 mentions while
    `aoc` carried 21."""
    import json
    import pathlib

    from pipeline.entities import normalize_entity

    path = pathlib.Path(__file__).resolve().parent.parent / "sources" / "entity_bootstrap.json"
    data = json.loads(path.read_text())
    bad = []
    for group, mapping in data["aliases"].items():
        for variant, target in mapping.items():
            if not any(normalize_entity(c) == target
                       for c in (target, target.title(), target.upper())):
                bad.append(f"{group}: {variant!r} -> {target!r}")
    assert not bad, "unreachable alias targets:\n  " + "\n  ".join(bad)
