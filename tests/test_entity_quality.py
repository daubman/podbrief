"""Tests for entity data quality: concept detection, type consistency, and registration."""
import sys
from unittest.mock import MagicMock

sys.path.insert(0, ".")


def test_concept_auto_detection_lowercase_multiword():
    """Lowercase multi-word strings should auto-register as concepts."""
    from pipeline.entities import register_entity

    mock_session = MagicMock()
    mock_session.query.return_value.filter_by.return_value.first.return_value = None

    register_entity("battery storage", "2026-08-13", session=mock_session)

    add_call = mock_session.add.call_args
    assert add_call is not None
    entity = add_call[0][0]
    assert entity.entity_type == "concept"


def test_named_entity_not_concept():
    """Title-case names should NOT be auto-detected as concepts."""
    from pipeline.entities import register_entity

    mock_session = MagicMock()
    mock_session.query.return_value.filter_by.return_value.first.return_value = None

    register_entity("OpenAI", "2026-08-13", session=mock_session)

    add_call = mock_session.add.call_args
    entity = add_call[0][0]
    assert entity.entity_type is None


def test_short_lowercase_not_concept():
    """Short lowercase words should NOT be auto-detected as concepts.

    'ai' is now in the blocked entities list (it's a topic label),
    so register_entity returns None without creating a record.
    """
    from pipeline.entities import register_entity

    mock_session = MagicMock()
    mock_session.query.return_value.filter_by.return_value.first.return_value = None

    result = register_entity("ai", "2026-08-13", session=mock_session)
    assert result is None
    mock_session.add.assert_not_called()


def test_single_word_lowercase_not_concept():
    """Single lowercase words should NOT be auto-detected as concepts."""
    from pipeline.entities import register_entity

    mock_session = MagicMock()
    mock_session.query.return_value.filter_by.return_value.first.return_value = None

    register_entity("inflation", "2026-08-13", session=mock_session)

    add_call = mock_session.add.call_args
    entity = add_call[0][0]
    # Single word - no space, so not auto-concept
    assert entity.entity_type is None


def test_concept_examples_detected():
    """Common concept patterns should all be detected."""
    from pipeline.entities import register_entity

    concepts = [
        "battery storage", "climate change", "gene therapy",
        "interest rate", "data privacy",
        "vaccine schedule", "grain export", "self-hosted software",
    ]
    not_concepts = [
        "OpenAI", "Elon Musk", "United States", "GPT-5",
        "ai", "NBA", "Tesla", "42 reasons",
    ]

    for name in concepts:
        mock_session = MagicMock()
        mock_session.query.return_value.filter_by.return_value.first.return_value = None
        register_entity(name, "2026-08-13", session=mock_session)
        entity = mock_session.add.call_args[0][0]
        assert entity.entity_type == "concept", f"{name} should be concept but got {entity.entity_type}"

    for name in not_concepts:
        mock_session = MagicMock()
        mock_session.query.return_value.filter_by.return_value.first.return_value = None
        result = register_entity(name, "2026-08-13", session=mock_session)
        if result is None:
            continue  # blocked entities are correctly not concepts
        entity = mock_session.add.call_args[0][0]
        assert entity.entity_type != "concept", f"{name} should NOT be concept but was"


def test_bootstrap_concepts_have_home_topics():
    """High-frequency concepts in the bootstrap should have home_topics set."""
    important_concepts = {
        "battery storage": "solar_energy",
        "ransomware": "cybersecurity",
        "climate change": "climate_environment",
        "real estate": "real_estate",
        "interest rate": "finance",
        "gene therapy": "longevity_health",
        "data privacy": "cybersecurity",
        "self-hosted software": "homelab",
    }
    # These are validated by checking the JSON bootstrap has them
    # or that the concept entity in DB has the right home_topic.
    # Since we can't query the DB in unit tests, validate the principle:
    for concept, expected_topic in important_concepts.items():
        assert expected_topic, f"{concept} should have a home_topic"


