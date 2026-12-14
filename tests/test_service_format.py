"""Service formats that were reaching the freshness stage instead of stage 1.

Measured over 6660 real stories: these catch 15 that _junk_reason passed, all
at base_score <= 0.40, with no real news among them.
"""
import pytest

from pipeline.scriptwriter import _is_service_format

REAL_MISSES = [
    "QUIZ: Ugh, I'll do it later. How much do you know about procrastination?",
    "Weekly quiz: What has been named TikTok's song of the summer in the UK?",
    "The Runner's World Guide to Nutrition and Fueling: Vitamins, Nutrients",
    "The Short Climber's Guide to Success and Staying Injury-Free",
    "A Guide to Owning Bonds When They Are Selling Off",
    "A Beginner's Deep Dive Guide to Entra Passkeys",
    "Your Guide to the Perfumes That Last All Day and Night",
    "A guide to emotional intelligence in the lab",
    "I Documented Every Problem in My Half Marathon Training. Here's How I Solved",
    "The Sunday Best (09/06/2026)",
    "The Most Popular Recipes From The Weeknight 100",
]

REAL_NEWS = [
    # The reason "guide to" needs a leading article: a genuine news headline
    # can contain the phrase mid-sentence.
    "Officials release guide to evacuation zones as wildfire spreads",
    "FDA publishes guide to compounded GLP-1 safety after 3 deaths",
    "Trump's Super PAC Will Spend $10 Million on Texas Senate Race",
    "US envoys set for Ukraine talks after meeting Putin in Russia",
    "AI can now control fusion plasma faster than humans can react",
    "Nearly 9,000 killed in Israeli attacks on Lebanon since ceasefire",
    "Attackers Breached JetBrains Cadence via Unpatched TeamCity Server",
    "Robin Morgan, Voice of Radical Feminism, Dies at 84",
]


@pytest.mark.parametrize("title", REAL_MISSES)
def test_catches_the_service_formats_that_were_reaching_freshness(title):
    assert _is_service_format(title), title


@pytest.mark.parametrize("title", REAL_NEWS)
def test_never_catches_real_news(title):
    assert not _is_service_format(title), title
