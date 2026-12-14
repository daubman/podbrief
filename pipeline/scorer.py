import json
import re
from sqlalchemy.orm import joinedload
from models.db import get_session, Story, TopicWeight, UserPreference, UserStoryScore, Entity


from pipeline.entities import get_topic_labels as _get_topic_labels
from pipeline.llm import llm_complete, llm_complete_json, has_llm_key
from pipeline import progress as prog
from pipeline.progress import log
from pipeline.llm_usage import tagged

BATCH_SIZE = 20

_known_entities_cache = None


def _get_known_entities():
    """Build lookups for entity enrichment.

    Returns (by_display, by_word):
    - by_display: {display_name: canonical} for exact matching
    - by_word: {single_word: canonical} for standalone word matching (e.g. "Navy" -> "us navy")

    Excludes source names. Includes orgs, people, products, and important places
    (those with home_topic set, indicating topical significance).
    """
    global _known_entities_cache
    if _known_entities_cache is not None:
        return _known_entities_cache
    try:
        session = get_session()
        entities = session.query(Entity).filter(
            Entity.mention_count >= 3,
            Entity.entity_type.in_(["organization", "person", "product", "place"]),
        ).all()
        from models.db import Source
        source_names = {src.name.lower() for src in session.query(Source).all()}
        source_words = set()
        for sn in source_names:
            for word in sn.split():
                if len(word) >= 3:
                    source_words.add(word)

        by_display = {}
        by_word = {}
        for e in entities:
            display = e.display_name or e.canonical
            if len(display) < 4:
                continue
            if display.lower() in source_names or display.lower() in source_words:
                continue
            if e.entity_type == "place":
                continue
            if not display[0:1].isupper():
                continue
            by_display[display] = e.canonical

        # A few place-like entities that are topically significant enough to enrich
        _topical_places = {"Middle East", "Wall Street", "Silicon Valley", "Gaza", "West Bank", "Capitol Hill"}
        for name in _topical_places:
            for e in entities:
                if (e.display_name or "") == name:
                    by_display[name] = e.canonical
                    break

        # Build single-word lookup from aliases for standalone matching
        from pipeline.entities import ENTITY_ALIASES
        for variant, canonical in ENTITY_ALIASES.items():
            # Find short aliases that map to multi-word canonicals
            # e.g. if "navy" isn't an alias, add words from display names
            pass  # aliases already handled by resolve_entity

        # Build word lookup from single-word entities that aren't places
        # This catches standalone mentions like "Boeing", "Senate", "Taliban"
        _ambiguous_words = frozenset({
            "ring", "snap", "swift", "move", "field", "spot", "block",
            "shell", "link", "mark", "lead", "stock", "bond", "share",
            "trade", "fund", "spring", "stone", "blade", "storm",
        })
        for e in entities:
            if e.entity_type == "place":
                continue
            display = e.display_name or e.canonical
            if ' ' not in display and len(display) >= 4 and display[0:1].isupper():
                if display.lower() not in source_words and display.lower() not in _ambiguous_words:
                    by_word[display] = e.canonical
            # For people, also add last name as a standalone word match
            # so "Zelensky" matches even when the LLM writes "Zelenskyy"
            if e.entity_type == "person" and ' ' in display:
                last_name = display.split()[-1]
                if len(last_name) >= 5 and last_name[0:1].isupper():
                    if last_name.lower() not in source_words:
                        by_word[last_name] = e.canonical
        # Also add common plural/variant forms that resolve to known entities
        _extra_words = {
            "Republicans": "republican party", "Republican": "republican party",
            "Democrats": "democratic party", "Democratic": "democratic party",
            "Houthis": "houthi", "Navy": "us navy",
        }
        for word, canonical in _extra_words.items():
            ent = session.query(Entity).filter_by(canonical=canonical).first()
            if ent and ent.mention_count >= 1:
                by_word[word] = canonical

        session.close()
        _known_entities_cache = (by_display, by_word)
    except Exception:
        _known_entities_cache = ({}, {})
    return _known_entities_cache


def _is_token_run(needle_tokens, hay_tokens):
    """Is `needle_tokens` a contiguous run of whole words inside `hay_tokens`?

    "charles" is a token run of "king charles iii" and must be suppressed.
    "ai" is NOT a token run of "ukraine" - a naive substring test says it is,
    which would delete a legitimate entity from a story that also mentions
    Ukraine. Same for "china" against "south china sea": that IS a token run,
    so China is suppressed only when the LONGER name is the one carrying it,
    which is the intended behaviour for a name the word lookup INVENTED.
    """
    n, h = len(needle_tokens), len(hay_tokens)
    if not n or n >= h:
        return False
    return any(hay_tokens[i:i + n] == needle_tokens for i in range(h - n + 1))


def _display_entities(session, entities):
    """Swap raw extracted names for the entity's maintained display_name.

    Extraction stores whatever casing the source used, so chips rendered 'ivf'
    on one story and 'IVF' on the next (flagged 2026-09-30). display_name is
    the curated form. Unknown names keep their raw text - resolve_entity maps
    every form to the same canonical either way, so preference learning is
    unchanged.
    """
    from models.db import Entity
    from pipeline.entities import resolve_entity
    names = [e.get("name") if isinstance(e, dict) else str(e) for e in entities]
    canon = {n: resolve_entity(n) for n in names}
    rows = session.query(Entity).filter(
        Entity.canonical.in_({c for c in canon.values() if c})).all()
    disp = {r.canonical: r.display_name or r.canonical for r in rows}
    out = []
    for e, n in zip(entities, names):
        d = disp.get(canon.get(n))
        if isinstance(e, dict):
            e = dict(e, name=d or n)
        else:
            e = d or n
        out.append(e)
    return out


def _enrich_missed_entities(entities, title, summary):
    """Add known named entities found in the title or summary but missed by the LLM."""
    import re as _re
    from pipeline.entities import (dedupe_entities, disambiguate_entities,
                                   resolve_entity)
    # Settle ambiguous acronyms FIRST, while the story text is still in hand -
    # "ICE to buy MarketAxess" is the exchange, not the immigration agency, and
    # resolve_entity cannot know that from the string alone.
    entities = dedupe_entities(disambiguate_entities(entities, title, summary))
    resolved = {resolve_entity(e) for e in entities}
    by_display, by_word = _get_known_entities()
    text = title + " " + (summary or "")

    # Exact display name matching (multi-word entities)
    for display_name, canonical in by_display.items():
        if canonical in resolved:
            continue
        if display_name not in text:
            continue
        # WORD BOUNDARIES ON EVERY NAME, not only the short ones. The length
        # gate meant any display name of 6+ characters was matched by a plain
        # substring test, so "Charles" matched inside "King Charles III",
        # "Charleston schools" and "Charles Darwin University" - three separate
        # stories on 09-10, 09-11 and 09-14 carried a bare "Charles" that is not
        # a person in the story at all.
        if not _re.search(r'(?<![a-zA-Z])' + _re.escape(display_name) + r'(?![a-z])', text):
            continue
        # And the same token guard the single-word branch already has. Without
        # it this branch appended "King Charles" beside "King Charles III" and
        # "Harry, Duke of Sussex" beside "Prince Harry" - redundant names that
        # split one person's mentions across several entities (35 mentions of
        # the monarch were spread over four) and inflate the entity OVERLAP that
        # `_days_running` and `_cross_day_grouping` threshold on.
        # TOKEN membership, not substring. A substring test is catastrophically
        # loose: "AI" is inside "Ukraine", "China" is inside "South China Sea",
        # "Seattle" is inside "Seattle Times" - and the first two are entities a
        # story legitimately carries alongside the longer name. Match the guard
        # the single-word branch already uses, which splits on whitespace.
        low_d = display_name.lower()
        d_tokens = low_d.split()
        if any(e.lower() != low_d
               and _is_token_run(d_tokens, e.lower().split())
               for e in entities):
            continue
        entities.append(display_name)
        resolved.add(canonical)

    # Standalone word matching (single words like "Navy", "Congress", "Senate")
    for word, canonical in by_word.items():
        if canonical in resolved:
            continue
        pattern = r'(?<![a-zA-Z])' + _re.escape(word)
        # Allow trailing duplicate letter (Zelensky matches Zelenskyy)
        if word[-1:].isalpha():
            pattern += word[-1] + '?'
        pattern += r'(?![a-z])'
        if not _re.search(pattern, text):
            continue
        # A single word that is already a TOKEN of an entity we are carrying is
        # that entity, not a second subject. "Taylor" matched the word lookup on
        # both "Taylor Haylett" (a person in a pension story) and "Taylor Farms"
        # (a grower in a cyclospora outbreak), and was appended beside each -
        # a bare forename shared across two unrelated stories, which is the
        # generic-overlap shape that manufactures a false prior.
        #
        # Only the ALREADY-PRESENT list is consulted, so this suppresses a
        # redundant token and never merges two entities the model deliberately
        # emitted: "Trump" beside "Trump Media" is the person and the company,
        # and neither is dropped because the model supplied both itself.
        low = word.lower()
        if any(low in e.lower().split() and e.lower() != low for e in entities):
            continue
        entities.append(word)
        resolved.add(canonical)

    # Dedupe AGAIN, after the enrichment has appended. The pass at the top of
    # this function only sees what the LLM returned; everything the word lookup
    # adds below it was never deduped, so a forename could be appended beside
    # the full name it came from - and appended twice. Both episodes of
    # 2026-09-11 shipped ["Taylor Haylett", ..., "Taylor", "Taylor"] on a pension
    # story and ["Taylor Farms", ..., "Taylor", "Taylor"] on a cyclospora
    # outbreak. That is not cosmetic: entity OVERLAP is the quantity
    # `_days_running` and `_cross_day_grouping` threshold on, and a bare forename
    # shared between a pension story and a food-safety story is exactly the
    # generic-overlap mechanism that manufactures a false prior.
    #
    # Blocked names are dropped here too. The blocklist prevented Entity ROWS
    # from being created but never stopped the string being stored on the story,
    # so "AI" still reached the UI as a chip on three stories today, still
    # counted toward entity overlap, and could still collect a preference.
    from pipeline.entities import _get_blocked_entities, normalize_entity
    entities = dedupe_entities(entities)
    try:
        blocked = _get_blocked_entities()
        entities = [e for e in entities if normalize_entity(e) not in blocked]
    except Exception:
        pass
    return entities



