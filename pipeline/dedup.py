import json
import re
from collections import defaultdict
from pipeline.llm import llm_complete_json, has_llm_key
from pipeline.progress import log
from pipeline.llm_usage import tagged


import threading
_dropped_ids_local = threading.local()

# Entities too common to establish story affinity: two stories sharing only
# "trump" are not thereby about the same event. Used by dedup batching and by
# the freshness stage's related-coverage gate.
COMMON_FOR_AFFINITY = {'trump', 'biden', 'congress', 'senate', 'united states',
                       'us', 'white house', 'china', 'russia', 'ukraine',
                       'meta', 'apple', 'google', 'microsoft', 'amazon', 'nvidia'}


def get_dropped_ids():
    return list(getattr(_dropped_ids_local, 'ids', []))


# The instruction half of the dedup prompt. Production appends the story list.
# Measured 90% on 50 hand-verified pairs with exactly these three rules; a
# rewrite that added "the same event may be worded completely differently" and
# "do NOT merge a market reaction with its cause" scored 82%, so extra rules made
# the model more conservative rather than more discriminating. Do not re-apply.
DEDUP_INSTRUCTION = """Group these news stories by the specific event they cover.

RULES:
- Group stories covering the EXACT SAME event from different sources.
- Do NOT group stories just because they share a topic, entity, or person.
- Single stories get their own group."""


# Subtracted from a story whose fetch was ATTEMPTED and came back with under
# 400 characters. Sized so it can overcome the 0.25 body bonus a full sibling
# earns and still not override a large base-score gap; the measurement that
# matters is that every representative it moves goes to a story with MORE
# readable source, never less.
UNREADABLE_PENALTY = 0.35


def _cluster_pick_score(story):
    """Score a story for cluster-best selection. Prefers richer content."""
    base = float(getattr(story, 'base_score', 0) or 0) or float(getattr(story, 'relevance_score', 0) or 0)
    # Prefer stories with more substance: longer RSS summary (not just clean_summary
    # which is always one sentence) and more informative titles
    rss_summary = getattr(story, 'summary', '') or ''
    title = getattr(story, 'title', '') or ''
    content_len = len(rss_summary) + len(title)
    content_bonus = min(content_len / 1000, 0.2)

    # Prefer the copy we can actually NARRATE. When two outlets cover the same
    # event, the representative decides what the listener hears, and a hard
    # paywall yields a two-sentence segment while its sibling yields six.
    # Measured over 134 real duplicate clusters, 25 (19%) picked a story with
    # ZERO readable source while a sibling had 2500 chars: NYT over BBC for the
    # Army Secretary's resignation, NYT over NPR for the Wendell Berry obituary,
    # Axios over CNBC, PBS over TechCrunch.
    #
    # The body is already known by the time dedup runs - feeds supply it at
    # insert and the scorer's thin-summary pass fetches before the scriptwriter
    # - so this costs nothing extra. Capped at the same magnitude as the summary
    # bonus so it breaks ties without overriding a genuinely better story.
    #
    # A bonus alone is not enough when the body is PROVEN empty. The bonus tops
    # out at 0.25, so a hard block still wins any cluster where it leads on base
    # score by more than that - which is how 3 of the 29 narrated NYT stories of
    # 2026-09-07..10 beat a readable sibling, one of them holding 9000 characters
    # against NYT's zero, and shipped a 21-word segment instead.
    #
    # So a story we ATTEMPTED to read and could not is penalised, not merely
    # unrewarded. The evidence standard is the same one `_no_narratable_source`
    # uses: `article_attempts > 0`. Predicting that a fetch WOULD fail is how a
    # working publisher gets silently dropped, so a story nobody has tried is
    # never penalised - it just earns no bonus, exactly as before.
    try:
        from pipeline.article_cache import ARTICLE_FETCH_CHARS, read_cached
        body_len = len(read_cached(story))
        body_bonus = min(body_len / ARTICLE_FETCH_CHARS, 1.0) * 0.25
        if body_len < 400 and (getattr(story, "article_attempts", 0) or 0) > 0:
            body_bonus = -UNREADABLE_PENALTY
    except Exception:
        body_bonus = 0.0
    return base + content_bonus + body_bonus


