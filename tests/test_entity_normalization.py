"""Trailing-s stripping must not mangle proper names.

Measured on 32 samples, 16 came back wrong: "Starbucks" -> starbuck,
"Reuters" -> reuter, "Netherlands" -> netherland, "Athens" -> athen, and every
-ics word. A mangled canonical never matches the real entity, so mentions stop
accumulating and preferences key off a name that does not exist. Worse, once a
mangled row exists, resolve_entity's fuzzy match pins correct new mentions onto
it, so the drift is self-reinforcing.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.entities import normalize_entity


def test_proper_nouns_keep_their_trailing_s():
    for name in ("starbucks", "reuters", "netherlands", "philippines", "athens"):
        assert normalize_entity(name) == name, name


def test_ics_words_are_not_singularised():
    for name in ("politics", "physics", "economics", "ethics", "logistics", "genetics"):
        assert normalize_entity(name) == name, name


def test_final_word_decides_not_the_whole_string():
    """"hacker news" ends in no protected suffix, so a whole-string rule made
    it "hacker new" even though bare "news" was safe."""
    cases = {
        "hacker news": "hacker news",
        "financial times": "financial times",
        "american airlines": "american airlines",
        "delta skymiles": "delta skymiles",
        "chase ultimate rewards": "chase ultimate rewards",
        "hilton honors": "hilton honors",
        "commonwealth games": "commonwealth games",
    }
    for src, want in cases.items():
        assert normalize_entity(src) == want, src


def test_genuine_plurals_are_still_singularised():
    """The behaviour this exists for in the first place."""
    assert normalize_entity("houthis") == "houthi"
    assert normalize_entity("photos") == "photo"


def test_names_are_never_singularised():
    """Surnames ending in s are everywhere, and getting one wrong is expensive:
    "sander" never matches Bernie Sanders again, so his mentions stop
    accumulating and preferences key off a name that does not exist."""
    for name in ("Roberts", "Sanders", "Edwards", "Torres", "Hastings",
                 "Stamos", "Santos", "Yiannopoulos", "Massachusetts"):
        assert normalize_entity(name) == name.lower(), name


def test_common_nouns_are_still_singularised():
    """The case the rule exists for."""
    assert normalize_entity("photos") == "photo"
    assert normalize_entity("videos") == "video"
    assert normalize_entity("casinos") == "casino"


def test_case_signal_can_be_passed_explicitly():
    """resolve_entity lowercases before calling, so it hands the signal down."""
    assert normalize_entity("sanders", proper=True) == "sanders"
    assert normalize_entity("Photos", proper=False) == "photo"
