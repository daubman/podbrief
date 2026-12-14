

def test_a_preference_boost_cannot_rescue_a_thin_story():
    """`relevance_score` carries the personalisation boost, which says the
    listener likes the SUBJECT - it cannot create content the story does not
    have. User 1 flagged "Cambodia Urged to Invest in Sex Education" as too_short
    while subscribed to that topic: base 0.50, relevance 0.605, so max() cleared
    the 0.6 bar. 40 of 1686 narrated stories got through this way, median
    segment 31 words."""
    from pipeline.scriptwriter import _no_narratable_source

    class S:
        title = "Cambodia Urged to Invest in Sex Education"
        summary = "A short wire blurb of only a dozen words or so here."
        content = ""
        article_text = None
        article_attempts = 2
        base_score = 0.50
        relevance_score = 0.605

    assert _no_narratable_source(S()) is True


def test_a_genuinely_newsworthy_thin_story_is_still_kept():
    """The gate must not take a timely obituary of a significant figure - that
    is the case the 0.6 threshold was chosen to protect."""
    from pipeline.scriptwriter import _no_narratable_source

    class S:
        title = "Gloria Steinem dies at 92"
        summary = "Short wire copy."
        content = ""
        article_text = None
        article_attempts = 2
        base_score = 1.00
        relevance_score = 1.00

    assert _no_narratable_source(S()) is False
