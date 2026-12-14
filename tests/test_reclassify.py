"""Tests for _reclassify_topic - extracted to catch scoping bugs and logic errors."""
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, ".")

MOCK_LABELS = {
    "ai_artificial_intelligence": "AI & Artificial Intelligence",
    "longevity_health": "Longevity & Health",
    "finance": "Finance",
    "fertility": "Fertility",
    "parenting_family": "Parenting & Family",
    "us_news": "US News",
    "world_news": "World News",
    "music_streaming_tech": "Music & Streaming Tech",
    "local_news": "Local News",
}


def _make_story(title, topic):
    s = MagicMock()
    s.title = title
    s.topic = topic
    return s


@patch("pipeline.scorer._get_topic_labels", return_value=MOCK_LABELS)
def test_no_reclassification_when_nothing_suggested(_mock):
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Some story about tech", "ai_artificial_intelligence")
    result = _reclassify_topic(story, ["OpenAI"], None, {})
    assert result is None


@patch("pipeline.scorer._get_topic_labels", return_value=MOCK_LABELS)
def test_proactive_reclassify_when_entities_disagree(_mock):
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Foster care awareness month", "fertility")
    home_cache = {"foster care": "parenting_family"}
    result = _reclassify_topic(story, ["foster care"], None, home_cache)
    assert result == "parenting_family"


@patch("pipeline.scorer._get_topic_labels", return_value=MOCK_LABELS)
def test_proactive_blocked_when_entity_agrees(_mock):
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Some health story", "longevity_health")
    home_cache = {"omada health": "longevity_health", "finance term": "finance"}
    result = _reclassify_topic(story, ["omada health", "finance term"], None, home_cache)
    assert result is None


@patch("pipeline.scorer._get_topic_labels", return_value=MOCK_LABELS)
def test_llm_suggested_reclassify(_mock):
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Whatnot bags funding", "music_streaming_tech")
    result = _reclassify_topic(story, ["Whatnot"], "AI & Artificial Intelligence", {})
    assert result == "ai_artificial_intelligence"


@patch("pipeline.scorer._get_topic_labels", return_value=MOCK_LABELS)
def test_llm_reclassify_blocked_by_home_topic(_mock):
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Omada Health earnings", "longevity_health")
    home_cache = {"omada health": "longevity_health"}
    result = _reclassify_topic(story, ["Omada Health"], "Finance", home_cache)
    assert result is None


@patch("pipeline.scorer._get_topic_labels", return_value=MOCK_LABELS)
def test_no_reclassify_to_local_news(_mock):
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Fire in downtown area", "world_news")
    home_cache = {"downtown": "local_news"}
    result = _reclassify_topic(story, ["downtown"], None, home_cache)
    assert result is None


@patch("pipeline.scorer._get_topic_labels", return_value=MOCK_LABELS)
def test_proactive_needs_unanimity(_mock):
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Multi-topic story", "finance")
    home_cache = {"entity_a": "ai_artificial_intelligence", "entity_b": "longevity_health"}
    result = _reclassify_topic(story, ["entity_a", "entity_b"], None, home_cache)
    assert result is None


@patch("pipeline.scorer._get_topic_labels", return_value=MOCK_LABELS)
def test_empty_entities_no_crash(_mock):
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Story with no entities", "finance")
    result = _reclassify_topic(story, [], None, {})
    assert result is None


@patch("pipeline.scorer._get_topic_labels", return_value=MOCK_LABELS)
def test_llm_reclassify_respects_case_insensitive(_mock):
    """LLM better_topic matching should be case-insensitive."""
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Hurricane in Hawaii", "finance")
    result = _reclassify_topic(story, [], "us news", {})
    assert result == "us_news"


# --- geographic buckets are not decidable from entities -----------------------

class _GeoStory:
    def __init__(self, topic, title="A story about something"):
        self.topic = topic
        self.title = title


def test_entities_cannot_push_a_us_story_into_world_news():
    """"Progressives Condemn Pick of Pro-Israel Democrat" was voted into
    world_news because Israel carries that home_topic. It is a US politics story."""
    from pipeline.scorer import _reclassify_topic
    story = _GeoStory("us_news")
    homes = {"israel": "world_news", "gaza": "world_news"}
    assert _reclassify_topic(story, ["israel", "gaza"], None, homes) is None