# Mass at which we are half-confident. One explicit thumbs (0.05) gets there;
# a single listen (0.001) does not, which is the point.
PREF_HALF_MASS = 0.05
# Keeps the output in the range _compute_preference_boost's coefficients were
# tuned against, so this change alters the SHAPE of preference strength without
# silently rescaling every boost in the pipeline.
PREF_SCALE = 0.08


def _pref_strength(score, mass):
    """Direction x confidence, instead of a mean that cheap signals dilute.

    Signal magnitudes differ by design: an explicit thumbs moves an entity 0.05,
    an implicit listen 0.001. Averaging them let volume beat weight - one
    thumbs-up plus twenty listens scored 0.0033 where the bare thumbs-up scored
    0.05, so acting on a recommendation made the system believe in it 15x LESS.

    direction = score / mass  in [-1, 1]: which way the evidence points, and how
                consistently. Equal thumbs up and down cancel to 0 rather than
                averaging to a confident-looking small number.
    confidence = mass / (mass + K): how much evidence there is at all,
                saturating so no single dimension can run away.
    """
    if not mass:
        return 0.0
    direction = max(-1.0, min(1.0, score / mass))
    confidence = mass / (mass + PREF_HALF_MASS)
    return direction * confidence * PREF_SCALE


def _compute_preference_boost(story, pref_map, watched_entities, parent_cache, children_cache=None):
    """Calculate total preference boost for a story based on learned preferences."""
    from pipeline.entities import resolve_entity

    boost = 0.0
    if story.source:
        src_pref = pref_map.get(("source", story.source.name.lower()), 0)
        boost += src_pref * 0.15
        # A FOLLOWED source is an explicit "put this publisher in my feed"
        # decision - the accumulated-rating path above cannot express it (its
        # coefficient tops out near +0.01, far under FEED_MIN_SCORE gaps).
        # Flat, positive-direction only, and deliberately below a watched
        # entity's +0.4: "interesting publisher" is a looser signal than
        # "this entity". At +0.20 a homelab post needs base ~0.25 to surface,
        # so the genuinely thin entries still stay out.
        if (pref_map.get(("followed_source", story.source.name.lower()), 0)
                > 0):
            boost += 0.20
    topic_pref = pref_map.get(("topic", story.topic), 0)
    boost += topic_pref * 0.1
    # content_class carries what topics cannot: "routine non-local crime"
    # spans us_news/local_news/other topics but is one kind of story to the
    # listener. _pref_strength tops out at 0.08, so the coefficient is sized
    # to land a confident dislike at about -0.3 - below the 0.5 feed cutoff
    # but above the 0.4 floor, so a thin pool can still resurface it.
    from pipeline.geo_scope import routine_crime_tag
    crime_pref = pref_map.get(("content_class", "routine_crime"), 0)
    if crime_pref and routine_crime_tag(story.title, story.summary):
        boost += crime_pref * 4.0
    if story.entities:
        try:
            ents = json.loads(story.entities) if isinstance(story.entities, str) else story.entities
            for ent in (ents or []):
                resolved = resolve_entity(ent)
                ent_pref = pref_map.get(("entity", resolved), 0)
                concept_pref = pref_map.get(("concept", resolved), 0)
                if ent_pref:
                    boost += ent_pref * 0.1
                if concept_pref:
                    boost += concept_pref * 0.15
                if resolved in watched_entities:
                    boost += 0.4
                # Child -> parent propagation (e.g. story about Starlink boosts from SpaceX pref)
                parent_canonical = parent_cache.get(resolved)
                if parent_canonical:
                    parent_pref = pref_map.get(("entity", parent_canonical), 0)
                    if parent_pref:
                        boost += parent_pref * 0.05
                # Parent -> children propagation (e.g. story about OpenAI boosts from Altman pref)
                if children_cache:
                    for child in children_cache.get(resolved, []):
                        child_pref = pref_map.get(("entity", child), 0)
                        if child_pref:
                            boost += child_pref * 0.03
        except Exception:
            pass
    return boost


# Niche topics and the generic topic that swallows them. Reclassifying a story
# from a child into its parent loses the specificity the source already
# established, and routes it to listeners who subscribed to the parent only.
#
# This is about which topic SWALLOWS which, not about the category taxonomy.
# `relationships` is not taxonomically under `longevity_health` - they sit in
# different categories - but a relationships story containing the word "health"
# gets voted into longevity_health all the same, and that is the drain this map
# exists to stop.
#
# The health cluster was added 2026-09-14 after measuring where each thin
# topic's own sources' stories actually land. All 39 stories that moved since
# 09-01 were judged, counting how many the guard would correctly KEEP against
# how many it would wrongly hold:
#
#   sex_sexuality          9 moved, 9 belong in sex_sexuality   keeps 9, costs 0
#                          "World Sexual Health Day", "male sexual dysfunction",
#                          "sex education from childhood" - all read as "health"
#   health_tech           17 moved, 17 are INDUSTRY news        keeps 17, costs 0
#                          HHS grants, Medicaid audits, FTC antitrust, the No
#                          Surprises Act - policy and business stories landing
#                          in a consumer-health chapter
#   running_weightlifting  7 moved, 5 belong in running         keeps 5, costs 2
#   relationships          6 moved, 4 belong in relationships    keeps 4, costs 2
#
# Net: 35 misroutes prevented against 4 stories wrongly held. The four are a
# Baker's cyst explainer, a sunscreen/skin-cancer piece, peanut allergies, and
# marriage vs heart disease - genuinely general health.
#
# The asymmetry is what makes this worth it. A wrongly-held story is still
# narrated, just under a slightly-off chapter heading, and BOTH listeners
# subscribe to all four topics. A wrongly-widened story drains a topic that is
# already starved into one carrying 228 stories a week.
#
# THE JUDGEMENT WAS VALIDATED, not asserted. Hand labels were written to disk
# before any judge output was read (94.9% against the final consensus), then the
# 39 were judged three ways: Gemma on :9931, Gemma again with the two options
# PRESENTED IN THE OPPOSITE ORDER (0 of 37 decided answers flipped, so no
# position bias), and qwen3.8:27b-mlx on :11434 with the order randomised per
# story. All three runs agree on every decided story - zero disagreements.
# The second family matters: judging Gemma's own routing with Gemma is the
# self-agreement circularity that made relevance score +0.0pp for months.
#
# Worth noting what the agreement MEANS. Gemma itself routed these stories into
# longevity_health in production, and Gemma asked directly puts 35 of 39 back in
# the source topic. The model is not wrong about the topic; it is wrong because
# of how the scorer asks. Same shape as "the batch is the problem, not the
# prompt".
#
# DELIBERATELY NOT ADDED, despite being the same shape:
#   glp1_weight_loss, muscle_building - structurally children of
#     longevity_health, but zero measured benefit (1 and 0 moves) and that one
#     glp1 move was CORRECT. Adding a guard on no evidence of benefit is the
#     documented way to make a system more conservative rather than more
#     discriminating. Revisit if the new Google News GLP-1 supply changes it.
#   parenting_family -> longevity_health - the single biggest mover at 21, and
#     the guard would be WRONG on all of them: they are NYT Well general-health
#     stories (magnesium for sleep, pig kidney transplant, balance training as
#     you age). The fault was that NYT Well was registered under
#     parenting_family at all. Fixed at the source, not here.
#   personal_finance_fire -> finance - the moves are defensible; A Wealth of
#     Common Sense is a markets blog more than a FIRE blog.
GENERIC_PARENT = {
    "homelab": "technology",
    "cybersecurity": "technology",
    "wearables": "technology",
    "gaming": "technology",
    "ai_technology": "technology",
    # Measured 2026-09-28 over 72h of entity-vote moves: solar_energy ->
    # technology ran 4 times and was wrong on all 4 (anti-solar meme
    # rebuttal, DIY plug-in solar, UK micro-cracks, CT no-permit solar).
    # The parent map did not cover it because solar's taxonomy parent is
    # 'energy', not technology. Both listeners flagged the two that
    # narrated that morning as wrong_topic.
    "solar_energy": "technology",
    # Measured 2026-09-29 over 72h of moves OUT of glp1_weight_loss: at least
    # four GLP-1 stories (Mounjaro-birth-control, GLP-1-for-OSA, a regulator
    # study, youth nutritional deficiencies) drained into the generic health
    # topic and one narrated as wrong_topic. glp1's taxonomy parent is
    # 'health'; the dedicated topic IS the niche - treat longevity_health as
    # its generic parent so moves out are blocked in both branches.
    "glp1_weight_loss": "longevity_health",
    "sex_sexuality": "longevity_health",
    "health_tech": "longevity_health",
    "running_weightlifting": "longevity_health",
    "relationships": "longevity_health",
}



# The topic stage: a SECOND call over the same batch that does one job.
#
# Measured 2026-09-15 on 150 real stories against the combined prompt, judged by
# a different model family with the arms randomised and blind: the dedicated
# prompt routes **+12.7pp** better (18 of 19 disagreements) and produces **1**
# niche-into-technology widening against the combined prompt's **10**. Those
# widenings are the exact failure `GENERIC_PARENT` exists to undo after the
# fact; this prompt does not make them in the first place.
#
# It is affordable ONLY because it shares a cached prefix with the scorer call.
# The scorer prompt is `Stories:\n{json}\n\n{instructions}` for this reason, and
# the JSON here must be byte-identical to the scorer's or the prefix misses and
# the call costs a full re-prefill (~68s a batch instead of ~11s of decode).
TOPIC_STAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "stories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "topic": {"type": "string"},
                },
                "required": ["id", "topic"],
            },
        }
    },
    "required": ["stories"],
}


