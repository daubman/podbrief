"""Respellings for names Kokoro mispronounces.

Each entry was verified by inspecting the phonemes Kokoro produces, not guessed.
"Los Angeles" came out as lˈOz ˈAnʤəlz - "lohz AN-juhlz" - which is what the
listener reported hearing.
"""
import pytest
from pipeline.tts import _preprocess_for_tts, PRONUNCIATION_FIXES


@pytest.mark.parametrize("text,expected", [
    ("Police in Los Angeles said", "Loss Angeliss"),
    ("strikes near Kyiv", "Keev"),
    ("Xi Jinping met", "Shee Jinping"),
    ("The Houthis claimed", "Hoothees"),
    ("A Houthi spokesman", "Hoothee"),
    ("Soldiers in Niger attacked", "Nee-zhair"),
])
def test_mispronounced_names_are_respelled(text, expected):
    assert expected in _preprocess_for_tts(text)


@pytest.mark.parametrize("text", ["Nigeria said", "Nigerian officials", "Nigerians voted"])
def test_niger_does_not_match_nigeria(text):
    # \b prevents the country fix from corrupting a different country.
    assert "Nee-zhair" not in _preprocess_for_tts(text)


def test_plural_is_replaced_before_singular():
    # "Houthi" matching first would leave "Hoothees" as "Hoothee" + "s".
    assert "Hoothees" in _preprocess_for_tts("The Houthis said")


@pytest.mark.parametrize("name", ["Reuters", "Oaxaca", "Nvidia", "Versailles"])
def test_correctly_pronounced_names_are_left_alone(name):
    # Verified correct in Kokoro; respelling them could only make things worse.
    assert name not in PRONUNCIATION_FIXES
    assert name in _preprocess_for_tts(f"reported by {name} today")
