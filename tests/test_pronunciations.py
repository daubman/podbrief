"""Respellings fed to Kokoro for names its G2P gets wrong.

Each entry was verified through misaki with the espeak fallback that Kokoro
actually uses (scripts/check_pronunciations.py). Checking WITHOUT that fallback
is misleading: every name outside misaki's lexicon comes back unpronounceable,
including "Spotify", "Putin" and "Brian", which are all fine in production.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.tts import PRONUNCIATION_FIXES, _preprocess_for_tts


def test_bloomberg_keeps_its_b():
    """espeak renders "Bloomberg" as blˈumɜɹɡ - "BLOOM-erg", b dropped."""
    assert "Bloomburg" in _preprocess_for_tts("according to Bloomberg, the deal closed")


def test_names_that_appear_constantly_in_the_feeds():
    cases = {
        "Dario Amodei said": "Am-oh-day",
        "Luigi Mangione pleaded": "Man-joh-nee",
        "Turkiye and Somalia": "Turkey-yeh",
        "Supermicro shipped it": "Super-meecro",
        "Volodymyr visited Mykolaiv": "Volodeemeer",
        "Governor Gavin Newsom said": "Newsum",
    }
    for text, expected in cases.items():
        assert expected in _preprocess_for_tts(text), text


def test_fixes_do_not_fire_on_unrelated_words():
    """Substring matches would corrupt ordinary prose."""
    assert "Nigeria" in _preprocess_for_tts("Nigeria and Nigerian officials met")
    assert "Nee-zhair" not in _preprocess_for_tts("Nigeria and Nigerian officials met")


def test_every_respelling_differs_from_its_trigger():
    """A no-op entry silently does nothing and hides a real problem."""
    for original, respelling in PRONUNCIATION_FIXES.items():
        assert original.lower() != respelling.lower(), original


def test_replacement_is_idempotent():
    """Applying twice must not double-substitute."""
    once = _preprocess_for_tts("according to Bloomberg")
    assert _preprocess_for_tts(once) == once


def test_glp1_speaks_as_letters_and_a_word():
    """'GLP-1' routed through the abbreviation map alone became 'G.L.P.-1',
    which the remote voice read as 'G dot L P dash one' (flagged 2026-09-30).
    It must leave the map before the GLP rule fires, on both backends.
    """
    for respell in (True, False):
        out = _preprocess_for_tts("the GLP-1 drug", respell=respell)
        assert "G L P one" in out, out
        assert "G.L.P." not in out
    assert "G L P ones" in _preprocess_for_tts("GLP-1s")
    # The spaced variant and the bare form too.
    assert "G L P one" in _preprocess_for_tts("new GLP 1 agonist")


def test_remote_abbreviations_use_spaced_letters():
    """The remote voice says the dots aloud - 'F.D.A.' came out 'F dot D dot
    A'. Remote expands abbreviations as spaced letters instead.
    """
    assert "F D A" in _preprocess_for_tts("the FDA said", respell=False)
    assert "F.D.A." not in _preprocess_for_tts("the FDA said", respell=False)
    # Kokoro path keeps the dotted forms espeak handles.
    assert "F.D.A." in _preprocess_for_tts("the FDA said", respell=True)
