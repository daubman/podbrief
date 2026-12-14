"""Per-story narration segments, written once and shared across listeners.

About half of all stories go to both listeners on any given day, and until now
each one was narrated separately per user. The two renderings were the same
prose with different synonyms, so the second write bought nothing and doubled
the chance of a hallucination.

The important design choice here is that a segment has **no length target**.
Every padding pathology found while reviewing episodes came from a word quota
the model had to reach - "While the specific financial terms of this particular
transaction were not disclosed", three sentences on what surrogacy contracts
"typically" contain. A segment is instead as long as the source supports.

Personalisation moves entirely to selection: a listener's topic weight and the
chapter's remaining budget decide whether a story is *included*, never how it
is written.
"""
import json
import os
import re
from datetime import datetime, timezone

from pipeline.llm import llm_complete
from pipeline.progress import log
from pipeline.llm_usage import tagged

# Bump when SEGMENT_SYSTEM or the prompt body changes, so cached segments written
# under the old wording are not silently reused.
# v6: a much larger context ceiling. NO prompt text changed.
#
#     The spec problem turned out NOT to be a prompt problem. v5 wrote "designed
#     for the mainstream desktop market" instead of core counts and bandwidth
#     because the top context tier stopped at 2400 characters - roughly 375
#     words of a 962-word article, which is the introduction and none of the
#     spec tables. A prompt rule telling it to keep specifications changed
#     nothing, because the specifications were never in the prompt. Raising the
#     ceiling took that segment from 65 to 159 words with the specs present.
#     The rule was removed again rather than left in as unproven ballast.
#
#     Measured on the v5 paired
#     regeneration: of 16 good segments that shrank, 10 were regeneration
#     artifacts (stale URL or a rejected article) but 6 shrank with the article
#     available, and inspection showed v5 collapsing spec-dense stories into
#     categories - a Mac launch lost its core counts, memory and bandwidth; a
#     Cisco story lost its switch models and GPU-count range. Separately a
#     listener flagged "End gets garbled, important details missing" on a
#     paragraph that stopped at the setup under a headline promising an outcome.
# v5: story age stated when older than two days, and promotional offers capped
#     at one or two sentences - both straight from listener flags ("No date
#     mentioned, but I think this was a week ago"; "Too long, could be very
#     brief" on two card bonuses).
# v4: specificity mandate + teaser ban. Measured on 600 shipped segments: 212
#     (35%) came in under 50 words and merely restated the headline, and 51 of
#     those had a summary of 45+ words the model simply discarded - a 170-word
#     source describing a read-only container with no database became "a
#     stateless webmail application". "Length follows the source" was being read
#     as licence to be terse rather than as a ban on padding.
# v3: context budget keys off base_score, not the legacy per-user relevance_score
#     (which is 0.0 in bulk, pinning every story to the smallest context tier).
# v2: article/story mismatch guard, deterministic source-name repair, prompt
#     anchored on Title+Summary, single-letter capitalisation fix.
SEGMENT_PROMPT_VERSION = "v6"

# Below this, a segment is a restated headline rather than a story. Such stories
# lose their slot to a fuller one and are only used to keep a chapter from
# emptying out.
MIN_SEGMENT_WORDS = 30

# Segment generation is deliberately SEQUENTIAL.
#
# llama.cpp runs with --parallel 2, so writing segments concurrently looked like
# free throughput. Measured against the real server it is not: 4 segments took
# 142s sequentially and 151s with two workers, a 0.94x "speedup". The model is
# CPU-bound (-t 10 -tb 12) and the two slots share the same cores, so splitting
# them halves each request's speed and total throughput is unchanged. --parallel
# helps when the bottleneck is latency, not when the cores are already saturated.
#
# If this is revisited, parallelise the ARTICLE FETCH (network-bound) rather
# than the generation - that overlaps I/O without contending for CPU.

# On by default. Set SEGMENT_CACHE=0 to fall back to whole-chapter generation,
# which is useful for comparing output before and after.
USE_SEGMENTS = os.getenv("SEGMENT_CACHE", "1").lower() not in ("0", "false", "no")

