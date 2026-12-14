"""Shared utilities for entity normalization and topic labels across the pipeline.

Three-tier entity resolution:
1. Static ENTITY_ALIASES + DB-persisted aliases (instant, zero cost)
2. Fuzzy matching via rapidfuzz (catches near-misses like typos/accents)
3. LLM batch resolution for semantic equivalence (discovers new aliases)
"""
import re
from functools import lru_cache as _lru_cache

from pipeline.progress import log
from pipeline.llm_usage import tagged

try:
    from unidecode import unidecode as _unidecode
except ImportError:
    _unidecode = lambda s: s

try:
    from rapidfuzz import fuzz as _fuzz
except ImportError:
    _fuzz = None


COMMON_ENTITIES = frozenset({
    'trump', 'biden', 'congress', 'senate', 'united states', 'us',
    'white house', 'iran', 'china', 'russia', 'ukraine',
    'washington', 'new york',
})

_bootstrap_data = None


def _load_bootstrap():
    """Load and cache the full bootstrap data."""
    global _bootstrap_data
    if _bootstrap_data is not None:
        return _bootstrap_data
    import json as _json
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sources", "entity_bootstrap.json")
    try:
        with open(path) as f:
            _bootstrap_data = _json.load(f)
    except Exception:
        _bootstrap_data = {}
    return _bootstrap_data


def _load_bootstrap_aliases():
    """Load entity aliases from sources/entity_bootstrap.json."""
    data = _load_bootstrap()
    aliases = {}
    for category in data.get("aliases", {}).values():
        aliases.update(category)
    return aliases


ENTITY_ALIASES = _load_bootstrap_aliases()

_db_aliases = {}
_db_case_sensitive = {}  # variant (original case) -> canonical for case-sensitive entries
_db_aliases_loaded = False


def _load_db_aliases():
    """Load active persisted aliases from DB into memory. Called once on first use."""
    global _db_aliases, _db_case_sensitive, _db_aliases_loaded
    if _db_aliases_loaded:
        return
    try:
        from models.db import get_session, EntityAlias
        session = get_session()
        try:
            for a in session.query(EntityAlias).filter(
                EntityAlias.status.in_(["active", "approved"])
            ).all():
                if a.case_sensitive:
                    _db_case_sensitive[a.variant] = a.canonical.lower()
                else:
                    _db_aliases[a.variant.lower()] = a.canonical.lower()
        finally:
            session.close()
        _db_aliases_loaded = True
    except Exception:
        _db_aliases_loaded = True


def reload_aliases():
    """Force reload aliases from DB (call after approving pending aliases)."""
    global _db_aliases_loaded
    _db_aliases.clear()
    _db_case_sensitive.clear()
    _db_aliases_loaded = False
    _load_db_aliases()
    _clear_resolution_cache()


def _clear_resolution_cache():
    """Drop memoised resolutions. MUST be called wherever the alias table
    changes, or a newly approved alias is ignored for the life of the process."""
    try:
        resolve_entity.cache_clear()
    except AttributeError:
        pass


def _save_alias(variant, canonical, source="llm"):
    """Persist a new alias to the DB. LLM-discovered ones go to pending review.

    Auto-rejects if a relationship already exists between the two entities
    (they're related but distinct, not aliases).
    """
    try:
        from models.db import get_session, EntityAlias, Entity, EntityRelationship
        session = get_session()
        try:
            existing = session.query(EntityAlias).filter_by(variant=variant.lower()).first()
            if existing:
                return
            status = "pending" if source == "llm" else "active"
            # Auto-reject if entities have a known relationship
            if source == "llm":
                v_ent = session.query(Entity).filter_by(canonical=variant.lower()).first()
                c_ent = session.query(Entity).filter_by(canonical=canonical.lower()).first()
                if v_ent and c_ent:
                    has_rel = session.query(EntityRelationship).filter(
                        ((EntityRelationship.source_entity_id == v_ent.id) &
                         (EntityRelationship.target_entity_id == c_ent.id)) |
                        ((EntityRelationship.source_entity_id == c_ent.id) &
                         (EntityRelationship.target_entity_id == v_ent.id))
                    ).first()
                    if has_rel:
                        status = "rejected"
            session.add(EntityAlias(
                variant=variant.lower(), canonical=canonical.lower(),
                source=source, status=status,
            ))
            session.commit()
        finally:
            session.close()
    except Exception:
        pass


def _get_all_aliases():
    """Return all aliases: static base + DB overrides/additions."""
    _load_db_aliases()
    combined = dict(ENTITY_ALIASES)
    combined.update(_db_aliases)
    return combined


def _load_bootstrap_acronyms():
    """Load case-sensitive acronyms from sources/entity_bootstrap.json."""
    return _load_bootstrap().get("case_sensitive_acronyms", {})


CASE_SENSITIVE_ACRONYMS = _load_bootstrap_acronyms()


# Acronyms that genuinely name more than one thing. `resolve_entity` is
# context-free by design - it takes a string, not a story - so an ambiguous
# acronym cannot be settled there. It is settled here, where the story text is
# in hand.
#
# ICE is the live example. Four stories covered the same deal on 2026-09-10:
# three extracted "Intercontinental Exchange" and one, whose headline read "ICE
# to buy MarketAxess", extracted "ICE" - which resolves to the immigration
# agency. That single story then shared no entity with its own duplicates while
# gaining a false link to immigration coverage, and a finance story taught the
# listener's ICE-agency preference.
#
# The default is deliberately the DOMINANT reading in this feed set (88 mentions
# of the agency against 2 of the exchange); a rewrite only happens when the
# story text names the alternative outright.
AMBIGUOUS_ACRONYMS = {
    "ice": [("intercontinental exchange", "Intercontinental Exchange"),
            ("nyse", "Intercontinental Exchange")],
    "mls": [("major league soccer", "Major League Soccer"),
            ("multiple listing service", "Multiple Listing Service")],
    "aca": [("affordable care act", "Affordable Care Act"),
            ("american camp association", "American Camp Association")],
}


_ENTITY_TYPE_CACHE = None


def _entity_type_map():
    """(canonical -> entity_type, set of alias targets), cached per process.

    Same staleness profile as `_load_db_aliases`, which also loads once and is
    never invalidated - a type does not change under a running pipeline, and a
    per-story query here would run on every scored story.
    """
    global _ENTITY_TYPE_CACHE
    if _ENTITY_TYPE_CACHE is not None:
        return _ENTITY_TYPE_CACHE
    types, targets = {}, set()
    try:
        from models.db import Entity, get_session
        s = get_session()
        try:
            for e in s.query(Entity).all():
                if e.entity_type:
                    types[e.canonical] = e.entity_type
        finally:
            s.close()
        targets = set(_get_all_aliases().values())
    except Exception:
        pass
    _ENTITY_TYPE_CACHE = (types, targets)
    return _ENTITY_TYPE_CACHE


