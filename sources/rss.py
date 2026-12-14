import json as _json
import os
import feedparser
import httpx
from datetime import datetime, timezone
from bs4 import BeautifulSoup

from pipeline.article_cache import ARTICLE_FETCH_CHARS

_ETAG_CACHE_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "etag_cache.json")
_etag_lock = __import__('threading').Lock()


def _load_etag_cache():
    try:
        with _etag_lock, open(_ETAG_CACHE_PATH) as f:
            return _json.load(f)
    except Exception:
        return {}


def _save_etag_cache(cache):
    try:
        os.makedirs(os.path.dirname(_ETAG_CACHE_PATH), exist_ok=True)
        with _etag_lock, open(_ETAG_CACHE_PATH, "w") as f:
            _json.dump(cache, f)
    except Exception:
        pass


def _apply_auth(headers, auth_config):
    """Apply authentication from source config to request headers."""
    if not auth_config or not auth_config.get("auth_type"):
        return
    auth_type = auth_config["auth_type"]
    if auth_type == "basic":
        import base64
        creds = base64.b64encode(
            f"{auth_config.get('auth_user', '')}:{auth_config.get('auth_pass', '')}".encode()
        ).decode()
        headers["Authorization"] = f"Basic {creds}"
    elif auth_type == "bearer":
        headers["Authorization"] = f"Bearer {auth_config.get('auth_token', '')}"
    elif auth_type == "header":
        header_name = auth_config.get("auth_header", "X-API-Key")
        headers[header_name] = auth_config.get("auth_value", "")
    elif auth_type == "cookie":
        headers["Cookie"] = auth_config.get("auth_cookie", "")
    elif auth_type == "query_param":
        return  # handled in URL construction, not headers