SEGMENT_SYSTEM = """You write a single paragraph of a daily news podcast. Be a reporter, not a commentator.

Write ONE self-contained paragraph covering exactly one story, for a listener who is hearing it read aloud.

LENGTH FOLLOWS THE SOURCE. There is no word target - but there is a floor and a ceiling, and the source sets both.
- A detailed source with names, numbers and context earns five or six sentences.
- A thin source earns two. That is a correct outcome, not a failure.
- Never pad. Do not write "the specific terms were not disclosed" or "it remains to be seen" or any sentence that adds no fact. If a detail is not in the source, omit it silently.

SPEND THE SOURCE. Being shorter than the source is as wrong as padding beyond it.
- Every concrete thing the source states must survive into your paragraph: names, numbers, dates, places, prices, product names, licences, what changed, and the mechanism by which it works.
- Never replace a specific with a summary of it. "Approved to reduce the risk of heart attack or stroke in adults with type two diabetes" is the story; "expanding applications to help mitigate heart risks" throws it away.
- If you have written two sentences and the source still contains unused facts, you are not finished.

NEVER TEASE. You are the whole story, not an ad for it.
- Do not refer to information you are not about to give. If the source says "these two settings" or "the one rule" or "five ways", either say what they actually are or do not mention that they exist.
- Headlines are often written to withhold the answer. Your paragraph must supply it. If the source genuinely never supplies it, write about what the source does establish and drop the withheld hook entirely.

RULES:
- Only facts present in the source material. Invent nothing - no statistics, quotes, context, trends or background.
- Every detail must belong to THIS story. Never borrow a person, organisation, place or role from another story.
- Preserve qualifiers exactly: former, ex-, acting, interim, outgoing, nominee, suspected, alleged. Dropping one changes the fact.
- Use the source name exactly as given; do not shorten it or drop a domain suffix.
- Attribute once, naturally, and only if the source name is meaningful to a listener.
- Spell out numbers and symbols as they should be spoken. No markdown, no headings, no bullet points, no square brackets.
- Do NOT begin with a connective like "Separately", "In other news", "Meanwhile" or "Additionally". The paragraph must stand alone; connectives are added when chapters are assembled.
- The paragraph must be ABOUT WHAT THE TITLE SAYS IT IS ABOUT. Some articles open on a tangent before reaching their subject - a post titled "Jerry Seinfeld's Evergreen Career Advice" began with several paragraphs quoting Bill Gates on AI. Narrating only that opening produces a paragraph that contradicts its own headline. If the Context starts elsewhere, find the part that supports the Title; if the Context never supports the Title, write from the Title and Summary alone.
- Write the paragraph only. No preamble, no title, no commentary about the story."""


def context_budget(story, summary_short=False):
    """How many characters of article the writer is given for this story.

    Shared with the DSPy loader so an offline evaluation feeds a candidate the
    SAME context production fed the original. Duplicating the rule there meant
    old examples - which predate `ctx_chars` being recorded - fell back to the
    smallest tier, under-feeding exactly the high-value stories the top tier
    exists for.
    """
    # base_score is the universal score set by the scorer. relevance_score is the
    # legacy PER-USER field and is 0.0 whenever a story is handled outside a user
    # context - which is every bulk generation - so keying context off it alone
    # silently pinned every story to the smallest tier. Measured effect: segments
    # for high-value stories came out SHORTER (p50 33w) than mid-value ones (40w).
    rel = max(getattr(story, "base_score", 0) or 0,
              getattr(story, "relevance_score", 0) or 0)
    # The top tier used to stop at 2400 characters, roughly 375 words. On a
    # 962-word hardware launch that is the introduction and none of the spec
    # tables, which is why v5 wrote "designed for the mainstream desktop market"
    # instead of the core counts, memory and bandwidth further down the page -
    # the facts a listener follows that topic for. Raising the ceiling is
    # affordable because a segment is written ONCE and reused by every listener.
    if rel >= 0.7:
        return 6000
    if rel >= 0.5 or summary_short:
        return 3200
    return 1600


def _strip_feed_boilerplate(text):
    """Remove the furniture RSS generators append to every item."""
    if not text:
        return ""
    out = re.sub(r'submitted by\s*/u/\S+', '', text, flags=re.I)
    out = re.sub(r'\[(link|comments)\]', '', out, flags=re.I)
    out = re.sub(r'The post .{0,120}? appeared first on .{0,60}?\.', '', out)
    out = re.sub(r'(?:Read|Continue reading)\s+(?:more|the full story)[^.\n]*\.?',
                 '', out, flags=re.I)
    return re.sub(r'\s{2,}', ' ', out).strip()


def _significant_words(text):
    stop = {"the", "and", "for", "with", "that", "this", "from", "have", "has",
            "was", "were", "are", "its", "his", "her", "their", "after", "over",
            "into", "about", "says", "said", "will", "would", "could", "been",
            "more", "than", "what", "when", "where", "which", "who", "how"}
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in stop}


def _article_matches(title, summary, article, threshold=0.12):
    """Does fetched article text plausibly belong to this story?

    Compares the story's own vocabulary against the article's. A genuine article
    shares proper nouns and topic words with its headline; a paywall notice,
    homepage or unrelated neighbouring piece does not.
    """
    own = _significant_words(title) | _significant_words(summary)
    if len(own) < 4:
        return True          # too little to judge on; keep the context
    got = _significant_words(article)
    if not got:
        return False
    overlap = len(own & got) / len(own)
    return overlap >= threshold


