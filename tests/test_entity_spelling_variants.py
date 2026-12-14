"""A spelling choice is not a different subject.

The ICE electric-shock-gloves story ran on 2026-08-13 (Wired), 2026-08-24
(Guardian) and 2026-09-03 (PBS). User 1 flagged the second and third appearances.

`_days_running` compared entity names by `str(e).lower()`, so:
    "electric-shock gloves"                    (Guardian)
    "electric shock gloves"                    (PBS)
    "Immigration and Customs Enforcement"      (Guardian)
    "U.S. Immigration and Customs Enforcement" (PBS)
were four distinct entities. Overlap collapsed to {ICE} - one entity, below the
two the function requires - so it returned 0, the freshness prompt was never
told the thread was running, and `_is_continuation` (which only fires at
days_covered >= 1) could not fire either.
"""
from pipeline.entities import resolve_entity
from pipeline.scriptwriter import _days_running

GUARDIAN = ["ICE", "Immigration and Customs Enforcement", "Kentucky",
            "electric-shock gloves", "civil liberties"]
PBS = ["ICE", "U.S. Immigration and Customs Enforcement",
       "electric shock gloves", "government technology", "human rights"]


def test_the_ice_gloves_thread_is_recognised_as_running():
    coverage = [{"date": "2026-08-24", "topic": "us_news",
                 "title": "Alarm over $20m plan to supply ICE officers with "
                          "electric-shock gloves",
                 "entities": GUARDIAN}]
    assert _days_running(PBS, "us_news", coverage) >= 1, (
        "the same ICE contract read as a brand new story")


def test_hyphenation_is_not_a_distinction():
    for a, b in [("electric-shock gloves", "electric shock gloves"),
                 ("weight-loss drug", "weight loss drug"),
                 ("open-source AI", "open source AI"),
                 ("supply-chain attack", "supply chain attack"),
                 ("denial-of-service", "denial of service")]:
        assert resolve_entity(a) == resolve_entity(b), f"{a!r} != {b!r}"


def test_a_us_prefix_is_a_qualifier_not_part_of_the_name():
    ice = resolve_entity("Immigration and Customs Enforcement")
    assert resolve_entity("U.S. Immigration and Customs Enforcement") == ice
    assert resolve_entity("US Immigration and Customs Enforcement") == ice


def test_the_prefix_fallback_does_not_swallow_real_names():
    # "US Open" must not become "Open"; the fallback only fires when the
    # stripped form is itself a known alias.
    assert resolve_entity("US Open") == "us open"
    # An exact alias still wins over the stripped form.
    assert resolve_entity("US Treasury") == resolve_entity("Treasury")


def test_unrelated_stories_still_do_not_look_like_a_running_thread():
    coverage = [{"date": "2026-08-24", "topic": "us_news",
                 "title": "Minneapolis apartment shooting leaves three dead",
                 "entities": ["Minneapolis", "Loring Park", "shooting"]}]
    assert _days_running(PBS, "us_news", coverage) == 0


def test_one_shared_entity_is_still_not_enough():
    coverage = [{"date": "2026-08-24", "topic": "us_news", "title": "Something else",
                 "entities": ["ICE", "Texas", "border patrol"]}]
    assert _days_running(["ICE", "solar panels", "California"], "us_news", coverage) == 0


def test_resolution_cache_is_dropped_when_an_alias_changes():
    """resolve_entity is memoised because `_days_running` resolves every
    candidate entity against every coverage row. Three places mutate the alias
    table at runtime (reload_aliases, LLM alias discovery, the settings route),
    and without an explicit clear a newly approved alias would be ignored for
    the entire life of the process."""
    from pipeline.entities import _clear_resolution_cache, _db_aliases

    probe = "zzz cache probe entity"
    _clear_resolution_cache()
    assert resolve_entity(probe) == probe
    _db_aliases[probe] = "mapped canonical"
    try:
        assert resolve_entity(probe) == probe, "expected the stale cached value"
        _clear_resolution_cache()
        assert resolve_entity(probe) == "mapped canonical", (
            "an approved alias was ignored because the cache was not cleared")
    finally:
        _db_aliases.pop(probe, None)
        _clear_resolution_cache()