def dedupe_entities(entities):
    """Collapse a story's entity list to one string per real-world thing.

    Two separate causes, both measured on 2590 stories where 241 (9.3%) carried
    entities resolving to the same thing:

    - The NYT enrichment deduped on exact lowercase, so it appended "Daniel
      McKee" beside our "Dan McKee" and "Democratic Party" beside "Democratic".
    - The scorer itself emits both a full name and a short form for the same
      subject: ["Donald Trump", "Trump"], ["Alternative for Germany", "AfD"],
      ["American Express", "Amex"], and sometimes the literal same string twice.

    A duplicate is not cosmetic here. Entity OVERLAP is the quantity
    `_days_running` and `_cross_day_grouping` both threshold on, so one subject
    counted twice inflates overlap and can manufacture a thread that is not
    there.

    Within a single story a forename prefix is also collapsed - "Dan McKee" and
    "Daniel McKee" are certainly one person when they appear in the SAME story.
    That is deliberately not done in `resolve_entity`, where there is no such
    context and "Sam Smith" and "Samantha Smith" could be two people.
    """
    kept = {}          # canonical -> label we will keep
    order = []
    for e in entities or []:
        if e is None:
            continue
        label = str(e).strip()
        if not label:
            continue
        canon = resolve_entity(label) or label.lower()
        if canon in kept:
            # Prefer the fuller spelling as the visible label.
            if len(label) > len(kept[canon]):
                kept[canon] = label
            continue
        kept[canon] = label
        order.append(canon)

    # Second pass: same surname, one forename a prefix of the other.
    merged = set()
    for i, a in enumerate(order):
        if a in merged:
            continue
        aw = kept[a].split()
        if len(aw) < 2:
            continue
        for b in order[i + 1:]:
            if b in merged:
                continue
            bw = kept[b].split()
            if len(bw) < 2 or aw[-1].lower() != bw[-1].lower():
                continue
            fa, fb = aw[0].lower(), bw[0].lower()
            if fa == fb or not (fa.startswith(fb) or fb.startswith(fa)):
                continue
            # Keep the EARLIER entry's position, but take the fuller spelling
            # as its label - dropping the first occurrence would reorder the
            # story's entities for no reason.
            kept[a] = max(kept[a], kept[b], key=len)
            merged.add(b)

    # Third pass: a bare GIVEN NAME beside the person it belongs to. The NYT
    # obituary carried "Dr. Anthony Robbins" and a bare "Anthony"; 111 such
    # pairs appeared over three weeks.
    #
    # Gated hard on TYPE, because the general shape is mostly legitimate: of
    # 1356 bare-first-token pairs, 594 have a product as the longer entity and
    # 313 an organisation - `Sony` + `Sony Music`, `Louisiana` + `Louisiana
    # Health Department`, `Senate` + `Senate runoff` are all two real things.
    # Only a PERSON collapses.
    #
    # Two further guards, each earned by a case that would otherwise be wrong:
    #   - the bare token is itself a recognised name (an alias target), so
    #     `Trump` + `Trump Family` and `Claude` + `Claude Fable` stay apart.
    #   - the bare token is a substantial entity of another KIND, so `Israel`
    #     the country does not merge into `Israel Katz` the person, nor
    #     `Chelsea` the club into `Chelsea McGillivray`.
    # Measured over three weeks: 98 collapse, 13 correctly skipped.
    types, alias_targets = _entity_type_map()
    for i, a in enumerate(order):
        if a in merged:
            continue
        # Compare against the CANONICAL, not the label. The label keeps the
        # honorific it was written with, so "Dr. Anthony Robbins" starts with
        # "Dr." while its canonical starts with "anthony" - matching on the
        # label silently skipped every titled name, which is the exact case
        # this pass was added for.
        aw = a.split()
        if len(aw) < 2 or types.get(a) != "person":
            continue
        for b in order:
            if b in merged or b == a:
                continue
            if " " in b or b != aw[0]:
                continue
            if b in alias_targets:
                continue
            bt = types.get(b)
            if bt in ("place", "organization", "product"):
                continue
            merged.add(b)

    return [kept[c] for c in order if c not in merged]


def disambiguate_entities(entities, title, summary=""):
    """Rewrite an ambiguous acronym when the story text names which one it is."""
    text = f"{title or ''} {summary or ''}".lower()
    out = []
    for e in entities or []:
        key = str(e).strip().lower()
        readings = AMBIGUOUS_ACRONYMS.get(key)
        if readings:
            for needle, replacement in readings:
                if needle in text:
                    out.append(replacement)
                    break
            else:
                out.append(e)
        else:
            out.append(e)
    seen, uniq = set(), []
    for e in out:
        k = str(e).strip().lower()
        if k and k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq


# Cached because `_days_running` resolves every entity of every candidate
# against every entity of every coverage row - tens of thousands of calls per
# run, and a miss walks the whole alias table doing fuzzy comparisons. Staleness
# is not a new risk: `_load_db_aliases()` already loads once per process and is
# never invalidated, so this cache can only be as stale as the table it reads.
@_lru_cache(maxsize=50000)
def resolve_entity(e):
    """Resolve an entity to its canonical form.

    Checks: case-sensitive acronyms -> DB aliases -> fuzzy match -> normalize.
    Uses original case as a signal:
    - All-caps short words check CASE_SENSITIVE_ACRONYMS first
    - All-lowercase input skips person aliases to avoid "musk" -> "elon musk"
    """
    original = e.strip()
    lower = _unidecode(original).lower().strip()

    # Case-sensitive aliases: only resolve when input case matches the variant exactly
    _load_db_aliases()
    if original in _db_case_sensitive:
        return _db_case_sensitive[original]

    all_aliases = _get_all_aliases()

    # Direct alias lookup
    canonical = all_aliases.get(lower)
    if canonical:
        # If input is a single lowercase word and canonical is a multi-word person name,
        # skip the alias - "musk" the word shouldn't become "elon musk"
        if original == original.lower() and ' ' not in lower and ' ' in canonical and original[0:1].islower():
            return lower
        return canonical

    # Fuzzy match against known aliases (catches typos, minor variations).
    #
    # A typo does not ADD A WHOLE WORD. When one string is a strict sub-phrase of
    # the other, the longer one is a SPECIALISATION and collapsing them is wrong:
    # "fh gene therapy" -> "familial hypercholesterolemia" is a correct alias, and
    # fuzz.ratio("gene therapy", "fh gene therapy") is 88.9, so every generic
    # "gene therapy" story was being tagged with a specific inherited cholesterol
    # disorder. Same shape turned "data center" into "ai data centers". That
    # corrupts entity overlap, which is what dedup, _days_running and
    # _cross_day_grouping all turn on.
    _lower_words = lower.split()

    def _is_subphrase(a_words, b_words):
        n = len(a_words)
        return n < len(b_words) and any(
            b_words[i:i + n] == a_words for i in range(len(b_words) - n + 1))

    if _fuzz and len(lower) > 4:
        best_score, best_canonical = 0, None
        for variant, canon in all_aliases.items():
            if abs(len(lower) - len(variant)) > 3:
                continue
            v_words = variant.split()
            if _is_subphrase(_lower_words, v_words) or \
               _is_subphrase(v_words, _lower_words):
                continue
            score = _fuzz.ratio(lower, variant)
            if score > best_score and score >= 88:
                best_score = score
                best_canonical = canon
        if best_canonical:
            return best_canonical

    return normalize_entity(lower, proper=original[:1].isupper())