_known_sources_cache = None


def _known_truncatable_sources():
    """All source names whose display form can be truncated, from the DB.

    Repairing only the story's OWN source is not enough: the model often takes
    the outlet name from the article body rather than the source field, so a
    story syndicated via Google News still came out saying "according to Phys."
    """
    global _known_sources_cache
    if _known_sources_cache is not None:
        return _known_sources_cache
    out = {}
    try:
        from models.db import get_session, Source
        session = get_session()
        try:
            for src in session.query(Source).all():
                name = (src.name or "").strip()
                for suffix in (".org", ".com", ".net", ".io", ".co", ".gov", ".edu"):
                    if name.lower().endswith(suffix):
                        stem = name[: -len(suffix)]
                        if len(stem) >= 4 and stem.isalnum():
                            out[stem.lower()] = name
                        break
        finally:
            session.close()
    except Exception:
        pass
    _known_sources_cache = out
    return out


def _repair_source_names(text, source_name):
    """Restore a source name the model shortened.

    Instructing the model not to truncate did not stop it: shipped segments still
    said "according to Phys" for Phys.org and "Military" for Military.com.
    """
    if not source_name or not text:
        return text
    for suffix in (".org", ".com", ".net", ".io", ".co", ".gov", ".edu"):
        if source_name.lower().endswith(suffix):
            stem = source_name[: -len(suffix)]
            if len(stem) >= 4:
                text = re.sub(rf"\b{re.escape(stem)}\b(?!{re.escape(suffix)})",
                              source_name, text)
            break
    # Any known outlet, not just this story's source - the model frequently takes
    # the name from the article body instead.
    for stem, full in _known_truncatable_sources().items():
        # Block only when the actual domain already follows. The old lookahead
        # was (?!\.) - any period at all - so "according to Phys." at the end of
        # a sentence, the exact case this function exists to repair, was skipped.
        # Replacing the bare stem and leaving the original period in place turns
        # "Phys. Forecasters say" into "Phys.org. Forecasters say".
        suffix = full[len(stem):].lstrip(".")
        text = re.sub(rf"\b{re.escape(stem)}\b(?!\.{re.escape(suffix)}\b)",
                      full, text, flags=re.IGNORECASE)

    # Hyphenated mastheads get clipped to their last word ("Quincy Herald-Whig"
    # becomes "Whig").
    if "-" in source_name:
        tail = source_name.rsplit("-", 1)[-1].strip()
        if len(tail) >= 4 and tail.lower() not in source_name.lower().split()[0]:
            text = re.sub(rf"\b(?:the\s+)?{re.escape(tail)}\b(?!\w)", source_name, text)
    return text


# Place names that collide with a news outlet's domain. The segment model reads
# the article body, which cites "Boston.com" / "newengland.com", and then writes
# "Boston.com Police Department" for Boston police or "northern New England.com".
# 81 occurrences of Boston.com in stored segments, almost all corrupt. The fix
# keeps the domain only when it is doing attribution work.
_PLACE_DOMAIN_RE = re.compile(r"\b(Boston|New England)\.com\b")
_PLACE_ATTR_PRE = re.compile(
    r"(?:according to|told|reported by|first reported by|as reported by|"
    r"cited by|speaking to|per|via)\s*$", re.I)
_PLACE_ATTR_POST = re.compile(
    r"^\s*(?:(?:has|first|also)\s+)*report(?:ed|s|ing)?\b|"
    r"^\s*(?:sa(?:id|ys)|notes?d?\b|wrote|writes)", re.I)


def _repair_place_domains(text):
    """Strip a publisher's domain suffix off a place name in narration.

    "according to Boston.com" and "Boston.com reports" stay; "Boston.com EMS"
    and "Boston.com's Jamaica Plain" become "Boston"."""
    if not text:
        return text
    out, last = [], 0
    for m in _PLACE_DOMAIN_RE.finditer(text):
        pre = text[max(0, m.start() - 40):m.start()].rstrip()
        post = text[m.end():m.end() + 30]
        if _PLACE_ATTR_PRE.search(pre) or _PLACE_ATTR_POST.match(post):
            continue
        out.append(text[last:m.start()])
        out.append(m.group(1))
        last = m.end()
    out.append(text[last:])
    return "".join(out)


_OFFER_RE = re.compile(
    r"(\$\s?\d[\d,]*\s*(bonus|credit|back|statement)|bonus offer|welcome offer|"
    r"sign[- ]up bonus|checking bonus|savings bonus|amex offer|spend \$|"
    r"\d+x\s+(points|miles)|limited[- ]time offer)", re.I)


