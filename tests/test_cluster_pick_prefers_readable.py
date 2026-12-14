"""The cluster representative decides what the listener actually hears.

When two outlets cover the same event, one may be a hard paywall that yields
nothing and the other may ship its full text. Picking the paywalled copy gives a
two-sentence segment about an event we had six sentences of material for.

Measured over 134 real duplicate clusters, 25 (19%) had picked a story with ZERO
readable source while a sibling carried 2500 chars: NYT over BBC for the Army
Secretary's resignation, NYT over NPR for the government shutdown vote, NYT over
NPR for the Wendell Berry obituary, Axios over CNBC, PBS over TechCrunch.

Applying the bonus to 350 real clusters moved 13 representatives, ALL of them to
a story with more source and none to less, adding 40,380 chars of narratable
material. It is deliberately small enough that only 13 of the 25 flipped - the
others had a genuinely better base score, and source availability is a
tie-breaker, not an override.
"""
from pipeline.dedup import _cluster_pick_score
from models.db import compress_text


class St:
    def __init__(self, base=0.5, summary="", title="A headline about something",
                 body=None):
        self.base_score = base
        self.relevance_score = 0.0
        self.summary = summary
        self.title = title
        self.article_text = compress_text(body) if body else None
        self.content = None


def test_the_readable_copy_wins_a_tie():
    paywalled = St(base=0.6, summary="x" * 200, title="Army secretary resigns")
    readable = St(base=0.6, summary="x" * 200, title="Army secretary resigns",
                  body="y" * 2500)
    assert _cluster_pick_score(readable) > _cluster_pick_score(paywalled)


def test_source_availability_does_not_override_a_much_better_story():
    # A tie-breaker, not an override. A 0.4 gap in base score is a real quality
    # difference and must survive a fully readable rival.
    strong_paywalled = St(base=0.9, title="The significant story")
    weak_readable = St(base=0.5, title="A minor story", body="y" * 9000)
    assert _cluster_pick_score(strong_paywalled) > _cluster_pick_score(weak_readable)


def test_the_bonus_is_bounded():
    none_at_all = St(base=0.5)
    enormous = St(base=0.5, body="y" * 500000)
    delta = _cluster_pick_score(enormous) - _cluster_pick_score(none_at_all)
    assert 0 < delta <= 0.2501, f"body bonus of {delta} is not bounded"


def test_scoring_survives_a_story_with_no_body_fields():
    class Bare:
        pass
    _cluster_pick_score(Bare())  # must not raise


def test_legacy_content_column_counts_as_readable():
    legacy = St(base=0.5)
    legacy.content = "y" * 2500
    assert _cluster_pick_score(legacy) > _cluster_pick_score(St(base=0.5))
