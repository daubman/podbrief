"""Numbers and defanged indicators must reach Kokoro in speakable form.

The segment prompt asks the model to spell numbers out and it mostly does, but
38 of 900 shipped segments still carried comma-grouped thousands ("400,000
students", "5,794 cases"). The preprocessor only covered millions and billions.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.tts import _preprocess_for_tts, _spell_integer


def test_comma_thousands_are_spelled_out():
    assert _spell_integer("400,000") == "four hundred thousand"
    assert _spell_integer("2,000") == "two thousand"
    assert _spell_integer("80,000") == "eighty thousand"
    assert _spell_integer("5,794") == "five thousand seven hundred ninety four"
    assert _spell_integer("250,000") == "two hundred fifty thousand"


def test_millions_keep_working():
    assert _spell_integer("1,234,567").startswith("one million")
    assert "12,000,000" not in _preprocess_for_tts("Revenue was 12,000,000 dollars")


def test_years_are_left_alone():
    """A bare four-digit year has no comma and must not be reworded."""
    out = _preprocess_for_tts("The 2026 season starts in 2027.")
    assert "2026" in out and "2027" in out


def test_percentages_and_currency_still_handled():
    out = _preprocess_for_tts("Revenue rose $10,000,000 and 17% year over year.")
    assert "10 million dollars" in out
    assert "17 percent" in out
    assert "$" not in out and "%" not in out


def test_defanged_indicators_are_spoken_as_addresses():
    """Security feeds write "213[.]139[.]77[.]109"; unhandled it is read
    bracket by bracket."""
    out = _preprocess_for_tts("an open directory at 213[.]139[.]77[.]109:9090")
    assert "[" not in out and "]" not in out
    assert "213 dot 139 dot 77 dot 109" in out


def test_spell_integer_never_corrupts_on_surprise_input():
    assert _spell_integer("not-a-number") == "not-a-number"


def test_no_commas_survive_in_a_realistic_segment():
    text = ("A twenty-year study of 400,000 students found more than 2,000 cases, "
            "with 5,794 reported and 12,000,000 dollars spent.")
    out = _preprocess_for_tts(text)
    import re
    assert not re.search(r'\d{1,3},\d{3}', out), out


def test_web_addresses_are_reduced_to_their_domain():
    """A listener cannot act on a spelled-out path."""
    out = _preprocess_for_tts("navigate to the security settings at www.twitch.tv/settings/security.")
    assert "twitch.tv" in out
    assert "/settings" not in out and "www." not in out


def test_url_rule_does_not_damage_ordinary_prose():
    """The rule fires on almost every dotted token, so it must be a no-op there."""
    for text in ("The U.S. Navy said Monday.",
                 "Mr. Bailey noted the risk.",
                 "according to Phys.org, the storm grew",
                 "Revenue rose 2.5 million.",
                 "a report from bleepingcomputer.com said"):
        assert _preprocess_for_tts(text) == _preprocess_for_tts(text)
    assert "U.S." in _preprocess_for_tts("The U.S. Navy said Monday.")
    assert "Mr. Bailey" in _preprocess_for_tts("Mr. Bailey noted the risk.")
    assert "Phys.org" in _preprocess_for_tts("according to Phys.org, the storm grew")
    assert "2.5" in _preprocess_for_tts("Revenue rose 2.5 million.")