def _is_offer(story):
    """Card/bank/travel promotions. Flagged twice as 'Too long, could be very
    brief' - a listener wants the amount, the requirement and the deadline, not
    a narrated paragraph. This is the one place a length ceiling is correct."""
    if (story.topic or "") not in ("travel_points", "personal_finance_fire"):
        return False
    return bool(_OFFER_RE.search(story.title or ""))


def _age_note(story, today=None):
    """Tell the model how old the story is.

    Two stories were flagged for exactly this: "No date mentioned, but I think
    this was a week ago" and "Didn't say which month". The prompt carried no
    date at all, so a road closure from last week was narrated as if it were
    happening now. Only fires past two days - saying "on Tuesday" about a story
    published this morning is noise.
    """
    published = getattr(story, "published_at", None)
    if not published:
        return ""
    today = today or datetime.now(timezone.utc)
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    days = (today - published).days
    if days < 2:
        return ""
    when = published.strftime("%A, %B %-d")
    return (f"\n\nThis story was published {days} days ago, on {when}. Say when it "
            f"happened, so the listener does not take it for news from today.")


def _clean_title(story):
    """Strip the publisher Google News appends to every headline.

    The domain-only pattern missed non-Latin mastheads, so a Ukrainian story
    came out as "according to \u041c\u0435\u0436\u0430. \u041d\u043e\u0432\u0438\u043d\u0438 \u0423\u043a\u0440\u0430\u0457\u043d\u0438." - Cyrillic read aloud by an
    English voice, which the listener flagged. On a Google News URL the trailing
    " - Publisher" is always the publisher, so it can go unconditionally.
    """
    title = story.title or ''
    title = re.sub(
        r'\s+[-–|]\s+[A-Za-z0-9][A-Za-z0-9.-]*\.(com|org|net|io|co|us|edu|gov)\s*$',
        '', title)
    if 'news.google.com' in (getattr(story, 'url', '') or ''):
        stripped = re.sub(r'\s+[-–]\s+[^-–]{2,60}$', '', title)
        # Only accept the strip if a real headline remains.
        if len(stripped.split()) >= 4:
            title = stripped
    return title.strip()


def _speakable_source(source_name):
    """A masthead an English TTS voice cannot pronounce is worse than none."""
    if not source_name:
        return "Unknown"
    letters = [c for c in source_name if c.isalpha()]
    if letters and sum(c.isascii() for c in letters) / len(letters) < 0.8:
        return "Unknown"
    return source_name


def _build_prompt(story, source_name, summary, article):
    source_name = _speakable_source(source_name)
    clean_title = _clean_title(story)
    block = f"Source: {source_name}\nTitle: {clean_title}\nSummary: {summary}"
    if article:
        block += f"\nContext: {article}"
    if _is_offer(story):
        return (
            "Write the podcast paragraph for this story.\n\n"
            f"{block}\n\n"
            "This is a promotional offer. Keep it to one or two sentences, and "
            "state them IN THIS ORDER:\n"
            "  1. Who is offering it and what the offer IS - the amount or the "
            "benefit. This must come first and must never be left out.\n"
            "  2. What the listener has to do to earn it.\n"
            "  3. The deadline, if the source gives one.\n\n"
            "Starting at step two produces a sentence like \"To qualify, you must "
            "deposit one thousand dollars\" that never says what is on offer, "
            "which is worse than saying nothing. Ignore every other detail: do "
            "not narrate the reasoning, the comparison to other cards, or the "
            "author\u2019s opinion.\n\n"
            "Spell every number and symbol out as it should be spoken - "
            "\"ninety thousand points\", not \"90,000\"; \"five thousand "
            "dollars\", not \"$5,000\". Brevity does not suspend this."
        )
    return (
        "Write the podcast paragraph for this story.\n\n"
        f"{block}\n\n"
        "The Title and Summary are authoritative. Context is supporting detail "
        "only - if it appears to describe a different story, ignore it entirely "
        "and write from the Title and Summary alone.\n\n"
        "Cover what happened, who is involved, and the numbers, dates and places "
        "the source gives. Stop when the source stops - do not stretch it."
        + _age_note(story)
    )



def _trim_unfinished(text):
    """Trim a trailing partial sentence left by token-budget truncation.

    Gemma reasons before answering, and when the deliberation runs long the
    paragraph itself hits max_tokens mid-sentence. Measured 2026-12-14: a Yemen
    munitions segment ended "...required approval from the United States
    government. The specific system" and the NEXT story's narration
    concatenated straight onto the dangling clause in the audio - flagged by
    the listener as a garbled combined story. Rare (1/1478 segments that week)
    but the cost of shipping even one is two garbled stories. Ending at the
    last complete sentence loses a clause; a dangling one corrupts the seam.
    """
    t = (text or "").rstrip()
    if not t or t[-1] in '.!?"\u201d':
        return text
    cut = -1
    for m in re.finditer(r'[.!?]["\u201d\)]?(?=\s|$)', text):
        cut = m.end()
    if cut <= 0:
        return ""
    return text[:cut].rstrip()