def _topic_stage(stories_json, topic_labels):
    """Route a batch to topics with a prompt that does nothing else.

    `stories_json` must be the SAME string the scorer call used - that is the
    cached prefix. Returns {story_id: topic_key}, empty on any failure, so a
    broken stage falls back to the scorer's own `better_topic` rather than
    costing the batch.
    """
    import os
    # DEFAULT OFF. The cached shape this was designed for does not exist: moving
    # the story block before the instructions - wording byte-identical - broke
    # the scorer's other outputs (entity Jaccard 0.47 against a 0.91 noise
    # floor). So this call pays a full re-prefill, ~96s on a 20-story batch,
    # which is +49% on scoring for +12.7pp routing accuracy. That trade is the
    # operator's to make, not a default.
    if os.getenv("SCORER_TOPIC_STAGE", "0").strip() != "1":
        return {}
    prompt = f"""Stories:
{stories_json}

Route each story to exactly one topic.

Available topics:
{chr(10).join('- ' + v for v in topic_labels.values())}

The SOURCE's declared topic is evidence you should respect: a Phoronix article is
homelab content by virtue of being on Phoronix, whatever its title looks like.
You may NARROW a topic (technology -> ai_technology) but never widen homelab,
cybersecurity, wearables, gaming or ai_technology into plain technology.
us_news, world_news and local_news are GEOGRAPHIC buckets, not subjects.
Sports results and celebrity personal life belong in Sports and Entertainment.

Return the topic LABEL exactly as written in the list above."""
    try:
        result = llm_complete_json(prompt, schema=TOPIC_STAGE_SCHEMA,
                                   max_tokens=1500, temperature=0)
    except Exception as e:
        log(f"[Scorer] topic stage failed ({type(e).__name__}: {e}); "
            f"falling back to better_topic")
        return {}
    label_to_key = {v.lower(): k for k, v in topic_labels.items()}
    out = {}
    for item in (result.get("stories") or []):
        sid, lab = item.get("id"), (item.get("topic") or "").strip()
        if sid is None or not lab:
            continue
        key = label_to_key.get(lab.lower())
        if not key:
            key = lab.lower().replace(" ", "_").replace("&", "and").strip(",")
        if key in topic_labels:
            out[sid] = key
    return out


def _reclassify_topic(story, entities, better_topic, home_topic_cache):
    """Decide if a story should move to a different topic. Returns new topic or None."""
    from pipeline.entities import resolve_entity

    label_to_key = {v.lower(): k for k, v in _get_topic_labels().items()}
    # local_news was in this set from 2026-07-29 ("local should only come from
    # location-based sources") until the 2026-09-25 local-routing experiment
    # measured the cost: 41 of 59 local-sourced stories were wrongly drained
    # out and the guard blocked every repair. LLM suggestions may now route
    # into local_news; entity home_topic votes still cannot (GEOGRAPHIC below).
    no_reclassify_into = set()

    # Labels the scorer invents that are not taxonomy topics ("Crime",
    # "Health"). Only unambiguous landings are mapped; everything else still
    # falls through to the Unmapped log line.
    _BETTER_TOPIC_ALIASES = {
        "crime": "us_news",
        "politics": "us_news",
        "world politics": "world_news",
        "international news": "world_news",
        "health": "longevity_health",
        "mental health": "longevity_health",
        "business": "finance",
        "personal finance": "personal_finance_fire",
        "ai": "ai_technology",
        "robotics": "technology",
        "tech": "technology",
        "science": "science_discovery",
        "climate": "climate_environment",
        "space": "space_astronomy",
        "education": "education_edtech",
        "celebrity": "entertainment",
        "celebrity news": "entertainment",
        "military": "us_news",
        "defense": "us_news",
        "defense tech": "us_news",
        "environment": "climate_environment",
        "environmental science": "climate_environment",
        "environment & climate": "climate_environment",
        "energy": "climate_environment",
        "energy & environment": "climate_environment",
        # Label is "Relationships & Psychology" - the model suggests the
        # second half alone often enough to earn the alias.
        "psychology": "relationships",
        # "Fashion" is invented by the model; the real label is
        # "Beauty & Aesthetics" and that is where clothing stories land.
        "fashion": "beauty_aesthetics",
        # "Smart Home" is invented for what is homelab content.
        "smart home": "homelab",
    }

    # LLM-suggested reclassification
    if better_topic:
        key = better_topic.lower()
        # Accept either the label ("Longevity & Health") or the raw key
        # ("longevity_health") - the model returns both shapes.
        new_topic = label_to_key.get(key)
        if not new_topic and key.replace(" ", "_") in _get_topic_labels():
            new_topic = key.replace(" ", "_")
        if not new_topic:
            new_topic = _BETTER_TOPIC_ALIASES.get(key)
        if not new_topic:
            # Silently dropping these hid a whole class of routing failure: we
            # could not tell a model that suggested nothing from one that
            # suggested a topic we do not have a mapping for.
            log(f"[Scorer] Unmapped better_topic {better_topic!r} for "
                f"'{story.title[:45]}' (currently {story.topic})")
        # A source's declared topic is EVIDENCE the scorer does not have. A
        # Phoronix article is homelab content by virtue of being on Phoronix; the
        # model sees only a title and reasonably calls "Linux's IO_uring Sees
        # Some Crazy Patches" technology. Letting it widen a niche topic into its
        # generic parent throws that evidence away, and it lands the story in
        # somebody's feed who never asked for it: one listener subscribes to technology
        # but NOT homelab or cybersecurity, and thumbed down io_uring patches and
        # an Ubuntu installer bug on 2026-09-12 for exactly this reason.
        #
        # Measured over stories since 08-25: homelab -> technology is 141 moves,
        # the fourth largest reclassification in the system, and 26 of Phoronix's
        # 27 stories made it. 12% of that listener's narrated technology stories came
        # from a niche source topic. It also hollowed out homelab itself, leaving
        # it to the Reddit feeds while every editorial source drained away.
        #
        # Only WIDENING is blocked. technology -> ai_technology (275 moves) is a
        # narrowing and still allowed, as is homelab -> entertainment for a
        # HowToGeek piece about Netflix.
        if (new_topic and GENERIC_PARENT.get(story.topic) == new_topic):
            log(f"[Scorer] Kept '{story.title[:40]}' in {story.topic} "
                f"(declined to widen into {new_topic})")
            return None
        # Public-health news read off the world desk kept landing in the
        # personal-health topic: an NHS trust apology, Fiji's HIV emergency
        # and CDC measles-death reporting all moved world_news ->
        # longevity_health in 72h, and the Fiji story narrated as a
        # wrong_topic flag on 2026-09-29. World-health-system stories are
        # news first; a world_news story the model calls "Health" stays put.
        if new_topic == "longevity_health" and story.topic == "world_news":
            log(f"[Scorer] Kept '{story.title[:40]}' in world_news "
                f"(health news stays news)")
            return None
        if new_topic and new_topic != story.topic and new_topic not in no_reclassify_into:
            entity_home_match = any(
                home_topic_cache.get(resolve_entity(ent)) == story.topic
                for ent in entities
            )
            if entity_home_match:
                log(f"[Scorer] Kept '{story.title[:40]}' in {story.topic} (entity home_topic)")
                return None
            log(f"[Scorer] Reclassified '{story.title[:40]}' from {story.topic} to {new_topic}")
            return new_topic

    # Entity home_topics cannot decide geography. us_news and world_news are
    # geographic buckets, not subject ones, and 249 entities carry one of them as
    # a home_topic - so a US politics story that mentions Israel gets voted into
    # world_news, and a world story that mentions Congress gets voted into
    # us_news. Both were flagged by the listener as wrong_topic:
    #   "Progressives Condemn Pick of Pro-Israel Democrat" -> world_news (wrong)
    #   "Harald V, Norway's King ... Dies"                 -> us_news    (wrong)
    GEOGRAPHIC = {"us_news", "world_news", "local_news"}

    # Proactive: entity home_topics unanimously disagree with current topic
    if entities:
        entity_homes = set()
        entity_agrees = False
        for ent in entities:
            ht = home_topic_cache.get(resolve_entity(ent))
            if ht and ht == story.topic:
                entity_agrees = True
            elif ht and ht != story.topic:
                entity_homes.add(ht)
        if len(entity_homes) == 1 and not entity_agrees:
            suggested = entity_homes.pop()
            if suggested in GEOGRAPHIC or story.topic in GEOGRAPHIC:
                log(f"[Scorer] Not moving '{story.title[:40]}' "
                    f"{story.topic} -> {suggested}: entity home_topics cannot "
                    f"determine geography")
                return None
            # Same widening rule as the better_topic branch above, and this
            # branch is where it actually leaked: `linux` carries
            # home_topic=technology, so a Phoronix kernel story with no
            # homelab-homed entity was voted unanimously into technology even
            # after better_topic was blocked. 15 of 93 homelab-source stories
            # still widened this way in the two days after that guard shipped.
            if GENERIC_PARENT.get(story.topic) == suggested:
                log(f"[Scorer] Kept '{story.title[:40]}' in {story.topic} "
                    f"(entity home_topic would widen it into {suggested})")
                return None
            if suggested not in no_reclassify_into:
                log(f"[Scorer] Reclassified '{story.title[:40]}' from {story.topic} to {suggested} (entity home_topic)")
                return suggested

    return None


def _local_region():
    """The home-region description the scorer routes local_news against.

    Install-level because scoring is SHARED across listeners (they typically
    share a household). Configure with PODBRIEF_LOCAL_REGION, a prose phrase
    like "Massachusetts and New England, especially greater Boston".
    """
    import os
    return os.getenv("PODBRIEF_LOCAL_REGION",
                     "the listeners' home region and state")


ENRICHMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "stories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "score": {"type": "number"},
                    "entities": {"type": "array", "items": {"type": "string"}},
                    "summary": {"type": "string"},
                    "duplicate_of": {"type": ["integer", "null"]},
                    "better_topic": {"type": ["string", "null"]},
                    "secondary_topic": {"type": ["string", "null"]},
                    "entity_relationships": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "child": {"type": "string"},
                                "parent": {"type": "string"},
                                "type": {"type": "string"},
                            },
                            "required": ["child", "parent"],
                        },
                    },
                },
                "required": ["id", "score", "entities", "summary", "duplicate_of", "better_topic", "secondary_topic"],
            },
        },
    },
    "required": ["stories"],
}


THIN_SUMMARY_WORDS = 20

# Feeds whose summaries run ~25-40 words - above THIN_SUMMARY_WORDS, so the
# thin-summary backfill never fired and every story scored and narrated
# headline-only (NPR World 0/18 stories with a body, measured 2026-11-14;
# NPR News ~0/8 same week). These hosts have a reliable fetch path
# (npr.org -> text.npr.org via _rewrite_host_url), so for them the thin bar
# is raised to _SHORT_FEED_WORDS.
_FETCHABLE_SHORT_FEED_HOSTS = ("npr.org", "pbs.org", "musically.com")
_SHORT_FEED_WORDS = 80


def _fetchable_short_feed(url):
    from urllib.parse import urlparse
    host = urlparse(url).netloc.lower()
    return any(host == h or host.endswith("." + h)
               for h in _FETCHABLE_SHORT_FEED_HOSTS)