def test_entities_cannot_push_a_world_story_into_us_news():
    from pipeline.scorer import _reclassify_topic
    story = _GeoStory("world_news", "Norway's King Harald V dies at 89")
    homes = {"congress": "us_news"}
    assert _reclassify_topic(story, ["congress"], None, homes) is None


def test_non_geographic_reclassification_still_works():
    """The guard must not disable legitimate subject-based moves."""
    from pipeline.scorer import _reclassify_topic
    story = _GeoStory("finance", "Lilly expands Mounjaro label")
    homes = {"eli lilly": "glp1_weight_loss"}
    assert _reclassify_topic(story, ["eli lilly"], None, homes) == "glp1_weight_loss"


class _Story:
    def __init__(self, topic, title="t"):
        self.topic = topic
        self.title = title


def test_a_niche_topic_is_not_widened_into_its_generic_parent():
    """A source's declared topic is evidence the scorer does not have. Phoronix
    is homelab by virtue of being Phoronix; the model sees only a title and
    reasonably calls "Linux's IO_uring Sees Some Crazy Patches" technology.
    User 2 subscribes to technology but NOT homelab, and thumbed exactly that
    story down on 2026-09-12."""
    from pipeline.scorer import _reclassify_topic
    for child in ("homelab", "cybersecurity", "wearables", "gaming",
                  "ai_technology"):
        assert _reclassify_topic(_Story(child), [], "technology", {}) is None, child


def test_narrowing_is_still_allowed():
    """technology -> ai_technology is 275 moves since 08-25 and is a narrowing,
    which is the reclassification working."""
    from pipeline.scorer import _reclassify_topic
    assert _reclassify_topic(_Story("technology"), [], "ai_technology", {}) \
        == "ai_technology"


def test_a_sideways_move_out_of_a_niche_topic_is_still_allowed():
    """A HowToGeek piece about Netflix originals genuinely is not homelab."""
    from pipeline.scorer import _reclassify_topic
    assert _reclassify_topic(_Story("homelab"), [], "entertainment", {}) \
        == "entertainment"


def test_entity_home_topics_cannot_widen_either():
    """The better_topic guard shipped 2026-09-12 and 15 of 93 homelab-source
    stories still widened in the two days after, because the ENTITY VOTE is a
    second path: `linux` carries home_topic=technology, so a Phoronix kernel
    story with no homelab-homed entity was voted unanimously into technology."""
    from pipeline.scorer import _reclassify_topic
    story = _Story("homelab", "Linux 7.3-rc3 Released")
    # one entity, homed in the generic parent, no disagreement
    assert _reclassify_topic(story, ["linux"], None,
                             {"linux": "technology"}) is None


def test_entity_home_topics_can_still_narrow():
    """A genuine narrowing through the entity vote must still work."""
    from pipeline.scorer import _reclassify_topic
    story = _Story("technology", "A new model ships")
    assert _reclassify_topic(story, ["openai"], None,
                             {"openai": "ai_technology"}) == "ai_technology"


# --- widening into a generic parent ----------------------------------------

def test_generic_parent_covers_the_health_cluster_not_just_technology():
    """The map started as a technology-cluster fix and the health cluster has
    the identical pathology. Measured 2026-09-14 on where each thin topic's own
    sources' stories actually land: sex_sexuality lost 9 of 65 to
    longevity_health, health_tech 17 of 138, running_weightlifting 7, and
    relationships 6 - all into a topic already carrying 228 stories a week."""
    from pipeline.scorer import GENERIC_PARENT
    for child in ("sex_sexuality", "health_tech", "running_weightlifting",
                  "relationships"):
        assert GENERIC_PARENT.get(child) == "longevity_health", child


def test_parenting_family_is_deliberately_not_guarded():
    """parenting_family -> longevity_health was the BIGGEST mover at 21, and a
    guard would have been wrong on all 21: they are NYT Well general-health
    stories (magnesium for sleep, pig kidney transplant, balance training as you
    age). NYT Well was registered under parenting_family, which is the actual
    fault. Guarding it would have dumped geriatric health into user 2's
    parenting chapter - a worse defect than the one being fixed."""
    from pipeline.scorer import GENERIC_PARENT
    assert "parenting_family" not in GENERIC_PARENT


