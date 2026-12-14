"""A WATCH LIVE page has no article behind it.

All three that shipped between 2026-08-25 and 09-11 became ~44 words of nothing:
the Flight 93 memorial observance, the Republican convention, a trial. The page
is a video stream of something still happening, so there is no article to narrate.
"""
from pipeline.scriptwriter import _is_service_format


def test_watch_live_pages_are_service_format():
    for t in ("WATCH LIVE: Flight 93 memorial holds observance ceremony",
              "WATCH LIVE: 2026 Republican Midterm Convention | Night 1",
              "Watch Live - Senate votes on the funding bill"):
        assert _is_service_format(t), t


def test_a_bare_watch_prefix_is_left_alone():
    """Deliberately narrow. Measured over 2705 narrated stories the prefix
    family matches 5, and two are real reporting that merely leads with video -
    "Watch: Moment 64-year-old Nepali woman is found alive" and "Watch:
    Archeologists discover ancient tomb in Peru". Taking those would be the same
    false-positive shape that got the sports filter rejected."""
    for t in ("Watch: Moment 64-year-old Nepali woman is found alive in mudslide",
              "Watch: Archeologists discover ancient tomb in Peru"):
        assert not _is_service_format(t), t


def test_link_digests_are_service_format():
    """A roundup is 8 unrelated items under one headline - there is no single
    story to narrate. "Liliputing News Roundup (Amazon, Single-board PCs,
    Framework)" shipped at 0.40 as 69 words covering none of them."""
    for t in ("Liliputing News Roundup (Amazon, Single-board PCs, Framework)",
              "Liliputing News Roundup: 09/10/2026",
              "Lilbits: GrapheneOS coming to Moto phones in 2027"):
        assert _is_service_format(t), t


def test_a_real_story_mentioning_a_roundup_survives():
    for t in ("Police roundup of protesters draws condemnation",
              "Cattle roundup season begins in Montana"):
        assert not _is_service_format(t), t