def _clean(text):
    if not text:
        return ""
    from pipeline.scriptwriter import _strip_tts_artifacts
    out = _strip_tts_artifacts(text)
    out = re.sub(r'\[([^\]]{2,50})\]', r'\1', out)
    # A leading connective would collide with the one assembly adds.
    out = re.sub(r'^(Separately|In other news|Meanwhile|Additionally|Also)[,:]\s*',
                 '', out.strip(), flags=re.I)
    return out.strip()


# A segment is cached on (story, prompt_version) and nothing invalidated it when
# the SOURCE got better. That matters because the source keeps getting better:
# the teaser re-fetch, the nav-preamble strip and the feed header fallback all
# land after a segment may already have been written from a thin body, and the
# listener keeps hearing the thin version.
#
# Measured 2026-09-09 over 1200 segments with comparable timestamps: 35 (2.9%)
# were written before a re-fetch that has since brought the body to 1500+ chars
# while the segment stayed under 90 words - "Deaths in Congo's fast-moving Ebola
# outbreak top 3,000" narrated in 50 words against 9000 characters of source.
#
# Regeneration is self-limiting: writing the new segment updates created_at, so
# the condition stops holding and it cannot loop.
SEGMENT_STALE_MIN_BODY = 1500
SEGMENT_STALE_MAX_WORDS = 90


def _source_improved_since(story, segment):
    """True when the body was re-fetched after a SHORT segment was written."""
    fetched = getattr(story, "article_fetched_at", None)
    created = getattr(segment, "created_at", None)
    if not fetched or not created or fetched <= created:
        return False
    if (segment.word_count or 0) > SEGMENT_STALE_MAX_WORDS:
        return False
    from models.db import decompress_text
    from pipeline.article_cache import clean_body
    body = clean_body(decompress_text(getattr(story, "article_text", None)) or "")
    return len(body) >= SEGMENT_STALE_MIN_BODY


