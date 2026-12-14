"""Fetch a story's article body ONCE, keep it, and serve every consumer from it.

Three call sites fetched the same URL independently - the scorer at 2500 chars,
segments at up to 7000, the scriptwriter at a variable budget - and all three
threw the text away afterwards. That cost up to three fetches per story and
stored none of them, which has two consequences worth more than the bandwidth:

1. A prompt's input is not reproducible. An A/B of the segment prompt has to
   replay what the model ACTUALLY saw; re-fetching weeks later hits paywalls,
   edits and URL rotation, so the comparison silently runs on different inputs.
   Measured on a random sample of 60 recent story URLs: 73% still return usable
   text, 25% return nothing (NYT, WSJ, MarketWatch, Nature, PBS are hard blocks).
   So a quarter of any historical replay is not merely degraded - it is absent,
   and absent in a way that correlates with the source being substantial.
2. The same class of defect as the freshness capture that stored the prior but
   not the coverage block: an example that does not record the decision-maker's
   view cannot be labelled, and grading against it teaches the wrong thing.

Fetch at one generous ceiling, store compressed, let callers slice.
"""
import datetime
import re

from models.db import Story, compress_text, decompress_text, get_session
from pipeline.llm import log

# One ceiling for every consumer. The largest existing budget was 7000; fetching
# to 9000 costs nothing extra (the fetch is a whole page either way, max_chars
# only truncates the extracted prose) and leaves headroom to raise a caller's
# slice later WITHOUT invalidating everything already stored.
ARTICLE_FETCH_CHARS = 9000

# A fetch that returned nothing is retried once - and only once. Failures split
# into two kinds and only one is worth a retry: a hard paywall is deterministic
# and will never yield, but a story fetched seconds after publication can 404 and
# then work minutes later. Unbounded retries would hammer the 25% that never
# yield, on every story, on every run.
MAX_ATTEMPTS = 2

# A FEED BODY IS NOT ALWAYS THE ARTICLE, and a short one used to satisfy this
# cache forever. Measured 2026-09-06 against the live article pages, taking the
# median over 5 recent entries each: Ars Technica's `content:encoded` is 0.15 of
# the page and The Verge's is 0.10. Those are teasers, not the piece.
#
# Because ANY non-empty cached body short-circuited `get_article`, an 800-char
# teaser blocked the 6700-char article permanently - the fetch never ran, and
# `article_attempts` stayed 0 forever, so nothing ever reconsidered it. In
# production 288 of 2022 stored bodies (14%) were in exactly that state, led by
# Guardian RSS (92), The Verge (56), Ars Technica (24) and Phys.org (21).
#
# This is the same defect class as storing page furniture: a body that satisfies
# the cache without being the article is worse than no body at all, because it
# also earns the cluster-pick length bonus and so becomes the copy the listener
# hears.
#
# Below this, try ONCE to do better and KEEP THE LONGER of the two. The floor
# sits well under the 3000 chars that marks a genuinely full-text feed: a
# needless fetch costs one politely-paced request, whereas replacing a real
# short article with nothing would be a regression - which is why the fetched
# text is only taken when it is actually longer.
TEASER_CHARS = 1500


