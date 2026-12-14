"""Per-story segment behaviour.

Segments are written once and reused by every listener; length follows the
source rather than a word target, and personalisation happens only through
which stories are selected.
"""
import pipeline.segments as seg
import pytest

@pytest.fixture(autouse=True)
def _connectives_on(monkeypatch):
    """Connectives are OFF by default (CONNECTIVE_EVERY_NTH = 0): user 1 flagged
    them in three separate sessions, and each segment is already its own
    paragraph with a TTS pause plus a spoken topic header. The machinery is kept
    - lowercasing after a bridge, the stable per-chapter offset - because the
    rate is a tunable, so these tests drive it explicitly instead of depending
    on the default."""
    import pipeline.segments as _sg
    monkeypatch.setattr(_sg, "CONNECTIVE_EVERY_NTH", 3)



def test_assembly_leaves_first_paragraph_alone():
    out = seg.assemble_chapter(["The court ruled against Kalshi today."])
    assert out == "The court ruled against Kalshi today."


def test_assembly_adds_connectives_to_later_paragraphs():
    # A connective lands on every THIRD story, so the chapter needs three.
    out = seg.assemble_chapter([
        "The court ruled against Kalshi today.",
        "A separate filing was docketed.",
        "The company announced a new product.",
    ])
    para = out.split("\n\n")
    assert len(para) == 3
    # Which connective is used varies by chapter (see the crc32 offset); what
    # matters is that one is present and the opener is lowercased after it.
    assert any(para[2].startswith(c) for c in seg.CONNECTIVES), para[2]
    assert "the company announced" in para[2]


def test_assembly_preserves_proper_nouns_after_a_connective():
    out = seg.assemble_chapter([
        "First story text here.",
        "Second story text here.",
        "Nvidia reported record revenue this quarter.",
    ])
    assert "Nvidia reported" in out.split("\n\n")[2]


def test_assembly_varies_connectives():
    out = seg.assemble_chapter(["one story.", "two story.", "three story.", "four story."])
    paras = out.split("\n\n")
    # Connectives land on every THIRD story, so 4 stories yield exactly 1.
    # (Every other story put one on 39% of EP366's paragraphs and read as a tic.)
    withconn = [p for p in paras[1:] if any(p.startswith(c) for c in seg.CONNECTIVES)]
    assert len(withconn) == 1, paras


def test_connective_choice_is_deterministic():
    """crc32, not hash() - str hashing is randomised per process, which would
    give the same chapter different connectives on every regeneration."""
    a = seg.assemble_chapter(["alpha story.", "beta story."])
    b = seg.assemble_chapter(["alpha story.", "beta story."])
    assert a == b


def test_different_chapters_get_different_openers():
    outs = {seg.assemble_chapter([f"lead {i} text here.", "second story follows.",
                                  "third story follows."]).split("\n\n")[2].split(",")[0]
            for i in range(12)}
    assert len(outs) > 1, "all chapters opened with the same connective"


def test_clean_strips_a_leading_connective():
    # Assembly adds its own; a doubled connective reads badly.
    assert seg._clean("Separately, the agency issued a fine.") == "the agency issued a fine."


def test_prompt_forbids_a_word_target():
    # The padding found in shipped episodes came from a length quota.
    assert "no word target" in seg.SEGMENT_SYSTEM.lower()
    assert "never pad" in seg.SEGMENT_SYSTEM.lower()


def test_prepositional_openers_are_lowercased():
    # "Separately, In Tela, Honduras..." shipped before this was handled.
    out = seg.assemble_chapter(["First story.", "Second story.",
                                "In Tela, Honduras, divers hunt lionfish."])
    assert "in Tela, Honduras" in out
    assert "In Tela" not in out.split("\n\n")[2]


def test_capitalisation_survives_for_names_and_acronyms():
    out = seg.assemble_chapter(["First story.", "Second story.", "FDA approved the drug."])
    assert "FDA approved" in out
    out2 = seg.assemble_chapter(["First story.", "Second story.",
                                 "Talavan led the revival effort."])
    assert "Talavan led" in out2


