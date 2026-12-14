"""A nav preamble with no recognisable marker still has to go.

ServeTheHome opens with ~2000 characters of "Facebook Linkedin RSS TikTok X
Youtube * Forums * AI * Server + Server Systems ..." and then carries a full
article. strip_furniture missed it entirely - its window is capped at 600
characters and none of its markers appear - so the QNAP switch story had ~7000
characters of real source behind that menu and narrated 45 words.
"""
from pipeline.article_cache import clean_body, strip_nav_block

NAV = "\n".join([
    "Facebook", "Linkedin", "RSS", "TikTok", "X", "Youtube", "* Forums",
    "* AI", "* Server", "+ Server Systems", "+ Server CPUs", "+ Accelerators",
    "+ Server Motherboards", "+ Server Chassis", "* 5G Edge", "* Storage",
    "* Networking", "* Workstation", "+ Workstation Processors", "* Software",
    "+ Operating Systems", "+ Virtualization", "* Guides", "+ Buyer's Guides",
]) + "\n"
ARTICLE = ("At Computex 2026 QNAP showed two new managed switches in the "
           "QSW-M2130 series, each carrying twenty-four 2.5GbE ports and six "
           "10GbE uplinks with both SFP+ cages and RJ45 jacks fitted.\n") * 12


def test_the_nav_preamble_is_removed_and_the_article_kept():
    out = strip_nav_block(NAV + ARTICLE)
    assert "Facebook" not in out
    assert "QSW-M2130" in out
    assert len(out) >= len(ARTICLE) - 5


def test_a_body_that_is_all_prose_is_untouched():
    assert strip_nav_block(ARTICLE) == ARTICLE


def test_never_cuts_more_than_half_the_body():
    """A long menu in front of a stub must not leave us with nothing useful."""
    stub = "A short line here.\n" * 3
    out = strip_nav_block(NAV * 4 + stub)
    assert out == NAV * 4 + stub


def test_a_prose_preamble_is_kept():
    """A real lead paragraph is not a menu, however short the following lines."""
    lead = ("Regulators said on Tuesday that the merger would proceed only "
            "after a further review of the competition concerns raised.\n")
    body = lead + ARTICLE
    assert strip_nav_block(body) == body


def test_short_bodies_are_left_alone():
    assert strip_nav_block("tiny\nbits\nhere") == "tiny\nbits\nhere"


def test_clean_body_applies_both_strippers():
    out = clean_body("Skip to main content\n" + NAV + ARTICLE)
    assert "Skip to main content" not in out and "Facebook" not in out
    assert "QSW-M2130" in out


def test_a_hard_wrapped_marker_still_matches():
    """Extracted bodies are hard-wrapped and the break lands MID-PHRASE.
    nature.com stores "To obtain\\nthe best experience", so a literal marker
    containing a space never matched and every Nature article kept its
    browser-support notice as the opening of the "article" - which is why a
    0.7-scored tsunami story with 3511 stored chars narrated in 23 words."""
    from pipeline.article_cache import strip_furniture
    body = ("Thank you for visiting nature.com. You are using a browser version "
            "with limited support for CSS. To obtain\nthe best experience, we "
            "recommend you use a more up to date browser (or turn off "
            "compatibility mode in\nInternet Explorer).\n\n" + ARTICLE)
    out = strip_furniture(body)
    assert "browser version" not in out
    assert "QSW-M2130" in out


def test_a_body_with_no_marker_is_untouched():
    from pipeline.article_cache import strip_furniture
    assert strip_furniture(ARTICLE) == ARTICLE
