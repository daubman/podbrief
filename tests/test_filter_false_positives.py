"""Content filters must not eat real news.

Measured over 3000 recent stories, `_is_podcast_episode` caught 23 titles and
roughly 15 of them were ordinary news it dropped silently every day. The cause
was substring matching over title AND summary with entries like `'ep.'` - which
matches "Rep." in every political headline - plus `'key takeaway'` and
`'on demand'`, which are just news language. RSS boilerplate saying "Listen now"
under a real article did the rest.

These filters are the cheapest thing in the pipeline to get wrong, because a
false positive is invisible: the story simply never appears, and nothing logs
that a real story was discarded.
"""
import sys

import pytest

sys.path.insert(0, ".")

from pipeline.scriptwriter import (  # noqa: E402
    _is_listicle_or_service,
    _is_podcast_episode,
    _is_product_review,
)

# Real headlines the filters were dropping.
REAL_NEWS = [
    "Kalshi bans ex-Congressman George Santos for life after concluding he likely was insider trading",
    "Kalshi permanently bans former GOP Rep. George Santos over illegal trading",
    "House Republicans launch investigation into DEA tactic that allowed fentanyl to hit streets",
    "Berlin says it won't pay ransom after hackers steal government data",
    "Alleged Charlie Kirk killer faces ruling on standing trial and death penalty",
    "SCO slams attacks, sanctions on Iran: Key takeaways from Bishkek summit",
    "Caffeine May Change How the Brain Sleeps, Not Just How Long",
    "Inside the socialists' civil war over AOC and 2028",
    "New York governor to 3D-printed gun leader: 'tell Cody I will get ahead of him'",
    "Hugging Face hack could indicate cultural issues at OpenAI",
    "Johnson's unavoidable, uncomfortable September problem",
    "Enormous 12TB Steam leak includes abandoned Half-Life 2: Episode 3 assets",
]

# Genuine podcast/newsletter listings that must still be caught.
REAL_PODCASTS = [
    "The Upgraded Points Podcast: Boston, Barcelona, and Rome [Episode 73]",
    "Hidden Gem Awards | Frequent Miler on the Air Ep373 | 8-28-26",
    "Fight Aging! Newsletter, August 31st 2026",
    "CNBC's The China Connection newsletter: McKinsey's contrarian economic view",
    "Ask Me Anything with Peter Attia",
]


@pytest.mark.parametrize("title", REAL_NEWS)
def test_podcast_filter_does_not_eat_real_news(title):
    assert not _is_podcast_episode(title, ""), title


@pytest.mark.parametrize("title", REAL_PODCASTS)
def test_podcast_filter_still_catches_podcasts(title):
    assert _is_podcast_episode(title, ""), title


def test_podcast_filter_ignores_the_summary():
    """RSS boilerplate says "Listen now" underneath perfectly real articles."""
    assert not _is_podcast_episode(
        "Senate confirms Trump ally as director of national intelligence",
        "Listen now. In this episode we discuss the vote. Show notes below.")


def test_a_numbered_security_headline_is_not_a_listicle():
    """"Malicious" ends in s, which is what made this look like "6 Beaches"."""
    assert not _is_listicle_or_service(
        "13 Malicious Packagist Packages Target Unpatched iPhones to Steal Crypto Wallet Seeds")


def test_top_officials_meeting_is_not_a_listicle():
    assert not _is_listicle_or_service(
        "Top officials from Turkiye, Saudi Arabia, Pakistan to meet in Istanbul")


def test_buying_guides_are_still_listicles():
    for t in ("6 Beaches With Refreshingly Cool Water",
              "The Best Face Sunscreens and SPF Moisturizers",
              "The Gear That Backpacker's Editors Loved in August 2026"):
        assert _is_listicle_or_service(t), t


def test_rhetorical_billions_are_not_a_product_review():
    assert not _is_product_review("Shein Had 4.4 Billion Reasons to Speed Its IPO Along")


def test_card_listicles_are_still_product_reviews():
    for t in ("4 reasons to hold both the American Express Gold and Platinum",
              "Is The Citi Strata Elite Card Worth The $595 Fee? 10 Reasons To Apply"):
        assert _is_product_review(t), t