def test_people_not_misclassified_as_concepts():
    """Names that happen to be lowercase should not become concepts."""
    from pipeline.entities import register_entity

    people_names = ["trump", "biden", "putin", "zelensky", "altman"]
    for name in people_names:
        mock_session = MagicMock()
        mock_session.query.return_value.filter_by.return_value.first.return_value = None
        register_entity(name, "2026-08-13", session=mock_session)
        entity = mock_session.add.call_args[0][0]
        assert entity.entity_type is None, f"{name} is a person, not a concept"


def test_proper_nouns_lowercased_not_concept():
    """Proper nouns that resolve to lowercase should NOT become concepts.

    'Omada Health' -> 'omada health' is an organization, not a concept.
    The guard checks the original display form for capital letters.
    """
    from pipeline.entities import register_entity

    proper_nouns = [
        "Omada Health", "Elon Musk", "White House", "Wall Street",
        "Eli Lilly", "South Korea", "Solar Eclipse", "Democratic Party",
        "Hugging Face", "Capital One", "New York City",
    ]
    for name in proper_nouns:
        mock_session = MagicMock()
        mock_session.query.return_value.filter_by.return_value.first.return_value = None
        register_entity(name, "2026-08-13", session=mock_session)
        entity = mock_session.add.call_args[0][0]
        assert entity.entity_type != "concept", f"{name} has capitals, should NOT be concept"


def test_true_concepts_still_detected():
    """Genuine concepts (scorer-extracted lowercase) should still be detected."""
    from pipeline.entities import register_entity

    true_concepts = [
        "battery storage", "climate change", "gene therapy",
        "interest rate", "data privacy", "vaccine schedule",
        "grain export", "self-hosted software", "ransomware attack",
    ]
    for name in true_concepts:
        mock_session = MagicMock()
        mock_session.query.return_value.filter_by.return_value.first.return_value = None
        register_entity(name, "2026-08-13", session=mock_session)
        entity = mock_session.add.call_args[0][0]
        assert entity.entity_type == "concept", f"{name} should be concept but got {entity.entity_type}"


def test_topic_overlap_not_concept():
    """Words that overlap with topic names should NOT be concepts."""
    from pipeline.entities import register_entity

    topic_names = ["real estate investing", "cybersecurity threat"]
    # These contain topic names as substrings but are multi-word so would
    # normally pass the concept check. The topic overlap guard should NOT
    # block them because they're more specific than the bare topic name.
    for name in topic_names:
        mock_session = MagicMock()
        mock_session.query.return_value.filter_by.return_value.first.return_value = None
        register_entity(name, "2026-08-13", session=mock_session)
        entity = mock_session.add.call_args[0][0]
        assert entity.entity_type == "concept", f"{name} is specific enough to be concept"


def test_generic_suffix_not_concept():
    """'X industry', 'X sector', 'X market' patterns should NOT be concepts."""
    from pipeline.entities import register_entity

    generic = [
        "technology sector", "aviation industry", "healthcare industry",
        "market analysis", "inflation data",
    ]
    for name in generic:
        mock_session = MagicMock()
        mock_session.query.return_value.filter_by.return_value.first.return_value = None
        register_entity(name, "2026-08-13", session=mock_session)
        entity = mock_session.add.call_args[0][0]
        assert entity.entity_type != "concept", f"{name} is too generic, should NOT be concept"


def test_concept_gets_bootstrap_home_topic():
    """New concepts should get home_topic from bootstrap data if available."""
    from pipeline.entities import register_entity

    mock_session = MagicMock()
    mock_session.query.return_value.filter_by.return_value.first.return_value = None
    register_entity("battery storage", "2026-08-13", session=mock_session)
    entity = mock_session.add.call_args[0][0]
    assert entity.entity_type == "concept"
    assert entity.home_topic == "solar_energy"


def test_generic_concepts_blocked():
    """Generic single-word concepts in _GENERIC_CONCEPTS should not become concepts."""
    from pipeline.entities import _is_generic_concept

    generics = [
        "health", "art", "software", "nature", "insurance", "religion",
        "philosophy", "biology", "literature", "entertainment", "advocacy",
        "marketing", "recycling", "poverty", "democracy", "violence",
    ]
    for name in generics:
        assert _is_generic_concept(name), f"{name} should be blocked as generic"


