"""Function words are not evidence that two stories are the same event.

The CROSS-TOPIC branch of `_titles_match` treats three shared "meaningful" words
as a match. Two stories in different topics agreeing on three words is ordinary,
so the words it counts must carry subject matter - and `_normalize_title`'s stop
list held articles and prepositions but no demonstratives, interrogatives or
modals. On 2026-09-03 it merged a caterpillar-hearing study with "These Russian
Mathematicians Taught AI Models How to Talk to Each Other Without Using Words"
on a shared vocabulary of exactly {how, without, these}.

Function words are stripped in that branch ONLY, via `_normalize_title_strict`.
Stripping them inside `_normalize_title` was tried and measurably REGRESSED the
same-topic branch: over 49,180 real same-topic pairs it lost 18 matches and
gained 11, and the losses were genuine duplicates - "Iran fires on Gulf
neighbors after US military strikes" and "U.S. and Iran Exchange Strikes
Overnight" share only {iran, strike} once "after" goes, which fails that
branch's absolute `overlap >= 3`. Lowering that threshold to 2 recovered 6 of
the 18 while adding 84 new matches; gating the two-word case on title similarity
was no better.

Final measurement - same-topic 0 lost and 0 gained (identical behaviour),
cross-topic 8 false positives removed and 0 gained.
"""
import pipeline.dedup as dd


class S:
    def __init__(self, title, topic="technology", summary=""):
        self.title = title
        self.topic = topic
        self.summary = summary
        self.id = id(self)
        self.entities = None
        self.duplicate_of = None
        self.source = None


def test_shared_function_words_are_not_a_match():
    a = S("Caterpillar twitches in an ultraquiet chamber help biologists "
          "understand how these insects hear without ears", topic="animal_nature")
    b = S("These Russian Mathematicians Taught AI Models How to Talk to Each "
          "Other Without Using Words", topic="ai_technology")
    assert not dd._titles_match(a, b), (
        "merged two unrelated stories on {how, without, these}")


def test_same_topic_matching_is_left_exactly_as_it_was():
    """The same-topic path is deliberately untouched. Its absolute
    `overlap >= 3` was tuned against the looser word set, and changing the set
    under it dropped real duplicates."""
    a = S("Iran fires on Gulf neighbors after US military strikes Iranian "
          "military targets", topic="world_news")
    b = S("U.S. and Iran Exchange Strikes Overnight After Monthlong Calm",
          topic="world_news")
    assert dd._titles_match(a, b), (
        "stripping function words in _normalize_title breaks this pair")


def test_function_words_are_stripped_for_the_cross_topic_branch_only():
    t = "How and why these could go without their own best time"
    assert dd._normalize_title(t), "the base normaliser must keep them"
    assert dd._normalize_title_strict(t) == set(), (
        "the strict normaliser must drop every function word")


def test_topical_words_survive_the_strict_normaliser():
    words = dd._normalize_title_strict("Federal Reserve holds interest rates steady")
    assert "reserve" in words and "interest" in words


def test_topical_words_still_survive():
    words = dd._normalize_title("Federal Reserve holds interest rates steady")
    assert "reserve" in words and "interest" in words
    assert len(words) >= 4


def test_unrelated_stories_sharing_only_a_question_word_do_not_match():
    pairs = [
        (S("What Dermatologists Want Black Patients to Know About Follicular Eczema",
           topic="longevity_health"),
         S("What to know about farming with solar panels", topic="solar_energy")),
        (S("A better way to think about Zone 2", topic="longevity_health"),
         S("Thinking about the edges of space-time can help build a better world",
           topic="science_discovery")),
        (S("After Five Years as an Ultralight Columnist, Here's What I Would "
           "Actually Buy", topic="outdoor_activities"),
         S("I've been to Gamescom six times - here's what excited me this year",
           topic="gaming")),
    ]
    for a, b in pairs:
        assert not dd._titles_match(a, b), f"false merge: {a.title!r} + {b.title!r}"
