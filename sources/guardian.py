"""Guardian Open Platform - the one major outlet that hands us full body text.

Every other route to full article text in this pipeline is a fetch that a
publisher may block, and the blocked ones stay blocked: of the nine NYT feeds,
364 stories carried a usable body 0% of the time. The Guardian simply returns
the article, as plain text, under a free developer key licensed for
non-commercial use (12 calls/sec, 5000/day). No scraping, no credentials, no
bot detection to lose a race against.

`fields.bodyText` is already plain text - no HTML to strip and no container
scoring to get wrong - so it goes straight into `article_text` and the HTTP
fetch never runs for these stories.

Register a key at https://open-platform.theguardian.com/access/ and put it in
the server .env as GUARDIAN_API_KEY.
"""
import os
import re
from datetime import datetime, timezone

import httpx

from sources.rss import ARTICLE_FETCH_CHARS

API_URL = "https://content.guardianapis.com/search"

# The same 72h horizon fetch_rss applies. A story older than this loses to
# freshness downstream anyway, and asking for more just burns quota.
MAX_AGE_HOURS = 72

# Matches fetch_rss: under 400 chars is a blurb, not an article, and storing one
# would satisfy the cache and suppress the real fetch forever.
MIN_BODY_CHARS = 400


class GuardianKeyMissing(RuntimeError):
    """Raised when no API key is configured, so the source reports WHY."""


def _parse_target(url):
    """Accept a bare section id, `q:<terms>`, or a full content API URL.

    The Sources UI gives one free-text box, so all three spellings people
    reasonably try must work rather than failing as an opaque empty fetch.
    """
    target = (url or "").strip()
    if not target:
        raise ValueError("Guardian source needs a section id or 'q:<terms>'")

    if target.startswith("http://") or target.startswith("https://"):
        # A full content API URL - pass its query through untouched.
        from urllib.parse import parse_qs, urlparse

        parsed = urlparse(target)
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        params.pop("api-key", None)
        return params

    if target.lower().startswith("q:"):
        return {"q": target[2:].strip()}

    # A bare section id: "world", "us-news", "science", "environment".
    return {"section": target}


def fetch_guardian(url, max_items=20, api_key=None, stats=None):
    """Return stories in the same shape fetch_rss produces."""
    key = api_key or os.getenv("GUARDIAN_API_KEY", "").strip()
    if not key:
        raise GuardianKeyMissing(
            "GUARDIAN_API_KEY is not set - get a free non-commercial key at "
            "https://open-platform.theguardian.com/access/"
        )

    params = _parse_target(url)
    params.update({
        "api-key": key,
        "show-fields": "bodyText,trailText,byline,headline",
        "page-size": min(max(int(max_items or 20), 1), 50),
        "order-by": "newest",
    })

    resp = httpx.get(API_URL, params=params, timeout=30)
    resp.raise_for_status()
    payload = resp.json().get("response", {})

    if payload.get("status") != "ok":
        raise RuntimeError(f"Guardian API returned status={payload.get('status')}")

    results = payload.get("results", []) or []
    if stats is not None:
        stats["entries"] = len(results)

    now = datetime.now(timezone.utc)
    stories = []
    for item in results:
        fields = item.get("fields") or {}

        published = None
        raw_date = item.get("webPublicationDate")
        if raw_date:
            try:
                published = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
            except ValueError:
                published = None
        # The newest entry the API OFFERS, regardless of the window - the same
        # signal fetch_rss records, so `check_stale_publishers` can see Guardian
        # sources too. Without it they are the one source type whose
        # newest_entry_at stays NULL forever and the check silently skips them.
        # Captured BEFORE the window filter, or a quiet section would record
        # nothing at all.
        if published and stats is not None:
            prev = stats.get("newest_entry")
            if prev is None or published > prev:
                stats["newest_entry"] = published

        if published and (now - published).total_seconds() / 3600 > MAX_AGE_HOURS:
            continue

        title = (fields.get("headline") or item.get("webTitle") or "").strip()
        title = re.sub(r"\s+", " ", title)
        if len(title) < 25:
            continue

        # trailText is the Guardian's own standfirst - it carries real summary
        # content, unlike the one-line blurbs most feeds ship.
        summary = re.sub(r"<[^>]+>", "", fields.get("trailText") or "").strip()
        summary = re.sub(r"\s+", " ", summary)

        body = (fields.get("bodyText") or "").strip()
        article_body = body if len(body) > len(summary) else summary
        if len(article_body) < MIN_BODY_CHARS:
            article_body = ""

        stories.append({
            "title": title,
            "url": item.get("webUrl", ""),
            "summary": summary[:1000],
            "article_text": article_body[:ARTICLE_FETCH_CHARS],
            "published": published,
        })

    return stories