def _backfill_thin_summaries(batch, max_workers=6):
    """Fetch article text for stories whose feed summary is too thin to score on.

    Returns the batch with thin summaries replaced by fetched article text.
    Cached on Story.content so a story is only ever fetched once. Never raises:
    a failed fetch leaves the story exactly as it was.
    """
    import concurrent.futures
    from models.db import get_session, Story

    thin_ids = []
    maybe_short_feed = []
    for item in batch:
        sid, _title, summary, _topic = item[0], item[1], item[2], item[3]
        words = len((summary or "").split())
        if words < THIN_SUMMARY_WORDS:
            thin_ids.append(sid)
        elif words < _SHORT_FEED_WORDS:
            maybe_short_feed.append(sid)
    if not thin_ids and not maybe_short_feed:
        return batch

    session = get_session()
    try:
        if maybe_short_feed:
            for sid, url in session.query(Story.id, Story.url).filter(
                    Story.id.in_(maybe_short_feed)).all():
                if url and _fetchable_short_feed(url):
                    thin_ids.append(sid)
        if not thin_ids:
            return batch
        rows = {r.id: r for r in session.query(Story).filter(Story.id.in_(thin_ids)).all()}
        from pipeline.article_cache import (
            MAX_ATTEMPTS, fetch_only, read_cached, store_many)

        # read_cached covers BOTH the new compressed column and the legacy
        # Story.content rows this function used to write.
        cached = {}
        for sid, r in rows.items():
            body = read_cached(r)
            if body:
                cached[sid] = body
        need = [(sid, rows[sid].url) for sid in thin_ids
                if sid in rows and rows[sid].url and sid not in cached
                and (rows[sid].article_attempts or 0) < MAX_ATTEMPTS]

        fetched = {}
        if need:
            def _fetch(pair):
                sid, url = pair
                return sid, fetch_only(url, story_id=sid)   # (text, transient)

            # The fetch runs in threads and touches no session; the write happens
            # here on the main thread, because a Session is not thread-safe.
            results = {}
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                for sid, outcome in pool.map(_fetch, need):
                    text, _transient = outcome
                    results[sid] = outcome
                    # The scorer's own quality bar for USING the text. The full
                    # body is stored regardless - a 30-word extract is useless
                    # for scoring but is still the real input to record.
                    if text and len(text.split()) >= THIN_SUMMARY_WORDS:
                        fetched[sid] = text
            store_many(session, results, rows=rows)
            session.commit()
        if fetched or cached:
            log(f"[Scorer] Thin summaries: {len(cached)} from cache, "
                f"{len(fetched)} fetched, {len(need) - len(fetched)} unavailable")

        have = {**cached, **fetched}
    finally:
        session.close()

    if not have:
        return batch

    out = []
    for item in batch:
        sid = item[0]
        if sid in have:
            item = list(item)
            item[2] = have[sid]
            item = tuple(item)
        out.append(item)
    return out


@tagged("scoring", "scorer")
def _score_batch_enriched(batch):
    """Score stories and extract entities, clean summaries, and duplicates in one LLM call.
    Uses JSON Schema grammar enforcement for guaranteed valid output."""
    # Many feeds ship a headline and a link and nothing else - Hacker News (582
    # stories since 08-20, median summary ZERO words), the Google News search
    # feeds, Ars Technica, Science Magazine. 22 of 125 sources are majority-thin,
    # covering ~1800 stories. Scoring those from a headline alone means the model
    # invents the "clean summary" it is asked to produce, and extracts entities
    # from six words of title.
    #
    # Fetch the article once, store it on Story.content, and reuse it forever.
    batch = _backfill_thin_summaries(batch)
    topic_labels = _get_topic_labels()
    story_list = []
    for item in batch:
        sid, title, summary, topic = item[:4]
        source_name = item[4] if len(item) > 4 else ""
        # Strip trailing " - Publication Name" from Google News titles
        clean_title = re.sub(r'\s+[-–]\s+[A-Z][A-Za-z\s.&\']+$', '', title).strip()
        if len(clean_title) < 15:
            clean_title = title
        # 200 chars is enough for a real feed summary but discards the article
        # text backfilled for thin sources, which is the whole point of fetching
        # it. Give the fetched text room to be useful.
        limit = 1200 if len((summary or "").split()) > THIN_SUMMARY_WORDS else 200
        entry = {"id": sid, "title": clean_title, "summary": (summary or "")[:limit],
                 "topic": topic_labels.get(topic, topic)}
        if source_name:
            entry["source"] = source_name
        story_list.append(entry)

    try:
        from pipeline.prompt_manager import get_prompt
        scorer_preamble, _, _ = get_prompt("scorer",
            "Analyze each story for a daily news podcast.")
        # DATA FIRST, TASK LAST. The wording below is unchanged - only the
        # order moved - so that a second call over the SAME batch shares a
        # cacheable prefix with this one. Measured 2026-09-15: with an
        # identical leading block, a second call over the same stories
        # prefills in 5.1s instead of 32.4s (cached_tokens 1428 of 1442).
        # Without this the extra topic call costs a full ~68s re-prefill.
        scorer_prompt = f"""{scorer_preamble} For each story, provide:

1. **score**: 0.0 to 1.0 based on timeliness, significance, and uniqueness
2. **entities**: 4-6 key entities. Extract ALL named entities first (people, organizations, places, specific programs/products mentioned by name), then add 1-2 subject concepts in lowercase. Read the SUMMARY carefully for names not in the title. Examples:
   - "Ukraine strikes Russian rocket factory" with summary mentioning Zelenskyy, Samara, Roscosmos -> ["Volodymyr Zelenskyy", "Roscosmos", "Samara", "Ukraine", "Russia", "cruise missiles"]
   - "FDA approves new Alzheimer's drug from Eli Lilly" -> ["FDA", "Eli Lilly", "alzheimer's disease", "drug approval"]
   - "Trump admin allows companies to hack cybercriminals" -> ["Donald Trump", "White House", "cyber warfare", "hacking"]
   CRITICAL: Do NOT stop at 2-3 generic entities. If the summary mentions specific people, organizations, places, or programs by name, include them. Country names alone ("Ukraine", "Russia") are insufficient when specific leaders, agencies, or locations are named.
3. **summary**: A clean, factual 1-2 sentence summary of the key fact. Must be at least 15 words. Include WHO, WHAT, and WHERE. For studies/policy, add brief WHY context. Never editorialize ("a good achievement") or quote without attribution. Bad: "Flamingo missiles were used." Good: "Ukraine struck the Progress Rocket Space Center in Russia's Samara region using Flamingo cruise missiles, targeting a key Roscosmos facility."
4. **duplicate_of**: If this story covers the EXACT SAME specific event as another story in this batch, set to that story's id. Otherwise null. Stories about the same person or company but covering DIFFERENT events are NOT duplicates. Example: "Zuckerberg publishes AI manifesto" and "Zuckerberg's yacht ignores distress call" are DIFFERENT events even though both mention Zuckerberg. Only group stories that a listener would consider redundant.
5. **better_topic**: Suggest a better topic if the story's CONTENT doesn't match its assigned topic. Set to null if the current topic fits.
   The assigned topic comes from the story's source feed, so general-news sources (CNBC, NYT Business, BBC, etc.) often assign broad topics that don't match specific content. Judge by what the story is ABOUT, not where it came from:
   - A hurricane/earthquake/weather story from a finance source -> reclassify to the appropriate news topic
   - A health/medical research story from a world news source -> reclassify to health
   - A company's industry-specific story (earnings, product launch) should stay in that industry's topic, NOT be moved to Finance just because it involves money
   - SPECIALIZED topics beat general ones. If a story is substantively ABOUT a niche subject the listener follows, route it there even when it is framed as crime, business or general news. A fraud prosecution involving a surrogacy agency belongs in Surrogacy, not US News; a lawsuit about a fertility clinic belongs in Fertility. General-news feeds routinely file these under US News, which strands them away from the listener who wants them.
   - Geography matters. A story set outside the United States is not US News, whatever feed it came from - a study about Mount Everest Base Camp belongs in Science & Discovery or Outdoor Activities, not US News.
   - Local News means the listeners' home region: {_local_region()}. A story whose events happen there - crime, courts, fires, schools, town development, state politics - belongs in Local News even when a general feed files it under US News.
   - A story about market competition between tech companies IS a finance/business story if the angle is market dynamics, not product reviews
   - Sports results, match coverage, player transfers, F1 races, UFC fights, tournament results -> reclassify to Sports
   - Celebrity personal life (weddings, dating, divorces), movie/TV reviews, awards shows, red carpet -> reclassify to Entertainment & Celebrity
   - Celebrity home sales/purchases (e.g. "Diane Keaton sells house for $18M") -> reclassify to Entertainment & Celebrity, NOT Real Estate. Real Estate is for market trends, investing, and housing policy.
   - A story about a sports league's business/policy (e.g. FIFA corruption) stays in its original topic; only reclassify stories whose PRIMARY content is the sporting event itself
   Available topics: {', '.join(topic_labels.values())}
6. **secondary_topic**: If this story spans two topics (e.g., "OpenAI stock surges" is both AI and Finance), name the secondary topic. Set to null if the story is purely about one topic.
7. **entity_relationships** (optional): If you notice parent-child entity relationships (e.g., a person is CEO of a company, a product belongs to a company, a subsidiary belongs to a parent org), include them. Each entry has "child" (the more specific entity), "parent" (the broader entity), and optionally "type" (e.g., "product", "subsidiary", "ceo_of", "division").

Stories:
{json.dumps(story_list, indent=1)}"""
        result = llm_complete_json(
            scorer_prompt,
            schema=ENRICHMENT_SCHEMA,
            # ~20 stories x (score, entities, concepts, clean_summary,
            # secondary_topic, relationships). Truncated on 2026-09-01 at
            # ~5554 tokens of input; 7000 still leaves headroom under the
            # ~14000 context limit.
            max_tokens=7000,
        )

        # Topic stage. It does NOT share a cached prefix with the call above -
        # the reorder that would have allowed that broke the scorer's other
        # outputs - so this pays a full re-prefill and is OFF by default.
        # Empty on any failure or when disabled, leaving better_topic in place.
        topic_overrides = _topic_stage(json.dumps(story_list, indent=1),
                                       topic_labels)
        if topic_overrides:
            # Counted in three buckets, because one "changed" number could not be
            # read. `better_topic` is EMPTY for most stories - the scorer only
            # names one when it wants a move - so comparing against it scored
            # every ordinary story as a disagreement and the log read "20 of 20
            # differing" on batches where the stage and the scorer never actually
            # disagreed about anything. A count is not a rate.
            filled = agreed = overrode = 0
            for item in result.get("stories", []):
                sid = item.get("id")
                if sid not in topic_overrides:
                    continue
                label = topic_labels.get(topic_overrides[sid], topic_overrides[sid])
                prev = (item.get("better_topic") or "").strip()
                if not prev:
                    filled += 1
                elif prev == label:
                    agreed += 1
                else:
                    overrode += 1
                item["better_topic"] = label
            log(f"[Scorer] topic stage routed {len(topic_overrides)} stories: "
                f"{filled} where the scorer named none, {agreed} agreeing, "
                f"{overrode} overriding a scorer suggestion")

        try:
            from pipeline.llm_logger import log_llm_call
            batch_sids = [e["id"] for e in story_list if "id" in e]
            log_llm_call("scorer", scorer_prompt, result, story_ids=batch_sids,
                         metadata={"batch_size": len(story_list), "stories": story_list})
        except Exception:
            pass

        enriched = {}
        all_relationships = []
        for item in result.get("stories", []):
            sid = item.get("id")
            if sid is None:
                continue
            enriched[sid] = {
                "score": item.get("score", 0.5),
                "entities": item.get("entities", []),
                "summary": item.get("summary", ""),
                "duplicate_of": item.get("duplicate_of"),
                "better_topic": item.get("better_topic"),
                "secondary_topic": item.get("secondary_topic"),
            }
            # Collect entity relationships from this story
            rels = item.get("entity_relationships", [])
            if rels:
                all_relationships.extend(rels)
        enriched["_entity_relationships"] = all_relationships
        return enriched

    except Exception as e:
        log(f"[Scorer] Enriched batch error (trying fallback): {e}")
        try:
            text2 = llm_complete(
                f"""Score each story 0.0 to 1.0 for a news podcast.
Return ONLY a JSON array of objects with "id" and "score" fields.

Stories:
{json.dumps(story_list, indent=1)}""",
                max_tokens=1500,
            )
            text2 = text2.strip()
            if text2.startswith("```"):
                text2 = text2.split("\n", 1)[1].rsplit("```", 1)[0]
            text2 = re.sub(r'<think>.*?</think>', '', text2, flags=re.DOTALL).strip()
            scores = json.loads(text2)
            return {item["id"]: {"score": item["score"]} for item in scores}
        except Exception as e2:
            log(f"[Scorer] Fallback also failed: {e2}")
            return {}


