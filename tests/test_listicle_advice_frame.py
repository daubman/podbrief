"""A leading count is not a listicle signal on its own.

User 1 flagged "7 simple but useful homelab upgrades you've never thought of"
with "'7' but story covers just 2?" - the writer announced seven and delivered
two. Filtering the piece is more reliable than asking the writer to enumerate
seven things, which is what NEVER TEASE already asks for and does not get.

Measured over 13293 real stories: a bare "^\\d+ ... plural noun" pattern also
catches casualty figures, so the advice frame is required.
"""
import pytest

from pipeline.scriptwriter import _is_listicle_or_service

LISTICLES = [
    "7 simple but useful homelab upgrades you've never thought of",
    "5 great Linux apps I run on my NAS",
    "12 hidden macOS features worth knowing",
    "9 Sneaky Culprits Behind Your Bad Run-And How to Avoid Them",
    "5 homelab upgrades you can 3D print to save some money",
    "11 ways to use points and miles for an incredible trip",
    "4 Credit Card Hotel Benefits I Use To Book Cheap Stays",
]

REAL_NEWS_WITH_NUMBERS = [
    # every one of these was caught by a count-only pattern
    "14 Newborns Die in Hospital Fire in Pakistan's Capital",
    "2 people die of measles in Pennsylvania as vaccination rates drop",
    "9 Days After Flood, 2 Men Are Pulled Alive From Mud-Filled Tunnel",
    "19 Chrome and Edge Extensions Found With Wallet-Stealing Code",
    "24 npm Packages Abuse unpkg Mirrors to Host Fake Cloudflare CAPTCHAs",
    "18 deaths from battery fires show hidden danger of UK's e-bike boom",
    "42 Years Later, Jury Finds Texas Man Guilty in Killing of Teen",
    "32 new Hyatt hotels open across Europe this quarter",
]


@pytest.mark.parametrize("title", LISTICLES)
def test_numbered_advice_pieces_are_filtered(title):
    assert _is_listicle_or_service(title), title


@pytest.mark.parametrize("title", REAL_NEWS_WITH_NUMBERS)
def test_a_number_alone_never_filters_real_news(title):
    assert not _is_listicle_or_service(title), title
