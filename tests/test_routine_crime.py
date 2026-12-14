"""content_class: routine_crime - police-blotter stories anchored outside
New England.

The class exists because the taxonomy has no crime topic (crime maps to
us_news/local_news) and a thumbs-down on one blotter story taught nothing:
it moved the topic, the source and the entities, none of which the listener
means. Far-away routine crime is high-volume and interchangeable - the
Kentucky trooper story that prompted this reached the feed because
geo_scope._MAJOR treats death and violence as reason enough to keep a
far-town story. Non-local stories get the tag; local crime and
national-scale events stay untouched so the preference applies to the
class the listener actually named.
"""
import sys
from types import SimpleNamespace

sys.path.insert(0, ".")

from pipeline.geo_scope import routine_crime_tag  # noqa: E402
from pipeline.scorer import _compute_preference_boost  # noqa: E402


def test_far_blotter_story_is_tagged():
    assert routine_crime_tag(
        "Suspect charged with murder in fatal shooting of Kentucky "
        "state trooper along highway")


def test_local_crime_is_not_tagged():
    assert not routine_crime_tag(
        "Man shot dead outside Dorchester convenience store")
    assert not routine_crime_tag(
        "Boston police arrest suspect in South End stabbing")


def test_crime_with_no_place_is_not_tagged():
    # No non-NE anchor means we cannot call it 'far away' - leave it alone
    # rather than guess.
    assert not routine_crime_tag("Police charge suspect in highway shooting")


def test_non_crime_far_story_is_not_tagged():
    assert not routine_crime_tag(
        "California governor signs balcony solar bill")


def test_national_scale_events_are_not_tagged():
    assert not routine_crime_tag(
        "Texas school shooting leaves 4 people killed")
    assert not routine_crime_tag(
        "Serial killer sentenced in Florida")


def test_civic_framing_is_not_tagged():
    # Stories ABOUT policy that mention a crime - the first-pass summary
    # match tagged all of these on their background facts.
    assert not routine_crime_tag(
        "Tennessee governor suspends all executions after Christa Pike's "
        "lethal injections fail",
        "Independent inquiry ordered after halted execution of Pike, who "
        "was convicted of murder")
    assert not routine_crime_tag(
        "Renee Good's Family Sues ICE Agent and Top Officials Over "
        "Minnesota Killing")
    assert not routine_crime_tag(
        "Cornell rape allegations renew push to change New York sexual "
        "assault law")


def test_new_england_marker_vetoes_the_tag():
    assert not routine_crime_tag(
        "Kentucky fugitive arrested after manhunt ends in Boston")


def _story(title, summary=""):
    return SimpleNamespace(title=title, summary=summary, topic="us_news",
                           source=None, entities=None)


def test_dislike_demotes_tagged_stories_only():
    pref_map = {("content_class", "routine_crime"): -0.078}
    crime = _story("Suspect charged with murder in fatal shooting of "
                   "Kentucky state trooper")
    plain = _story("Senate passes farm bill")
    crime_boost = _compute_preference_boost(crime, pref_map, set(), {})
    plain_boost = _compute_preference_boost(plain, pref_map, set(), {})
    assert crime_boost < -0.2
    assert plain_boost == 0


def test_no_preference_means_no_demotion():
    crime = _story("Suspect charged with murder in fatal shooting of "
                   "Kentucky state trooper")
    assert _compute_preference_boost(crime, {}, set(), {}) == 0


def test_human_interest_frame_is_not_tagged():
    assert not routine_crime_tag(
        "South Georgia mother turns to IVF after losing two children in "
        "fatal crash")


def test_dateline_abbreviations_are_tagged():
    # Real production titles that went untagged before _PLACE_ABBREV
    # existed: wire style writes "Vienna, Ga." and "L.A.", never the full
    # place name the matcher needs.
    assert routine_crime_tag(
        "Shooting in Vienna, Ga., Leaves 2 Dead and Dozens Wounded")
    assert routine_crime_tag(
        "Bus Driver in L.A. Is Fatally Shot by Passenger After Possible "
        "Wrong Turn")


def test_ambiguous_abbreviations_stay_unexpanded():
    # "mo." is months more often than Missouri; "me." is just a word.
    # These must not tag - expanding them would false-positive constantly.
    assert not routine_crime_tag(
        "Woman killed in crash at 9 mo. pregnant")
    # No place anchor at all - leave alone rather than guess.
    assert not routine_crime_tag("Police charge suspect in highway shooting")


def test_summary_place_anchors_a_vague_title():
    # "in US" in the title, real dateline in the summary lead - the
    # Baltimore parking-space shooting user 1 thumbed down on 10-05.
    assert routine_crime_tag(
        "Girl, 12, fatally shot in US during 'dispute over parking "
        "space'",
        "Police in Baltimore have said the young girl was not a target "
        "of the shooting but was caught in the crossfire.")
    # A vague title with no place anywhere still does not tag.
    assert not routine_crime_tag(
        "Girl, 12, fatally shot during 'dispute over parking space'",
        "Police said the young girl was not a target of the shooting.")


def test_abbreviated_place_still_drops_from_local_news():
    # The same expansion feeds local_scope: an L.A. wire story sitting in
    # local_news should now read not_local instead of regional.
    from pipeline.geo_scope import local_scope
    assert local_scope(
        "Bus Driver in L.A. Is Fatally Shot by Passenger After Possible "
        "Wrong Turn") == "not_local"