# collect() costs ~2 min of HTTP per call. The second listener's pass in the
# same tick, and a listener run that starts right after a tick, reuse the
# result; NYT tags for a story arriving inside the window land on the next pass.
NYT_COLLECT_TTL_S = 1500  # 25 min
_NYT_COLLECT_CACHE = {"ts": 0.0, "data": None}


def _enrich_nyt_entities(episode_date):
    """Merge NYT's own per/org/geo tags into today's NYT stories.

    Additive only: whatever the scorer extracted is kept, and the newsroom's
    tags are appended. Nothing is replaced, so a bad match cannot lose entities.
    """
    import json as _j
    import time as _t

    from sources.nyt_api import collect
    if _t.time() - _NYT_COLLECT_CACHE["ts"] < NYT_COLLECT_TTL_S:
        by_url = _NYT_COLLECT_CACHE["data"]
    else:
        by_url = collect()
        _NYT_COLLECT_CACHE["ts"] = _t.time()
        _NYT_COLLECT_CACHE["data"] = by_url
    if not by_url:
        return
    sess = get_session()
    try:
        rows = sess.query(Story).filter(
            Story.episode_date == episode_date,
            Story.url.in_(list(by_url)),
        ).all()
        added = 0
        for st in rows:
            extra = by_url.get(st.url) or []
            if not extra:
                continue
            cur = st.entities
            if isinstance(cur, str):
                try:
                    cur = _j.loads(cur)
                except Exception:
                    cur = []
            cur = list(cur or [])
            from pipeline.entities import dedupe_entities as _dedupe
            merged = _dedupe(list(cur) + list(extra))
            new = [e for e in merged if e not in cur]
            if not new:
                continue
            st.entities = _j.dumps(merged) if isinstance(st.entities, str) else merged
            added += len(new)
        if added:
            sess.commit()
            log(f"[Scorer] NYT API added {added} entities across {len(rows)} stories")
    finally:
        sess.close()


def _is_stock_pick(story, src_name, ents_lower, summary):
    """Does this story read as investment advice rather than news?

    The three conditions are the ones the post-filter demotion pass has always
    applied; the score test now reads `llm_score` (the raw model score) instead
    of `base_score`, which the demotion itself has already multiplied - testing
    the mutated value let the gate fire differently on every recompute.
    """
    # Stock pick signals from summary
    if any(w in summary for w in ["investors should", "buy the dip", "is a buy", "consider buying",
        "add to your portfolio", "strong buy", "price target", "upside potential"]):
        return True
    # Motley Fool low-scoring stories are almost always stock picks
    if "motley fool" in src_name and (story.llm_score or 0.0) <= 0.6:
        return True
    # Entity-heavy stock stories (entities are all company/ticker names)
    if story.topic == "finance" and len(ents_lower) >= 3:
        stock_words = {"stock", "share", "dividend", "investor", "portfolio", "etf", "fund"}
        if len(set(ents_lower) & stock_words) >= 2:
            return True
    return False


def _recompute_base_scores(episode_date):
    """Recompute base_score from llm_score, idempotently.

    The stock-pick demotion and the source-consensus boost used to multiply and
    add to base_score in place, so every call to score_stories with a non-empty
    unenriched pool compounded them - a continuous enrichment loop would
    saturate every multi-source story at 1.0. Recomputing from the raw
    `llm_score` makes both passes a pure function of state that already
    happened, not of how many times they ran.

    Rows with llm_score NULL (scored before the column existed) are left
    untouched. Returns the number of stories that received a nonzero boost.
    """
    session = get_session()
    try:
        import json as _rc_json
        all_scored = session.query(Story).options(
            joinedload(Story.source)
        ).filter(
            Story.episode_date == episode_date,
            Story.llm_score.isnot(None),
            Story.llm_score > 0.01,
        ).all()

        # Build map of canonical story -> set of covering source names. Dup
        # rows contribute their source to the canonical story's count.
        canonical_sources = {}
        for s in all_scored:
            canonical_id = s.duplicate_of if s.duplicate_of else s.id
            if canonical_id not in canonical_sources:
                canonical_sources[canonical_id] = set()
            src_name = s.source.name if s.source else "unknown"
            canonical_sources[canonical_id].add(src_name)

        boosted = 0
        changed = False
        for s in all_scored:
            src_name = (s.source.name if s.source else "").lower()
            try:
                ents = _rc_json.loads(s.entities) if isinstance(s.entities, str) else (s.entities or [])
            except Exception:
                ents = []
            ents_lower = [e.lower() for e in ents]
            summary = (s.clean_summary or "").lower()

            base = s.llm_score
            if s.llm_score < 0.9 and _is_stock_pick(s, src_name, ents_lower, summary):
                base *= 0.4
            if s.duplicate_of is None:
                source_count = len(canonical_sources.get(s.id, set()))
                if source_count >= 6:
                    base += 0.15
                    boosted += 1
                elif source_count >= 4:
                    base += 0.10
                    boosted += 1
                elif source_count >= 2:
                    base += 0.05
                    boosted += 1
            new = round(min(1.0, base), 3)
            if new != s.base_score:
                s.base_score = new
                changed = True
        if changed:
            session.commit()
        if boosted:
            log(f"[Scorer] Source consensus: boosted {boosted} stories (multi-source coverage)")
        return boosted
    finally:
        session.close()


def _xt_summary_jaccard(summary_a, summary_b):
    """Word-set Jaccard over two story summaries, or None when either side
    is empty. Used by the report-only cross-topic merge gate - see the
    2026-10-02 over-merge eval."""
    from pipeline.dedup import _normalize_title
    wa, wb = _normalize_title(summary_a or ""), _normalize_title(summary_b or "")
    if not wa or not wb:
        return None
    return len(wa & wb) / len(wa | wb)


def _prefer_heard_canonical(episode_date):
    """A story the listener already consumed must stay the canonical side of a
    duplicate pair.

    Every dedup pass picks canonical by score, so a story narrated this
    morning or played in the feed can be marked duplicate_of a newer,
    higher-scored twin. The heard row is then suppressed and the unheard twin
    re-serves the same event - the passport-story repeat a listener flagged on
    2026-10-01 (s89624 listened, s90630 served again under a different topic).

    "Consumed" means actually delivered: chapter story_ids plus `listened`
    feed events, NOT used_story_ids - that ledger also charges suppressed
    duplicates, and flipping one of those would wrongly suppress its correct
    canonical.

    A canonical that is itself marked a duplicate is left alone: no chains.
    """
    import json as _json
    session = get_session()
    try:
        from models.db import Episode, User
        heard = set()
        for ep in session.query(Episode).filter(
                Episode.date == episode_date).all():
            script = ep.script
            for _ in range(2):
                if not isinstance(script, str):
                    break
                try:
                    script = _json.loads(script)
                except Exception:
                    break
            if isinstance(script, dict):
                for ch in script.get("chapters") or []:
                    heard.update(ch.get("story_ids") or [])
        try:
            from pipeline.feed import heard_story_ids
            for (uid,) in session.query(User.id).all():
                heard.update(heard_story_ids(session, uid, days=2))
        except Exception:
            pass
        if not heard:
            return

        flipped = 0
        for s in session.query(Story).filter(
                Story.episode_date == episode_date,
                Story.duplicate_of.isnot(None)).all():
            if s.id not in heard:
                continue
            canon = session.get(Story, s.duplicate_of)
            if canon and canon.id not in heard and not canon.duplicate_of:
                s.duplicate_of = None
                canon.duplicate_of = s.id
                flipped += 1
        if flipped:
            session.commit()
            log(f"[Scorer] flipped {flipped} duplicate marks so heard "
                f"stories stay canonical")
    finally:
        session.close()