# Words ending in -ies that are an -ie noun plus s, NOT a pluralised -y noun.
# "movies" -> movie, not movy. Listed rather than inferred: English gives no
# morphological signal that separates these from "batteries" -> battery.
_IE_PLURAL_WORDS = frozenset({
    "movies", "calories", "zombies", "cookies", "rookies", "selfies",
    "smoothies", "prairies", "genies", "hoodies", "brownies", "birdies",
    "veggies", "aunties", "newbies", "collies", "bogies", "caddies",
    "freebies", "goalies", "junkies", "pinkies", "techies", "yuppies",
})

# Identical in singular and plural - singularising them invents a word.
_NEVER_SINGULAR = frozenset({"series", "species"})

# Final words whose trailing s is never a plural to strip. Checked against the
# last token, because "hacker news" and "delta skymiles" do not end in any of
# the whole-string suffixes above.
_NOT_PLURAL_WORDS = frozenset({
    "news", "times", "lines", "airlines", "miles", "skymiles", "lifemiles",
    "rewards", "honors", "privileges", "games", "series", "works", "press",
    "analytics", "dynamics", "systems", "solutions", "sciences", "labs",
    "studios", "partners", "holdings", "industries", "technologies",
})


# Names whose trailing s survives every ending-based rule above.
_NOT_PLURAL = frozenset({
    "starbucks", "reuters", "yankees", "dodgers", "lakers", "celtics", "steelers",
    "packers", "knicks", "rangers", "warriors", "raiders", "bears", "giants",
    "cowboys", "eagles", "saints", "chiefs", "titans", "jets",
    "brussels", "naples", "cannes", "versailles", "buenos aires",
    "netherlands", "highlands", "midlands", "falklands",
    # Brand and publication names whose trailing s is part of the name. These
    # were previously "protected" by alias entries that mapped them to the
    # mangled form (delta air lines -> delta air line); removing those aliases
    # exposed them to the naive rule, so they belong here instead.
    "delta air lines", "united airlines", "american airlines", "alaska airlines",
    "hawaiian airlines", "spirit airlines", "frontier airlines",
    "windows", "threads", "measles", "hilton honors", "ultimate rewards",
    "choice privileges", "membership rewards", "new york times", "taylor farms",
    "financial times", "los angeles times", "sunday times", "aadvantage miles",
    "athens", "philippines", "maldives", "seychelles", "wales", "andes",
    "alps", "pyrenees", "himalayas", "everglades", "hers", "aires",
})


# ASCII hyphen plus the unicode dash range (non-breaking, figure, en, em).
_HONORIFIC = re.compile(
    r"^(dr|mr|mrs|prof|professor|sen|senator|rep|representative|gov|governor|"
    r"judge|sir|dame|rev)\.?\s+", re.I)

_HYPHENS = re.compile(r"[-\u2010-\u2015]")
# Leading US qualifier: "u.s. ", "us ", "the ".
_US_PREFIX = re.compile(r"^(?:u\.?s\.?a?|the)\s+")

# "U.S. Military", "US Military" and "United States Military" are ONE institution
# spelled three ways, and each spelling became its own entity: 54 concepts were
# split across 121 prefixed spellings holding 622 mentions, including military
# (37/33/12), treasury (67/3), navy (46/13) and house of representatives
# (16/12/3). The listener flagged the visible symptom - "United States Senate vs Senate
# topic chips?" - but the cost is not cosmetic: mentions never accumulate, and
# preference learning keys off whichever spelling that outlet happened to use.
#
# This CANONICALISES the spelling to "us "; it does NOT strip the qualifier.
# That distinction is the whole safety property. Stripping would merge
# "us inflation" into "inflation" (111 mentions, a different claim) and
# "us mexico border" into "mexico border"; rewriting the spelling cannot change
# the referent, because all three spellings already carry the same qualifier.
#
# Bare "usa " is DELIBERATELY excluded - the existing fallback's `a?` would turn
# "USA Today" into "Today". A period or the spelled-out form is required, which
# no newspaper masthead has.
_US_SPELLING = re.compile(r"^(?:united\s+states|u\.\s*s\.?)\s+")


