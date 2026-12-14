"""Filters written from listener flags. Cases are the flagged titles verbatim."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.scriptwriter import _is_personnel_news, _is_product_listing


def test_routine_corporate_hires_are_filtered():
    """Both were flagged as ads and both slipped through the old patterns:
    the first has no "as", the second has three words before it."""
    assert _is_personnel_news("Meta hires OpenAI veteran Luke Metz")
    assert _is_personnel_news("QXO names Honeywell executive Ken West as president and COO")
    assert _is_personnel_news("Acme appoints Bob Smith as chief executive")
    assert _is_personnel_news("Nvidia names Jane Roe as chief financial officer")


def test_political_appointments_are_news_not_personnel():
    """A government appointment is a story the listener subscribed for."""
    for title in ("Trump taps Heidi Overton to lead the FDA",
                  "Trump taps loyalists to reshape the agency",
                  "Senate confirms new Treasury chief"):
        assert not _is_personnel_news(title), title


def test_significant_departures_stay_in():
    assert not _is_personnel_news("CEO fired after accounting scandal")
    assert not _is_personnel_news("Chief executive resigned amid controversy")


def test_hiring_at_scale_is_not_a_personnel_notice():
    assert not _is_personnel_news("Meta hires 400 engineers for its AI division")
    assert not _is_personnel_news("Court names plaintiffs in Meta suit")


def test_retail_listings_are_filtered():
    """Flagged as an ad: a storefront title, not a story."""
    assert _is_product_listing(
        "Gaia Herbs Male Libido, 60 Vegan Capsules, 60 Servings | Herbal Supplement")
    assert _is_product_listing("Vitamin D3 5000 IU, 120 Count, 2 Pack")


def test_ordinary_headlines_with_numbers_are_kept():
    for title in ("Study of 60 servings of vegetables finds benefit",
                  "Apple unveils the M5 chip",
                  "FDA approves 3 new treatments this year"):
        assert not _is_product_listing(title), title


def test_newsletter_section_markers_are_roundups():
    """The Guardian appends "| First Thing" to morning-briefing items; one
    shipped as a us_news story that was actually about Nepal."""
    from pipeline.scriptwriter import _is_news_wrap
    assert _is_news_wrap("Desperate rescue attempts continue in Nepal | First Thing")
    assert _is_news_wrap("What we learned today | The Briefing")
    assert not _is_news_wrap("Nepal floods kill hundreds, rescuers say")


def test_promo_deals_are_filtered_outside_deal_topics():
    """One episode carried "Womanizer Peach Toy is the juiciest Labor Day deal"
    under sex_sexuality, narrated down to the promo code."""
    from pipeline.scriptwriter import _is_promo_deal
    assert _is_promo_deal("Womanizer Peach Toy is the juiciest Labor Day deal", "sex_sexuality")
    assert _is_promo_deal("Save 40% off this air purifier today", "longevity_health")
    assert _is_promo_deal("Garmin deal knocks $150 off this smartwatch", "wearables")


def test_deal_topics_keep_their_deals():
    """travel_points and personal_finance_fire exist partly for offers."""
    from pipeline.scriptwriter import _is_promo_deal
    assert not _is_promo_deal("Garmin Instinct 3 deal knocks $150 off the price", "travel_points")
    assert not _is_promo_deal("Best Western: $20 bonus when buying gift cards", "travel_points")
    assert not _is_promo_deal("Amex Platinum 40% off statement credit", "personal_finance_fire")


def test_the_word_deal_alone_is_not_a_promotion():
    from pipeline.scriptwriter import _is_promo_deal
    assert not _is_promo_deal("Trump signs deal with Venezuela on oil", "world_news")
    assert not _is_promo_deal("Aon nears $17 billion deal for USI", "finance")


def test_listicles_and_service_pieces_are_filtered():
    """These leaked into thin niche topics where nothing competed with them."""
    from pipeline.scriptwriter import _is_listicle_or_service as f
    assert f("6 Beaches With Refreshingly Cool Water")
    assert f("The Gear That Backpacker's Editors Loved in August 2026")
    assert f("The Fall Pedicure Colors of 2026 Will Have You Feeling Extra Cozy")
    assert f("12 Hikes You Should Try This Fall")


def test_numbered_news_headlines_are_not_listicles():
    """Casualty and incident headlines carry numbers too."""
    from pipeline.scriptwriter import _is_listicle_or_service as f
    for title in ("5 Marines die in helicopter crash",
                  "3 Israelis killed in West Bank attack",
                  "7 Ukrainians rescued from collapsed building",
                  "4 Firefighters injured battling wildfire",
                  "19 Chrome and Edge Extensions Found With Wallet-Stealing Code"):
        assert not f(title), title


def test_buying_guides_without_a_number_are_filtered():
    """"The Best Face Sunscreens and SPF Moisturizers" carries no number, so
    the numbered-list pattern never sees it."""
    from pipeline.scriptwriter import _is_listicle_or_service as f
    assert f("The Best Face Sunscreens and SPF Moisturizers")
    assert f("Best Running Shoes for Beginners")
    assert f("The Best Budget Laptops of 2026")


def test_news_headlines_that_start_the_same_way_are_kept():
    """A buying guide is a noun phrase; these have verbs, including the bare
    forms a plural subject takes."""
    from pipeline.scriptwriter import _is_listicle_or_service as f
    for title in ("Best Picture nominees announced",
                  "Top Democrats push back on the plan",
                  "Top scientists warn of climate tipping point",
                  "Top officials urge calm after the ruling",
                  "Best Buy reports quarterly earnings"):
        assert not f(title), title
