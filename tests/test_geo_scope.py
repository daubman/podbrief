"""Tests for pipeline.geo_scope - town-ring local relevance and
geo-restricted deal detection, driven by the 2026-09-28 listener flags."""
import os
import sys

sys.path.insert(0, ".")

# geo_scope reads its ring from the environment at import time. The test ring
# is a Massachusetts example - the measured lessons (town business in a far
# town is not local; a fatal crash in the same town is) hold for any ring.
os.environ["PODBRIEF_NEAR_TOWNS"] = (
    "andover,north andover,boxford,georgetown,groveland,haverhill,"
    "methuen,newburyport")
os.environ["PODBRIEF_DEAL_REGIONS"] = "ma,massachusetts,nh,vt,me,ct,ri,new england,northeast"

from pipeline.geo_scope import drop_reason, geo_deal_excluded, local_scope


# --- local_scope -----------------------------------------------------------

def test_adjacent_towns_are_near():
    for town in ("Andover", "North Andover", "Haverhill", "Methuen",
                 "Newburyport", "Boxford", "Georgetown", "Groveland"):
        assert local_scope(f"{town} select board approves new budget",
                           "", "local_news") == "near", town


def test_far_town_municipal_is_far_local():
    """The exact stories flagged 'Not actually local' on 2026-09-28."""
    assert local_scope("Three businesses vie for two new package store "
                       "licenses - Arlington", "", "local_news") == "far_local"
    assert local_scope("After 12 Crashes in Three Years, Newton To Install "
                       "Stop Sign", "", "local_news") == "far_local"
    assert local_scope("Dracut not using Flock cameras, despite benefits",
                       "", "local_news") == "far_local"
    assert local_scope("Free Cambridge MA preschool available. When you can "
                       "sign up", "", "local_news") == "far_local"


def test_far_town_major_stays():
    """The Lynnfield fatal crash is the one the listener asked to be
    counted as local - far town, but a death is regional news, not town
    business."""
    assert local_scope("19-year-old killed in I-95 overpass crash in "
                       "Lynnfield", "", "local_news") == "far_major"
    assert local_scope("Police investigating deadly single-vehicle crash in "
                       "Lynnfield", "", "local_news") == "far_major"
    assert local_scope("26-year-old man charged with killing his father in "
                       "Lawrence", "", "local_news") == "far_major"
    assert local_scope("Man accused of setting Nashua home on fire will "
                       "remain in jail", "", "local_news") == "far_major"
    assert local_scope("Malden man faces judge after allegedly holding "
                       "woman captive for weeks", "", "local_news") == "far_major"
    assert local_scope("Lawrence mayor indicted on wiretapping charges",
                       "", "local_news") == "far_major"


def test_private_wage_lawsuit_in_far_town_is_far_local():
    """Flagged not_local+irrelevant 2026-09-29: 'Harvard' matches a far-town
    anchor and 'sues' used to keep it as far_major."""
    assert local_scope(
        "Harvard Resident Tutor Sues University Over Unpaid Wages, Sick "
        "Leave", "", "local_news") == "far_local"


def test_government_lawsuit_in_far_town_stays_major():
    """The same 'sues' keyword keeps Boston-vs-Trump suits - the listener
    plays every one of them. A government party makes it civic news."""
    assert local_scope(
        "Boston sues Trump administration over infrastructure grant "
        "withdrawal", "", "local_news") == "far_major"
    assert local_scope(
        "Boston is suing Trump administration over cut funding for Roxbury",
        "", "local_news") == "far_major"


def test_strike_authorization_vote_is_far_local():
    """Flagged irrelevant 2026-09-29: a vote to authorize is pre-event town
    business. The strike itself would stay major."""
    assert local_scope(
        "Brigham hospital nurses vote to authorize indefinite strike",
        "Union members at the Boston hospital voted Tuesday.",
        "local_news") == "far_local"
    assert local_scope(
        "Nurses strike shuts down Boston hospital outpatient clinics",
        "", "local_news") == "far_major"