def normalize_entity(e, proper=None):
    """Normalize an entity name for basic matching.
    Handles plural/singular (Houthis->Houthi) and transliteration."""
    if proper is None:
        proper = e[:1].isupper()
    e = _unidecode(e).lower().strip()
    if len(e) <= 4:
        return e
    # Before the alias lookup, so one curated alias covers all three spellings
    # instead of the table having to carry "us congress" AND "u.s. congress" by
    # hand - which it does today, for exactly this reason.
    _sp = _US_SPELLING.match(e)
    if _sp:
        e = "us " + e[_sp.end():].strip()
    all_aliases = _get_all_aliases()
    if e in all_aliases:
        return all_aliases[e]
    # Hyphens are a spelling choice, not a distinction. Outlets disagree freely -
    # "electric-shock gloves" (Guardian) and "electric shock gloves" (PBS) are
    # the same object - and two spellings mean two canonicals, so entity overlap
    # between the two stories collapsed to a single shared name and
    # `_days_running` scored the thread at 0 days. That let the SAME ICE shock
    # gloves story run on 2026-08-13, 08-24 and 09-03.
    #
    # Done AFTER the alias lookup so a hyphenated alias still resolves by its
    # stored spelling, and it is safe for names: "COVID-19" and "T-Mobile"
    # normalise consistently whichever way an outlet spells them. Measured: 27
    # entity groups in the live table differ ONLY by hyphenation, including
    # "weight-loss drug", "open-source ai", "supply-chain attack" and "gpt-5.6".
    e = _HYPHENS.sub(" ", e)
    e = " ".join(e.split())
    if e in all_aliases:
        return all_aliases[e]
    # An honorific is a form of address, not part of the name. "Dr. Anthony
    # Robbins" and "Anthony Robbins" appeared as two chips on the same NYT
    # obituary, alongside a bare "Anthony" - three canonicals for one man.
    #
    # DELIBERATELY NARROW, because the obvious list is a minefield. Measured over
    # 17,232 stories, a naive strip of every honorific-looking prefix would have
    # mangled "Justice Department" -> "department", "Gen Digital" -> "digital",
    # "MS Paint" -> "paint" and "DR Congo" -> "congo". So `justice`, `gen`, `ms`,
    # `pres`, `fr`, `lt`, `col`, `capt` and `sgt` are all EXCLUDED, and what
    # remains must look like a person: two or more tokens, so "DR Congo" keeps
    # its country and only "Dr Alex Armitage" loses its title.
    _h = _HONORIFIC.match(e)
    if _h:
        rest = e[_h.end():].strip()
        if len(rest.split()) >= 2:
            e = rest
            if e in all_aliases:
                return all_aliases[e]
    # A leading "U.S." is a qualifier, not part of the name. The alias table
    # carries "immigration and customs enforcement" -> "ice (agency)" but not
    # the "u.s." prefixed spelling, and the table already has to list "us
    # congress" AND "u.s. congress" by hand for the same reason. Strip it as a
    # FALLBACK only, so an exact alias always wins: "us treasury" is not a key,
    # but stripping to "treasury" finds the alias that maps back to it.
    _stripped = _US_PREFIX.sub("", e).strip()
    if _stripped and _stripped != e and _stripped in all_aliases:
        return all_aliases[_stripped]
    # Strip trailing 's' for plural (Houthis -> Houthi).
    #
    # The exception list has to carry every ending where a trailing s is NOT a
    # plural, or real names get mangled. Measured on 32 samples, 16 came back
    # wrong: "Starbucks" -> starbuck, "Reuters" -> reuter, "Netherlands" ->
    # netherland, "Athens" -> athen, and every -ics word ("politics" ->
    # politic, "physics" -> physic, "economics" -> economic). A mangled
    # canonical never matches the real entity, so mentions do not accumulate
    # and preferences key off a name that does not exist.
    if e.endswith('s') and len(e) > 5:
        # 'ics' only - adding 'es'/'ds'/'os' would also protect real plurals
        # like "companies", "funds" and "photos".
        #
        # The LAST WORD is what matters, not the whole string's ending:
        # "hacker news" does not end in any protected suffix, so it became
        # "hacker new" even though bare "news" was safe. Checking the final
        # token fixes the whole class - news, times, lines, miles, rewards.
        #
        # Only COMMON nouns are singularised. A capitalised input is a name, and
        # names ending in s are everywhere: Roberts, Sanders, Edwards, Torres,
        # Hastings, Stamos, Yiannopoulos, Massachusetts. No suffix list scales
        # to surnames, and getting one wrong is expensive - "sander" never
        # matches Bernie Sanders again, so his mentions stop accumulating.
        #
        # Genuine proper-noun plurals are handled by explicit aliases instead
        # (houthis -> houthi lives in entity_bootstrap.json), which is a list of
        # the cases that actually arise rather than a guess about spelling.
        last = e.rsplit(" ", 1)[-1]
        if not proper \
                and not e.endswith(('ss', 'us', 'as', 'is', 'nis', 'ms', 'nes',
                                    'mes', 'ys', 'ics')) \
                and e not in _NOT_PLURAL and last not in _NOT_PLURAL_WORDS:
            # '-ies' is '-y' pluralised, not a bare 's'. Stripping only the 's'
            # produced 275 entities in the live table with a broken tail:
            # "batteries" -> batterie, "companies" -> companie, "casualties" ->
            # casualtie, "vulnerabilities" -> vulnerabilitie, "universities" ->
            # universitie. None of those ever matches the real entity, so
            # mentions stop accumulating and every preference keys off a name
            # that does not exist.
            #
            # The rule is NOT unconditional: "movies" and "calories" are an -ie
            # word plus s, and -ies -> -y would give "movy" and "calory". Those
            # are listed rather than guessed at, the same way _NOT_PLURAL lists
            # the -s exceptions, because English does not distinguish the two
            # shapes morphologically. Capitalised inputs never reach here, so
            # surnames like Mackenzie and Massie are already safe.
            if last in _NEVER_SINGULAR:
                pass          # "series"/"species" are already both forms
            elif last.endswith("ies") and len(last) > 4 \
                    and last not in _IE_PLURAL_WORDS:
                e = e[:-3] + "y"
            else:
                e = e[:-1]
    # Strip trailing duplicate 'y' for transliteration variants (Zelenskyy -> Zelensky)
    if len(e) > 5 and e.endswith('yy'):
        e = e[:-1]
    return e


ENTITY_ALIAS_INSTRUCTION = """Group these entities that refer to the same person, organization, or concept.
Return groups where multiple names refer to the same entity.

Rules:
- Full name and last name are the same: "Elon Musk" and "Musk" -> canonical "elon musk"
- Titles and names: "President Lula" and "Luiz Inacio Lula da Silva" -> canonical "lula"
- Abbreviations: "European Central Bank" and "ECB" -> canonical "ecb"
- Only group entities that DEFINITELY refer to the same thing
- For PEOPLE: use the most recognizable short form. If the last name is distinctive (trump, obama, musk, zelensky), use it alone. If the last name is a common word or surname (cook, harris, collins, bush, abbott), use first name or "firstname lastname" instead. "tim cook" not "cook", "kamala" not "harris".
- For ORGANIZATIONS: use the common abbreviation or short name as canonical
- Do NOT group BBC sub-brands (BBC Panorama, BBC Radio) with "BBC" - these are distinct programs
- Do NOT group a political party with its committee (DNC is not the same as Democrats)
- Skip entities that have no variants (appear only once with one form)"""


ENTITY_TYPE_INSTRUCTION = """Classify each entity by type and write a brief one-line description.

Types: person, organization, place, event, product, other

Rules:
- Government agencies (FBI, CIA, EPA, SEC, IRS, CDC, NSA, DHS, NIH) are "organization"
- Countries, cities, regions, territories (Gaza, Ukraine, Taiwan) are "place"
- Religious/cultural observances (Arbaeen, Ramadan, Hajj) are "event"
- Companies, political parties, sports teams, media outlets are "organization"
- Software, hardware, apps, devices, medications are "product"
- Individuals (politicians, CEOs, athletes, celebrities) are "person"
- Stock indices (S&P 500, Nasdaq) are "other"
- Keep descriptions concise: one sentence, factual, no opinions"""