def test_solar_energy_is_not_widened_into_technology():
    """Measured 2026-09-28: solar_energy -> technology ran 4 times in 72h
    via the entity vote and was wrong on all 4 - a UK solar-panel owner, a
    DIY plug-in array, a CT no-permit solar story and an anti-solar meme
    rebuttal. Both narrated ones were flagged wrong_topic by the listener.
    solar_energy's taxonomy parent is 'energy', which is why the map had
    no pair for it."""
    from pipeline.scorer import _reclassify_topic, GENERIC_PARENT
    assert GENERIC_PARENT.get("solar_energy") == "technology"
    # both guard paths: LLM suggestion AND entity vote
    assert _reclassify_topic(_Story("solar_energy"), [], "technology", {}) is None
    assert _reclassify_topic(_Story("solar_energy"), ["solar panels"], None,
                             {"solar panels": "technology"}) is None
    # sideways moves stay free - solar research genuinely is science
    assert _reclassify_topic(_Story("solar_energy"), [], "science_discovery", {}) \
        == "science_discovery"


def test_no_guard_is_added_without_measured_benefit():
    """muscle_building is structurally a child of longevity_health and stays
    excluded: 0 measured moves. glp1_weight_loss earned its guard on
    2026-09-29 after 4 wrong moves in 72h plus a listener wrong_topic flag
    (youth nutritional deficiencies pulled glp1 -> longevity_health)."""
    from pipeline.scorer import GENERIC_PARENT
    assert GENERIC_PARENT.get("glp1_weight_loss") == "longevity_health"
    assert "muscle_building" not in GENERIC_PARENT


def test_glp1_does_not_drain_into_generic_health():
    """The four moves that earned the guard: a GLP-1 story is GLP-1 news
    whether the scorer calls it 'health' or an entity votes it away."""
    from pipeline.scorer import _reclassify_topic
    story = _make_story("Can Mounjaro Make Birth Control Less Effective",
                        "glp1_weight_loss")
    assert _reclassify_topic(story, [], "Health",
                             {"mounjaro": "glp1_weight_loss"}) is None
    assert _reclassify_topic(story, ["glp 1"], None,
                             {"glp 1": "longevity_health"}) is None


def test_world_news_health_stories_stay_news():
    """Fiji's HIV emergency and the NHS trust apology moved world_news ->
    longevity_health and the Fiji story was flagged wrong_topic 2026-09-29."""
    from pipeline.scorer import _reclassify_topic
    story = _make_story("'Children are dying': Fiji hopes declaring an HIV "
                        "emergency will help it tackle crisis", "world_news")
    assert _reclassify_topic(story, ["fiji", "hiv"], "Health", {}) is None
    # only world_news is blocked; a same-label move from elsewhere is free
    story3 = _make_story("Screen time and teen sleep", "entertainment")
    assert _reclassify_topic(story3, [], "Health", {}) == "longevity_health"


def test_widening_is_blocked_but_narrowing_is_not():
    """Only WIDENING is refused. technology -> ai_technology is the single
    largest move in the system at 275 and is a narrowing, so it must still be
    allowed - as must longevity_health -> relationships."""
    from pipeline.scorer import GENERIC_PARENT
    assert GENERIC_PARENT.get("ai_technology") == "technology"
    assert GENERIC_PARENT.get("technology") is None
    assert GENERIC_PARENT.get("longevity_health") is None


def test_the_map_is_acyclic_so_a_guard_cannot_trap_a_story():
    """A child pointing at a parent that points back would refuse a move in
    both directions and strand every story in whichever topic it started in."""
    from pipeline.scorer import GENERIC_PARENT
    for child, parent in GENERIC_PARENT.items():
        seen, cur = {child}, parent
        while cur in GENERIC_PARENT:
            assert cur not in seen, f"cycle through {child}"
            seen.add(cur)
            cur = GENERIC_PARENT[cur]