def get_article(story, max_chars=None, session=None):
    """Article body for `story`, fetched at most MAX_ATTEMPTS times ever.

    Returns "" when the URL does not yield text. Never raises: a fetch failure
    must degrade a segment to summary-only, not fail the pipeline.
    """
    if story is None:
        return ""
    cached = decompress_text(getattr(story, "article_text", None))
    if not cached:
        # Legacy: the scorer's thin-summary path wrote uncompressed text to
        # Story.content long before this module existed. 1104 rows have one and
        # they are perfectly good article bodies - just capped at 2500 chars.
        cached = (getattr(story, "content", None) or "").strip()
    def _out(txt):
        # Clean on the way OUT, not only at the store gate: 285 bodies already
        # stored carry a nav preamble and would otherwise keep feeding it to the
        # segment writer as the article's opening.
        txt = clean_body(txt) if txt else txt
        return (txt[:max_chars] if (txt and max_chars) else txt) or ""

    # A substantial cached body is the answer. A teaser is only PROVISIONAL:
    # fall through and try to better it, but never lose it.
    if cached and len(cached) >= TEASER_CHARS:
        return _out(cached)
    if not getattr(story, "url", None):
        return _out(cached)
    if (getattr(story, "article_attempts", 0) or 0) >= MAX_ATTEMPTS:
        return _out(cached)

    text, transient = fetch_only(story.url, story_id=story.id)
    if transient:
        # Leave article_attempts alone so the story is retried on a later run.
        return _out(cached)
    # Keep whichever copy carries more source. A publisher that blocks us must
    # not cost us the teaser we already had.
    if len(text or "") <= len(cached or ""):
        text = cached
    _persist(story.id, text, session)
    # Keep the in-memory object consistent with what was just written, so a
    # second call in the same request does not re-enter the fetch path.
    # These must NOT go through the ORM setter: on an attached story a plain
    # assignment marks the caller's session dirty, and the next query on that
    # session autoflushes - acquiring the SQLite write lock which is then held
    # for the rest of the caller's slow work (get_segment's LLM call plus the
    # TTS render in synthesize_story_audio, the 2026-10-01 lock storms). The
    # row is already durable via _persist; __dict__ updates the loaded value
    # without entering the unit-of-work history.
    try:
        story.__dict__["article_text"] = compress_text(text) if text else None
        story.__dict__["article_attempts"] = (
            getattr(story, "article_attempts", 0) or 0) + 1
    except Exception:
        pass
    return _out(text)


def _persist(story_id, text, session=None):
    """Write the fetched body. Owns its session unless given one."""
    own = session is None
    s = get_session() if own else session
    try:
        row = s.query(Story).filter_by(id=story_id).first()
        if row is None:
            return
        if text:
            row.article_text = compress_text(text)
        row.article_attempts = (row.article_attempts or 0) + 1
        row.article_fetched_at = datetime.datetime.utcnow()
        if own:
            s.commit()
    except Exception as e:
        log(f"[Article] Could not store article for story {story_id}: {e}")
        if own:
            try:
                s.rollback()
            except Exception:
                pass
    finally:
        if own:
            s.close()


def read_cached(story):
    """Stored body for `story`, or "" - never fetches. Safe in a worker thread."""
    if story is None:
        return ""
    txt = decompress_text(getattr(story, "article_text", None))
    return clean_body(txt or (getattr(story, "content", None) or "").strip())


def fetch_only(url, story_id=None):
    """Fetch a URL. Returns (text, transient) - NO database access, so this is
    the piece that is safe to call from a worker thread; persist the result on
    the main thread with `store_many`. A SQLAlchemy Session is not thread-safe,
    and the scorer fetches thin summaries through a ThreadPoolExecutor.

    `transient` marks a 429/202/503 - the publisher declined THIS request, not
    every request. Counting one against MAX_ATTEMPTS would permanently strand a
    story over a momentary rate limit; phys.org and pbs.org both answer that way
    under load.
    """
    if not url:
        return "", False
    from sources.web_search import TransientFetchError, fetch_article_text
    try:
        text = clean_body(fetch_article_text(url, max_chars=ARTICLE_FETCH_CHARS) or "")
        if text and not looks_like_prose(text):
            # Storing furniture is worse than storing nothing. It would be
            # narrated as if it were the article, it would satisfy the cache so
            # the real text is never fetched, and it would earn the cluster-pick
            # body bonus - making the junk copy the one the listener hears.
            log(f"[Article] Discarded non-prose extraction for story {story_id} "
                f"({url}): {len(text)} chars of page furniture")
            return "", False
        return text, False
    except TransientFetchError as e:
        log(f"[Article] Deferred (not counted) for story {story_id}: {e}")
        return "", True
    except Exception as e:
        # Deliberately not silent. The reason this module exists is that a bare
        # `except: pass` around a fetch made a systemic failure look like thin
        # sources for weeks.
        log(f"[Article] Fetch failed for story {story_id} ({url}): "
            f"{type(e).__name__}: {e}")
        return "", False