def _extract_entities(title):
    """Extract proper noun bigrams from original-case title (e.g., 'Lindsey Graham')."""
    words = re.sub(r'[^\w\s]', '', title).split()
    entities = set()
    for i in range(len(words) - 1):
        if words[i][0:1].isupper() and words[i+1][0:1].isupper():
            entity = f"{words[i].lower()} {words[i+1].lower()}"
            entities.add(entity)
    return entities


# Function words that must NOT count as evidence in the CROSS-TOPIC branch,
# which treats three shared "meaningful" words as a match. That rule merged a
# caterpillar-hearing study with "These Russian Mathematicians Taught AI Models
# How to Talk to Each Other Without Using Words" on {how, without, these}.
#
# Deliberately NOT applied to the same-topic branch. Measured over 49,180 real
# same-topic pairs, stripping these there LOST 18 matches and gained 11, and the
# losses were genuine duplicates: "Iran fires on Gulf neighbors after US
# military strikes" vs "U.S. and Iran Exchange Strikes Overnight" share only
# {iran, strike} once "after" is removed, which fails that branch's absolute
# `overlap >= 3`. Lowering that threshold to 2 recovered 6 of the 18 while
# adding 84 new matches, and gating the 2-word case on title similarity was no
# better - so the same-topic path keeps the word set it was tuned against.
_FUNCTION_WORDS = frozenset({
    'this', 'that', 'these', 'those', 'there', 'here', 'how', 'why',
    'what', 'when', 'where', 'who', 'whom', 'which', 'whose',
    'they', 'them', 'their', 'his', 'her', 'hers', 'our', 'ours',
    'your', 'yours', 'you', 'she', 'him', 'been', 'being', 'were',
    'will', 'would', 'can', 'could', 'should', 'shall', 'may',
    'might', 'must', 'does', 'did', 'doing', 'done', 'get', 'gets',
    'got', 'make', 'makes', 'made', 'about', 'after', 'before',
    'over', 'under', 'into', 'onto', 'out', 'off', 'up', 'down',
    'through', 'during', 'without', 'within', 'between', 'among',
    'against', 'across', 'behind', 'beyond', 'near', 'next',
    'each', 'every', 'other', 'others', 'another', 'some', 'any',
    'all', 'both', 'few', 'many', 'much', 'such', 'own', 'same',
    'only', 'just', 'still', 'even', 'back', 'now', 'then', 'once',
    'very', 'too', 'again', 'ever', 'never', 'because', 'while',
    'if', 'so', 'no', 'nor', 'yet', 'per', 'via', 'amid', 'like',
    'using', 'used', 'use', 'one', 'two', 'first', 'second',
    'top', 'best', 'big', 'set', 'way', 'day', 'time', 'take',
    'come', 'go', 'goes', 'going', 'know', 'see', 'want', 'need'})


def _normalize_title_strict(title):
    """Normalised title with function words removed as well. Cross-topic only."""
    return {w for w in _normalize_title(title) if w not in _FUNCTION_WORDS}


def _normalize_title(title):
    t = re.sub(r'[^a-z0-9 ]', '', title.lower())
    # This set is UNCHANGED. The cross-topic branch additionally strips
    # _FUNCTION_WORDS via _normalize_title_strict; stripping them here as well
    # measurably regressed same-topic dedup. See the note above that set.
    stop = {'the', 'a', 'an', 'is', 'are', 'was', 'were', 'to', 'of', 'in', 'for', 'on', 'and', 'but', 'or', 'its', 'it', 'by', 'as', 'at', 'from', 'with', 'not', 'be', 'has', 'had', 'have', 'more', 'than', 'most', 'least', 'also', 'new', 'says', 'said'}
    words = set()
    for w in t.split():
        if w in stop or len(w) <= 2:
            continue
        stem = w
        for suffix in ['ing', 'tion', 'sion', 'ment', 'ness', 'ive', 'able', 'ful', 'less', 'ity', 'ies', 'ians', 'ian', 'ers', 'ors', 'ly', 'ed', 'es', 's']:
            if len(stem) > len(suffix) + 2 and stem.endswith(suffix):
                stem = stem[:-len(suffix)]
                break
        synonyms = {'kyiv': 'ukrain', 'kiev': 'ukrain', 'moscow': 'russi'}
        words.add(synonyms.get(stem, stem))
    return words