STORY_CONCEPTS_INSTRUCTION = """For each story, identify 1-2 subject concepts that capture what the story is fundamentally about.

Subject concepts are broad topics or fields, NOT named entities (people, companies, places).
Good examples: "gene therapy", "AI safety", "foster care", "climate policy", "electric vehicles",
"renewable energy", "housing affordability", "immigration policy", "quantum computing",
"weight loss drugs", "autonomous driving", "space exploration", "cybersecurity",
"mental health", "food safety", "nuclear energy", "cryptocurrency regulation"

Bad examples (these are named entities, not concepts): "OpenAI", "Elon Musk", "FDA", "Tesla"

Return 1-2 concepts per story. Use lowercase. Be specific but not overly narrow."""


def normalize_common():
    """Entities too common to be evidence that two stories share a subject.

    COMMON_ENTITIES alone held **12** names and did not include "united states",
    "israel", "AI" or "cybersecurity", while `blocked_entities` - the maintained
    list of names that identify nothing - held 178 with ZERO overlap. Cross-day
    linking therefore counted them as distinguishing: 14 of 895 real links rested
    entirely on them, pairing "Trump Mocks Data-Center Opponents" with "The
    Cybersecurity Apocalypse Is Coming" and "House passes funding bill" with
    "High Debt and Rising Prices Catch Up to Trump".

    A false prior is worse than no prior: it tells the freshness prompt a story
    was already covered when it was not, so a genuinely new story is dropped as
    stale. Blocked entities are non-distinguishing BY DEFINITION - that is what
    blocking them means - so the two lists belong together.
    """
    common = frozenset(normalize_entity(e) for e in COMMON_ENTITIES)
    try:
        blocked = frozenset(normalize_entity(str(b)) for b in (_get_blocked_entities() or ()))
    except Exception:
        blocked = frozenset()
    return common | blocked


@tagged("entity_alias")
def resolve_entities_batch(entity_lists):
    """Use LLM to normalize a batch of entity lists to canonical forms.

    Discovers new aliases and persists them to the DB for future use.
    """
    from pipeline.llm import llm_complete_json, has_llm_key
    if not has_llm_key():
        return {}

    all_aliases = _get_all_aliases()
    unknown = set()
    for ent_list in entity_lists:
        if not ent_list:
            continue
        for e in ent_list:
            lower = _unidecode(e).lower().strip()
            if lower not in all_aliases and len(lower) > 2:
                # Also skip if fuzzy-matched
                if _fuzz:
                    matched = any(_fuzz.ratio(lower, v) >= 88 for v in all_aliases if abs(len(lower) - len(v)) <= 3)
                    if matched:
                        continue
                unknown.add(e.strip())

    if len(unknown) < 5:
        return {}

    entity_sample = sorted(unknown)[:80]
    NORM_SCHEMA = {
        "type": "object",
        "properties": {
            "aliases": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "variants": {"type": "array", "items": {"type": "string"}},
                        "canonical": {"type": "string"},
                    },
                    "required": ["variants", "canonical"],
                },
            },
        },
        "required": ["aliases"],
    }

    try:
        import json
        from pipeline.prompt_manager import get_prompt as _gp_ent
        _alias_rules, _, _ = _gp_ent("entity_alias", ENTITY_ALIAS_INSTRUCTION)
        result = llm_complete_json(
            f"""{_alias_rules}

Entities:
{json.dumps(entity_sample)}""",
            schema=NORM_SCHEMA,
            max_tokens=1500,
        )
        _log_entity_example("entity_alias", entity_sample, result)
        new_aliases = {}
        for group in result.get("aliases", []):
            canonical = group.get("canonical", "").lower().strip()
            if not canonical:
                continue
            for variant in group.get("variants", []):
                key = _unidecode(variant).lower().strip()
                if key and key != canonical:
                    new_aliases[key] = canonical
                    _db_aliases[key] = canonical
                    _save_alias(key, canonical, source="llm")
                    _clear_resolution_cache()

        if new_aliases:
            log(f"[Entities] LLM resolved {len(new_aliases)} new aliases (persisted to DB)")
        return new_aliases
    except Exception as e:
        log(f"[Entities] LLM entity resolution failed: {e}")
        return {}


_GENERIC_CONCEPTS = frozenset({
    "health", "art", "software", "nature", "insurance", "religion",
    "literature", "biology", "philosophy", "entertainment",
    "documentation", "advocacy", "transparency", "innovation",
    "productivity", "archaeology", "sociology", "geography",
    "forestry", "recycling", "hospitality", "advertising",
    "nutrition", "architecture", "marketing", "recruitment",
    "citizenship", "loneliness", "volunteering", "parenting",
    "folklore", "nostalgia", "poverty", "censorship", "democracy",
    "violence", "displacement", "harassment", "exile", "adaptation",
    "policing", "detention", "sentencing", "spirituality",
    "self-help", "minimalism", "self-determination", "philanthropy",
    "networking", "entrepreneurship", "footwear", "neutrality",
    "pageantry", "counterculture", "botany", "gerrymandering",
    "emulation", "parasitology", "paleontology", "epidemiology",
    "scholarship", "logging", "monopoly", "cryptography",
    "etymology", "meteorology", "preservation", "mixology",
    "microbiology", "insolvency", "counterinsurgency", "ecology",
    "disarmament", "podiatry", "entomology", "globalization",
    "counterterrorism", "counterintelligence", "psychotherapy",
    "deforestation", "authoritarianism", "caregiving", "healthcare",
    "weaponry", "cartography", "gastroenterology", "hydropower",
    "outsourcing", "pharmacology", "brokerage", "endocrinology",
    "immunology", "literacy", "bioeconomy", "transhumanism",
    "biosecurity", "containerization", "decolonization", "geology",
    "agritech", "ornithology", "viticulture", "neurobiology",
    "musicology", "volcanology", "filmmaking", "biography",
    "defamation", "monetization", "theatre", "glaciology",
    "cybercrime", "litigation", "seismology", "gastronomy",
    "paleoclimatology", "oceanography", "embezzlement", "zoology",
    "oncology", "cardiology", "biotechnology", "criminality",
    "desegregation", "corruption", "extremism",
    "co-living", "plagiarism", "rehabilitation", "anti-corruption",
    "securitization", "neurotechnology", "livestreaming",
    "transportation", "doping", "scams", "fraud",
})


def _is_generic_concept(name):
    """Check if a concept name is too generic to be useful."""
    return name in _GENERIC_CONCEPTS or name in _TOPIC_OVERLAP


_TOPIC_OVERLAP = frozenset({
    "ai", "real estate", "fertility", "cybersecurity", "homelab",
    "astronomy", "running", "football", "technology", "finance",
    "gaming", "music", "education",
})


_blocked_entities_cache = None