def store_many(session, texts, rows=None):
    """Record fetch results for {story_id: text-or-(text, transient)}. Caller commits.

    Empty strings are recorded too - an attempt that yielded nothing is exactly
    what MAX_ATTEMPTS needs to know about, and not recording it is how a hard
    paywall gets re-fetched on every run forever.
    """
    now = datetime.datetime.utcnow()
    if rows is None:
        ids = list(texts.keys())
        rows = {r.id: r for r in session.query(Story).filter(Story.id.in_(ids))} if ids else {}
    for sid, value in texts.items():
        text, transient = value if isinstance(value, tuple) else (value, False)
        if transient:
            # Do not spend an attempt on a rate limit.
            continue
        row = rows.get(sid)
        if row is None:
            continue
        if text:
            row.article_text = compress_text(text)
        row.article_attempts = (row.article_attempts or 0) + 1
        row.article_fetched_at = now


# Phrases that only appear in navigation, consent banners and embed markup.
_FURNITURE = (
    "advertiser disclosure", "iframe src", "toggle more options",
    "skip to main content", "accept all cookies", "subscribe to continue",
    "enable javascript", "your browser does not support", "frameborder",
    "embedded audio player", "sign up for our newsletter",
)

# Share of characters that must sit inside real sentences (40+ chars). An
# article is mostly prose; a nav-and-player page is mostly short fragments.
_MIN_PROSE_DENSITY = 0.45
_MIN_BODY_CHARS = 400
_MIN_WORDS_PER_LINE = 5

# A navigation/consent PREAMBLE sits in front of the article, so strip it and
# keep what follows. psychologytoday, wwd and healthcaredive all open this way
# and then carry the full piece.
_LEADING_FURNITURE = (
    "skip to main content", "we use cookies", "accept all cookies",
    "this site uses cookies", "enable javascript", "continue to site",
    # PROSE preambles. strip_nav_block cannot see these: it looks for a run of
    # short nav lines before the first real sentence, and a browser-support
    # notice IS a real sentence, so the cut point is line 0 and nothing moves.
    # nature.com opens every article with one, which is why "Distant sensors
    # announced a fearsome tsunami's birth" - base_score 0.7, 3511 chars stored -
    # narrated in 23 words: every one of those characters was the notice and the
    # share buttons. 21 of the 27 affected bodies are Nature titles.
    "we are displaying the site without styles and javascript",
    "turn off compatibility mode in internet explorer",
    "javascript is disabled",
    "to obtain the best experience",
    # WSJ and MarketWatch open every article with a Dow Jones reprint notice -
    # "This copy is for your personal, non-commercial use only ... or visit
    # www.djreprints.com" - followed by the bare article URL. 60 stored bodies
    # carry it (55 wsj.com, 5 via Google News), and it matters more than its
    # length suggests because these bodies are SMALL: "Brooks Automation Files
    # Confidentially for IPO" stored 1568 characters and roughly 300 of them
    # were this notice. Matching the final token cuts the whole notice rather
    # than leaving its tail behind.
    #
    # TechCrunch's "Disrupt 2026 ... 25% off tickets" promo was measured at the
    # same time (55 bodies) and deliberately NOT added: the wording is
    # campaign-specific, so a marker for it would rot, and its bodies are large
    # enough (4061 chars for Mach Industries) that the promo displaces nothing.
    "djreprints.com",
    # Al Jazeera prefixes every article with a share/listen widget that
    # extracts as one run of prose-free tokens: "ListenListen (6 mins) Save
    # Share <headline> on social media share-nodes Share
    # facebookxwhatsapp-strokecopylink googleAdd Al Jazeera on Googleinfo".
    # 514 stored bodies carry it - 10% of everything stored and the largest
    # single furniture class found so far, because Al Jazeera is a high-volume
    # source. It sits in FRONT of the article, so cutting at its last token
    # keeps the piece intact.
    # Both forms: the trailing "info" is run together with "Google" in the
    # extracted text, and `cut = max(cut, m.end())` means the longer match wins
    # where it is present.
    "add al jazeera on google",
    "add al jazeera on googleinfo",
    # Ars Technica prefixes articles with a reader-preferences block: "Text
    # settings Story text Size Small Standard Large Width Standard Wide Links
    # Standard Orange Subscribers only Learn more Minimize to nav". 23 stored
    # bodies carry it and it ends on a distinctive token, so the cut is exact.
    #
    # The XDA and HowToGeek author bio was measured at the same time (43 bodies,
    # and growing since both were added 09-11) and deliberately NOT handled:
    # "By Simon Batt Published Sep 12 ... Simon is a Computer Science BSc
    # graduate who has been writing about technology since 2014..." runs into the
    # article with no end marker, so any cut would be a guess at where the bio
    # stops. Same call as the TechCrunch promo.
    "minimize to nav",
)

