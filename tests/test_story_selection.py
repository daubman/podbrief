import sys
sys.path.insert(0, ".")
from unittest.mock import MagicMock
from pipeline.scriptwriter import _select_topics
from pipeline.dedup import _text_dedup_stories


def _make_story(title, topic, score=0.5, source_name="Test Source"):
    s = MagicMock()
    s.title = title
    s.topic = topic
    s.relevance_score = score
    s.base_score = score
    s.summary = "Test summary with enough content to pass the length check for filtering."
    s.url = f"https://example.com/{title.lower().replace(' ', '-')}"
    s.source = MagicMock()
    s.source.name = source_name
    s.secondary_topic = None
    s.entities = None
    s.cluster_id = None
    s.cluster_best = False
    s.force_separate = False
    return s


def _make_weight(w=1.0, ddm=5, tier=None, tier_position=0):
    tw = MagicMock()
    tw.weight = w
    tw.max_deep_dive_minutes = ddm
    tw.tier = tier
    tw.tier_position = tier_position
    return tw


def test_select_topics_with_many_topics():
    """With stories across multiple topics, should produce a viable topic list."""
    realistic_titles = {
        "finance": ["Fed raises interest rates", "S&P 500 hits record high", "Bitcoin surges past 80k", "Mortgage rates drop", "Buffett sells Apple"],
        "technology": ["Google launches Gemini 5", "Apple announces M5 chip", "Microsoft acquires Discord", "OpenAI releases GPT-6", "Amazon drone delivery"],
        "health_tech": ["Omada Health revenue growth", "Digital therapeutics market", "Apple Watch AFib trial", "Teladoc merges Amwell", "FDA clears AI diagnostic"],
        "us_news": ["Supreme Court immigration", "Wildfires in California", "Hurricane forecast upgraded", "Senate infrastructure bill", "Census population shift"],
        "world_news": ["Ukraine peace talks Geneva", "China GDP slows", "UK election polls Labour", "Brazil Amazon drops", "India Mars mission"],
        "real_estate": ["Housing starts rise June", "Commercial vacancy record", "Zillow median home price", "FHA down payment rules", "Rent stabilizes cities"],
        "glp1_weight_loss": ["Wegovy pill FDA approval", "Eli Lilly Phase 3 data", "GLP-1 pharmacies crackdown", "Insurance obesity drugs"],
        "wearables": ["Garmin Fenix 8 roundup", "Samsung Galaxy Ring global", "Google Pixel Watch 4 specs"],
        "outdoor_activities": ["Appalachian Trail season", "National Park visits record", "REI strongest Q1"],
    }
    stories = []
    for topic, titles in realistic_titles.items():
        for i, title in enumerate(titles):
            stories.append(_make_story(title, topic, score=0.5 + i*0.05))

    weights = {t: _make_weight() for t in realistic_titles.keys()}
    topics, by_topic = _select_topics(stories, weights)

    assert len(topics) >= 7, f"Expected at least 7 viable topics, got {len(topics)}"
    print(f"  Viable topics: {len(topics)}")


def test_select_topics_with_few_topics():
    """With only 3 topics, should still produce viable topics."""
    stories = []
    for topic in ["finance", "technology", "us_news"]:
        for i in range(5):
            stories.append(_make_story(f"{topic} story {i}", topic, score=0.6))

    weights = {t: _make_weight() for t in ["finance", "technology", "us_news"]}
    topics, by_topic = _select_topics(stories, weights)

    assert len(topics) == 3, f"Expected 3 topics, got {len(topics)}"
    print(f"  Viable topics: {len(topics)}")


def test_select_topics_filters_junk():
    """Product reviews, blogs, and podcast episodes should be filtered."""
    stories = [
        _make_story("Fed raises rates by quarter point", "finance", 0.8),
        _make_story("The 15 best wireless chargers for 2026", "technology", 0.7),
        _make_story("Ramit Sethi joins me on the podcast", "finance", 0.6),
        _make_story("AMA #398: GLP-1 and muscle mass", "health", 0.7),
        _make_story("NASA launches new Mars mission", "technology", 0.9),
        _make_story("Deal of the Week: Best tent on sale now", "outdoor", 0.5),
        _make_story("Apple announces M5 chip at WWDC", "technology", 0.85),
    ]
    weights = {"finance": _make_weight(), "technology": _make_weight(), "health": _make_weight(), "outdoor": _make_weight()}
    topics, by_topic = _select_topics(stories, weights)
    all_titles = [s.title for t in by_topic.values() for s in t]
    assert "Fed raises rates by quarter point" in all_titles
    assert "NASA launches new Mars mission" in all_titles
    assert "The 15 best wireless chargers for 2026" not in all_titles
    assert "Ramit Sethi joins me on the podcast" not in all_titles
    print(f"  Filtered junk: {7 - sum(len(v) for v in by_topic.values())} stories removed")