def score_stories(user_id, episode_date, stop_event=None, shared_tick=False):
    """Score stories: enrichment is shared, personalization is per-user.

    `stop_event` lets a background enrichment loop yield between batches when a
    real pipeline run is due: the batch loop breaks early, the non-LLM
    post-passes still run (they are idempotent and fast), and the two LLM
    entity steps are skipped so the run is not kept waiting on the LLM.

    `shared_tick` marks a shared-enrichment pass: the source-health report trio
    is skipped, since it is a per-run report and ticks would run it ~96x a day.
    """
    session = get_session()

    # Get ALL stories for this date (shared across users)
    all_stories = session.query(Story).options(
        joinedload(Story.source)
    ).filter(
        Story.episode_date == episode_date,
    ).all()

    if not all_stories:
        session.close()
        return []

    topic_weights = {
        tw.topic: tw.weight
        for tw in session.query(TopicWeight).filter(TopicWeight.user_id == user_id).all()
    }

    # Filter to stories in this user's topics
    user_topics = set(topic_weights.keys())
    user_stories = [s for s in all_stories if s.topic in user_topics]

    # Pre-filter junk before expensive LLM scoring
    from pipeline.scriptwriter import _is_product_review, _is_personal_blog, _is_podcast_episode, _is_podcast_source, _is_creator_content, _is_selfhelp_content, _is_personnel_news, _is_obituary_or_notice
    import re as _re
    junk_count = 0
    for s in all_stories:
        if s.base_score == 0.0:
            t = s.title.lower()
            summary = (s.summary or "").strip()
            is_junk = (
                _is_product_review(s.title)
                or _is_personal_blog(s.title, summary)
                or _is_podcast_episode(s.title, summary)
                or _is_podcast_source(s.source.name if s.source else '')
                or _is_creator_content(s.title, summary)
                or _is_selfhelp_content(s.title, summary)
                or _is_personnel_news(s.title)
                or _is_obituary_or_notice(s.title, summary)
                or (len(summary) < 20 and len(s.title) < 30)  # skip only if both summary and title are uninformative
                or bool(_re.match(r'^(the )?\d+ (best|top|ways|things|tips|signs|reasons|steps|rules)', t))
            )
            if is_junk:
                s.base_score = 0.01
                s.relevance_score = 0.01
                junk_count += 1
    if junk_count:
        session.commit()
        log(f"[Scorer] Pre-filtered {junk_count} junk stories (skipping LLM scoring)")

    # Phase 1: Enrichment (shared, user-independent)
    # Only enrich stories that haven't been enriched yet
    unenriched = [s for s in all_stories if s.base_score == 0.0]
    already_enriched = len(all_stories) - len(unenriched)
    stopped = False

    if already_enriched > 0:
        log(f"[Scorer] Resuming: {already_enriched} already enriched, {len(unenriched)} new to score")
        prog.update(user_id, episode_date, "scoring",
                    f"Resuming: {already_enriched} cached, {len(unenriched)} new...", 0)

    # Build entity home_topic cache once for reclassification guard
    home_topic_cache = {}
    try:
        ht_session = get_session()
        for e in ht_session.query(Entity).filter(Entity.home_topic.isnot(None)).all():
            home_topic_cache[e.canonical] = e.home_topic
        ht_session.close()
    except Exception:
        pass

    if unenriched and has_llm_key():
        # Group by topic before batching so duplicates land in the same batch
        from collections import defaultdict
        by_topic = defaultdict(list)
        for s in unenriched:
            source_name = s.source.name if s.source else ""
            by_topic[s.topic].append((s.id, s.title, (s.summary or "")[:300], s.topic, source_name))
        story_data = []
        for topic in sorted(by_topic.keys()):
            story_data.extend(by_topic[topic])
        batches = [story_data[i:i + BATCH_SIZE] for i in range(0, len(story_data), BATCH_SIZE)]
        total_batches = len(batches)
        completed = 0

        prog.update(user_id, episode_date, "scoring",
                    f"Scoring {len(story_data)} stories in {total_batches} batches...", 0)

        # Scoring log for monitoring, quality review, and debugging
        import os
        from datetime import datetime as _dt
        log_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "scoring_logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, f"{episode_date}_user{user_id}.jsonl")

        def _log_batch(batch_idx, batch_data, results, elapsed):
            try:
                with open(log_path, "a") as f:
                    for item in batch_data:
                        sid, title, summary, topic = item[:4]
                        enrichment = results.get(sid, {})
                        entry = {
                            "ts": _dt.now().isoformat(),
                            "batch": batch_idx,
                            "elapsed_s": round(elapsed, 1),
                            "story_id": sid,
                            "topic": topic,
                            "title": title,
                            "score": enrichment.get("score") if isinstance(enrichment, dict) else None,
                            "entities": enrichment.get("entities", []) if isinstance(enrichment, dict) else [],
                            "duplicate_of": enrichment.get("duplicate_of") if isinstance(enrichment, dict) else None,
                            "summary": (enrichment.get("summary", "")[:80]) if isinstance(enrichment, dict) else "",
                        }
                        f.write(json.dumps(entry) + "\n")
            except Exception:
                pass

        import time as _time
        for batch_idx, batch in enumerate(batches):
            if stop_event is not None and stop_event.is_set():
                log(f"[Scorer] Stop requested - yielding after {completed}/{total_batches} batches")
                break
            t0 = _time.time()
            batch_results = _score_batch_enriched(batch)
            elapsed = _time.time() - t0
            completed += 1

            _log_batch(batch_idx, batch, batch_results, elapsed)

            batch_session = get_session()
            try:
                for item in batch:
                    sid, title, summary, topic = item[:4]
                    story = batch_session.get(Story, sid)
                    if story:
                        enrichment = batch_results.get(sid, {})
                        base_score = enrichment.get("score", 0.5) if isinstance(enrichment, dict) else 0.5
                        story.base_score = round(base_score, 3)
                        story.llm_score = round(base_score, 3)

                        if isinstance(enrichment, dict):
                            entities = enrichment.get("entities") or []
                            entities = _enrich_missed_entities(
                                entities, title, (summary or "")[:300]
                            )
                            # register_entities_from_story used to sit in the
                            # elif, so it only ran when the list was EMPTY -
                            # registering nothing - and never ran when entities
                            # were actually found. The Entity table stopped
                            # growing entirely: no row was created after
                            # 2026-08-28, and mention_count and last_seen stopped
                            # updating, so preference propagation, home topics
                            # and the entity chips were all working off a frozen
                            # corpus. Markiplier, MediaTek, NeoVolta and every
                            # other name from the 2026-08-31 episodes was absent.
                            from pipeline.entities import register_entities_from_story
                            if entities:
                                register_entities_from_story(
                                    entities, episode_date, session=batch_session)
                                entities = _display_entities(batch_session,
                                                             entities)
                                story.entities = json.dumps(entities)
                            elif story.entities is None:
                                story.entities = json.dumps([])
                            clean_sum = enrichment.get("summary")
                            if clean_sum:
                                story.clean_summary = clean_sum
                            dup = enrichment.get("duplicate_of")
                            if dup is not None:
                                story.duplicate_of = dup
                            better = enrichment.get("better_topic")
                            new_topic = _reclassify_topic(
                                story, entities or [], better, home_topic_cache
                            )
                            if new_topic:
                                story.topic = new_topic

                            secondary = enrichment.get("secondary_topic")
                            if secondary:
                                _label_to_key = {v.lower(): k for k, v in _get_topic_labels().items()}
                                sec_key = _label_to_key.get(secondary.lower())
                                if sec_key and sec_key != story.topic:
                                    story.secondary_topic = sec_key

                # Process LLM-discovered entity relationships from this batch
                from pipeline.entities import resolve_entity as _resolve_rel
                batch_rels = batch_results.get("_entity_relationships", [])
                new_rels = 0
                for rel in batch_rels:
                    child_name = rel.get("child", "").strip()
                    parent_name = rel.get("parent", "").strip()
                    rel_type = rel.get("type", "related").strip().lower()
                    if not child_name or not parent_name:
                        continue
                    child_canonical = _resolve_rel(child_name)
                    parent_canonical = _resolve_rel(parent_name)
                    if child_canonical == parent_canonical:
                        continue
                    try:
                        child_ent = batch_session.query(Entity).filter_by(canonical=child_canonical).first()
                        parent_ent = batch_session.query(Entity).filter_by(canonical=parent_canonical).first()
                        if child_ent and parent_ent and child_ent.parent_id is None:
                            child_ent.parent_id = parent_ent.id
                            child_ent.relationship_type = rel_type or "related"
                            new_rels += 1
                    except Exception:
                        pass
                if new_rels:
                    log(f"[Scorer] Discovered {new_rels} new entity parent-child relationships")

                batch_session.commit()
            finally:
                batch_session.close()

            scored_so_far = completed * BATCH_SIZE
            pct = int((completed / total_batches) * 100)
            prog.update(user_id, episode_date, "scoring",
                        f"Scored {min(scored_so_far, len(story_data))}/{len(story_data)} stories", pct)
            log(f"[Scorer] Batch {batch_idx+1}/{total_batches} done in {elapsed:.0f}s ({len(batch_results)}/{len(batch)} scored)")

        stopped = bool(stop_event is not None and stop_event.is_set())

        # Post-filter: demote stories that look like stock picks based on LLM-extracted data
        pf_session = get_session()
        try:
            import json as _pf_json
            scored_stories = pf_session.query(Story).options(joinedload(Story.source)).filter(
                Story.episode_date == episode_date,
                Story.llm_score.isnot(None),
                Story.llm_score > 0.01,
                Story.llm_score < 0.9,
            ).all()
            demoted = 0
            for s in scored_stories:
                src_name = (s.source.name if s.source else "").lower()
                try:
                    ents = _pf_json.loads(s.entities) if isinstance(s.entities, str) else (s.entities or [])
                except Exception:
                    ents = []
                ents_lower = [e.lower() for e in ents]
                summary = (s.clean_summary or "").lower()

                if _is_stock_pick(s, src_name, ents_lower, summary):
                    new_score = round(s.llm_score * 0.4, 3)
                    if new_score != s.base_score:
                        s.base_score = new_score
                        demoted += 1
            if demoted:
                pf_session.commit()
                log(f"[Scorer] Post-filter: demoted {demoted} stock pick stories")
        finally:
            pf_session.close()

        # Resolve bidirectional duplicate_of references: keep higher-scored story as canonical
        dup_session = get_session()
        try:
            dupes = dup_session.query(Story).filter(
                Story.episode_date == episode_date,
                Story.duplicate_of.isnot(None),
            ).all()
            resolved = 0
            for s in dupes:
                other = dup_session.get(Story, s.duplicate_of)
                if other and other.duplicate_of == s.id:
                    # Bidirectional - keep the higher-scored one as canonical
                    if s.base_score >= other.base_score:
                        other.duplicate_of = s.id
                        s.duplicate_of = None
                    else:
                        s.duplicate_of = other.id
                        other.duplicate_of = None
                    resolved += 1
            if resolved:
                dup_session.commit()
                log(f"[Scorer] Resolved {resolved} bidirectional duplicate pairs")
        finally:
            dup_session.close()

        # Same-topic text dedup: catch obvious duplicates the batch-limited LLM missed
        # The scorer LLM only sees 20 stories per batch, so duplicates in different
        # batches are never compared. This pass uses title similarity to find them.
        st_session = get_session()
        try:
            from pipeline.dedup import _titles_match
            from collections import defaultdict as _st_dd
            st_stories = st_session.query(Story).filter(
                Story.episode_date == episode_date,
                Story.base_score > 0.01,
                Story.duplicate_of.is_(None),
                Story.force_separate.isnot(True),
            ).order_by(Story.base_score.desc()).all()

            # Sort by score + summary richness so stories with better context win
            by_topic = _st_dd(list)
            for s in st_stories:
                by_topic[s.topic].append(s)
            for topic in by_topic:
                by_topic[topic].sort(
                    key=lambda s: s.base_score + min(len(s.clean_summary or s.summary or '') / 500, 0.15),
                    reverse=True
                )

            st_duped = 0
            for topic, topic_stories in by_topic.items():
                canonical = []
                for s in topic_stories:
                    matched = False
                    for c in canonical:
                        if _titles_match(s, c):
                            s.duplicate_of = c.id
                            st_duped += 1
                            matched = True
                            break
                    if not matched:
                        canonical.append(s)
            if st_duped:
                st_session.commit()
                log(f"[Scorer] Same-topic text dedup: marked {st_duped} duplicates")
        finally:
            st_session.close()

        # Cross-topic entity dedup: find stories about the same event across different topics
        xt_session = get_session()
        try:
            import json as _json
            scored = xt_session.query(Story).filter(
                Story.episode_date == episode_date,
                Story.base_score > 0.01,
                Story.duplicate_of.is_(None),
                Story.force_separate.isnot(True),
                Story.entities.isnot(None),
            ).order_by(Story.base_score.desc()).all()

            from pipeline.entities import resolve_entity as _resolve, normalize_common
            common_ents = normalize_common()
            xt_resolved = 0
            seen = []
            for s in scored:
                try:
                    raw = _json.loads(s.entities) if isinstance(s.entities, str) else s.entities
                    s_ents = {_resolve(e) for e in (raw or [])}
                except Exception:
                    continue
                s_distinct = s_ents - common_ents
                if len(s_distinct) < 1:
                    continue
                from pipeline.dedup import _normalize_title
                s_words = _normalize_title(s.title)
                for prev_s, prev_ents, prev_distinct, prev_words in seen:
                    if s.topic == prev_s.topic:
                        continue
                    shared = s_distinct & prev_distinct
                    if len(shared) >= 2 or (len(shared) >= 1 and len(s_ents & prev_ents & common_ents) >= 1):
                        # Graduated 2026-12-01 from report-only to blocking.
                        # The 2026-10-02 eval measured 53/80 false merges
                        # blocked at 3.7% true-merge loss (CI top 6.3%, over
                        # the 5% bar - hence report-only then). What changed:
                        # two months of production logs show this branch firing
                        # almost exclusively on false merges (jensen huang+nvidia
                        # bridging the whole arc, france+french merging a Lebanon
                        # detention into an IVF story), pass C now repairs both
                        # directions downstream every morning, and the cost of a
                        # false merge (a story never told) is asymmetrically
                        # worse than a blocked true merge (a mildly redundant
                        # story, re-mergeable by pass E). Log kept for
                        # precision monitoring.
                        gate_jac = _xt_summary_jaccard(s.summary, prev_s.summary)
                        if gate_jac is None or gate_jac < 0.08:
                            log(f"[DedupGate] blocked xt entity merge "
                                f"{s.id}->{prev_s.id} (sumjac {gate_jac}, "
                                f"ents {sorted(shared)[:3]})")
                            continue
                        s.duplicate_of = prev_s.id
                        xt_resolved += 1
                        break
                    # When 1 entity is shared, also check title word overlap
                    if len(shared) >= 1 or len(s_ents & prev_ents) >= 1:
                        word_overlap = s_words & prev_words
                        if len(word_overlap) >= 3 and len(word_overlap) >= min(len(s_words), len(prev_words)) * 0.4:
                            s.duplicate_of = prev_s.id
                            xt_resolved += 1
                            break
                else:
                    seen.append((s, s_ents, s_distinct, s_words))
            if xt_resolved:
                xt_session.commit()
                log(f"[Scorer] Cross-topic dedup: marked {xt_resolved} duplicates")
        finally:
            xt_session.close()

        # Dedup guard (report-only): a merge where the two titles share zero
        # content words AND share no distinctive entity is the shape of every
        # confirmed over-merge (Jesse Baird/Qantas, US-Iran/UN speech, Wegovy
        # pill, Pritzker). Do not un-merge - log so the suspect set accumulates
        # precision data before any automatic action is considered.
        dg_session = get_session()
        try:
            import json as _dg_json
            from pipeline.dedup import _normalize_title as _dg_norm
            from pipeline.entities import resolve_entity as _dg_resolve, normalize_common as _dg_common
            dg_common_ents = _dg_common()
            dg_dupes = dg_session.query(Story).filter(
                Story.episode_date == episode_date,
                Story.duplicate_of.isnot(None),
            ).all()
            dg_suspect = 0
            for s in dg_dupes:
                c = dg_session.get(Story, s.duplicate_of)
                if not c:
                    continue
                if _dg_norm(s.title) & _dg_norm(c.title):
                    continue
                try:
                    s_ents = {_dg_resolve(e) for e in (_dg_json.loads(s.entities) if isinstance(s.entities, str) else s.entities) or []} - dg_common_ents
                    c_ents = {_dg_resolve(e) for e in (_dg_json.loads(c.entities) if isinstance(c.entities, str) else c.entities) or []} - dg_common_ents
                except Exception:
                    continue
                if s_ents & c_ents:
                    continue
                dg_suspect += 1
                log(f"[Dedup guard] suspect merge: {s.id} '{s.title[:60]}' "
                    f"-> {c.id} '{c.title[:60]}' (no shared words or distinctive entities)")
            if dg_suspect:
                log(f"[Dedup guard] {dg_suspect}/{len(dg_dupes)} merges flagged as suspect")
        except Exception as e:
            log(f"[Dedup guard] skipped: {e}")
        finally:
            dg_session.close()

        # Canonical direction must favour the story the listener already
        # consumed. The dedup passes pick canonical by score, so a narrated
        # story can end up marked as the duplicate of a newer, higher-scored
        # twin - suppressing the heard row and re-serving the same event in
        # the feed or the next episode (the cross-topic passport repeat a listener
        # flagged on 2026-10-01). Flip any same-day pair where the marked side
        # was consumed and the canonical side was not.
        try:
            _prefer_heard_canonical(episode_date)
        except Exception as e:
            log(f"[Scorer] heard-canonical pass skipped: {e}")

        # Source consensus + stock-pick recompute from llm_score. Idempotent:
        # both adjustments used to mutate base_score in place, so every tick of
        # the shared enrichment loop compounded them. See _recompute_base_scores.
        _recompute_base_scores(episode_date)

        # NYT tags its own stories better than we can extract from a headline,
        # and this has to happen BEFORE cross-day grouping because that is what
        # consumes entities. Measured 2026-09-08: we extracted 2 entities for
        # "A Far-Right Win Puts New Pressure on Germany's Leader" (Merz,
        # Germany) where NYT lists six including the AfD and the CDU. Two is the
        # exact threshold `_cross_day_grouping` and `_days_running` need, so NYT
        # stories were sitting on the edge of being linkable at all.
        #
        # This adds NO article text - every NYT endpoint returns the same short
        # abstract the RSS feed already carries.
        try:
            _enrich_nyt_entities(episode_date)
        except Exception as e:
            log(f"[Scorer] NYT entity enrichment skipped: {e}")

        # Cross-day grouping: match today's stories against last 3 days by entities
        xd_session = get_session()
        try:
            from pipeline.entities import resolve_entity as _resolve, normalize_common
            common_ents = normalize_common()
            from datetime import datetime as _xd_dt, timedelta as _xd_td
            today = _xd_dt.strptime(episode_date, "%Y-%m-%d")
            recent_dates = [(today - _xd_td(days=d)).strftime("%Y-%m-%d") for d in range(1, 4)]

            today_stories = xd_session.query(Story).options(joinedload(Story.source)).filter(
                Story.episode_date == episode_date,
                Story.base_score > 0.01,
                Story.duplicate_of.is_(None),
                Story.force_separate.isnot(True),
                Story.entities.isnot(None),
            ).all()

            recent_stories = xd_session.query(Story).filter(
                Story.episode_date.in_(recent_dates),
                Story.base_score > 0.01,
                Story.entities.isnot(None),
            ).all()

            if recent_stories:
                import json as _xd_json
                from pipeline.dedup import _normalize_title_strict as _nts
                xd_linked = 0

                # `related_to` becomes `previously_covered_as`, the single field
                # the freshness decision turns on - so the WRONG prior does not
                # merely weaken the judgement, it poses a different question.
                #
                # The old rule took the FIRST match in arbitrary DB order and
                # broke, with a gate as loose as one distinct shared entity plus
                # one COMMON one. A common entity is no evidence: "trump" linked
                # "Trump drinks Venezuela's milkshake" to an Energy Secretary
                # CNBC interview, and "Seattle Times and Newsday sue OpenAI" was
                # compared against "Tumbler Ridge mass shooting victims file 30
                # new lawsuits".
                #
                # Now: score EVERY candidate and keep the strongest. A shared
                # TITLE WORD replaces the shared common entity as the weak-branch
                # evidence, because it is about the event rather than the cast.
                # Measured on 339 real stories against 2610 days of prior
                # coverage: 51 of 109 links (47%) move to a better prior and only
                # 4 are dropped. Every moved example examined by hand went from
                # an unrelated story to the actual earlier report - "US envoys
                # set for Ukraine talks" moved off "Witkoff meets UAE official"
                # onto "Putin Orders Pause in Kyiv Strikes Ahead of Visit by U.S.
                # Envoys".
                #
                # Entities and titles are resolved ONCE up front: this now scans
                # every candidate instead of stopping at the first, and
                # `resolve_entity` walks the alias table on a miss.
                _ent_cache, _title_cache = {}, {}
                for _st in today_stories + recent_stories:
                    if _st.id in _ent_cache:
                        continue
                    try:
                        _ent_cache[_st.id] = {_resolve(e) for e in (
                            _xd_json.loads(_st.entities)
                            if isinstance(_st.entities, str) else _st.entities) or []}
                    except Exception:
                        _ent_cache[_st.id] = set()
                    _title_cache[_st.id] = _nts(_st.title or "")

                for ts in today_stories:
                    if ts.related_to:
                        continue
                    t_ents = _ent_cache.get(ts.id) or set()
                    t_distinct = t_ents - common_ents
                    if len(t_distinct) < 1:
                        continue
                    t_title = _title_cache.get(ts.id) or set()
                    best, best_key = None, None
                    for rs in recent_stories:
                        r_ents = _ent_cache.get(rs.id) or set()
                        shared_distinct = t_distinct & (r_ents - common_ents)
                        if not shared_distinct:
                            continue
                        title_overlap = len(t_title & (_title_cache.get(rs.id) or set()))
                        if len(shared_distinct) < 2 and title_overlap < 1:
                            continue
                        key = (len(shared_distinct), title_overlap,
                               len(t_ents & r_ents & common_ents))
                        if best_key is None or key > best_key:
                            best, best_key = rs, key
                    if best is not None:
                        ts.related_to = best.id
                        xd_linked += 1
                if xd_linked:
                    xd_session.commit()
                    log(f"[Scorer] Cross-day grouping: linked {xd_linked} stories to previous coverage")
        finally:
            xd_session.close()

    elif unenriched and not has_llm_key():
        for s in unenriched:
            s.base_score = 0.5
            s.llm_score = 0.5
        session.commit()

    if not stopped:
        # Entity resolution: batch-resolve new entities via LLM
        try:
            entity_lists = []
            for s in all_stories:
                if s.entities:
                    ents = json.loads(s.entities) if isinstance(s.entities, str) else s.entities
                    if isinstance(ents, list):
                        entity_lists.append(ents)
            if entity_lists:
                from pipeline.entities import resolve_entities_batch
                resolve_entities_batch(entity_lists)
        except Exception as e:
            log(f"[Scorer] Entity resolution failed (non-fatal): {e}")

        # Classify untyped entities (best-effort, non-blocking)
        try:
            from pipeline.entities import classify_entities_batch
            classify_entities_batch(progress=(user_id, episode_date))
        except Exception as e:
            log(f"[Scorer] Entity classification failed (non-fatal): {e}")

    # Phase 2: Personalization (per-user)
    # Create/update UserStoryScore entries for this user's relevant stories
    # Reload stories with fresh base_scores
    session.close()
    session = get_session()
    try:
        user_stories = session.query(Story).options(
            joinedload(Story.source)
        ).filter(
            Story.episode_date == episode_date,
            Story.topic.in_(user_topics),
        ).all()

        # Load preferences with time decay
        from datetime import datetime as _pref_dt, timezone as _pref_tz
        now = _pref_dt.now(_pref_tz.utc)
        pref_map = {}
        prefs = session.query(UserPreference).filter(
            UserPreference.user_id == user_id,
            # count>=2 is a noise gate for IMPLICIT-only preferences, where a
            # single stray skip should not steer anything. An explicit rating is
            # deliberate and applies at once: requiring a second event meant a
            # thumbs-down did nothing until the listener happened to touch the
            # same entity again, which hid 71% of that listener's preferences.
            (UserPreference.count >= 2) | (UserPreference.explicit_count >= 1),
        ).all()
        for p in prefs:
            avg = _pref_strength(p.score, p.mass)
            # Time decay: recent preferences matter more
            if p.updated_at:
                age_days = (now - p.updated_at.replace(tzinfo=_pref_tz.utc)).days if p.updated_at.tzinfo is None else (now - p.updated_at).days
                if age_days > 90:
                    avg *= 0.3
                elif age_days > 30:
                    avg *= 0.5
                elif age_days > 7:
                    avg *= 0.8
            pref_map[(p.dimension, p.key.lower())] = avg

        # Build watched entities set from per-user preferences
        watched_entities = set()
        try:
            watched_prefs = session.query(UserPreference).filter(
                UserPreference.user_id == user_id,
                UserPreference.dimension == "watched",
            ).all()
            for wp in watched_prefs:
                watched_entities.add(wp.key)
        except Exception:
            pass

        # Build parent/children caches for bidirectional preference propagation
        parent_cache = {}
        children_cache = {}
        try:
            all_with_parents = session.query(Entity).filter(
                Entity.parent_id.isnot(None),
                Entity.relationship_type != "competitor_of",
            ).all()
            for e in all_with_parents:
                parent = session.query(Entity).get(e.parent_id)
                if parent:
                    parent_cache[e.canonical] = parent.canonical
                    if parent.canonical not in children_cache:
                        children_cache[parent.canonical] = []
                    children_cache[parent.canonical].append(e.canonical)
        except Exception:
            pass

        # Create/update personalized scores
        existing_scores = {uss.story_id: uss for uss in session.query(UserStoryScore).filter(
            UserStoryScore.user_id == user_id,
            UserStoryScore.story_id.in_([s.id for s in user_stories]),
        ).all()}

        for s in user_stories:
            weight = topic_weights.get(s.topic, 1.0)
            personalized = round(s.base_score * weight, 3)

            # Apply preference boosts from story ratings
            if pref_map:
                boost = _compute_preference_boost(
                    s, pref_map, watched_entities, parent_cache, children_cache
                )
                personalized = round(max(0.0, min(1.0, personalized + boost)), 3)

            # Also set legacy relevance_score for backward compatibility
            s.relevance_score = personalized

            if s.id in existing_scores:
                existing_scores[s.id].relevance_score = personalized
            else:
                session.add(UserStoryScore(
                    user_id=user_id,
                    story_id=s.id,
                    relevance_score=personalized,
                ))

        session.commit()

        # A feed can look healthy - items every run, so `consecutive_empty`
        # never fires - while every item is a headline plus one line of summary.
        # That is invisible from feed yield and immediately audible in the
        # episode as a thirty-word segment restating the title. Per-RUN, not
        # per shared-enrichment tick.
        if not shared_tick:
            try:
                from pipeline.source_health import (check_body_yield,
                                                     check_stale_publishers,
                                                     check_zero_yield)
                check_body_yield()
                # A source that produces NOTHING is invisible otherwise: every case
                # found on 2026-09-11 returned plenty of feed items, so
                # `consecutive_empty` stayed 0 while the source contributed nothing
                # for weeks.
                check_zero_yield()
                # And a source whose PUBLISHER stopped is invisible even to that:
                # the story count is zero either way, so a blog that last posted in
                # 2024 reads exactly like one that is merely between posts. The
                # feed's own newest-entry date is the only thing that separates them.
                check_stale_publishers()
            except Exception as e:
                log(f"[Scorer] source health check skipped: {e}")

        prog.update(user_id, episode_date, "score_done",
                    f"Scored {len(user_stories)} stories for user {user_id}", 100)
        return user_stories
    finally:
        session.close()