def _get_blocked_entities():
    """Load blocked entity set from bootstrap. Cached after first call."""
    global _blocked_entities_cache
    if _blocked_entities_cache is not None:
        return _blocked_entities_cache
    bootstrap = _load_bootstrap()
    blocked = set(b for b in bootstrap.get("blocked_entities", []) if not b.startswith("_comment"))
    # Also block all topic labels and keys
    from config import TOPIC_LABELS
    for key, label in TOPIC_LABELS.items():
        blocked.add(key.replace("_", " "))
        blocked.add(label.lower())
    _blocked_entities_cache = frozenset(blocked)
    return _blocked_entities_cache


def register_entity(raw_name, episode_date, session=None):
    """Register an entity in the Entity registry.

    Resolves via resolve_entity(), creates or updates the Entity record.
    Tracks display_name as the most common original-case form.
    Returns the Entity record (or None on error).
    """
    from models.db import get_session as _get_session, Entity
    canonical = resolve_entity(raw_name)
    if not canonical or len(canonical) < 2:
        return None
    if canonical in _get_blocked_entities():
        return None

    display = raw_name.strip()
    own_session = session is None
    if own_session:
        session = _get_session()
    try:
        entity = session.query(Entity).filter_by(canonical=canonical).first()
        if entity:
            entity.mention_count = (entity.mention_count or 0) + 1
            if episode_date and (not entity.last_seen or episode_date > entity.last_seen):
                entity.last_seen = episode_date
            # Update display_name if the new form looks better (title-case or more common)
            # Prefer forms that aren't all-lowercase
            if display and display != display.lower() and entity.display_name == entity.display_name.lower():
                entity.display_name = display
        else:
            _GENERIC_SUFFIXES = frozenset({
                "industry", "sector", "market", "policy", "data",
                "news", "report", "update", "analysis",
            })
            is_concept = (display == display.lower() and ' ' in canonical
                          and len(canonical) > 5 and not any(c.isdigit() for c in canonical)
                          and not any(w[0:1].isupper() for w in raw_name.split() if len(w) > 1)
                          and not _is_generic_concept(canonical)
                          and not any(canonical.endswith(' ' + s) for s in _GENERIC_SUFFIXES))
            home_topic = None
            if is_concept:
                home_topic = _load_bootstrap().get("concept_home_topics", {}).get(canonical)
            entity = Entity(
                canonical=canonical,
                display_name=display,
                first_seen=episode_date,
                last_seen=episode_date,
                mention_count=1,
                entity_type="concept" if is_concept else None,
                home_topic=home_topic,
            )
            session.add(entity)
        if own_session:
            session.commit()
        return entity
    except Exception:
        if own_session:
            session.rollback()
        return None
    finally:
        if own_session:
            session.close()


def register_entities_from_story(entity_list, episode_date, session=None):
    """Register all entities from a story's entity list. Batch-friendly."""
    if not entity_list:
        return
    for raw_name in entity_list:
        if isinstance(raw_name, str) and len(raw_name.strip()) > 1:
            register_entity(raw_name, episode_date, session=session)


@tagged("entity_classify")
def classify_entities_batch(entity_canonicals=None, max_batches=20, batch_size=50,
                            progress=None):
    """Classify untyped entities using the LLM.

    If entity_canonicals is None, queries for all entities with entity_type=None.
    Processes in batches of batch_size, up to max_batches iterations.
    Best-effort, non-fatal.

    `progress` is an optional `(user_id, episode_date)` pair. This phase runs
    for up to ~35 minutes (14 batches at ~2.5min) WITHOUT touching the progress
    record, which the stall watchdog reads - so a healthy run looked frozen for
    longer than the 20-minute alert threshold. It has to heartbeat.
    """
    from models.db import get_session as _get_session, Entity
    from pipeline.llm import llm_complete_json, has_llm_key

    if not has_llm_key():
        return

    import json

    CLASSIFY_SCHEMA = {
        "type": "object",
        "properties": {
            "entities": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "type": {"type": "string", "enum": ["person", "organization", "place", "event", "product", "other"]},
                        "description": {"type": "string"},
                    },
                    "required": ["name", "type", "description"],
                },
            },
        },
        "required": ["entities"],
    }

    total_classified = 0
    for batch_num in range(max_batches):
        session = _get_session()
        try:
            q = session.query(Entity).filter(Entity.entity_type.is_(None))
            if entity_canonicals:
                q = q.filter(Entity.canonical.in_(entity_canonicals))
            unclassified = q.limit(batch_size).all()

            if not unclassified:
                break

            names = [e.canonical for e in unclassified]

            from pipeline.prompt_manager import get_prompt as _gp_ent2
            _type_rules, _, _ = _gp_ent2("entity_type", ENTITY_TYPE_INSTRUCTION)
            result = llm_complete_json(
                f"""{_type_rules}

Entities to classify:
{json.dumps(names)}""",
                schema=CLASSIFY_SCHEMA,
                # 50 entities x (name + type + one-sentence description) cannot
                # fit in 2000 tokens, and Gemma reasons before it answers. This
                # truncated on 2026-09-01 with only ~371 tokens of input, which
                # the old code returned as a fragment.
                max_tokens=6000,
            )
            _log_entity_example("entity_type", names, result)

            classified = 0
            by_name = {e.canonical: e for e in unclassified}
            for item in result.get("entities", []):
                name = item.get("name", "").lower().strip()
                etype = item.get("type", "").lower().strip()
                desc = item.get("description", "").strip()
                entity = by_name.get(name)
                if entity and etype in ("person", "organization", "place", "event", "product", "other"):
                    entity.entity_type = etype
                    if desc:
                        entity.description = desc
                    classified += 1

            session.commit()
            total_classified += classified
            if classified:
                log(f"[Entities] Batch {batch_num + 1}: classified {classified}/{len(unclassified)} entities")
                if progress:
                    try:
                        from pipeline import progress as _prog
                        _prog.update(progress[0], progress[1], "scoring",
                                     f"Classifying entities (batch {batch_num + 1})", 100)
                    except Exception:
                        pass

            # If we classified very few, stop - likely hitting entities the LLM can't classify
            if classified < len(unclassified) * 0.3:
                break

        except Exception as e:
            session.rollback()
            log(f"[Entities] Entity classification batch {batch_num + 1} failed (non-fatal): {e}")
            break
        finally:
            session.close()

    if total_classified:
        log(f"[Entities] Total classified: {total_classified} entities across {batch_num + 1} batches")