def test_dedup_clusters_similar_titles():
    """Stories about the same event from different sources should cluster."""
    stories = [
        _make_story("Tidal Fully Demonetizes AI-Generated Music Effective Immediately", "music_tech", 0.8, "Digital Music News"),
        _make_story("Tidal Allows AI-Generated Music But Won't Earn Royalties", "music_tech", 0.7, "Music Ally"),
        _make_story("TIDAL Cracks Down On AI Music By Cutting Off Monetization", "music_tech", 0.6, "TechCrunch"),
        _make_story("Federal Reserve Raises Interest Rates By Quarter Point", "finance", 0.9, "NYT"),
    ]
    deduped = _text_dedup_stories(stories)
    # Tidal stories share "tidal", "music", "generated"/"monetization" - should cluster
    # Fed story is unrelated
    assert len(deduped) <= 3, f"Expected at most 3 clusters, got {len(deduped)}"
    assert len(deduped) >= 2, f"Expected at least 2 clusters, got {len(deduped)}"
    print(f"  {len(stories)} stories -> {len(deduped)} after dedup")


def test_dedup_preserves_different_stories():
    """Unrelated stories should not be clustered."""
    stories = [
        _make_story("Apple launches new iPhone", "technology", 0.8),
        _make_story("Fed raises interest rates", "finance", 0.7),
        _make_story("Earthquake hits Turkey", "world_news", 0.9),
    ]
    deduped = _text_dedup_stories(stories)
    assert len(deduped) == 3, f"Expected 3 (all different), got {len(deduped)}"
    print(f"  {len(stories)} stories -> {len(deduped)} after dedup")


def test_dedup_cross_topic_precision():
    """Same event across topics should merge; unrelated stories should not."""
    stories = [
        _make_story("Trump memecoin investors lost billions in crypto crash", "us_news", 0.8, "The Guardian US"),
        _make_story("Runners World best running shoes for marathon training", "running_weightlifting", 0.6, "Runner's World"),
        _make_story("Trump memecoin losses reach 3.8 billion dollars", "finance", 0.7, "TechCrunch"),
    ]
    deduped = _text_dedup_stories(stories)
    titles = [s.title for s in deduped]
    assert any("Runners World" in t for t in titles), f"Runner's World incorrectly merged! Got: {titles}"
    # Trump memecoin stories SHOULD merge (same event, different topics)
    assert len(deduped) == 2, f"Expected 2 (Trump merged, Runner's kept), got {len(deduped)}"
    print(f"  Cross-topic precision: {len(stories)} -> {len(deduped)} (Trump merged, Runner's kept)")


def test_dedup_merges_same_event_cross_topic():
    """Same event tagged in different topics should merge when title overlap is high."""
    stories = [
        _make_story("FIFA reverses Balogun suspension allowing him to play World Cup", "us_news", 0.8, "NPR"),
        _make_story("FIFA reverses suspension of Balogun for World Cup match", "world_news", 0.7, "BBC"),
        _make_story("FIFA Balogun suspension reversal sparks controversy at World Cup", "finance", 0.6, "CNBC"),
    ]
    deduped = _text_dedup_stories(stories)
    assert len(deduped) == 1, f"Expected 1 (same event merged cross-topic), got {len(deduped)}: {[s.title[:40] for s in deduped]}"
    print(f"  Cross-topic same-event dedup: {len(stories)} -> {len(deduped)} (merged, correct)")