def test_every_alias_mutation_site_clears_the_cache():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    ent = (root / "pipeline" / "entities.py").read_text()
    setts = (root / "routes" / "settings.py").read_text()
    assert ent.count("_clear_resolution_cache()") >= 3, (
        "reload_aliases and LLM alias discovery must both clear the cache")
    assert "_clear_resolution_cache()" in setts, (
        "the settings route edits _db_aliases directly and must clear too")


def test_blocked_entities_are_not_evidence_of_a_shared_subject():
    """Cross-day linking asks whether two stories share DISTINCT entities.
    COMMON_ENTITIES held 12 names and blocked_entities held 178 with zero
    overlap, so "AI", "cybersecurity" and "finance" counted as distinguishing.
    14 of 895 real links rested entirely on them - "Trump Mocks Data-Center
    Opponents" paired with "The Cybersecurity Apocalypse Is Coming".

    A false prior is worse than no prior: it tells the freshness prompt a story
    was already covered when it was not.
    """
    from pipeline.entities import (_get_blocked_entities, normalize_common,
                                   normalize_entity)

    common = normalize_common()
    assert len(common) > 100, f"only {len(common)} names treated as common"
    # Compare NORMALISED forms: the set is built through normalize_entity, and
    # that is also how a story's entities arrive at the comparison.
    missing = {b for b in (_get_blocked_entities() or ())
               if normalize_entity(str(b)) not in common}
    assert not missing, f"blocked names still counted as distinctive: {sorted(missing)[:10]}"
    for generic in ("ai", "cybersecurity", "finance"):
        assert generic in common, f"{generic!r} still counts as a distinguishing entity"


def test_us_prefix_spelling_is_canonicalised_not_stripped():
    """"U.S. Military", "US Military" and "United States Military" are one
    institution spelled three ways. Each became its own entity: 54 concepts were
    split across 121 prefixed spellings holding 622 mentions.

    The distinction that keeps this safe is CANONICALISE vs STRIP. Rewriting the
    spelling cannot change the referent, because every spelling already carries
    the same qualifier. Stripping the qualifier can, and would.
    """
    from pipeline.entities import normalize_entity

    for group in (
        ("U.S. Military", "US Military", "United States Military"),
        ("U.S. Navy", "US Navy", "United States Navy"),
        ("U.S. House of Representatives", "US House of Representatives",
         "United States House of Representatives"),
        ("U.S. Department of Energy", "US Department of Energy"),
    ):
        forms = {normalize_entity(g) for g in group}
        assert len(forms) == 1, f"{group} normalised {len(forms)} ways: {forms}"


def test_the_us_qualifier_is_never_stripped_by_the_spelling_fix():
    """The qualifier carries meaning. "US inflation" is not "inflation" (111
    mentions, a different claim), and "US Mexico border" is not "Mexico border".
    """
    from pipeline.entities import normalize_entity

    for qualified, bare in (("United States inflation", "inflation"),
                            ("U.S. stock market", "stock market"),
                            ("U.S. battery storage", "battery storage"),
                            ("United States Mexico border", "mexico border")):
        got = normalize_entity(qualified)
        assert got != normalize_entity(bare), (
            f"{qualified!r} was collapsed into the unqualified {bare!r}")
        assert got.startswith("us "), f"{qualified!r} -> {got!r}, lost its qualifier"


def test_a_masthead_is_not_a_us_prefix():
    """The pre-existing fallback regex allows a bare "usa", so a naive reuse of
    it would turn "USA Today" into "Today". Canonicalisation requires a period
    or the spelled-out form, which no masthead has.
    """
    from pipeline.entities import normalize_entity

    assert normalize_entity("USA Today") == "usa today"
    assert normalize_entity("USA Gymnastics") == "usa gymnastics"
    # "United States Steel" is genuinely US Steel, so canonicalising it is
    # correct - but it must not lose the qualifier and become "steel".
    assert normalize_entity("United States Steel") == "us steel"
