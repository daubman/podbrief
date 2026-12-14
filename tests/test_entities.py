import sys
sys.path.insert(0, ".")
from pipeline.entities import normalize_entity, resolve_entity


def test_resolve_trump_variants():
    """All Trump name variants should resolve to 'trump'."""
    assert resolve_entity("Donald Trump") == "trump"
    assert resolve_entity("Trump") == "trump"
    assert resolve_entity("Donald J. Trump") == "trump"
    assert resolve_entity("President Trump") == "trump"
    assert resolve_entity("President Donald Trump") == "trump"


def test_resolve_mbs_variants():
    assert resolve_entity("Mohammed bin Salman") == "mbs"
    assert resolve_entity("MBS") == "mbs"
    assert resolve_entity("Saudi Crown Prince") == "mbs"
    assert resolve_entity("Saudi Crown Prince MBS") == "mbs"
    assert resolve_entity("Crown Prince Mohammed bin Salman") == "mbs"


def test_resolve_fed_variants():
    assert resolve_entity("Federal Reserve") == "fed"
    assert resolve_entity("the Fed") == "fed"
    assert resolve_entity("The Federal Reserve") == "fed"


def test_resolve_zelensky_variants():
    assert resolve_entity("Volodymyr Zelensky") == "zelensky"
    assert resolve_entity("Volodymyr Zelenskyy") == "zelensky"
    assert resolve_entity("President Zelensky") == "zelensky"
    assert resolve_entity("Zelenskyy") == "zelensky"


def test_resolve_preserves_unknown():
    """Unknown entities should normalize but not alias."""
    assert resolve_entity("SpaceX") == "spacex"
    assert resolve_entity("Anthropic") == "anthropic"
    assert resolve_entity("Houthis") == "houthi"  # explicit alias


def test_case_preserves_disambiguation():
    """Lowercase input should not resolve to person aliases."""
    assert resolve_entity("Tim Cook") == "tim cook"  # full name resolves
    assert resolve_entity("Elon Musk") == "elon musk"
    assert resolve_entity("musk") == "musk"  # lowercase = could be musk ox
    assert resolve_entity("FBI") == "fbi"  # orgs always resolve
    assert resolve_entity("fbi") == "fbi"


def test_normalize_plurals():
    assert normalize_entity("Houthis") == "houthi"
    assert normalize_entity("Democrats") == "democratic party"
    # Protected endings
    assert normalize_entity("Texas") == "texas"
    assert normalize_entity("Congress") == "congress"
    assert normalize_entity("crisis") == "crisis"


def test_double_letter_not_stripped():
    """Double consonants in proper names should be preserved.

    Only 'yy' (transliteration variant) should be stripped.
    """
    assert normalize_entity("Marriott") == "marriott"
    assert normalize_entity("Abbott") == "abbott"
    assert normalize_entity("Qualcomm") == "qualcomm"
    assert normalize_entity("Leavitt") == "leavitt"
    assert normalize_entity("Bennett") == "bennett"
    assert normalize_entity("Zelenskyy") == "zelensky"  # yy still strips


def test_resolve_case_insensitive():
    assert resolve_entity("DONALD TRUMP") == "trump"
    assert resolve_entity("federal reserve") == "fed"
    assert resolve_entity("ELON MUSK") == "elon musk"


def test_honorifics_are_stripped_from_person_names():
    """"Dr. Anthony Robbins" and "Anthony Robbins" appeared as two chips on the
    same NYT obituary, alongside a bare "Anthony" - three canonicals for one
    man. 162 stored chips carried an honorific."""
    from pipeline.entities import normalize_entity
    assert normalize_entity("Dr. Anthony Robbins") == normalize_entity("Anthony Robbins")
    assert normalize_entity("Dr Alex Armitage") == "alex armitage"
    assert normalize_entity("Sir Chris Hoy") == "chris hoy"
    assert normalize_entity("Judge Reed O'Connor") == "reed o'connor"


def test_honorific_stripping_does_not_eat_organisations():
    """The obvious list is a minefield. Measured over 17,232 stories, a naive
    strip would have produced "Justice Department" -> "department", "Gen
    Digital" -> "digital", "MS Paint" -> "paint" and "DR Congo" -> "congo"."""
    from pipeline.entities import normalize_entity
    assert normalize_entity("Justice Department") == "justice department"
    assert normalize_entity("Gen Digital") == "gen digital"
    assert normalize_entity("MS Paint") == "ms paint"
    # DR Congo resolves through the alias table to drc - the country, not "congo"
    assert normalize_entity("DR Congo") == "drc"


def test_a_single_token_after_an_honorific_is_left_alone():
    """Requiring a two-token remainder is what keeps "DR Congo" a country."""
    from pipeline.entities import normalize_entity
    assert normalize_entity("Dr Smith").startswith("dr")


def test_ies_plurals_singularise_to_y_not_a_broken_tail():
    """Stripping only the trailing 's' from an -ies plural produced 275 broken
    canonicals in the live table: batterie, companie, casualtie, universitie,
    vulnerabilitie, agencie, ovarie, galaxie. None ever matches the real entity,
    so mentions stop accumulating and preferences key off a name that does not
    exist."""
    from pipeline.entities import normalize_entity
    for plural, singular in (
            ("batteries", "battery"), ("companies", "company"),
            ("casualties", "casualty"), ("universities", "university"),
            ("vulnerabilities", "vulnerability"), ("agencies", "agency"),
            ("ovaries", "ovary"), ("galaxies", "galaxy"),
            ("royalties", "royalty"), ("theories", "theory"),
            ("lithium ion batteries", "lithium ion battery")):
        assert normalize_entity(plural) == singular, plural


def test_ie_plus_s_words_are_not_turned_into_y():
    """"movies" is an -ie noun plus s, so -ies -> -y would give "movy". English
    gives no morphological signal separating these from "batteries", so they are
    listed rather than inferred - the same way _NOT_PLURAL lists the -s
    exceptions."""
    from pipeline.entities import normalize_entity
    assert normalize_entity("movies") == "movie"
    assert normalize_entity("calories") == "calorie"
    assert normalize_entity("cookies") == "cookie"


def test_words_identical_in_both_numbers_are_left_alone():
    """Singularising "series" invents "sery". Caught by my own test before this
    shipped - the -ies branch ran before the never-singular check."""
    from pipeline.entities import normalize_entity
    assert normalize_entity("series") == "series"
    assert normalize_entity("species") == "species"


def test_capitalised_names_ending_in_ies_are_untouched():
    """A capitalised input is a name. Surnames are protected by the `proper`
    guard, which is why Mackenzie and Massie survived the broken rule."""
    from pipeline.entities import normalize_entity
    assert normalize_entity("Davies") == "davies"
    assert normalize_entity("Hastie") == "hastie"


def test_domain_variants_resolve_to_canonical():
    """Domain extensions (.com, .org) for known organizations resolve to the canonical brand."""
    from models.db import _seed_entity_aliases
    from pipeline.entities import reload_aliases, resolve_entity
    _seed_entity_aliases()
    reload_aliases()
    assert resolve_entity("WordPress.org") == "wordpress"
    assert resolve_entity("wordpress.com") == "wordpress"
    assert resolve_entity("Firefox.com") == "firefox"
    assert resolve_entity("Costco.com") == "costco"
    assert resolve_entity("Walmart.com") == "walmart"
    assert resolve_entity("Zillow.com") == "zillow"