def test_personal_blog_filtered():
    from pipeline.scriptwriter import _is_personal_blog
    assert _is_personal_blog("Ramit Sethi joins me on the podcast to teach")
    assert _is_personal_blog("How I Lost $120,000 By Not Waiting")
    assert _is_personal_blog("My journey to financial independence")
    assert not _is_personal_blog("Fed raises interest rates by quarter point")
    assert not _is_personal_blog("Spotify reports record quarterly revenue")


def test_product_reviews_filtered():
    """Product reviews should be excluded from story selection."""
    from pipeline.scriptwriter import _is_product_review
    stories = [
        _make_story("The 15 best MagSafe wireless chargers for 2026", "technology", 0.8),
        _make_story("Best pulse oximeters in 2026: Tested and compared", "wearables", 0.7),
        _make_story("NASA launches new Mars mission", "technology", 0.6),
        _make_story("Fed raises rates by quarter point", "finance", 0.9),
        _make_story("Best mattress for 2026", "technology", 0.7),
    ]
    filtered = [s for s in stories if not _is_product_review(s.title)]
    assert len(filtered) == 2, f"Expected 2 non-review stories, got {len(filtered)}"
    assert all("best" not in s.title.lower() for s in filtered)


def test_used_story_ids_tracks_all_chapters():
    """Verify that topic-based selection produces trackable story IDs."""
    stories = []
    for i, topic in enumerate(["finance", "technology", "us_news", "world_news", "health_tech",
                                "running_weightlifting", "outdoor_activities"]):
        for j in range(5):
            s = _make_story(f"{topic} story {j}", topic, score=0.3 + j * 0.15)
            s.id = i * 10 + j
            stories.append(s)

    weights = {t: _make_weight() for t in ["finance", "technology", "us_news", "world_news",
               "health_tech", "running_weightlifting", "outdoor_activities"]}
    viable_topics, by_topic = _select_topics(stories, weights)

    # Simulate tracking all stories used across topic chapters
    all_used_ids = set()
    for topic in viable_topics:
        for s in by_topic.get(topic, [])[:5]:
            all_used_ids.add(s.id)

    assert len(all_used_ids) > 20, f"Expected >20 tracked IDs, got {len(all_used_ids)}"
    print(f"  Tracked {len(all_used_ids)} story IDs across all chapters")


def test_within_topic_dedup_same_study():
    """Two stories about the same study in the same topic should collapse."""
    from pipeline.dedup import _titles_match
    stories = [
        _make_story("Sleep loss leads to weight gain in new study", "longevity_health", 0.8, "ScienceDaily"),
        _make_story("Losing 80 minutes of sleep causes weight gain", "longevity_health", 0.7, "Columbia Medical"),
        _make_story("New mRNA vaccine boosts cancer immunity", "longevity_health", 0.6, "Nature"),
    ]
    # Simulate within-topic dedup
    clusters = []
    used = set()
    for i, s in enumerate(stories):
        if i in used:
            continue
        cluster = [s]
        used.add(i)
        for j in range(i+1, len(stories)):
            if j in used:
                continue
            if _titles_match(s, stories[j]):
                cluster.append(stories[j])
                used.add(j)
        clusters.append(max(cluster, key=lambda x: x.relevance_score))
    assert len(clusters) == 2, f"Expected 2 (sleep merged, cancer kept), got {len(clusters)}"
    print(f"  Within-topic dedup: {len(stories)} -> {len(clusters)} (sleep merged)")


def test_high_profile_topic_not_over_filtered():
    """Trump stories should not be completely filtered by dedup."""
    stories = [
        _make_story("Trump proposes 20 percent Hormuz toll", "us_news", 0.9),
        _make_story("Trump meets NATO leaders in Ankara", "world_news", 0.8),
        _make_story("Trump tax case dismissed by judge", "us_news", 0.7),
        _make_story("Oil prices surge after Trump Iran comments", "finance", 0.85),
        _make_story("Apple launches new AI chip", "technology", 0.6),
    ]
    weights = {t: _make_weight() for t in ["us_news", "world_news", "finance", "technology"]}
    topics, by_topic = _select_topics(stories, weights)
    # Trump stories are DIFFERENT events and should all survive
    all_stories = [s for t in by_topic.values() for s in t]
    trump_count = sum(1 for s in all_stories if 'trump' in s.title.lower())
    assert trump_count >= 3, f"Expected at least 3 Trump stories (different events), got {trump_count}"
    print(f"  High-profile topic: {trump_count} Trump stories survived (different events)")


