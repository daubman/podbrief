"""Why a story was left out must be recorded, and the refactor must not change
WHICH stories are left out.

The stage-1 junk filter was one long boolean chain, so the only record that a
story had been excluded was its absence from the episode. That made "why is this
story not in my episode" unanswerable, and the reverse question - why something
WAS included - equally opaque. `_junk_reason` reports the specific predicate
while dropping exactly the same set.
"""
import pipeline.scriptwriter as sw


class S:
    def __init__(self, title, summary="", topic="technology", source=None, sid=1):
        self.title = title
        self.summary = summary
        self.topic = topic
        self.source = source
        self.id = sid


def _chain_drops(s, exempt):
    """The original boolean chain, kept verbatim as the oracle."""
    return not (
        not (sw._is_product_review(s.title) and s.topic not in exempt)
        and not sw._is_personal_blog(s.title, s.summary)
        and not sw._is_podcast_episode(s.title, s.summary)
        and not sw._is_podcast_source(s.source.name if s.source else '')
        and not sw._is_creator_content(s.title, s.summary)
        and not sw._is_press_release(s.title)
        and not sw._is_advice_column(s.title)
        and not sw._is_personnel_news(s.title)
        and not sw._is_product_listing(s.title)
        and not sw._is_promo_deal(s.title, s.topic)
        and not sw._is_listicle_or_service(s.title)
        and not sw._is_news_wrap(s.title, s.summary)
        and not sw._is_opinion_or_service(s.title, s.summary)
        and not sw._is_content_mill(s.title, s.summary)
        and not sw._is_obituary_or_notice(s.title, s.summary))


TITLES = [
    "Federal Reserve holds interest rates steady at four and a quarter percent",
    "The 10 best laptops for students in 2026, tested and ranked",
    "My husband refuses to help with the kids. What should I do?",
    "Acme Corp announces the appointment of a new chief financial officer",
    "Episode 214: We talk to the founder of a robotics startup",
    "News wrap: Storms batter the coast and other headlines from Tuesday",
    "Apple unveils M6 MacBook Pro with a redesigned thermal system",
    "Obituary: The chemist who changed how we store hydrogen, dead at 91",
    "Scientists identify the gene that lets tardigrades survive vacuum",
    "Save $400 on this robot vacuum for a limited time only",
]


def test_reason_function_drops_exactly_what_the_boolean_chain_dropped():
    exempt = frozenset()
    for i, t in enumerate(TITLES):
        s = S(t, sid=i)
        assert bool(sw._junk_reason(s, exempt)) == _chain_drops(s, exempt), (
            f"drop decision changed for: {t}")


def test_a_reason_is_a_specific_predicate_name_not_a_generic_flag():
    exempt = frozenset()
    reasons = {sw._junk_reason(S(t, sid=i), exempt) for i, t in enumerate(TITLES)}
    reasons.discard(None)
    assert len(reasons) >= 3, f"expected several distinct reasons, got {reasons}"
    assert all(r and r.replace("_", "").isalpha() for r in reasons)


def test_ordinary_news_is_not_dropped():
    assert sw._junk_reason(S(TITLES[0]), frozenset()) is None
    assert sw._junk_reason(S(TITLES[8]), frozenset()) is None


def test_product_review_exemption_is_honoured():
    t = "Reviewed: the new trail runner that survived 300 miles"
    if sw._is_product_review(t):
        assert sw._junk_reason(S(t, topic="running_weightlifting"),
                               frozenset({"running_weightlifting"})) != "product_review"


def test_recording_exclusions_never_raises_without_a_user():
    # An episode must not fail because the audit trail could not be written.
    sw._record_exclusions(None, {1: "promo_deal"})
    sw._record_exclusions(1, {})


def test_every_stage_boundary_records_a_reason():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "scriptwriter.py").read_text()
    for reason in ("llm_relevance", "identical_title", "llm_dedup"):
        assert f'"{reason}"' in src, f"stage {reason} drops stories without recording why"
    assert "_record_exclusions(user_id, dropped)" in src


def test_exclusions_never_create_a_score_row():
    """`get_curated_stories` JOINs UserStoryScore and orders by relevance_score.
    A row invented here would default to 0.0 and put an excluded story back into
    the candidate pool on a later backfill run - the filter would be undone by
    the thing recording that it fired."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "scriptwriter.py").read_text()
    body = src[src.index("def _record_exclusions"):]
    body = body[:body.index("\ndef ")]
    assert "session.add(" not in body, "exclusion recording must never create a score row"
    assert "UPDATE ONLY" in body