def test_no_town_is_regional():
    """State-level stories carry no specific town and stay untouched."""
    assert local_scope("Massachusetts legislature debates new housing bill",
                       "The Massachusetts House voted Tuesday on a sweeping "
                       "bond bill backed by Governor Healey.",
                       "local_news") == "regional"


def test_summary_anchored_town():
    """The Fenway 311 complaint's title names a street, not a town - the
    summary's lead anchors it."""
    assert local_scope(
        "311 complaint of the day: Beware the parking-lot scam on "
        "Peterborough Street",
        "Residents in the Fenway area are being warned about a parking "
        "lot scam near the McKinley School on Peterborough Street.",
        "local_news") == "far_local"


def test_state_level_story_with_boston_mention_stays_regional():
    assert local_scope(
        "Housing bond bill advances",
        "Massachusetts lawmakers in Boston voted on the measure Tuesday.",
        "local_news") == "regional"


# --- geo_deal_excluded -----------------------------------------------------

def test_state_list_without_new_england_excluded():
    """All three were flagged 'Very local'/'Hyper local' on 2026-09-28."""
    assert geo_deal_excluded("[PA & MD only] ACNB $200-$600 Checking Bonus")
    assert geo_deal_excluded("[Northern KY] University of Kentucky Federal "
                             "Credit Union $200 Checking Bonus")
    assert geo_deal_excluded("[UT, CO, NM, ID, WY, TX] AmaZing Business "
                             "Credit Card Up To $1,000")
    assert geo_deal_excluded("[AZ, FL] Regional Bank $500 Bonus")


def test_new_england_and_nationwide_kept():
    assert not geo_deal_excluded("[MA] Local Credit Union $200 Bonus")
    assert not geo_deal_excluded("[CT, MA] Regional Bank Bonus")
    assert not geo_deal_excluded("[Nationwide] Chase $300 Bonus")


def test_non_geo_brackets_kept():
    assert not geo_deal_excluded("[Targeted] Amex Offer: Save on Frontier")
    assert not geo_deal_excluded("Save On Frontier Flights With Amex Offers")
    assert not geo_deal_excluded("Northern Star shares pop on takeover "
                                 "rejection")


# --- drop_reason integration ----------------------------------------------

def test_drop_reason_only_applies_far_local_inside_local_news():
    """A Cambridge municipal story is droppable from local_news; the same
    title in another topic (e.g. an MIT story in technology) is not the
    filter's business."""
    assert drop_reason("Cambridge preschool lottery opens", "",
                       "local_news") == "far_local"
    assert drop_reason("Cambridge startup raises $50M", "",
                       "technology") is None


def test_drop_reason_geo_deal_is_topic_agnostic():
    assert drop_reason("[TX only] Bank bonus", "",
                       "personal_finance_fire") == "geo_restricted"


def test_foreign_wire_story_on_local_feed_dropped():
    """Measured 2026-11-12: '22 killed in Kenya bus crash' was narrated in
    local_news with scope 'regional' - no US place matcher knew Kenya.
    The NE-marker veto still protects stories ABOUT here set there."""
    assert drop_reason("22 killed in Kenya bus crash near the site of a "
                       "previous fatal accident", "",
                       "local_news") == "not_local"
    assert drop_reason("Ukraine strike kills 12 in Kharkiv", "",
                       "local_news") == "not_local"
    # ... but the same title in world_news is not the funnel's business
    assert drop_reason("Ukraine strike kills 12 in Kharkiv", "",
                       "world_news") is None


def test_nyc_borough_wire_story_dropped():
    """Measured 2026-11-12: a Brooklyn building fire narrated in local_news
    - borough names are not 'new york' and fell through 'regional'."""
    assert drop_reason("Six dead and others injured in fire at Brooklyn "
                       "building", "", "local_news") == "not_local"
    assert drop_reason("Manhattan DA indicts gallery owner", "",
                       "local_news") == "not_local"