@tagged("segment")
def get_segment(story, force=False):
    """Return the narration paragraph for one story, generating it if needed.

    Owns its own DB session - the scriptwriter's chapter loop has none in scope
    and uses short-lived sessions throughout.

    Returns (text, was_cached). Never raises: a failure here should drop the
    story from the chapter, not fail the whole episode.
    """
    from models.db import get_session, StorySegment

    # Resolve the managed system prompt FIRST, because the cache key depends on
    # which variant is serving. Segments are shared by every listener and cached
    # by version alone, so an A/B that keyed only on SEGMENT_PROMPT_VERSION
    # would have both arms reading and writing the same rows - each arm
    # inheriting the other's text and the comparison measuring nothing.
    from pipeline.prompt_manager import get_prompt as _gp_seg
    seg_system, _, seg_variant = _gp_seg("segment", SEGMENT_SYSTEM)
    cache_version = (SEGMENT_PROMPT_VERSION if seg_variant == "baseline"
                     else f"{SEGMENT_PROMPT_VERSION}+opt")

    session = get_session()
    try:
        existing = session.query(StorySegment).filter_by(
            story_id=story.id, prompt_version=cache_version).first()
        if existing and not force and not _source_improved_since(story, existing):
            existing.reuse_count = (existing.reuse_count or 0) + 1
            text = existing.text
            session.commit()
            return text, True
        if existing and not force:
            log(f"[Segments] Source improved since the segment was written; "
                f"regenerating: {(story.title or '')[:60]}")
    finally:
        session.close()

    from pipeline.article_cache import get_article
    # Feed more source, not a bigger word target. Measured segment lengths sat at
    # a mean of 58 words with nothing above 103, because the model only had ~500
    # chars of summary and ~600 of article to work with - a major lawsuit story
    # came out at 56 words. Length is supposed to track substance, so the fix is
    # to give substantive stories more substance to work from.
    #
    # This is affordable precisely because segments are shared: the fetch and the
    # longer prompt are paid once per story rather than once per listener.
    # clean_summary is the SCORER's one-line condensation, written for scoring
    # and dedup - not for narration. Preferring it ran every story through two
    # lossy passes: RSS text -> scorer one-liner -> segment. Measured on 300
    # shipped stories, clean_summary had lost more than half the words of the
    # raw summary in 87 of them (29%), and none of the 212 too-short segments
    # had a clean_summary worth 45 words while 51 had a raw summary that was.
    # Take whichever actually carries more source material.
    raw = _strip_feed_boilerplate(story.summary or '')
    condensed = (story.clean_summary or '').strip()
    summary = raw if len(raw.split()) >= len(condensed.split()) else condensed
    summary = summary[:1200]
    summary_short = len(summary.strip()) < 150
    # base_score is the universal score set by the scorer. relevance_score is the
    # legacy PER-USER field and is 0.0 whenever a story is handled outside a user
    # context - which is every bulk generation - so keying context off it alone
    # silently pinned every story to the smallest tier. Measured effect: segments
    # for high-value stories came out SHORTER (p50 33w) than mid-value ones (40w).
    ctx_chars = context_budget(story, summary_short)
    article = ""
    if story.url:
        # Fetched once per story ever and stored (pipeline/article_cache.py):
        # this used to re-fetch on every run and on every prompt-version bump,
        # and kept nothing, so no A/B could replay the real input.
        article = get_article(story, max_chars=ctx_chars)
        if article and not _article_matches(story.title, summary, article):
            # A fetch can return a paywall page, a homepage, or a neighbouring
            # article. The model then follows the context over the title and
            # narrates the wrong story entirely: a segment for "The Cybersecurity
            # Apocalypse Is Coming in Months" came back describing a Georgia
            # police officer looking up license plates.
            log(f"[Segments] Fetched article does not match story {story.id}; "
                f"using summary only")
            article = ""
    source_name = story.source.name if story.source else "Unknown"

    try:
        # Managed slot: an optimised system prompt is served verbatim, so no
        # reshaping is needed. Before this the segment prompt was not wired to
        # prompt_manager at all and its 296 labelled examples could never
        # improve the audio anyone hears.
        raw = llm_complete(_build_prompt(story, source_name, summary, article),
                           system=seg_system,
                           # Gemma reasons before answering (~1100 chars of
                           # reasoning precede the text), so the budget must
                           # cover deliberation AND the paragraph. 700 left no
                           # margin for a long source.
                           max_tokens=2000)
    except Exception as e:
        log(f"[Segments] Generation failed for story {story.id}: {e}")
        return None, False

    text = _repair_place_domains(_repair_source_names(_clean(raw), source_name))
    trimmed = _trim_unfinished(text)
    if trimmed != text:
        log(f"[Segments] story {story.id}: generation ended mid-sentence "
            f"(token budget gone to reasoning); trimmed to last full stop: "
            f"...{text[len(trimmed):][-60:]!r} dropped")
        text = trimmed

    # Surface segments that wandered off their headline. Not fatal - an accurate
    # paragraph about a tangent still beats nothing - but it is a quality signal
    # worth seeing rather than discovering in a shipped episode.
    title_words = _significant_words(story.title)
    if title_words and len(title_words) >= 3:
        overlap = len(title_words & _significant_words(text)) / len(title_words)
        if overlap < 0.15:
            log(f"[Segments] Story {story.id} segment shares little with its title "
                f"({overlap:.0%}); the article may open on a tangent: "
                f"{(story.title or '')[:60]}")
    if len(text.split()) < 15:
        log(f"[Segments] Discarded too-short segment for story {story.id} "
            f"({len(text.split())} words)")
        return None, False

    # Capture every written segment as an UNLABELLED example, so there is always
    # a pool to judge from. Nothing was being captured before, which is why the
    # first segment label set had to be assembled by hand from story_segments.
    # The shape matches what _load_examples expects for prompt_key "segment".
    try:
        from pipeline.llm_logger import log_llm_call
        log_llm_call(
            "segment",
            json.dumps({
                "source": source_name,
                "title": story.title or "",
                "summary": summary,
                "segment_text": text,
            }),
            "",                      # verdict is supplied by a labeller, not the writer
            story_ids=[story.id],
            # The article body is NOT duplicated here. It is stored once, on
            # the story (pipeline/article_cache.py), and rehydrated at load time
            # from story_ids + ctx_chars - which reproduces the exact slice the
            # model saw without writing 6KB per example.
            #
            # This used to record `had_article_context: bool(article)`: a
            # boolean, for the input that most determines what the segment can
            # say. 920 of the first 921 examples therefore describe a task the
            # model was never given - summary only - and any optimisation run on
            # them was tuning the wrong prompt.
            metadata={"prompt_version": cache_version,
                      "prompt_variant": seg_variant,
                      "word_count": len(text.split()),
                      "had_article_context": bool(article),
                      "article_chars": len(article or ""),
                      "ctx_chars": ctx_chars},
        )
    except Exception as e:
        log(f"[Segments] Could not capture example for story {story.id}: {e}")

    def _cache():
        session = get_session()
        try:
            row = session.query(StorySegment).filter_by(
                story_id=story.id, prompt_version=cache_version).first()
            if row:
                row.text = text
                row.word_count = len(text.split())
                row.judge_score = None
                row.judge_notes = None
            else:
                session.add(StorySegment(
                    story_id=story.id, prompt_version=cache_version,
                    text=text, word_count=len(text.split()), reuse_count=1))
            session.commit()
        finally:
            session.close()
    try:
        from models.db import run_with_lock_retry
        run_with_lock_retry(_cache)
    except Exception as e:
        # Caching is an optimisation; a failure here must not lose the segment.
        log(f"[Segments] Could not cache segment for story {story.id}: {e}")

    return text, False