class _S:
    def __init__(self, sid):
        self.id = sid


def _fetcher(lengths, cached=()):
    """Return a fetch fn yielding segments of the given word counts."""
    def fetch(story):
        w = lengths.get(story.id)
        if w is None:
            return None, False
        return (" ".join(["word"] * w), story.id in cached)
    return fetch


def test_selection_stops_at_the_budget():
    stories = [_S(1), _S(2), _S(3)]
    texts, chosen, used, _ = seg.select_for_budget(
        stories, word_max=100, max_stories=5, fetch=_fetcher({1: 60, 2: 60, 3: 30}))
    # 60 fits, +60 would exceed 100 and is skipped, +30 fits.
    assert [s.id for s in chosen] == [1, 3]
    assert used == 90


def test_first_story_is_taken_even_if_it_alone_exceeds_budget():
    # Otherwise a topic whose best story is long yields an empty chapter.
    texts, chosen, used, _ = seg.select_for_budget(
        [_S(1), _S(2)], word_max=50, max_stories=5, fetch=_fetcher({1: 200, 2: 10}))
    assert [s.id for s in chosen] == [1]
    assert used == 200


def test_failed_segments_are_skipped_not_fatal():
    texts, chosen, _, _ = seg.select_for_budget(
        [_S(1), _S(2), _S(3)], word_max=500, max_stories=5,
        fetch=_fetcher({2: 40, 3: 40}))          # story 1 fails to generate
    assert [s.id for s in chosen] == [2, 3]


def test_max_stories_is_respected():
    _, chosen, _, _ = seg.select_for_budget(
        [_S(i) for i in range(1, 8)], word_max=10_000, max_stories=3,
        fetch=_fetcher({i: 10 for i in range(1, 8)}))
    assert len(chosen) == 3


def test_reuse_count_reports_cache_hits():
    _, _, _, reused = seg.select_for_budget(
        [_S(1), _S(2)], word_max=500, max_stories=5,
        fetch=_fetcher({1: 20, 2: 20}, cached={1}))
    assert reused == 1


def test_empty_input_is_safe():
    texts, chosen, used, reused = seg.select_for_budget([], 300, 5, fetch=_fetcher({}))
    assert (texts, chosen, used, reused) == ([], [], 0, 0)


# --- article/story mismatch guard ---------------------------------------------
# A fetch can return a paywall page, a homepage, or a neighbouring article. The
# model then follows the context over the title: a segment for "The Cybersecurity
# Apocalypse Is Coming in Months" came back describing a Georgia police officer
# looking up license plates.

def test_matching_article_is_kept():
    assert seg._article_matches(
        "Cybersecurity apocalypse coming, AI giants warn",
        "AI leaders warn hackers are targeting US water systems",
        "AI giants warned a cybersecurity apocalypse targeting water systems is months away")


def test_unrelated_article_is_rejected():
    assert not seg._article_matches(
        "Cybersecurity apocalypse coming, AI giants warn",
        "AI leaders warn hackers are targeting US water systems",
        "A police officer in Alpharetta Georgia searched license plates of a coworker "
        "using Flock cameras shared with other departments")


def test_thin_story_keeps_context_rather_than_guessing():
    # Too few words to judge on; dropping context would lose real detail.
    assert seg._article_matches("Nvidia up", "", "anything at all here")


def test_empty_article_is_rejected():
    assert not seg._article_matches(
        "Cybersecurity apocalypse coming soon", "hackers target water systems", "")


# --- source name repair -------------------------------------------------------
# Telling the model not to shorten names did not work; shipped segments still
# said "according to Phys" and "Military".

def test_repairs_dropped_domain_suffix():
    assert seg._repair_source_names("reported by Phys.", "Phys.org") == "reported by Phys.org."
    assert seg._repair_source_names("according to Military.", "Military.com") == \
        "according to Military.com."


def test_leaves_correct_source_names_untouched():
    assert seg._repair_source_names("according to Phys.org.", "Phys.org") == \
        "according to Phys.org."