@tagged("entity_concept")
def backfill_subject_concepts(days=7, batch_size=30):
    """Extract subject concepts from recent stories that only have named entities.

    Runs a lightweight LLM prompt per batch to identify 1-2 subject concepts
    (e.g. "gene therapy", "AI safety") and appends them to the story's entity list.
    Registers concept entities with entity_type="concept" and infers home_topics.
    """
    from models.db import get_session as _get_session, Story, Entity
    from pipeline.llm import llm_complete_json, has_llm_key
    from datetime import datetime as _dt, timedelta as _td
    import json as _json

    if not has_llm_key():
        print("[Concepts] No LLM key available")
        return

    session = _get_session()
    try:
        cutoff = (_dt.now() - _td(days=days)).strftime("%Y-%m-%d")
        stories = session.query(Story).filter(
            Story.episode_date >= cutoff,
            Story.base_score > 0.01,
            Story.entities.isnot(None),
        ).order_by(Story.episode_date.desc()).all()

        # Filter to stories that likely don't have concepts yet:
        # concepts are typically lowercase multi-word phrases without capitals
        concept_entities = {e.canonical for e in session.query(Entity).filter(
            Entity.entity_type == "concept"
        ).all()}

        needs_concepts = []
        for s in stories:
            try:
                ents = _json.loads(s.entities) if isinstance(s.entities, str) else s.entities
                has_concept = any(e.lower() in concept_entities for e in (ents or []))
                if not has_concept:
                    needs_concepts.append(s)
            except Exception:
                continue

        log(f"[Concepts] {len(needs_concepts)} of {len(stories)} stories need concept extraction")
        if not needs_concepts:
            return

        CONCEPT_SCHEMA = {
            "type": "object",
            "properties": {
                "stories": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "integer"},
                            "concepts": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["id", "concepts"],
                    },
                },
            },
            "required": ["stories"],
        }

        total_added = 0
        new_concepts = set()
        batches = [needs_concepts[i:i + batch_size] for i in range(0, len(needs_concepts), batch_size)]
        for batch_idx, batch in enumerate(batches):
            story_list = [{"id": s.id, "title": s.title, "topic": s.topic,
                           "summary": (s.clean_summary or s.summary or "")[:150]}
                          for s in batch]
            try:
                from pipeline.prompt_manager import get_prompt as _gp_ent2
                _concept_rules, _, _ = _gp_ent2("story_concepts", STORY_CONCEPTS_INSTRUCTION)
                result = llm_complete_json(
                    f"""{_concept_rules}

Stories:
{_json.dumps(story_list, indent=1)}""",
                    schema=CONCEPT_SCHEMA,
                    max_tokens=1500,
                )

                _log_entity_example("story_concepts", story_list, result)
                story_map = {s.id: s for s in batch}
                for item in result.get("stories", []):
                    sid = item.get("id")
                    concepts = item.get("concepts", [])
                    story = story_map.get(sid)
                    if not story or not concepts:
                        continue
                    # Append concepts to existing entity list
                    try:
                        existing = _json.loads(story.entities) if isinstance(story.entities, str) else story.entities
                        existing = list(existing or [])
                        for c in concepts[:2]:
                            c = c.strip().lower()
                            if c and len(c) > 2 and c not in {e.lower() for e in existing} and not _is_generic_concept(c):
                                existing.append(c)
                                new_concepts.add(c)
                                total_added += 1
                        story.entities = _json.dumps(existing)
                    except Exception:
                        continue

                session.commit()
                if (batch_idx + 1) % 10 == 0 or batch_idx == len(batches) - 1:
                    log(f"[Concepts] Batch {batch_idx + 1}/{len(batches)}: {total_added} concepts added so far")

            except Exception as e:
                log(f"[Concepts] Batch {batch_idx + 1} failed: {e}")
                # A failed commit leaves the batch's writes pending on the
                # session - the next batch's autoflush would retry them and
                # hold the write lock across its LLM call.
                try:
                    session.rollback()
                except Exception:
                    pass
                continue

        # Register concept entities
        for concept in new_concepts:
            if _is_generic_concept(concept):
                continue
            register_entity(concept, _dt.now().strftime("%Y-%m-%d"), session=session)
            entity = session.query(Entity).filter_by(canonical=concept).first()
            if entity and not entity.entity_type:
                entity.entity_type = "concept"
        session.commit()

        log(f"[Concepts] Done: {total_added} concepts added across {len(needs_concepts)} stories, {len(new_concepts)} unique concepts")

        # Run home_topic inference for new concepts
        _infer_concept_home_topics(session, new_concepts)
    finally:
        session.close()


def _infer_concept_home_topics(session, concept_names):
    """Infer home_topics for new concept entities from the stories they appear in."""
    from models.db import Entity, Story
    from collections import Counter
    import json as _json

    if not concept_names:
        return

    # Decide first, write once. Setting entity.home_topic inside the loop made
    # every following query autoflush - the session then held the SQLite write
    # lock across the remaining LIKE scans, starving other writers for the
    # duration of the loop.
    decisions = []
    for concept in concept_names:
        entity = session.query(Entity).filter_by(canonical=concept).first()
        if not entity or entity.home_topic:
            continue
        stories = session.query(Story).filter(
            Story.entities.like(f'%{concept}%'),
            Story.base_score > 0.01,
        ).limit(100).all()
        topic_counts = Counter()
        for s in stories:
            try:
                ents = _json.loads(s.entities) if isinstance(s.entities, str) else s.entities
                if concept in [e.lower() for e in (ents or [])]:
                    topic_counts[s.topic] += 1
            except Exception:
                continue
        total = sum(topic_counts.values())
        if total >= 3:
            top_topic, top_count = topic_counts.most_common(1)[0]
            if top_count / total > 0.5:
                decisions.append((entity, top_topic))
    for entity, top_topic in decisions:
        entity.home_topic = top_topic
    if decisions:
        session.commit()
        log(f"[Concepts] Inferred home_topic for {len(decisions)} concept entities")