def fetch_rss(url, max_items=20, auth_config=None, stats=None):
    """Fetch and parse an RSS feed.

    `stats`, if given, is populated with why the result is the size it is.
    An empty list is ambiguous on its own: it can mean the server returned
    304 Not Modified (healthy, nothing new), the feed genuinely has no items
    (dead), or every entry was older than the 72h window (a slow blog). The
    caller needs to tell those apart - counting a 304 as an empty feed would
    flag every stable source as starving.
    """
    headers = {"User-Agent": "PodBrief/1.0 (personal podcast generator)"}
    _apply_auth(headers, auth_config)
    if auth_config and auth_config.get("auth_type") == "query_param":
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{auth_config.get('auth_param', 'auth')}={auth_config.get('auth_value', '')}"
    cache = _load_etag_cache()
    cached = cache.get(url)
    if cached:
        if cached.get("etag"):
            headers["If-None-Match"] = cached["etag"]
        if cached.get("last_modified"):
            headers["If-Modified-Since"] = cached["last_modified"]

    resp = httpx.get(url, timeout=15, follow_redirects=True, headers=headers)

    if resp.status_code == 304:
        if stats is not None:
            stats["not_modified"] = True
        return []  # feed unchanged since last fetch

    # Feed hosts are split on which client they trust, and a blanket switch is
    # wrong in BOTH directions. Measured over all 273 enabled feeds, one request
    # each, spaced:
    #
    #   blocked by the PodBrief UA   Nature News 0 -> 75 entries, CISA 403 -> 200,
    #                                VentureBeat 429 -> 200
    #   blocked by BROWSER headers   Zillow 200 -> 403, Parenting Science 200 -> 403,
    #                                PBS 200 -> 202, ESPN 200 -> 202
    #
    # A real browser has no business fetching RSS, so some publishers refuse it
    # there while refusing unknown agents elsewhere. Retry with the other identity
    # ONLY when the first attempt fails, so the common path stays one request and
    # nobody is polled twice for nothing. Nature News alone is 75 entries that
    # were silently absent - the source read as healthy because it answered 200.
    if resp.status_code != 200 or not feedparser.parse(resp.text).entries:
        try:
            from sources.web_search import browser_headers
            alt = dict(browser_headers())
            alt["Accept"] = ("application/rss+xml, application/atom+xml, "
                             "application/xml;q=0.9, text/xml;q=0.9, */*;q=0.8")
            alt_resp = httpx.get(url, timeout=15, follow_redirects=True,
                                 headers=alt)
            if (alt_resp.status_code == 200
                    and len(feedparser.parse(alt_resp.text).entries)
                    > len(feedparser.parse(resp.text).entries)):
                resp = alt_resp
                if stats is not None:
                    stats["used_browser_headers"] = True
        except Exception:
            pass

    cache[url] = {
        "etag": resp.headers.get("ETag"),
        "last_modified": resp.headers.get("Last-Modified"),
    }
    _save_etag_cache(cache)

    feed = feedparser.parse(resp.text)
    if stats is not None:
        stats["entries"] = len(feed.entries)
        stats["not_modified"] = False
        # An error response is UNKNOWN state, not an empty feed. YouTube's
        # channel endpoint intermittently 404s (rate limiting) and every one of
        # those used to accrue toward the empty-yield alert: Jeff Nippard
        # flagged "0 items for 76 fetches" while the channel was live and his
        # feed was 200ing half the fetches. A feed that 404s forever is caught
        # by newest_entry_at going stale in check_stale_publishers instead.
        if resp.status_code != 200:
            stats["http_error"] = resp.status_code
    stories = []
    for entry in feed.entries[:max_items]:
        published = None
        if hasattr(entry, "published_parsed") and entry.published_parsed:
            published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
        elif hasattr(entry, "updated_parsed") and entry.updated_parsed:
            published = datetime(*entry.updated_parsed[:6], tzinfo=timezone.utc)

        # The newest entry the feed OFFERS, regardless of the window. This is
        # the only way to tell a quiet publisher from an abandoned one, and it
        # is free here - we already have the parsed feed. Measured over the 31
        # zero-yield sources in subscribed topics on 2026-09-14, every single
        # one returned HTTP 200 with a well-formed feed; the fetcher was never
        # at fault. What separated them was the newest entry's age: Mad Fientist
        # 40 days (quiet), Mark Manson 262 (abandoned), Chip Huyen 607 (gone).
        # Story counts cannot see that difference, because both produce zero.
        if published and stats is not None:
            prev = stats.get("newest_entry")
            if prev is None or published > prev:
                stats["newest_entry"] = published

        # Skip stories older than 3 days
        if published:
            age_hours = (datetime.now(timezone.utc) - published).total_seconds() / 3600
            if age_hours > 72:
                continue

        summary = ""
        if hasattr(entry, "summary"):
            summary = BeautifulSoup(entry.summary, "html.parser").get_text(separator=" ", strip=True)

        # content:encoded is the FULL article on a large minority of feeds and
        # was being discarded outright. Measured across 225 reachable sources and
        # 1783 entries: 38% carry a content block materially richer than the
        # summary. Ars Technica ships a 12-word summary and 163 words of content;
        # DC Rainmaker 45 words against 6047. We threw all of it away and then
        # tried to re-fetch the same article over HTTP, which fails outright for
        # 25% of URLs (NYT, WSJ, MarketWatch, Nature and PBS block every
        # non-browser client). The feed already handed us the text.
        body = ""
        if getattr(entry, "content", None):
            try:
                richest = max((c.get("value", "") or "" for c in entry.content), key=len)
                body = BeautifulSoup(richest, "html.parser").get_text(separator=" ", strip=True)
            except Exception:
                body = ""

        import re
        from html import unescape as _html_unescape
        title = entry.get("title", "Untitled")
        if "<" in title:
            title = BeautifulSoup(title, "html.parser").get_text(strip=True)
        if "&" in title:
            title = _html_unescape(title)
        title = re.sub(r'^(STAT\+|Exclusive|BREAKING|UPDATE|UPDATED)[:\s]+', '', title, flags=re.IGNORECASE).strip()
        title = re.sub(r'^[/|]\s*', '', title).strip()
        if len(title) > 200:
            title = title[:200].rsplit(" ", 1)[0]
        # Strip Google News / aggregator source suffix (e.g. " - energytech.com", " - about.gitlab.com")
        title = re.sub(r'\s+[-–|]\s+[A-Za-z0-9][A-Za-z0-9.-]*\.(com|org|net|io|co|us|edu|gov)\s*$', '', title)

        # Clean summary - strip WordPress/CMS boilerplate footers
        summary = re.sub(r'The post .{10,200} appeared first on .{5,40}\.?', '', summary).strip()
        summary = re.sub(r'The post .{10,200} (?:is (?:linked|related) to|was published)[^.]*\.?', '', summary).strip()
        summary = re.sub(r'Read more\s*[→›>]?\s*$', '', summary).strip()
        summary = re.sub(r'Continue reading\s*[→›>]?\s*$', '', summary).strip()
        summary = re.sub(r'^In [Tt]his [Aa]rticle[,:]?\s*', '', summary).strip()
        # Strip paywall/subscription promotional text
        summary = re.sub(r'Only \w+\+? subscribers have (?:unlimited |full )?access[^.]*\.?', '', summary, flags=re.IGNORECASE).strip()
        summary = re.sub(r'\w+ Explains is (?:a series|supported by)[^.]*\.?', '', summary, flags=re.IGNORECASE).strip()
        summary = re.sub(r'(?:Subscribe|Sign up) to (?:unlock|read|access|get)[^.]*\.?', '', summary, flags=re.IGNORECASE).strip()
        summary = re.sub(r'This (?:content|article|story) is (?:for|available to) (?:subscribers|members) only[^.]*\.?', '', summary, flags=re.IGNORECASE).strip()
        # Strip author bylines and dates that leak into summaries
        summary = re.sub(r'(?:By|by) [A-Z][a-z]+ [A-Z][a-z]+\.?\s*$', '', summary).strip()
        summary = re.sub(r'\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+20\d{2}\.\s*$', '', summary).strip()
        summary_full = summary
        summary = summary[:1000]

        # Skip ClinicalTrials.gov listings (trial registrations, not news)
        if 'clinicaltrials.gov' in (entry.get("link", "")).lower():
            continue

        # Skip promotional/ad/product review content
        title_lower = title.lower()
        skip_phrases = [
            'best deals', 'deals:', 'deal of the week', 'sale:', 'on sale now',
            'shop now', 'use code', 'promo code',
            'affiliate', 'sponsored', 'ad:', 'gear of the year', 'our picks for',
            'tested and compared', 'tested and ranked', 'buyer guide', 'buying guide',
            'vs.', 'vs ', 'which should you buy', 'top up your',
            'bizarrely cheap', 'price, specs',
            'company profile & introduction', 'company profile and introduction',
            'we want to hear', 'we want your', 'tell us your story',
            'submit your', 'call for entries', 'call for submissions',
            'best deals this week', 'deals of the day', 'price drop',
            'percent off', '% off at', 'save $', 'lowest price',
            'under $', 'save up to', 'for a limited time',
            'deals are here', 'deals are live',
            "here's the latest", 'live updates:', 'live blog:',
        ]
        if any(p in title_lower for p in skip_phrases):
            continue
        if re.search(r'\b\d+\s+best\s+', title_lower):
            continue
        if re.search(r'\bbest\s+\w+\s+(for|in)\s+20\d{2}', title_lower):
            continue
        if re.search(r'\bbest\s+(?:credit card|debit card|checking account|savings account|bank account|hotel|airline|reward)', title_lower):
            continue
        if len(title) < 25:
            continue

        # `summary` stays capped at 1000 chars because every prompt that takes a
        # summary expects the short form. The FULL text goes to article_text, so
        # the 9% of summaries that overflow that cap are no longer lost either.
        article_body = body if len(body) > len(summary_full) else summary_full
        if len(article_body) < 400:
            # Not worth storing: a feed blurb is not an article, and claiming it
            # is would stop the real fetch from ever running for that story.
            article_body = ""

        stories.append({
            "title": title,
            "url": entry.get("link", ""),
            "summary": summary,
            "article_text": article_body[:ARTICLE_FETCH_CHARS],
            "published": published,
        })
    return stories
