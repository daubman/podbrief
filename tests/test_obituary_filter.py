"""Obituaries and civic filler must not be read aloud.

Modeled on real titles from a town local-news feed: three of fourteen results were
obituaries. A newsworthy death is different and must still pass.
"""
import pytest
from pipeline.scriptwriter import _is_obituary_or_notice


@pytest.mark.parametrize("title", [
    "Jane M. Smith Obituary - Andover, MA (1931-2024) - Boston Herald",
    'Mr. Robert J. "Bob" Jones Obituary (2026) - Andover, MA - Riverside Funeral Home',
    "Kevin J. Murphy Obituary (2026) - Andover, MA - Memorial Funeral Home - Legacy",
    "State official: Andover Farmers Market is 'so vibrant'",
    "Cider Mill Land clean-up day announced",
    # Announcement-class filler narrated 2026-09-22 and flagged irrelevant.
    "Town of Acton Marks Recovery Month With Community Film Screening - John Guilfoil Public Relations",
    "City Council thrilled about Oct. 4 Farmer's Market in Woburn Center",
    "Details Released On Vaccine Clinics In Reading - Patch",
    "Women's shelter has a new home in Methuen - Eagle-Tribune",
    "Popular Massachusetts burger, ice cream shop closing for good after 22 years - Boston 25 News",
    "Beloved burger, ice cream spot in Boston suburb to close after 22 years",
    "Gordon Sets Bedford Office Hours for September - The Bedford Citizen",
    "PHOTO SLIDESHOW: Methuen Fire Dept. 9/11 Remembrance - Eagle-Tribune",
    "Lowell cuts ribbon on renovated Father Maguire Park - Lowell Sun",
    "Witchcraft history tours return in Oct. - Eagle-Tribune",
    "Tewksbury Community Market To Feature Food Trucks, Seafood, Coffee - Patch",
    "'Ultimate Privacy Meets Modern Living': Home For Sale In Burlington - Patch",
    "2 Mass Lottery Players Score Big Prizes - Patch",
    "An award-winning homebrewer is opening a brewery in Davis Square",
    "Longtime Cambridge breakfast spot to open new South Boston location - MassLive",
])
def test_filters_obituaries_and_civic_filler(title):
    assert _is_obituary_or_notice(title)


@pytest.mark.parametrize("title", [
    # A newsworthy death is news.
    "Harald V, Norway's King as Tradition and Modernity Collided, Dies at 89",
    "Yayoi Kusama, Japanese artist who became a global superstar, dies aged 97",
    "James Roche, Embattled Air Force Secretary, Dies at 86",
    "Andover-based EMD Serono lays off 20 employees",
    "Water main break shuts part of Boston Road in Andover for more than a day",
    # Substantive local stories narrated 2026-09-22 - none are announcements.
    "Third suspect charged in death of Cambridge DPW worker - WHDH",
    "Man arrested for murder in deadly Lawrence shooting - NBC Boston",
    "SmartLabs exiting Boston Landing HQ amid mounting troubles - NBC Boston",
    "Malden street closed after concrete falls from bridge onto roadway - WCVB",
    "MBTA schedules nine-day Green Line service suspension - WCVB",
    "Mosquitoes Test Positive For West Nile Virus In Lexington - Patch",
    "Nearly 500 Without Power In Malden Due To Electricity Outage - Patch",
    "Somerville moves forward with new 925-student school building to replace Winter Hill",
    "A Concord man believes he's a victim of government tyranny. Town Hall says he's the tyrant.",
    "Newton woman who owns miniature horse fighting to keep animal as neighbors complain to city - WHDH",
    "Mini-horse smell complaint sparks permit fight in Mass. city - WCVB",
])
def test_keeps_newsworthy_deaths_and_local_events(title):
    assert not _is_obituary_or_notice(title)