def _extract_proper_nouns(title):
    """Extract individual proper nouns (capitalized words, not common words)."""
    common = {'the', 'a', 'an', 'in', 'on', 'at', 'to', 'for', 'of', 'and', 'but', 'or',
              'is', 'are', 'was', 'were', 'has', 'had', 'have', 'new', 'how', 'why', 'what',
              'who', 'when', 'after', 'before', 'says', 'said', 'from', 'with', 'not', 'its',
              'here', 'this', 'that', 'it', 'by', 'as', 'be', 'more', 'most', 'also', 'may',
              'could', 'would', 'should', 'will', 'can', 'over', 'up', 'out', 'just', 'about'}
    words = re.sub(r'[^\w\s]', '', title).split()
    nouns = set()
    for w in words:
        if w[0:1].isupper() and len(w) > 2:
            n = w.lower()
            if n not in common:
                # Strip trailing 's' for plural matching (Houthis -> houthi)
                if n.endswith('s') and len(n) > 4:
                    n = n[:-1]
                nouns.add(n)
    return nouns


def _titles_match(s1, s2):
    """Check if two stories are about the same event."""
    from difflib import SequenceMatcher

    s1_dup = getattr(s1, 'duplicate_of', None)
    s2_dup = getattr(s2, 'duplicate_of', None)
    s1_id = getattr(s1, 'id', None)
    s2_id = getattr(s2, 'id', None)
    if s1_dup and s1_dup == s2_id:
        return True
    if s2_dup and s2_dup == s1_id:
        return True

    words_i = _normalize_title(s1.title)
    words_j = _normalize_title(s2.title)
    if len(words_i) < 2 or len(words_j) < 2:
        return False

    overlap = len(words_i & words_j)
    min_len = min(len(words_i), len(words_j))

    ratio = SequenceMatcher(None, s1.title.lower(), s2.title.lower()).ratio()
    generic_words = {'stock', 'market', 'roundup', 'talk', 'credit', 'union',
                     'bonus', 'check', 'offer', 'card', 'point', 'mile'}
    meaningful_overlap = len((words_i & words_j) - generic_words)
    if ratio >= 0.80:
        return True
    if ratio >= 0.65 and meaningful_overlap >= 2:
        return True

    entities_1 = _extract_entities(s1.title)
    entities_2 = _extract_entities(s2.title)
    common_bigrams = {'stock market', 'white house', 'supreme court', 'wall street',
                      'market talk', 'roundup market', 'united states', 'new york',
                      'los angeles', 'health care', 'real estate', 'south korea',
                      'north korea'}
    shared_bigrams = (entities_1 & entities_2) - common_bigrams
    if shared_bigrams and overlap >= 3:
        return True

    nouns_1 = _extract_proper_nouns(s1.title)
    nouns_2 = _extract_proper_nouns(s2.title)
    common_nouns = {'trump', 'biden', 'congress', 'senate', 'house', 'court', 'federal',
                    'president', 'white', 'supreme', 'national', 'american', 'united',
                    'stock', 'market', 'world', 'report', 'state', 'year',
                    'roundup', 'talk', 'update', 'review', 'weekly', 'daily',
                    'pro', 'max', 'plus', 'ultra', 'mini', 'air', 'studio'}
    distinctive_nouns = (nouns_1 & nouns_2) - common_nouns

    if len(distinctive_nouns) >= 2 and overlap >= 3:
        return True
    if distinctive_nouns and overlap >= 3:
        return True

    import json as _json
    from pipeline.entities import resolve_entity, expand_entity_set_with_parents
    s1_stored = getattr(s1, 'entities', None)
    s2_stored = getattr(s2, 'entities', None)
    if s1_stored and s2_stored:
        try:
            e1 = set(resolve_entity(e) for e in (_json.loads(s1_stored) if isinstance(s1_stored, str) else s1_stored))
            e2 = set(resolve_entity(e) for e in (_json.loads(s2_stored) if isinstance(s2_stored, str) else s2_stored))
            # Expand with parent entities so "Apple TV" and "Apple Music" share parent "Apple"
            e1 = expand_entity_set_with_parents(e1)
            e2 = expand_entity_set_with_parents(e2)
            common_entities = {'trump', 'biden', 'congress', 'senate', 'house', 'court',
                             'united states', 'us', 'iran', 'china', 'fed', 'fbi', 'cia',
                             'doj', 'epa', 'fda', 'sec', 'pentagon', 'white house',
                             'spotify', 'apple', 'google', 'microsoft', 'meta', 'amazon',
                             'openai', 'anthropic', 'nvidia', 'tesla'}
            shared = e1 & e2 - common_entities
            if len(shared) >= 2 and overlap >= 2:
                return True
            if shared and overlap >= 3:
                return True
        except Exception:
            pass

    same_topic = s2.topic == s1.topic
    meaningful_words = (words_i & words_j) - generic_words
    if same_topic:
        return len(meaningful_words) >= 2 and overlap >= 3 and overlap >= min_len * 0.4
    else:
        # CROSS-TOPIC. "Three shared meaningful words" is weak evidence on its
        # own - two stories in different topics agreeing on three words is
        # ordinary - so the words it counts must actually carry subject matter.
        # Function words are stripped here and ONLY here; doing it in
        # `_normalize_title` regressed the same-topic branch, whose absolute
        # `overlap >= 3` was tuned against the looser word set.
        strict_i = _normalize_title_strict(s1.title)
        strict_j = _normalize_title_strict(s2.title)
        strict_shared = (strict_i & strict_j) - generic_words
        if len(strict_shared) >= 3:
            return True
        strict_min = min(len(strict_i), len(strict_j))
        strict_overlap = len(strict_i & strict_j)
        return strict_overlap >= 4 and strict_overlap >= strict_min * 0.5


