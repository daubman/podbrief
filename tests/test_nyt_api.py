"""NYT API enrichment: entity tags only, never article text, never a ban.

Measured against the live API 2026-09-08: Article Search returns abstract 139
chars with NO lead_paragraph field, Top Stories abstract median 147, Most
Popular 135 - all the same length as the RSS summary we already have. The API
cannot fix NYT segment length and is not used for that.
"""
import time

import pytest

from sources import nyt_api as N


def test_person_names_are_reordered():
    """NYT writes "Merz, Friedrich"; our entities are "Friedrich Merz"."""
    assert N._person("Merz, Friedrich") == "Friedrich Merz"
    assert N._person("Miliband, Edward S") == "Edward Miliband"
    assert N._person("Trump, Donald J") == "Donald Trump"


def test_a_name_without_a_comma_is_untouched():
    assert N._person("Hamas") == "Hamas"


def test_des_facet_is_excluded():
    """des_facet is bare subject labels - "Politics and Government",
    "International Relations" - which is exactly the blocklist's territory."""
    ents = N.entities_for({
        "per_facet": ["Merz, Friedrich"],
        "org_facet": ["Alternative for Germany"],
        "geo_facet": ["Saxony-Anhalt (Germany)"],
        "des_facet": ["Politics and Government", "Right-Wing Extremism"],
    })
    assert "Friedrich Merz" in ents
    assert "Alternative for Germany" in ents
    # normalised: the parenthetical qualifier is stripped
    assert "Saxony-Anhalt" in ents
    assert not [e for e in ents if "Politics and Government" in e]


def test_entities_are_deduplicated_case_insensitively():
    ents = N.entities_for({"org_facet": ["Hamas", "hamas"], "geo_facet": ["Israel"]})
    assert sorted(e.lower() for e in ents) == ["hamas", "israel"]


def test_no_key_returns_nothing_rather_than_calling(monkeypatch):
    monkeypatch.setattr(N, "api_key", lambda: "")
    assert N.collect() == {}


def test_a_429_stops_the_pass_and_sets_a_cooldown(monkeypatch):
    """Getting the key banned costs more than one enrichment."""
    class R:
        status_code = 429
    monkeypatch.setattr(N.httpx, "get", lambda *a, **k: R())
    monkeypatch.setattr(N, "_pace", lambda: None)
    N._cooldown_until[0] = 0
    with pytest.raises(N.NYTRateLimited):
        N.fetch_section("world", key="k")
    assert N._cooldown_until[0] > time.time() + 3000
    N._cooldown_until[0] = 0


def test_collect_returns_partial_results_after_a_rate_limit(monkeypatch):
    calls = []

    def fake(section, key=None):
        calls.append(section)
        if len(calls) > 1:
            raise N.NYTRateLimited("429")
        return [{"url": "https://nyt.com/a", "org_facet": ["Hamas"]}]

    monkeypatch.setattr(N, "fetch_section", fake)
    monkeypatch.setattr(N, "api_key", lambda: "k")
    out = N.collect(sections=("world", "us", "science"))
    assert out == {"https://nyt.com/a": ["Hamas"]}
    assert len(calls) == 2, "must stop at the 429, not keep trying every section"


def test_pacing_is_at_or_under_five_per_minute():
    """The published limits could not be read (the portal is not fetchable), so
    the strictest commonly-published figure is assumed and beaten."""
    assert N.MIN_SPACING_SECONDS >= 12.0
    assert 60.0 / N.MIN_SPACING_SECONDS <= 5.0


def test_a_pass_cannot_exceed_its_call_budget():
    assert N.MAX_CALLS_PER_PASS <= 12


def test_generational_suffixes_attach_to_the_surname():
    """"Kennedy, Robert F Jr" is Robert Kennedy Jr, not "Robert F Jr Kennedy"
    - which is what the recall metric was actually comparing against."""
    assert N._person("Kennedy, Robert F Jr") == "Robert Kennedy Jr"


def test_unclosed_parentheticals_are_stripped():
    """NYT ships "Hughes, Chris (1983- )" with an open-ended birth year."""
    assert N._person("Hughes, Chris (1983- )") == "Chris Hughes"


def test_corporate_and_place_decorations_are_stripped():
    assert N.normalize_facet("Google Inc") == "Google"
    assert N.normalize_facet("OpenAI Labs") == "OpenAI"
    assert N.normalize_facet("Washington (DC)") == "Washington"
    assert N.normalize_facet("Nature (Journal)") == "Nature"
    assert N.normalize_facet("Miami-Dade County (Fla)") == "Miami-Dade County"


def test_a_plain_name_is_untouched():
    assert N.normalize_facet("Hamas") == "Hamas"
    assert N.normalize_facet("West Bank") == "West Bank"


def test_org_and_geo_facets_are_normalised_too():
    ents = N.entities_for({"org_facet": ["Google Inc"], "geo_facet": ["Washington (DC)"]})
    assert sorted(ents) == ["Google", "Washington"]