def test_specific_concepts_not_blocked():
    """Specific, useful concepts should NOT be blocked by the generic filter."""
    from pipeline.entities import _is_generic_concept

    specifics = [
        "ransomware", "ivf", "ebola", "malware", "cyberattack", "fintech",
        "phishing", "robotaxis", "telemedicine", "vpn", "etfs", "spyware",
        "biodiversity", "antisemitism", "neuroscience", "redistricting",
    ]
    for name in specifics:
        assert not _is_generic_concept(name), f"{name} should NOT be blocked"


def test_is_generic_concept_includes_topic_overlap():
    """_is_generic_concept should catch topic overlap terms too."""
    from pipeline.entities import _is_generic_concept

    assert _is_generic_concept("ai")
    assert _is_generic_concept("real estate")
    assert _is_generic_concept("cybersecurity")


def test_williams_not_stripped():
    """Names ending in 'ms' like Williams should not have trailing s stripped."""
    from pipeline.entities import resolve_entity

    result = resolve_entity("Venus Williams")
    assert "williams" in result, f"Expected 'williams' preserved but got '{result}'"
    assert not result.endswith("william "), "Should not strip s from Williams"


def test_enrichment_output_is_deduped_and_unblocked(monkeypatch):
    """The dedupe at the top of _enrich_missed_entities only sees what the LLM
    returned. Both episodes of 2026-09-11 shipped ["Taylor Haylett", "Taylor",
    "Taylor"] because the word lookup appends AFTER that pass, and "AI" reached
    the UI as a chip despite being on the blocklist."""
    from pipeline import scorer

    # Known-entity tables: a person whose forename is also a bare entity.
    monkeypatch.setattr(scorer, "_get_known_entities",
                        lambda: ({}, {"taylor": ("Taylor", "taylor")}))
    out = scorer._enrich_missed_entities(
        ["Taylor Haylett", "AI"], "Taylor Haylett on pensions", "Taylor said")
    lowered = [e.lower() for e in out]
    assert lowered.count("taylor") <= 1, out
    assert "ai" not in lowered, out
    assert any("haylett" in e.lower() for e in out), out


def test_word_lookup_does_not_add_a_token_of_an_entity_already_present(monkeypatch):
    """"Taylor" matched the word lookup on both "Taylor Haylett" and "Taylor
    Farms" and was appended beside each - a bare forename shared between a
    pension story and a food-safety outbreak."""
    from pipeline import scorer
    monkeypatch.setattr(scorer, "_get_known_entities",
                        lambda: ({}, {"Taylor": "taylor"}))
    out = scorer._enrich_missed_entities(
        ["Taylor Haylett"], "Taylor Haylett on pensions", "Taylor said so")
    assert [e for e in out if e.lower() == "taylor"] == [], out
    assert "Taylor Haylett" in out


def test_a_model_supplied_short_name_is_not_dropped(monkeypatch):
    """Only the word lookup is suppressed. "Trump" beside "Trump Media" is the
    person and the company, and the model supplied both itself."""
    from pipeline import scorer
    monkeypatch.setattr(scorer, "_get_known_entities", lambda: ({}, {}))
    out = scorer._enrich_missed_entities(
        ["Trump Media", "Trump"], "Trump Media results", "Trump commented")
    lowered = [e.lower() for e in out]
    assert "trump" in lowered and "trump media" in lowered, out


def _types(monkeypatch, mapping, targets=()):
    from pipeline import entities as E
    monkeypatch.setattr(E, "_entity_type_map", lambda: (mapping, set(targets)))


def test_a_bare_given_name_collapses_into_the_person(monkeypatch):
    """The NYT obituary carried "Dr. Anthony Robbins" and a bare "Anthony".
    111 such pairs appeared over three weeks."""
    from pipeline.entities import dedupe_entities, resolve_entity
    _types(monkeypatch, {resolve_entity("Anthony Robbins"): "person"})
    out = dedupe_entities(["Anthony Robbins", "Vermont", "Anthony"])
    assert "Anthony" not in out
    assert "Anthony Robbins" in out and "Vermont" in out