def test_dedup_preserves_minimum_stories_per_topic():
    """After dedup, topics should retain at least 2 stories."""
    stories = [
        _make_story("Fed raises interest rates", "finance", 0.8),
        _make_story("Federal Reserve hikes rates by quarter point", "finance", 0.7),
        _make_story("Interest rate increase announced by Fed", "finance", 0.6),
        _make_story("Stock market drops on rate hike news", "finance", 0.5),
        _make_story("Bond yields rise after Fed decision", "finance", 0.4),
    ]
    deduped = _text_dedup_stories(stories)
    finance_stories = [s for s in deduped if s.topic == "finance"]
    assert len(finance_stories) >= 2, f"Expected at least 2 finance stories after dedup, got {len(finance_stories)}"
    print(f"  Minimum stories: {len(stories)} -> {len(finance_stories)} finance stories")


def test_podcast_episodes_filtered():
    from pipeline.scriptwriter import _is_podcast_episode
    assert _is_podcast_episode("AMA #398: GLP-1 and muscle mass")
    assert _is_podcast_episode("In this episode, we discuss weight loss")
    assert _is_podcast_episode("Key takeaway: Placebo effects are real")
    assert not _is_podcast_episode("FDA approves new weight loss drug")
    assert not _is_podcast_episode("Scientists discover new brain circuit")


def test_crime_blotter_filtered():
    from pipeline.scriptwriter import _is_crime_blotter
    # Should filter: local crime with no broader context
    assert _is_crime_blotter("Woman, 25, shot dead while attending adult-school class in East Oakland")
    assert _is_crime_blotter("Tuolumne County sheriff investigating 3-year-old girl's drowning as homicide")
    assert _is_crime_blotter("Man found dead in parking lot, police investigating")
    assert _is_crime_blotter("Police chase ends with suspect arrested on highway")
    assert _is_crime_blotter("Teen stabbed outside convenience store, suspect at large")
    # Should NOT filter: crime stories with broader context/trend
    assert not _is_crime_blotter("Mass shooting at festival kills 5, gun control debate intensifies")
    assert not _is_crime_blotter("FBI data shows rise in hate crimes across 15 states")
    assert not _is_crime_blotter("New legislation aims to reform police pursuit policies nationwide")
    assert not _is_crime_blotter("School shooting sparks renewed gun violence debate in Congress")
    # Should NOT filter: non-crime news
    assert not _is_crime_blotter("Fed raises interest rates by quarter point")
    assert not _is_crime_blotter("Apple launches new M5 chip at WWDC")


def test_anecdote_content_filtered():
    from pipeline.scriptwriter import _is_anecdote_content
    assert _is_anecdote_content("StoryCorps: A mother reflects on losing her son")
    assert _is_anecdote_content("My journey to recovery after cancer diagnosis")
    assert _is_anecdote_content("What it's like to live with chronic pain")
    assert not _is_anecdote_content("New study finds chronic pain affects 50 million Americans")
    assert not _is_anecdote_content("Cancer treatment breakthrough in clinical trial")


def test_newsletter_digest_filtered():
    from pipeline.scriptwriter import _is_podcast_episode
    assert _is_podcast_episode("July 2026 newsletter")
    assert _is_podcast_episode("Weekly roundup: the best stories this week")
    assert _is_podcast_episode("Monthly digest for subscribers")
    assert _is_podcast_episode("Call Her Daddy: w/ Esther Perel (Transcript)")
    assert not _is_podcast_episode("Esther Perel discusses cheating on Call Her Daddy")
    assert not _is_podcast_episode("Apple launches new AI features at WWDC")


def test_entity_resolution_in_dedup():
    """Dedup should treat 'Donald Trump' and 'Trump' as the same entity."""
    from pipeline.dedup import _titles_match
    from unittest.mock import MagicMock
    import json

    def make(title, entities):
        s = MagicMock()
        s.title = title
        s.topic = 'world_news'
        s.entities = json.dumps(entities)
        s.id = 1
        s.duplicate_of = None
        return s

    s1 = make("President Donald Trump cancels Iran strike", ["Donald Trump", "Iran"])
    s2 = make("Trump halts attack on Iran, deal pending", ["Trump", "Iran"])
    assert _titles_match(s1, s2), "Should match: same person (Trump) + same topic (Iran)"

    s3 = make("Saudi Crown Prince urges restraint", ["Saudi Crown Prince", "Iran"])
    s4 = make("MBS calls Trump about Iran war", ["MBS", "Trump", "Iran"])
    assert _titles_match(s3, s4), "Should match: MBS = Saudi Crown Prince"


