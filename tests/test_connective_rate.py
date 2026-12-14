"""Generic connectives must stay rare enough not to become a tic.

The listener's complaint, twice: "Separately... In other news... Also...
Elsewhere..." is what you hear instead of the news. First fix took it from
EVERY story to every other story; EP366 still opened 17 of 44 paragraphs (39%)
with one of four words. Each segment is already its own paragraph and TTS pauses
between paragraphs, so the bridge is decoration - every third story keeps a
change-of-subject marker without the drumbeat.
"""
import sys

sys.path.insert(0, ".")

from pipeline.segments import CONNECTIVES, assemble_chapter  # noqa: E402
import pytest

@pytest.fixture(autouse=True)
def _connectives_on(monkeypatch):
    """Connectives are OFF by default (CONNECTIVE_EVERY_NTH = 0): user 1 flagged
    them in three separate sessions, and each segment is already its own
    paragraph with a TTS pause plus a spoken topic header. The machinery is kept
    - lowercasing after a bridge, the stable per-chapter offset - because the
    rate is a tunable, so these tests drive it explicitly instead of depending
    on the default."""
    import pipeline.segments as _sg
    monkeypatch.setattr(_sg, "CONNECTIVE_EVERY_NTH", 3)


# Chapter sizes from the real EP366 (17 chapters, 44 stories).
EP366_SHAPE = [3, 2, 3, 4, 2, 3, 2, 2, 3, 2, 3, 2, 2, 3, 3, 3, 2]
LOWER = tuple(c.lower() for c in CONNECTIVES)


def _rate(sizes):
    total = hits = 0
    for n in sizes:
        segs = [f"Story {i} reports a concrete fact about the world." for i in range(n)]
        for para in assemble_chapter(segs).split("\n\n"):
            p = para.strip().lower()
            if not p:
                continue
            total += 1
            if p.startswith(LOWER):
                hits += 1
    return hits, total


def test_connective_rate_on_a_real_episode_shape():
    hits, total = _rate(EP366_SHAPE)
    assert total == 44, total
    rate = hits / total
    assert rate <= 0.25, f"{hits}/{total} = {rate:.0%}; EP366 was 39% and drew a complaint"


def test_a_short_chapter_gets_no_connective_at_all():
    """Two stories need no verbal bridge; the paragraph break is the bridge."""
    hits, _ = _rate([2])
    assert hits == 0


def test_the_first_story_never_gets_one():
    out = assemble_chapter(["First story here.", "Second story here.", "Third story."])
    assert not out.strip().lower().startswith(LOWER)


def test_connectives_still_appear_sometimes():
    """Removing them entirely is a different change; keep the marker."""
    hits, _ = _rate([4, 4, 4])
    assert hits > 0, "no change-of-subject marker survives at all"


def test_chapters_do_not_all_open_with_the_same_word():
    """24 of 31 were 'Separately,' when every chapter restarted the cycle."""
    seen = set()
    for seed in ("Alpha story text here.", "Beta story text here.",
                 "Gamma story text here.", "Delta story text here."):
        out = assemble_chapter([seed, "Second.", "Third story is here.", "Fourth."])
        for para in out.split("\n\n"):
            p = para.strip()
            for c in CONNECTIVES:
                if p.startswith(c):
                    seen.add(c)
    assert len(seen) > 1, f"only {seen} ever used"


def test_connectives_are_off_by_default():
    """User 1 flagged connectives in three separate sessions - "In other news"
    twice and "Elsewhere" once in EP368 alone, after the rate had already been
    cut from 39% to 21% across two earlier reductions.

    The case for keeping any was never strong: each segment is its own
    paragraph, TTS pauses between paragraphs, and every topic change is
    announced by a spoken header, so the bridge marks a transition the listener
    has already been told about.
    """
    # Read the source, not the module: the autouse fixture in this file patches
    # the constant so the machinery can still be exercised.
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "segments.py").read_text()
    m = re.search(r"^CONNECTIVE_EVERY_NTH = (\d+)", src, re.M)
    assert m and int(m.group(1)) == 0, (
        "connectives are back on; user 1 has flagged them three times")


def test_no_connective_appears_in_an_assembled_chapter_by_default(monkeypatch):
    import pipeline.segments as sg
    monkeypatch.setattr(sg, "CONNECTIVE_EVERY_NTH", 0)
    out = sg.assemble_chapter(
        ["First story here.", "Second story here.", "Third story is here.",
         "Fourth story.", "Fifth story here.", "Sixth story."])
    for c in sg.CONNECTIVES:
        assert not any(p.strip().lower().startswith(c.lower())
                       for p in out.split("\n\n")), f"{c!r} still opens a paragraph"