_LEADING_FURNITURE_RE = tuple(
    re.compile(r"\s+".join(re.escape(w) for w in marker.split()))
    for marker in _LEADING_FURNITURE)


# These mean the extractor returned the WRONG BLOCK entirely - the article is
# not behind them, so there is nothing to keep. upgradedpoints.com returns its
# advertiser disclosure for every story: 11 stored bodies, all identical, all
# written in complete sentences so no density or words-per-line test sees them.
_REJECT_MARKERS = (
    "advertiser disclosure",
    "many of the credit card offers that appear on this site",
    "subscribe to continue", "sign in to continue",
    "this content is available to subscribers",
)


def strip_furniture(text):
    """Drop a navigation/consent preamble, keeping the article behind it.

    Many extractions are a real article with a nav prefix - "Skip to main
    content", a logo line, share buttons - and cutting the prefix is strictly
    better than either storing it or discarding the whole body. Only the OPENING
    window is considered, because the same phrases appear legitimately in a
    footer after the article.
    """
    if not text:
        return ""
    low = text.lower()
    window = max(120, min(600, len(low) // 3))
    cut = 0
    # Match with FLEXIBLE whitespace. Extracted bodies are hard-wrapped, and the
    # break lands mid-phrase: nature.com stores "To obtain\nthe best experience",
    # so a literal marker containing a space never matched and every Nature
    # article kept its browser-support notice as the opening of the "article".
    for pattern in _LEADING_FURNITURE_RE:
        for m in pattern.finditer(low, 0, window):
            cut = max(cut, m.end())
    return text[cut:].lstrip(" \n\t*|-.") if cut else text


# A nav preamble with no recognisable marker. ServeTheHome opens with 2000
# characters of "Facebook Linkedin RSS TikTok X Youtube * Forums * AI * Server
# + Server Systems ..." and then carries a full article; strip_furniture missed
# it entirely because its window is capped at 600 characters and none of the
# markers appear. The QNAP switch story had ~7000 characters of real source
# behind that menu and narrated 45 words.
#
# So detect the nav STRUCTURALLY instead of by phrase: a run of very short
# lines before the first real sentence. Measured over 2338 stored bodies it
# fires on 285 (12.2%), removing 432 characters on average, and every one of
# the 16 cuts over 1000 characters is an unambiguous menu (Frequent Miler's
# credit-card nav, O&O's product tree, ETF Database's content hubs) with no
# prose removed.
_NAV_PROSE_WORDS = 12      # a line this long is a sentence, not a menu item
_NAV_MAX_FRACTION = 0.5    # never cut more than half the body
_NAV_MIN_CHARS = 200       # below this the marker strip already suffices
_NAV_MAX_WORDS_PER_LINE = 5  # above this the preamble reads like prose - keep it


def strip_nav_block(text):
    """Drop a marker-less navigation preamble, keeping the article behind it."""
    if not text or len(text) < _MIN_BODY_CHARS * 2:
        return text
    lines = text.split("\n")
    if len(lines) < 2:
        return text
    cut_line, consumed = None, 0
    for i, ln in enumerate(lines):
        if len(ln.split()) >= _NAV_PROSE_WORDS:
            cut_line = i
            break
        consumed += len(ln) + 1
    if cut_line is None or consumed < _NAV_MIN_CHARS:
        return text
    if consumed > len(text) * _NAV_MAX_FRACTION:
        return text
    head = "\n".join(lines[:cut_line])
    if len(head.split()) / max(cut_line, 1) >= _NAV_MAX_WORDS_PER_LINE:
        return text
    rest = "\n".join(lines[cut_line:])
    return rest if len(rest) >= _MIN_BODY_CHARS else text


# Everything from here on is the subscription wall, not the article. Unlike the
# LEADING markers this needs a TRAILING cut: the piece is in front of it and the
# rest is offers. Measured over 4993 stored bodies, "access options" alone
# appears in 39 (science.org 27, nature.com 12) carrying 178,793 characters
# between them - about 4,600 of furniture per body, on stories whose real text is
# a two-sentence teaser. That inflates the cluster-pick body bonus, so the
# paywalled copy wins the representative slot, and it makes a faithful short
# segment look STARVED. "The neurons that can put a brake on a nervous-system
# cancer" stored 3258 characters, of which the article was a few hundred.
#
# Safe as a cut where it would be unsafe as a rejection: everything BEFORE the
# marker is kept, so a false match costs only the tail.
_PAYWALL_TAIL = (
    "access options",
    "access through your institution",
    "get nature+",
    "buy this article",
    "subscribe to journal",
)


def truncate_at_paywall(text):
    """Drop the subscription block that follows a teaser."""
    if not text:
        return text
    low = text.lower()
    cut = len(text)
    for marker in _PAYWALL_TAIL:
        i = low.find(marker)
        if i >= 0:
            cut = min(cut, i)
    return text[:cut].rstrip() if cut < len(text) else text


def clean_body(text):
    """Everything a consumer should have stripped before reading a body."""
    return truncate_at_paywall(strip_nav_block(strip_furniture(text)))


def looks_like_prose(text):
    """Is this an article, or the page it was printed on?

    Measured over 512 stored bodies, 4% were furniture rather than prose - 14 of
    19 from npr.org, whose extraction returned the audio-player markup, and one
    from upgradedpoints.com which returned the advertiser disclosure. Those pass
    `_article_matches` when the boilerplate happens to share vocabulary with the
    title, and once stored they are permanent.
    """
    import re
    if not text:
        return False
    low_raw = text.lower()
    window_raw = low_raw[:max(200, min(800, len(low_raw) // 2))]
    if any(m in window_raw for m in _REJECT_MARKERS):
        return False
    text = strip_furniture(text)
    if not text:
        return False
    low = text.lower()
    if sum(1 for m in _FURNITURE if m in low) >= 2:
        return False
    # A real article does not OPEN with a consent banner or an advertiser
    # disclosure. upgradedpoints.com returned 1500 chars of disclosure written in
    # complete sentences, so it sails past the density test; what gives it away
    # is the position. Checked in the opening window only, because the same
    # phrases appear legitimately in a footer after the article itself.
    # NOTE: leading furniture is STRIPPED by `strip_furniture`, not judged here.
    # Rejecting a body for its nav prefix threw away real articles: the
    # psychologytoday, wwd and healthcaredive extractions all open with "Skip to
    # main content" and then carry the full piece at 0.98 prose density.
    # A 158-char "article" is a blocked stub, not a source. phys.org returns one
    # for every story - 29 stored bodies, all identically shaped.
    if len(text) < _MIN_BODY_CHARS:
        return False
    # Words per line separates prose from a navigation list. Measured across 512
    # stored bodies the median is 16.7; every phys.org stub sits at 3.8 and the
    # lowest value from any domain producing real articles is 7.2, so 5 is a
    # floor with clear air on both sides.
    #
    # It does NOT catch theverge.com's nav (7.2-12.3), which overlaps real NPR
    # and Psychology Today articles (9.6, 10.4). Deliberately not chased: The
    # Verge ships content:encoded, so the feed body is stored at insert and the
    # fetch never runs. Tightening the floor to 10 would reject real articles to
    # fix a case that no longer arises.
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    if lines and sum(len(ln.split()) for ln in lines) / len(lines) < _MIN_WORDS_PER_LINE:
        return False
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", text) if len(x) > 40]
    density = sum(len(x) for x in sentences) / max(len(text), 1)
    return density >= _MIN_PROSE_DENSITY
