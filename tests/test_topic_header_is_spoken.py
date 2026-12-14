"""The spoken chapter opener must survive the TTS length filter.

`_generate_segment_kokoro` drops paragraphs of 30 characters or fewer to strip
fragments left by chapter assembly. Measured 2026-09-04, that also ate 27 of the
37 topic headers - "Now, in Technology." is 19 characters, "Now, in US News."
and "Now, in Finance." are 16. Only long labels survived, e.g.
"Now, in G.L.P.-1 & Weight Loss." at 31 after number expansion.

The listener therefore heard one story run straight into the next with no
transition for most chapters, which is what user 1 reported ("No transition to
technology"). It mattered more once connectives were turned off, because the
bridge had been the only remaining cue.
"""
import re

from pipeline.tts import _is_topic_header, _preprocess_for_tts

FILTER_FLOOR = 30


def _survives(paragraph):
    """Mirror of the filter in _generate_segment_kokoro."""
    p = _preprocess_for_tts(paragraph).strip()
    return len(p) > FILTER_FLOOR or _is_topic_header(p)


def test_every_topic_header_is_spoken():
    from config import TOPIC_LABELS

    silent = [label for label in TOPIC_LABELS.values()
              if not _survives(f"Now, in {label}.")]
    assert not silent, f"{len(silent)} topic headers would never be spoken: {silent[:6]}"


def test_short_headers_specifically():
    for label in ("Technology", "US News", "Finance", "Gaming", "Sports"):
        header = f"Now, in {label}."
        assert len(header) <= FILTER_FLOOR, "fixture must exercise the short case"
        assert _survives(header), f"{header!r} would be dropped from the audio"


def test_prose_is_not_mistaken_for_a_header():
    """The rule must not rescue a short fragment that is not a header, or the
    filter stops doing its job."""
    assert not _is_topic_header(
        "Now the company says it will appeal the ruling in a federal court.")
    assert not _is_topic_header("Separately, the Justice Department acted.")
    assert not _is_topic_header("In other news, the vote passed.")


def test_the_filter_still_drops_short_non_header_fragments():
    assert not _survives("Read more")
    assert not _survives("* * *")


def test_the_filter_in_the_source_uses_the_header_exemption():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "tts.py").read_text()
    m = re.search(r"paragraphs = \[p\.strip\(\).*?\]", src, re.S)
    assert m and "_is_topic_header" in m.group(0), (
        "the length filter no longer exempts the topic header")


def test_roman_numerals_are_spoken_as_words():
    """Kokoro reads "II" letter by letter: EP376 said "world war eye eye", which
    user 1 flagged. Only unambiguous positions are expanded - a bare "Section II"
    is not "Section the Second", and "I" is far more often the pronoun."""
    from pipeline.tts import _preprocess_for_tts as pre

    assert "World War Two" in pre("the end of World War II.")
    assert "World War One" in pre("World War I changed everything.")
    assert "Benedict the Sixteenth" in pre("Pope Benedict XVI resigned.")
    assert "Charles the Third" in pre("King Charles III spoke.")


def test_ambiguous_numerals_and_the_pronoun_are_left_alone():
    from pipeline.tts import _preprocess_for_tts as pre

    assert "Section II" in pre("Section II of the report.")
    assert pre("I went to the store.").startswith("I went")
    assert "ranked II" in pre("He ranked II in the standings.")