def bootstrap_entity_home_topics():
    """Assign home_topic to entities based on which topic their stories appear in most.

    For entities with 5+ mentions, if >60% of story appearances are in one topic,
    sets home_topic to that topic. Run manually to populate the field.
    """
    from models.db import get_session as _get_session, Entity, Story
    import json as _json
    from collections import Counter

    session = _get_session()
    try:
        entities = session.query(Entity).filter(Entity.mention_count >= 5).all()
        log(f"[Entities] Bootstrapping home_topic for {len(entities)} entities (5+ mentions)...")

        updated = 0
        for entity in entities:
            # Find stories mentioning this entity via substring match on entity name
            search_term = entity.canonical
            if entity.display_name and len(entity.display_name) > len(search_term):
                search_term = entity.display_name
            stories = session.query(Story).filter(
                Story.entities.isnot(None),
                Story.entities.like(f'%{search_term}%')
            ).limit(200).all()

            if not stories:
                continue

            # Count topic occurrences, verifying via resolve_entity
            topic_counts = Counter()
            for s in stories:
                try:
                    ents = _json.loads(s.entities) if isinstance(s.entities, str) else s.entities
                    resolved = [resolve_entity(e).lower() for e in (ents or [])]
                    if entity.canonical.lower() in resolved:
                        topic_counts[s.topic] += 1
                except Exception:
                    continue

            total = sum(topic_counts.values())
            if total < 5:
                continue

            # Check if >60% are in one topic
            top_topic, top_count = topic_counts.most_common(1)[0]
            if top_count / total > 0.6:
                entity.home_topic = top_topic
                updated += 1

        session.commit()
        log(f"[Entities] Set home_topic for {updated}/{len(entities)} entities")

        # Print summary
        from collections import Counter as _Counter
        topic_summary = _Counter()
        for e in entities:
            if e.home_topic:
                topic_summary[e.home_topic] += 1
        if topic_summary:
            print("[Entities] Home topic distribution:")
            for topic, count in topic_summary.most_common():
                print(f"  {topic}: {count}")
    finally:
        session.close()


def bootstrap_entity_parents():
    """Assign parent_id based on name containment (e.g. 'apple tv' -> parent 'apple').

    For entities with canonical names of 3+ chars, checks if a higher-mention entity's
    canonical is contained in this entity's canonical. Skips short matches (<4 chars)
    and potential cycles. Run manually to populate the field.
    """
    from models.db import get_session as _get_session, Entity

    session = _get_session()
    try:
        # Get all entities ordered by mention_count desc (potential parents first)
        entities = session.query(Entity).order_by(Entity.mention_count.desc()).all()
        log(f"[Entities] Bootstrapping parent_id for {len(entities)} entities...")

        # Ordered list of potential parents (higher mentions = more likely parent)
        potential_parents = [(e.canonical, e) for e in entities if len(e.canonical) >= 4]

        updated = 0
        skipped_cycle = 0
        for entity in entities:
            if len(entity.canonical) < 3:
                continue
            if entity.parent_id is not None:
                continue  # already has a parent

            best_parent = None
            for parent_canonical, parent_entity in potential_parents:
                if parent_entity.id == entity.id:
                    continue
                if len(parent_canonical) < 4:
                    continue
                # Parent canonical must be a proper substring of child canonical
                if parent_canonical == entity.canonical:
                    continue
                if parent_canonical not in entity.canonical:
                    continue
                # The parent name must appear as a word boundary (not mid-word)
                # e.g., "apple" in "apple tv" is OK, but "app" in "apple" is not
                idx = entity.canonical.find(parent_canonical)
                end_idx = idx + len(parent_canonical)
                # Check start boundary
                if idx > 0 and entity.canonical[idx - 1] not in (' ', '-', '_'):
                    continue
                # Check end boundary
                if end_idx < len(entity.canonical) and entity.canonical[end_idx] not in (' ', '-', '_'):
                    continue

                # Check for cycles: parent should not already be a child of this entity
                check = parent_entity
                is_cycle = False
                depth = 0
                while check.parent_id and depth < 10:
                    if check.parent_id == entity.id:
                        is_cycle = True
                        break
                    parent_of_check = session.get(Entity, check.parent_id)
                    if not parent_of_check:
                        break
                    check = parent_of_check
                    depth += 1
                if is_cycle:
                    skipped_cycle += 1
                    continue

                # Higher mention count = better parent
                if parent_entity.mention_count > entity.mention_count:
                    best_parent = parent_entity
                    break  # parents are sorted by mention_count desc, so first match wins

            if best_parent:
                entity.parent_id = best_parent.id
                entity.relationship_type = "related"
                updated += 1

        session.commit()
        log(f"[Entities] Set parent_id for {updated} entities (skipped {skipped_cycle} cycles)")

        # Print some examples
        examples = session.query(Entity).filter(Entity.parent_id.isnot(None)).limit(20).all()
        if examples:
            print("[Entities] Example parent relationships:")
            for e in examples:
                parent = session.get(Entity, e.parent_id)
                if parent:
                    print(f"  {e.canonical} -> {parent.canonical} ({parent.mention_count} mentions)")
    finally:
        session.close()


_parent_cache = {}
_parent_cache_loaded = False


def _load_parent_cache():
    """Load entity parent mappings from DB into memory. Called once on first use."""
    global _parent_cache, _parent_cache_loaded
    if _parent_cache_loaded:
        return
    try:
        from models.db import get_session as _get_session, Entity
        session = _get_session()
        try:
            for e in session.query(Entity).filter(
                Entity.parent_id.isnot(None),
                Entity.relationship_type != "competitor_of",
            ).all():
                parent = session.query(Entity).get(e.parent_id)
                if parent:
                    _parent_cache[e.canonical] = parent.canonical
        finally:
            session.close()
        _parent_cache_loaded = True
    except Exception:
        _parent_cache_loaded = True


def expand_entity_set_with_parents(entity_set):
    """Expand a set of entity canonicals by adding their parent canonicals.

    Returns a new set containing all original entities plus any parent entities.
    Uses a cached mapping to avoid repeated DB lookups. Does not traverse
    grandparents (max depth 1).
    """
    _load_parent_cache()
    expanded = set(entity_set)
    for ent in entity_set:
        parent = _parent_cache.get(ent)
        if parent and parent not in expanded:
            expanded.add(parent)
    return expanded


_topic_labels_cache = None
_topic_labels_ts = 0


def get_topic_labels():
    """Get topic labels from DB with fallback to config. Cached for 60s."""
    import time
    global _topic_labels_cache, _topic_labels_ts
    now = time.time()
    if _topic_labels_cache and now - _topic_labels_ts < 60:
        return _topic_labels_cache
    from models.db import get_session, Topic
    from config import TOPIC_LABELS
    session = get_session()
    try:
        labels = {t.key: t.label for t in session.query(Topic).all()}
        labels.update(TOPIC_LABELS)
        _topic_labels_cache = labels
        _topic_labels_ts = now
        return labels
    finally:
        session.close()


def _log_entity_example(prompt_key, payload, result):
    """Capture an entity-prompt call as an UNLABELLED example.

    These three prompts had NO logging at all, so they could not be optimised,
    A/B tested, or audited - and alias resolution is load-bearing: `_days_running`
    and cross-day linking both compare RESOLVED entities, so a mis-resolution
    shows up as a freshness error, which is exactly what hand review found on
    2026-09-03. Nothing can be improved that is not first recorded.
    """
    try:
        import json as _lj
        from pipeline.llm_logger import log_llm_call
        log_llm_call(prompt_key, _lj.dumps(payload)[:8000], _lj.dumps(result)[:8000])
    except Exception:
        pass