def record_implicit_preferences(user_id, episode_stories):
    """Record gentle implicit preference signals from stories selected for an episode.

    Stories that survive all filters and make it into the episode carry a weak
    positive signal for their entities, concepts, and sources. Weight is ~10x
    gentler than explicit ratings (0.003-0.005 vs 0.05).
    """
    if not episode_stories:
        return
    session = get_session()
    try:
        from pipeline.entities import resolve_entity as _resolve_imp

        updated = 0
        for story in episode_stories:
            # Source signal: weak positive for sources that produce selected stories
            if story.source:
                _implicit_upsert(session, user_id, "source", story.source.name, 0.005)
                updated += 1

            # Entity/concept signal: weak positive for entities in selected stories
            if story.entities:
                try:
                    ents = json.loads(story.entities) if isinstance(story.entities, str) else story.entities
                    for ent in (ents or [])[:5]:
                        resolved = _resolve_imp(ent)
                        # Use concept dimension for concept entities, entity for named
                        ent_obj = session.query(Entity).filter_by(canonical=resolved).first()
                        if ent_obj and ent_obj.entity_type == "concept":
                            _implicit_upsert(session, user_id, "concept", resolved, 0.002)
                        else:
                            _implicit_upsert(session, user_id, "entity", resolved, 0.003)
                        updated += 1
                except Exception:
                    pass

        if updated:
            session.commit()
    except Exception:
        session.rollback()
    finally:
        session.close()