def _titles_match_any(story, story_list):
    """Check if a story matches any story in a list."""
    for s in story_list:
        if _titles_match(story, s):
            return True
    return False


def _canonical_title(title):
    """Title reduced to a comparable form: lowercased, de-punctuated, and with
    any trailing " - Publisher" attribution removed (Google News and Hacker News
    append these, so the same article arrives under several spellings)."""
    t = (title or "").strip()
    t = re.sub(r"\s+[-|]\s+[^-|]{2,40}$", "", t)  # trailing " - Reuters"
    t = re.sub(r"[^a-z0-9 ]", "", t.lower())
    return re.sub(r"\s+", " ", t).strip()


def collapse_identical_titles(stories):
    """Collapse stories whose titles are identical after normalisation.

    The scorer's text pass only compares within a topic, so the same article
    syndicated into two topics survives it - an OpenAI post reached one episode
    twice, once via Hacker News under `technology` and once via the OpenAI blog
    under `ai_technology`, and the LLM pass did not catch it either. Exact title
    equality is high enough precision to collapse unconditionally.
    """
    seen = {}
    kept = []
    for s in stories:
        key = _canonical_title(getattr(s, "title", ""))
        if not key:
            kept.append(s)
            continue
        if key in seen:
            winner = seen[key]
            loser = s
            if _cluster_pick_score(s) > _cluster_pick_score(winner):
                winner, loser = s, winner
                kept[kept.index(seen[key])] = s
                seen[key] = s
            if hasattr(loser, "id") and loser.id and hasattr(loser, "duplicate_of"):
                # In-memory verdict only - the scorer owns persistent
                # duplicate_of. A plain ORM assignment here marks the caller's
                # session dirty when the story is attached, and the next query
                # on it autoflushes mid-stage, holding the SQLite write lock
                # across the LLM calls that follow (2026-10-01 storms).
                loser.__dict__["duplicate_of"] = getattr(winner, "id", None)
            log(f"[Dedup] Identical title collapsed: {getattr(loser, 'title', '')[:60]}")
        else:
            seen[key] = s
            kept.append(s)
    return kept


def _text_dedup_stories(stories):
    """Dedup stories by title similarity and entity matching."""
    clusters = []
    used = set()
    for i, s in enumerate(stories):
        if i in used:
            continue
        cluster = [s]
        used.add(i)
        for j, s2 in enumerate(stories):
            if j in used:
                continue
            if _titles_match(s, s2):
                cluster.append(s2)
                used.add(j)
        clusters.append(cluster)

    deduped = []
    for cluster_idx, cluster in enumerate(clusters):
        best = max(cluster, key=lambda s: _cluster_pick_score(s))
        best._cluster_size = len(cluster)
        # Store cluster assignments if the stories have DB fields. Same rule
        # as collapse_identical_titles: these are selection-time signals, so
        # they are written to __dict__ - an ORM assignment on an attached
        # story dirties the caller's session and the next autoflush would pin
        # the write lock for the rest of the stage.
        for s in cluster:
            if hasattr(s, 'cluster_id'):
                s.__dict__['cluster_id'] = cluster_idx
                s.__dict__['cluster_best'] = (s is best)
        deduped.append(best)
        for s in cluster:
            if s is not best and hasattr(s, 'id') and s.id:
                if not hasattr(_dropped_ids_local, 'ids'): _dropped_ids_local.ids = []
                _dropped_ids_local.ids.append(s.id)
    return deduped