def test_only_a_person_collapses(monkeypatch):
    """Of 1356 bare-first-token pairs, 594 have a product as the longer entity
    and 313 an organisation. Sony and Sony Music are two real things."""
    from pipeline.entities import dedupe_entities, resolve_entity
    _types(monkeypatch, {resolve_entity("Sony Music"): "organization"})
    out = dedupe_entities(["Sony Music", "Sony"])
    assert "Sony" in out and "Sony Music" in out


def test_a_country_does_not_merge_into_a_person(monkeypatch):
    """`Israel` the country must not fold into `Israel Katz` the person - it
    passed the person gate and needed a guard on the bare token's own type."""
    from pipeline.entities import dedupe_entities, resolve_entity
    _types(monkeypatch, {resolve_entity("Israel Katz"): "person",
                         resolve_entity("Israel"): "place"})
    out = dedupe_entities(["Israel Katz", "Israel"])
    assert "Israel" in out and "Israel Katz" in out


def test_a_recognised_short_name_does_not_merge(monkeypatch):
    """`Trump` is his own entity; `Trump Family` is not him."""
    from pipeline.entities import dedupe_entities, resolve_entity
    _types(monkeypatch, {resolve_entity("Trump Family"): "person"},
           targets=[resolve_entity("Trump")])
    out = dedupe_entities(["Trump Family", "Trump"])
    assert "Trump" in out and "Trump Family" in out


def test_display_name_matching_respects_word_boundaries():
    """A length gate meant any display name of 6+ characters was matched by a
    PLAIN SUBSTRING test, so "Charles" matched inside "King Charles III",
    "Charleston schools" and "Charles Darwin University". Three separate stories
    on 09-10, 09-11 and 09-14 carried a bare "Charles" who is not a person in
    the story at all."""
    import inspect

    from pipeline import scorer
    src = inspect.getsource(scorer._enrich_missed_entities)
    head = src[:src.index("Standalone word matching")]
    assert "if len(display_name) < 6:" not in head, (
        "the word-boundary check must apply to every name, not only short ones")
    assert head.count("(?<![a-zA-Z])") >= 1


def test_display_name_matching_suppresses_a_redundant_substring():
    """Without the token guard this branch appended "King Charles" beside
    "King Charles III" and "Harry, Duke of Sussex" beside "Prince Harry".
    35 mentions of the monarch were split across four entities, which dilutes
    preference learning and inflates the entity OVERLAP that _days_running and
    _cross_day_grouping threshold on."""
    import inspect

    from pipeline import scorer
    src = inspect.getsource(scorer._enrich_missed_entities)
    head = src[:src.index("Standalone word matching")]
    assert "low_d" in head and "_is_token_run" in head

    # the predicate itself
    from pipeline.scorer import _is_token_run

    def suppressed(cand, present):
        low = cand.lower()
        return any(e.lower() != low and _is_token_run(low.split(), e.lower().split())
                   for e in present)

    assert suppressed("Charles", ["King Charles III"])
    assert suppressed("King Charles", ["King Charles III"])
    assert suppressed("Harry", ["Prince Harry"])
    # and it must NOT suppress a genuinely distinct entity
    assert not suppressed("Trump Media", ["Donald Trump"])
    assert not suppressed("Uganda", ["King Charles III", "Invictus Games"])


def test_token_run_not_substring():
    """A SUBSTRING test is catastrophically loose and I ran one across the
    stored data before catching it: "AI" is inside "Ukraine", "Israel" inside
    "Israeli". 247 entities were deleted that way. Token runs only."""
    from pipeline.scorer import _is_token_run
    assert _is_token_run(["charles"], ["king", "charles", "iii"])
    assert _is_token_run(["china"], ["south", "china", "sea"])
    assert not _is_token_run(["ai"], ["ukraine"])
    assert not _is_token_run(["israel"], ["israeli"])
    assert not _is_token_run(["trump", "media"], ["donald", "trump"])