def _implicit_upsert(session, user_id, dimension, key, delta):
    """Upsert a preference with implicit signal weight."""
    from datetime import datetime as _iu_dt, timezone as _iu_tz
    pref = session.query(UserPreference).filter(
        UserPreference.user_id == user_id,
        UserPreference.dimension == dimension,
        UserPreference.key == key,
    ).first()
    if pref:
        pref.score += delta
        pref.count += 1
        pref.mass = (pref.mass or 0) + abs(delta)
        pref.updated_at = _iu_dt.now(_iu_tz.utc)
        return
    # (user_id, dimension, key) is UNIQUE - see _upsert_pref. Fold a losing
    # insert into the winning row rather than dropping the signal.
    from sqlalchemy.exc import IntegrityError
    sp = session.begin_nested()
    try:
        session.add(UserPreference(
            user_id=user_id,
            dimension=dimension,
            key=key,
            score=delta,
            count=1,
            mass=abs(delta),
        ))
        sp.commit()
    except IntegrityError:
        sp.rollback()
        pref = session.query(UserPreference).filter(
            UserPreference.user_id == user_id,
            UserPreference.dimension == dimension,
            UserPreference.key == key,
        ).first()
        if pref:
            pref.score = (pref.score or 0) + delta
            pref.count = (pref.count or 0) + 1
            pref.mass = (pref.mass or 0) + abs(delta)
            pref.updated_at = _iu_dt.now(_iu_tz.utc)