@tagged("dedup")
def llm_dedup_stories(stories, skip_text_dedup=False, episode_date=None,
                      stop_check=None, max_llm_calls=None):
    _dropped_ids_local.ids = []
    if not stories or not has_llm_key():
        return stories

    if not skip_text_dedup:
        stories = _text_dedup_stories(stories)
        log(f"[Dedup] Text dedup: {len(stories)} stories remain after fast pass")

    # Replay today's stored same-event pairs. The second listener's pool
    # overlaps the first's heavily; "same event" is a property of the stories,
    # so a pair judged once applies to every run. Components are re-picked by
    # THIS listener's cluster score, so personalisation is preserved - the
    # pick can differ between listeners even though the grouping is shared.
    if episode_date:
        try:
            from models.db import get_session as _gs, DedupPair
            _ps = _gs()
            try:
                stored = [(p.story_a, p.story_b) for p in _ps.query(DedupPair).filter(
                    DedupPair.episode_date == episode_date).all()]
            finally:
                _ps.close()
            present = {s.id: i for i, s in enumerate(stories)}
            parent = {}
            def _find(x):
                while parent.get(x, x) != x:
                    parent[x] = parent.get(parent[x], parent[x])
                    x = parent[x]
                return x
            for a, b in stored:
                if a in present and b in present \
                        and not getattr(stories[present[a]], 'force_separate', 0) \
                        and not getattr(stories[present[b]], 'force_separate', 0):
                    parent.setdefault(a, a); parent.setdefault(b, b)
                    ra, rb = _find(a), _find(b)
                    if ra != rb:
                        parent[rb] = ra
            comps = defaultdict(list)
            for sid in list(present):
                if sid in parent:
                    comps[_find(sid)].append(sid)
            replayed_drop = set()
            for members in comps.values():
                if len(members) < 2:
                    continue
                best = max(members, key=lambda m: _cluster_pick_score(stories[present[m]]))
                for m in members:
                    if m != best:
                        replayed_drop.add(m)
                        _dropped_ids_local.ids.append(m)
            if replayed_drop:
                log(f"[Dedup] Replayed {len(comps)} stored clusters: "
                    f"{len(replayed_drop)} stories dropped without an LLM call")
                stories = [s for s in stories if s.id not in replayed_drop]
        except Exception as e:
            log(f"[Dedup] pair replay skipped: {e}")

    # Stage 2: LLM dedup for nuanced grouping
    # Build affinity-based batches: stories sharing entities/concepts are grouped
    # together regardless of topic, so the LLM can compare related stories
    import json as _json_dedup
    from pipeline.entities import resolve_entity as _resolve_dedup

    entity_sets = {}
    for i, s in enumerate(stories):
        ents = set()
        stored = getattr(s, 'entities', None)
        if stored:
            try:
                raw = _json_dedup.loads(stored) if isinstance(stored, str) else stored
                ents = {_resolve_dedup(e) for e in (raw or []) if len(e.strip()) > 2}
            except Exception:
                pass
        entity_sets[i] = ents

    # Build adjacency: stories sharing 2+ entities/concepts are connected
    adjacency = defaultdict(set)
    # Invert: entity -> list of story indices
    entity_to_stories = defaultdict(list)
    common_for_affinity = COMMON_FOR_AFFINITY
    for i, ents in entity_sets.items():
        for e in ents - common_for_affinity:
            entity_to_stories[e].append(i)
    for e, indices in entity_to_stories.items():
        if len(indices) > 20:
            continue
        for a in indices:
            for b in indices:
                if a < b:
                    shared = entity_sets[a] & entity_sets[b] - common_for_affinity
                    if len(shared) >= 2:
                        adjacency[a].add(b)
                        adjacency[b].add(a)

    # Find connected components for affinity batches
    visited = set()
    affinity_batches = []
    for i in range(len(stories)):
        if i in visited:
            continue
        component = []
        queue = [i]
        while queue:
            node = queue.pop()
            if node in visited:
                continue
            visited.add(node)
            component.append(node)
            queue.extend(adjacency.get(node, set()) - visited)
        if len(component) > 1:
            affinity_batches.append(component)

    # Stories not in any affinity group fall back to topic-based batching
    in_affinity = set()
    for batch in affinity_batches:
        in_affinity.update(batch)
    topic_remainder = defaultdict(list)
    for i in range(len(stories)):
        if i not in in_affinity:
            topic_remainder[stories[i].topic].append(i)

    # Combine: affinity batches + topic remainder batches
    all_batches = []
    for component in affinity_batches:
        if len(component) <= 60:
            all_batches.append(component)
        else:
            for j in range(0, len(component), 60):
                all_batches.append(component[j:j + 60])
    for topic, indices in topic_remainder.items():
        for j in range(0, len(indices), 60):
            all_batches.append(indices[j:j + 60])

    affinity_count = sum(1 for b in affinity_batches if len(b) > 1)
    cross_topic = sum(1 for b in affinity_batches
                      if len(b) > 1 and len({stories[i].topic for i in b}) > 1)
    log(f"[Dedup] Batching: {affinity_count} affinity groups ({cross_topic} cross-topic), "
          f"{len(topic_remainder)} topic remainder groups, {len(all_batches)} total batches")

    # Pair-judgment index from recorded batches. A pair counts as judged iff
    # the two stories co-occurred in a batch already sent to the LLM today
    # (whether or not the model grouped them). member -> indexes of judged
    # batches, so pair-judged is a one-set intersection.
    member_to_batches = {}
    judged_batch_rows = []
    if episode_date:
        try:
            from models.db import get_session as _gs2, DedupBatch
            _qs = _gs2()
            try:
                import json as _jb_json
                judged_batch_rows = [set(_jb_json.loads(r.member_ids) or [])
                                     for r in _qs.query(DedupBatch).filter(
                                         DedupBatch.episode_date == episode_date)]
            finally:
                _qs.close()
            for bi, members in enumerate(judged_batch_rows):
                for sid in members:
                    member_to_batches.setdefault(sid, set()).add(bi)
        except Exception as e:
            log(f"[Dedup] judged-batch index skipped: {e}")

    def _pair_judged(a, b):
        return bool(member_to_batches.get(a) and
                    member_to_batches.get(a) & member_to_batches.get(b, set()))

    def _batch_unjudged(batch_indices):
        ids = [stories[i].id for i in batch_indices]
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                if not _pair_judged(ids[x], ids[y]):
                    return True
        return False

    CLUSTER_SCHEMA = {
        "type": "object",
        "properties": {
            "groups": {
                "type": "array",
                "items": {
                    "type": "array",
                    "items": {"type": "integer"},
                },
            },
        },
        "required": ["groups"],
    }

    all_clusters = []
    llm_calls = 0
    skipped_judged = 0
    for batch_indices in all_batches:
        if len(batch_indices) < 2:
            continue
        if stop_check is not None and stop_check():
            log(f"[Dedup] stop requested after {llm_calls} calls")
            break
        if max_llm_calls is not None and llm_calls >= max_llm_calls:
            break
        if episode_date and member_to_batches and not _batch_unjudged(batch_indices):
            skipped_judged += 1
            continue
        story_list = [{"idx": idx, "topic": stories[idx].topic,
                      "source": stories[idx].source.name if stories[idx].source else "Unknown",
                      "title": stories[idx].title}
                     for idx in batch_indices]

        try:
            # Managed slot: production owns the story list below, the candidate
            # owns the instruction above it. Previously hardcoded, so dedup's
            # 209 labelled examples could never reach production.
            from pipeline.prompt_manager import get_prompt as _gp_dedup
            _dedup_rules, _, _ = _gp_dedup("dedup", DEDUP_INSTRUCTION)
            dedup_prompt = f"""{_dedup_rules}

Stories:
{json.dumps(story_list, indent=1)}"""
            parsed = llm_complete_json(
                dedup_prompt,
                schema=CLUSTER_SCHEMA,
                max_tokens=1500,
            )
            llm_calls += 1
            batch_sids = [stories[idx].id for idx in batch_indices]
            # The pair index updates in-memory too: a story appearing in a
            # later batch today does not force a re-judgment of pairs this
            # call already covered.
            judged_batch_rows.append(set(batch_sids))
            for sid in batch_sids:
                member_to_batches.setdefault(sid, set()).add(
                    len(judged_batch_rows) - 1)
            # Every pair in a successfully judged batch is now decided, so the
            # member set is recorded (compactly, one row per batch) - later
            # runs and ticks only re-send batches containing unseen pairs.
            if episode_date:
                try:
                    from models.db import get_session as _gs3, DedupBatch
                    _ws = _gs3()
                    try:
                        import json as _jb2
                        _ws.add(DedupBatch(episode_date=episode_date,
                                           member_ids=_jb2.dumps(batch_sids)))
                        _ws.commit()
                    finally:
                        _ws.close()
                except Exception as e:
                    log(f"[Dedup] batch record skipped: {e}")

            try:
                from pipeline.llm_logger import log_llm_call
                log_llm_call("dedup", dedup_prompt, parsed, story_ids=batch_sids,
                             metadata={"batch_size": len(batch_indices), "groups_found": len(parsed.get("groups", []))})
            except Exception:
                pass

            for group in parsed.get("groups", []):
                if isinstance(group, list) and len(group) > 1:
                    all_clusters.append(group)
        except Exception as e:
            log(f"[Dedup] LLM batch failed: {e}")

    if skipped_judged:
        log(f"[Dedup] skipped {skipped_judged} fully-judged batches "
            f"(pairs already decided)")

    # Persist every judged cluster as story pairs for later runs today. A pair
    # is evidence "same event" - reusable regardless of which pool members
    # survive a given listener's upstream filters.
    if episode_date and all_clusters:
        try:
            from models.db import get_session as _gs, DedupPair
            _ps = _gs()
            try:
                existing = {(p.story_a, p.story_b) for p in _ps.query(DedupPair).filter(
                    DedupPair.episode_date == episode_date).all()}
                added = 0
                for group in all_clusters:
                    ids = [stories[idx].id for idx in group
                           if isinstance(idx, int) and 0 <= idx < len(stories)
                           and not getattr(stories[idx], 'force_separate', 0)]
                    for i in range(len(ids)):
                        for j in range(i + 1, len(ids)):
                            a, b = sorted((ids[i], ids[j]))
                            if (a, b) not in existing:
                                existing.add((a, b))
                                _ps.add(DedupPair(episode_date=episode_date,
                                                  story_a=a, story_b=b))
                                added += 1
                _ps.commit()
                if added:
                    log(f"[Dedup] stored {added} same-event pairs for {episode_date}")
            finally:
                _ps.close()
        except Exception as e:
            log(f"[Dedup] pair store skipped: {e}")

    try:
        clusters = all_clusters

        if not clusters:
            log(f"[Dedup] No LLM clusters found, returning {len(stories)} stories")
            return stories

        deduped = []
        used = set()
        for cluster in clusters:
            if not isinstance(cluster, list) or not cluster:
                continue
            # force_separate means "never group this story": it stays out of
            # `used`, drops through to the bottom loop, and survives alone.
            valid_indices = [idx for idx in cluster
                             if isinstance(idx, int) and 0 <= idx < len(stories)
                             and idx not in used
                             and not getattr(stories[idx], 'force_separate', 0)]
            if not valid_indices:
                continue
            for idx in valid_indices:
                used.add(idx)
            cluster_stories = [stories[idx] for idx in valid_indices]
            best = max(cluster_stories, key=lambda s: _cluster_pick_score(s))
            best._cluster_size = len(cluster_stories)
            deduped.append(best)
            for s in cluster_stories:
                if s is not best and hasattr(s, 'id') and s.id:
                    if not hasattr(_dropped_ids_local, 'ids'): _dropped_ids_local.ids = []
                    _dropped_ids_local.ids.append(s.id)

        for i, s in enumerate(stories):
            if i not in used:
                deduped.append(s)

        if len(deduped) < len(stories) * 0.4:
            log(f"[Dedup] LLM over-clustered ({len(stories)} -> {len(deduped)}), falling back to text dedup")
            return _text_dedup_stories(stories)

        log(f"[Dedup] LLM clustered {len(stories)} stories into {len(deduped)} ({len(stories) - len(deduped)} duplicates removed)")
        return deduped

    except Exception as e:
        log(f"[Dedup] LLM dedup failed, falling back to text dedup: {e}")
        return _text_dedup_stories(stories)
