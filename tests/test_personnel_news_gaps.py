"""Routine appointment stories user 2 thumbed down that the filter let through.

On 2026-09-07 four Global Cosmetics News appointment stories shipped to user 2
and all four were rated -1. Each failed for a different reason.
"""
import pytest

from pipeline.scriptwriter import _is_personnel_news

ROUTINE = [
    # "steps down" described the OUTGOING exec and exempted the whole story
    "Natura Appoints Alessandro Carlucci CEO as João Paulo Ferreira Steps Down",
    # a modifier between "as" and the role blocked the match
    "PZ Cussons Appoints Hush CEO Sarah Miles as Non-Executive Director",
    # "ambassador" was on the GOVERNMENT exemption list
    "Lush Appoints Amity Murray as First Skincare Ambassador",
    # the role follows the name directly, with no "as"
    "L’Oréal Appoints Manashi Guha Country Manager for Malaysia",
    "KB Home names Casey Dare president of Tampa division",
    "Veterans United promotes Jeremyah Grigery to CMO",
]

REAL_NEWS = [
    "CEO fired after accounting scandal",
    "Boeing CEO resigns after 737 crisis",
    "Trump names new ambassador to France",
    "US ambassador to UN resigns",
    "FDA names new commissioner",
    "Trump taps loyalists to reshape the agency",
    "Meta hires 400 engineers",
    "Court names plaintiffs in landmark suit",
    # the story is the 12%, not the hire
    "Gap shares jump 12% after company names new Old Navy CEO to revive brand",
]


@pytest.mark.parametrize("title", ROUTINE)
def test_routine_appointments_are_caught(title):
    assert _is_personnel_news(title), title


@pytest.mark.parametrize("title", REAL_NEWS)
def test_real_news_is_never_caught(title):
    assert not _is_personnel_news(title), title
