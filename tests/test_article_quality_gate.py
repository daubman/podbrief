"""Storing page furniture is worse than storing nothing.

Once a body is cached it is permanent: it would be narrated as if it were the
article, it satisfies the cache so the real text is never fetched, and it earns
the cluster-pick body bonus - making the junk copy the one the listener hears.

Measured over 512 stored bodies, 4% were furniture rather than prose: 14 of 19
from npr.org, whose extraction returns the audio-player markup, and one from
upgradedpoints.com which returned 1500 chars of advertiser disclosure written in
complete sentences (so a prose-density test alone does not catch it - what gives
it away is that it OPENS the extraction).
"""
from pipeline.article_cache import looks_like_prose

# Long enough to clear the 400-char floor, which exists because a 158-char
# "article" is a blocked stub: phys.org returns one for every story.
ARTICLE = (
    "The Federal Reserve held interest rates steady on Tuesday, citing persistent "
    "inflation in services. Officials said they expect one cut before the end of "
    "the year, down from two. The decision was unanimous among voting members of "
    "the committee, which had been split at the previous meeting. Policymakers "
    "pointed to shelter costs and wage growth as the main sources of pressure, "
    "and said the labour market remained tighter than headline payrolls suggest. "
    "Futures markets moved to price a first cut in December rather than October."
)

NPR_PLAYER = (
    " ### Health  NPR's 2-year search ==== August 31, 2026 4:29 PM ET Heard on All "
    "Things Considered By Alejandra Borunda #### Listen · 4:32 Transcript Toggle "
    'more options * Download * Embed `<iframe src="https://www.npr.org/player/'
    'embed/x" width="100%" frameborder="0" scrolling="no" title="NPR embedded '
    'audio player">` * Transcript'
)

DISCLOSURE = "Advertiser Disclosure  " + (
    "Many of the credit card offers that appear on this site are from credit card "
    "companies. This compensation may impact how and where products appear. " * 6)


def test_a_real_article_passes():
    assert looks_like_prose(ARTICLE)


def test_player_markup_is_rejected():
    assert not looks_like_prose(NPR_PLAYER)


def test_a_leading_advertiser_disclosure_is_rejected():
    assert not looks_like_prose(DISCLOSURE), (
        "written in full sentences, so density alone will not catch it")


def test_an_article_is_not_condemned_by_its_own_footer():
    """A fixed opening window swallows the whole of a short article, so its
    footer would look like a leading banner."""
    assert looks_like_prose(
        ARTICLE + " All rights reserved. Terms of service. Privacy policy. "
                  "Advertiser disclosure.")


def test_empty_is_not_prose():
    assert not looks_like_prose("")
    assert not looks_like_prose(None)


def test_a_blocked_stub_is_not_an_article():
    """phys.org returns the same ~158-char stub for every story - 29 of them
    among 512 stored bodies, all at 3.8 words per line."""
    assert not looks_like_prose(
        "Sign in\nRemember me\nForget password?\nLearn more\nShare\nTwitter\n"
        "Facebook\nEmail\nphys.org\nScience X\nnewsletter\nSubscribe")


def test_a_navigation_list_is_not_prose():
    nav = "\n".join(["Home", "News", "Reviews", "Sign Up", "Login", "Subscribe",
                     "Facebook", "Twitter", "Newsletter", "About us"] * 8)
    assert not looks_like_prose(nav)


def test_the_gate_runs_before_anything_is_stored():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "article_cache.py").read_text()
    body = src[src.index("def fetch_only"):]
    body = body[:body.index("\ndef ")]
    assert "looks_like_prose(text)" in body, (
        "the gate must run in fetch_only, before _persist/store_many see the text")


def test_a_nav_preamble_is_stripped_but_the_article_is_kept():
    """A navigation/consent preamble sits IN FRONT of the article. Rejecting the
    whole body for it threw away real text: the psychologytoday, wwd and
    healthcaredive extractions all open with "Skip to main content" and then
    carry the full piece at 0.98 prose density."""
    from pipeline.article_cache import strip_furniture

    body = "Skip to main content\n\nThe Verge logo.\n\n" + ARTICLE
    assert looks_like_prose(body)
    assert "Skip to main content" not in strip_furniture(body)
    assert ARTICLE[:40] in strip_furniture(body)


def test_a_disclosure_block_is_rejected_not_stripped():
    """These mean the extractor returned the WRONG BLOCK - the article is not
    behind them, so there is nothing to keep. upgradedpoints.com returns its
    advertiser disclosure for every story: 11 stored bodies, all identical, all
    in complete sentences, so no density or words-per-line test sees them."""
    assert not looks_like_prose(DISCLOSURE)
    assert not looks_like_prose(
        "Many of the credit card offers that appear on this site are from credit "
        "card companies from which we may receive financial compensation when a "
        "customer clicks on a link, when an application is approved, or when an "
        "account is opened. This compensation may impact how and where products "
        "appear on this site, including the order in which they appear. However "
        "the information we publish has been evaluated by experts.")


def test_a_footer_disclosure_does_not_condemn_the_article():
    # The reject markers are checked in the opening half only, or an article
    # that merely ends with a disclosure line would be discarded.
    assert looks_like_prose(ARTICLE + ARTICLE + " Advertiser disclosure.")