def test_repairs_clipped_hyphenated_masthead():
    out = seg._repair_source_names("according to the Whig.", "Quincy Herald-Whig")
    assert "Quincy Herald-Whig" in out


def test_repairs_place_domain_glued_onto_place_name():
    # The model lifts "Boston.com" out of the article body and glues it onto
    # every Boston mention: real shipped segments said "Boston.com Police
    # Department", "Boston.com's Jamaica Plain", "Boston.com University".
    fix = seg._repair_place_domains
    assert fix("Arriving Boston.com EMTs determined he was dead") == \
        "Arriving Boston EMTs determined he was dead"
    assert fix("a crash in Boston.com's Jamaica Plain") == \
        "a crash in Boston's Jamaica Plain"
    assert fix("the Boston.com Police Department") == \
        "the Boston Police Department"
    assert fix("heading to Boston.com Logan International Airport") == \
        "heading to Boston Logan International Airport"
    assert fix("northern New England.com for the weekend") == \
        "northern New England for the weekend"
    # Attribution keeps the domain: the outlet really is Boston.com.
    assert fix("his lawyer told Boston.com") == "his lawyer told Boston.com"
    assert fix("several women, according to Boston.com") == \
        "several women, according to Boston.com"
    assert fix("Boston.com first reported the arrest") == \
        "Boston.com first reported the arrest"
    assert fix("According to New England.com, the best colors") == \
        "According to New England.com, the best colors"


def test_single_letter_opener_is_lowercased():
    # "In other news, A manhunt is underway" shipped in the 2026-08-30 episode:
    # str.isupper() is True for "A", so it was mistaken for an acronym.
    out = seg.assemble_chapter(["First story.", "Second story.", "A manhunt is underway in Aarau."])
    assert "a manhunt is underway" in out
    assert "A manhunt" not in out.split("\n\n")[2]


def test_two_letter_acronym_keeps_its_capitals():
    out = seg.assemble_chapter(["First story.", "Second story.", "EU ministers met in Brussels."])
    assert "EU ministers met" in out


class _Story:
    def __init__(self, base=0.0, rel=0.0):
        self.base_score = base
        self.relevance_score = rel


def test_context_tier_uses_base_score_not_the_legacy_field():
    """relevance_score is per-user and 0.0 in bulk; base_score is universal.

    Keying only off relevance_score pinned every bulk-generated story to the
    smallest context tier, so high-value stories got SHORTER segments than
    mid-value ones.
    """
    import inspect
    src = inspect.getsource(seg.get_segment)
    assert "base_score" in src, "context tier must consider base_score"
    idx_base = src.index("base_score")
    # Match the tier assignment structurally, not by its literal size - the
    # ceiling has been raised since (2400 -> 6000 chars) and pinning the test to
    # a number made a deliberate change look like a break.
    idx_tier = src.index("ctx_chars =")
    assert idx_base < idx_tier, "base_score must be read before the tier decision"


def test_ambiguous_openers_keep_their_capital_before_a_name():
    """"New" is a legitimate opener ("New research suggests...") but also opens
    "New York". A shipped chapter read "Also, new York City police shot and
    killed...". Only openers that can themselves begin a proper noun are
    protected, and only when the next word is also capitalised."""
    out = seg.assemble_chapter(["First story here.", "Second story here.",
                                "New York City police shot a woman."])
    assert "New York City" in out.split("\n\n")[2]
    out2 = seg.assemble_chapter(["First story here.", "Second story here.",
                                 "New research suggests a link."])
    assert "new research" in out2.split("\n\n")[2]


def test_determiners_and_prepositions_still_lowercase_before_a_name():
    """A safe-list of the opposite kind would break these: they constantly
    precede proper nouns and must still be lowercased."""
    out = seg.assemble_chapter(["First story here.", "Second story here.",
                                "The New York Times reported the deal."])
    assert "the New York Times" in out.split("\n\n")[2]
    out2 = seg.assemble_chapter(["First story here.", "Second story here.",
                                 "In Tela, Honduras, divers hunt lionfish."])
    assert "in Tela" in out2.split("\n\n")[2]