def test_celebrity_real_estate_filtered():
    from pipeline.scriptwriter import _is_celebrity_real_estate
    # Should filter: celebrity real estate stories
    assert _is_celebrity_real_estate("Meg Ryan finds a buyer for her Hamptons estate")
    assert _is_celebrity_real_estate("Joy Behar Hamptons sale closes at $3.2 million")
    assert _is_celebrity_real_estate("Jennifer Lopez lists her $42 million Bel Air mansion")
    assert _is_celebrity_real_estate("Tom Brady's $17 million Miami estate hits the market")
    assert _is_celebrity_real_estate("Ellen DeGeneres sells Montecito home for $13.5 million")
    assert _is_celebrity_real_estate("Kylie Jenner buys $36.5 million estate in Hidden Hills")
    # Should NOT filter: non-real-estate stories
    assert not _is_celebrity_real_estate("Housing market shows signs of recovery")
    assert not _is_celebrity_real_estate("Fed raises interest rates by quarter point")
    assert not _is_celebrity_real_estate("Meg Ryan returns to Broadway in new play")
    assert not _is_celebrity_real_estate("Median home prices hit record in June")


def test_celebrity_real_estate_in_selection():
    """Celebrity real estate stories should be filtered from topic selection."""
    stories = [
        _make_story("Meg Ryan finds a buyer for her Hamptons estate", "real_estate", 0.7),
        _make_story("Housing starts rise sharply in June", "real_estate", 0.8),
        _make_story("FHA announces new down payment rules", "real_estate", 0.6),
        _make_story("Joy Behar Hamptons sale closes at $3.2 million", "real_estate", 0.5),
        _make_story("Commercial vacancy hits record high", "real_estate", 0.75),
    ]
    weights = {"real_estate": _make_weight()}
    topics, by_topic = _select_topics(stories, weights)
    all_titles = [s.title for t in by_topic.values() for s in t]
    assert "Meg Ryan finds a buyer for her Hamptons estate" not in all_titles
    assert "Joy Behar Hamptons sale closes at $3.2 million" not in all_titles
    assert "Housing starts rise sharply in June" in all_titles


def test_category_ordering_groups_topics():
    """Topics should be grouped by category, not interleaved."""
    stories = []
    for topic in ["world_news", "finance", "technology", "us_news", "ai_technology", "real_estate"]:
        for i in range(4):
            stories.append(_make_story(f"{topic} story {i}", topic, score=0.5 + i * 0.1))

    weights = {t: _make_weight(tier=i) for i, t in enumerate(
        ["world_news", "finance", "technology", "us_news", "ai_technology", "real_estate"])}
    topics, by_topic = _select_topics(stories, weights)

    from models.db import TOPIC_CATEGORY_DEFAULTS
    cats = [TOPIC_CATEGORY_DEFAULTS.get(t, "other") for t in topics]
    # Verify no category appears, disappears, then reappears
    seen = set()
    current = None
    for cat in cats:
        if cat != current:
            assert cat not in seen, f"Category '{cat}' reappears after leaving (order: {cats})"
            seen.add(cat)
            current = cat


if __name__ == "__main__":
    test_select_topics_with_many_topics()
    test_select_topics_with_few_topics()
    test_select_topics_filters_junk()
    test_dedup_clusters_similar_titles()
    test_dedup_preserves_different_stories()
    test_dedup_cross_topic_precision()
    test_dedup_merges_same_event_cross_topic()
    test_within_topic_dedup_same_study()
    test_high_profile_topic_not_over_filtered()
    test_dedup_preserves_minimum_stories_per_topic()
    test_personal_blog_filtered()
    test_podcast_episodes_filtered()
    test_product_reviews_filtered()
    test_used_story_ids_tracks_all_chapters()
    test_celebrity_real_estate_filtered()
    test_celebrity_real_estate_in_selection()
    print("All story selection tests passed")