def select_for_budget(stories, word_max, max_stories, fetch=None):
    """Pick which stories fit a listener's chapter budget.

    This is where personalisation now lives. Segment prose is identical for
    everyone; the listener's topic weight and remaining capacity decide only
    which stories are included.

    Returns (texts, chosen_stories, used_words, reused_count).
    """
    fetch = fetch or get_segment

    texts, chosen, used, reused = [], [], 0, 0
    deferred = []
    # Deferring a thin segment means looking further down the candidate list, so
    # cap the extra generation. Without this, a topic where every source is
    # paywalled would write a segment for every story it has.
    fetch_budget = max_stories + 3
    for st in stories:
        if len(chosen) >= max_stories or fetch_budget <= 0:
            break
        fetch_budget -= 1
        text, cached = fetch(st)
        if not text:
            continue
        w = len(text.split())
        # A one-sentence entry is the thing listeners complain about: "read like
        # just a headline", "reads like a teaser". It happens when the source is
        # paywalled or bot-blocked and the summary is a single line, so no prompt
        # can rescue it. Prefer a fuller story further down the list and only
        # fall back to the thin ones if the chapter would otherwise be empty.
        if w < MIN_SEGMENT_WORDS:
            deferred.append((st, text, cached, w))
            continue
        # The first story is taken unconditionally. Otherwise a topic whose best
        # story happens to be long would produce an empty chapter.
        if chosen and used + w > word_max:
            continue
        texts.append(text)
        chosen.append(st)
        used += w
        reused += 1 if cached else 0

    # Thin segments are still better than a missing chapter, so they fill in
    # once the substantial ones have had first refusal.
    for st, text, cached, w in deferred:
        if len(chosen) >= max_stories:
            break
        if chosen and used + w > word_max:
            continue
        texts.append(text)
        chosen.append(st)
        used += w
        reused += 1 if cached else 0
    return texts, chosen, used, reused


# Openers that can THEMSELVES begin a multi-word proper noun. Only these are
# left capitalised when the following word is also capitalised.
#
# A safe-list of the opposite kind does not work: prepositions and determiners
# constantly precede names ("in Tela, Honduras", "the New York Times") and must
# still be lowercased, so the exception has to name the ambiguous words rather
# than the safe ones.
_AMBIGUOUS_PROPER_OPENERS = frozenset({
    "new", "real", "north", "south", "east", "west", "united", "national",
    "international", "general", "standard", "american", "british", "european",
    "first", "second", "grand", "royal", "saint", "mount", "lake", "port",
    "fort", "great", "little", "old", "upper", "lower", "central",
})


# How often a story opens with a verbal bridge. 0 disables them entirely.
#
# The listener has flagged these in three separate sessions. The rate went 39% -> 21%
# across two reductions and they still flagged three in one episode of EP368
# ("In other news" twice, "Elsewhere" once). The argument for keeping any of
# them was never strong: each segment is already its own paragraph, TTS pauses
# between paragraphs, and every topic change is announced by a spoken header
# ("Now, in World News"), so the bridge marks a transition the listener has
# already been told about. Set to 3 or 4 to bring them back.
CONNECTIVE_EVERY_NTH = 0

CONNECTIVES = ["Separately,", "In other news,", "Also,", "Elsewhere,"]


