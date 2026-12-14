"""Opinion columns and how-to guides should not be narrated as news.

All the positives below are real titles from user 2's 2026-08-29 episode, where
they were read aloud as straight reporting.
"""
import pytest
from pipeline.scriptwriter import _is_opinion_or_service


@pytest.mark.parametrize("title", [
    "A surrogate broke her contract to save a baby. Was she wrong? | Opinion - USA Today",
    "EWTN News explains: Why does the Catholic Church oppose surrogacy? - EWTN News",
    "The Grand Canyon's Mooney Falls Are Taller Than Niagara. Here's How to Hike Them.",
    "Does water drain in different directions in the Northern and Southern hemispheres?",
    "Opinion: The case against prediction markets",
    "How to protect your knees while climbing",
])
def test_filters_non_news(title):
    assert _is_opinion_or_service(title)


@pytest.mark.parametrize("title", [
    "9th Circuit sides with states in Kalshi gambling fight",
    "James Roche, Embattled Air Force Secretary, Dies at 86",
    "At least 27 dead and hundreds evacuated after strikes near Kyiv",
    "Walmart to Pay $50 Million to Settle Opioid Lawsuit, US Says",
    "Statins can safely cut risk of heart attacks in healthy people aged over 70",
    # "Why" inside a headline is fine; only a trailing question mark counts.
    "Scientists discover why damaged nerves struggle to heal",
    "Nvidia's revenue forecast is so huge that Wall Street wonders if SpaceX is the reason",
])
def test_keeps_real_news(title):
    assert not _is_opinion_or_service(title)


from pipeline.scriptwriter import _is_news_wrap


@pytest.mark.parametrize("title", [
    "Delta One Changes, Dolly Parton Airport, Unique Routes to Mexico, and More Airline News",
    "Olivia Rodrigo, Prince: Songs to Know This Week",
    "Weekly Coffee News: US AeroPress Champion + Coffee 101 with the Howells",
])
def test_detects_trailing_roundup_markers(title):
    assert _is_news_wrap(title)


@pytest.mark.parametrize("title", [
    "Delta Air Lines adds two European routes from Seattle",
    "Southwest launches Rapid Rewards points sale",
    "Olivia Rodrigo announces a world tour",
])
def test_single_story_titles_are_not_roundups(title):
    assert not _is_news_wrap(title)


@pytest.mark.parametrize("title", [
    # Real reporting that happens to be phrased as a question.
    "Why is one WNBA team calling in national security experts?",
    "Can 'super coral' and cooling the sea, save reefs from climate change?",
    "Will the Fed raise rates in September?",
    "Who is Norway's new King Haakon VIII?",
])
def test_question_headlines_that_are_news_are_kept(title):
    assert not _is_opinion_or_service(title)


@pytest.mark.parametrize("title", [
    "Does water drain in different directions in the Northern and Southern hemispheres?",
    "How many cosmic particles are passing through your body at any moment?",
    "Why do cats purr?",
    "What is a stablecoin?",
])
def test_timeless_explainer_questions_are_filtered(title):
    assert _is_opinion_or_service(title)


@pytest.mark.parametrize("title", [
    "Jerry Seinfeld's Evergreen Career Advice",
    "Money advice for new graduates",
    "Our best career advice",
    "Lessons from a decade of investing",
    "What I Learned Running 100 Miles",
])
def test_advice_columns_are_filtered(title):
    """A FIRE blog's "Jerry Seinfeld's Evergreen Career Advice" aired as news;
    its own summary was "Some advice for young people on how to handle AI"."""
    assert _is_opinion_or_service(title)


@pytest.mark.parametrize("title", [
    # A bare \badvice\b match would wrongly catch all of these.
    "Fed advice panel names new chair",
    "Advice Group PLC acquires rival",
    "Treasury advice on tariffs published",
    "Nvidia reports record revenue",
])
def test_news_containing_the_word_advice_is_kept(title):
    assert not _is_opinion_or_service(title)