def assemble_chapter(segments):
    """Join standalone segments into chapter prose.

    The chapter prompt already forbade claiming stories are related and asked for
    neutral transitions, so the paragraphs were effectively independent already.
    """
    parts = []
    for idx, seg in enumerate(segments):
        # A connective on EVERY story produced twenty of them in a single
        # episode - "Separately... In other news... Also... Elsewhere..." - which
        # is what a listener notices instead of the news. Each segment is already
        # its own paragraph, and TTS pauses between paragraphs, so most stories
        # need no verbal bridge at all. Use one on every other story to mark a
        # change of subject without becoming a tic.
        # Every OTHER story was still too many: 17 of 44 paragraphs in EP366
        # (39%) opened with one of four words, which is what a listener hears
        # instead of the news - "Also... Elsewhere... In other news...
        # Separately..." Each segment is already its own paragraph and TTS
        # pauses between paragraphs, so the bridge is decoration, not
        # comprehension. Every THIRD story keeps the occasional change-of-
        # subject marker without the tic.
        if idx == 0 or CONNECTIVE_EVERY_NTH <= 0 or idx % CONNECTIVE_EVERY_NTH != CONNECTIVE_EVERY_NTH - 1:
            parts.append(seg)
        else:
            # Offset by a stable hash of the first segment so chapters do not
            # all open with the same word. Without this, 24 of 31 connectives in
            # the 2026-08-31 episode were "Separately," because every chapter
            # restarted the cycle at index 0.
            # zlib.crc32, not hash(): str hashing is randomised per process, so
            # the same chapter would get different connectives on every run.
            import zlib
            offset = zlib.crc32(segments[0][:40].encode()) % len(CONNECTIVES)
            connective = CONNECTIVES[(offset + (idx - 2) // 3) % len(CONNECTIVES)]
            first, rest = (seg.split(" ", 1) + [""])[:2]
            # Lowercase the original first word so the connective reads naturally,
            # unless it is a proper noun or an acronym.
            # `first.isupper()` is True for a single letter, so "A manhunt is
            # underway" was treated as an acronym and left capitalised, giving
            # "In other news, A manhunt is underway". Only treat a word as an
            # acronym when it is at least two characters.
            is_acronym = len(first) > 1 and first.isupper()
            # Do not lowercase the first word of a multi-word proper noun.
            # "New" is a legitimate opener ("New research suggests...") but it
            # also opens "New York", and a shipped chapter read "Also, new York
            # City police shot and killed...". If the NEXT word is capitalised
            # the pair is probably a name, unless the opener is one that
            # routinely precedes a name ("former Spotify director").
            next_word = rest.split(" ", 1)[0] if rest else ""
            starts_proper = next_word[:1].isupper() and not next_word.isupper()
            ambiguous = first.lower() in _AMBIGUOUS_PROPER_OPENERS
            if rest and first[:1].isupper() and not is_acronym and \
                    first.lower() in _COMMON_OPENERS and \
                    not (starts_proper and ambiguous):
                seg = f"{first.lower()} {rest}"
            parts.append(f"{connective} {seg}")
    return "\n\n".join(parts)


# Words safe to lowercase after a connective. Anything not listed keeps its
# capitalisation, so proper nouns ("Nvidia reported...") survive intact. Missing
# prepositions here produced "Separately, In Tela, Honduras, Mario...".
_COMMON_OPENERS = {
    # determiners and demonstratives
    "the", "a", "an", "this", "that", "these", "those", "its", "his", "her",
    "their", "no",
    # prepositions and subordinators that commonly open a sentence
    "in", "on", "at", "for", "from", "by", "with", "within", "across", "along",
    "after", "before", "during", "since", "under", "over", "between", "amid",
    "following", "despite", "while", "when", "because", "as", "if", "though",
    "although", "about", "against", "toward", "towards", "near", "beyond",
    # common subjects
    "researchers", "scientists", "officials", "authorities", "police", "users",
    "customers", "investors", "analysts", "lawmakers", "regulators", "doctors",
    "patients", "students", "workers", "people", "members", "residents",
    "employees", "executives", "engineers", "activists", "prosecutors",
    "critics", "experts", "shares", "sales", "prices", "revenue", "data",
    # quantifiers and numerals
    "many", "more", "most", "some", "several", "few", "both", "all", "one",
    "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "new", "another", "each", "every",
    # common verbs/adverbs that open a clause
    "there", "it", "he", "she", "they", "we", "you", "now", "then", "later",
    "officials", "according",
    # participles and adjectives seen opening shipped segments ("Separately,
    # Rising fertility costs...", "Separately, Former Spotify director..."). All
    # unambiguous - none of these begins a proper noun on its own, so they need
    # no next-word check. "New" and "Real" are deliberately absent: they open
    # "New York" and "Real Madrid".
    "rising", "falling", "growing", "former", "current", "recent", "major",
    "leading", "senior", "top", "early", "late", "ongoing",
    # Descriptive adjectives that opened shipped segments after a connective
    # ("Also, Global oil prices...", "Also, Lifestyle factors..."). None of
    # these begins a proper noun on its own.
    "global", "physical", "lifestyle", "digital", "financial", "medical",
    "federal", "national", "international", "environmental", "artificial",
    "additional", "regional", "domestic", "annual", "monthly", "weekly",
    "electric", "renewable", "nuclear", "solar", "public", "private",
    "commercial", "industrial", "military", "political", "economic",
}
