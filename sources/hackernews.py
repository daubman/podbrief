"""Hacker News top stories.

WHAT THIS SOURCE ACTUALLY COSTS, measured 2026-09-11 over 1041 stories since
08-25: only **30 (2.9%) were ever narrated**. The rest were scored by the LLM
and discarded by the existing gates, which is the system working - those 30 have
a median base_score of 0.40 and include the FBI driver-licence probe, the GLP-1
infection finding and RISC-V landing in CPython.

So HN is a COST problem, not a quality one. It spends ~1041 scoring slots and
~700 article fetches to yield 30 stories, and scoring dominates pipeline
duration.

AND VOTES CANNOT REDUCE THAT COST - measured, not assumed. Points were recovered
retrospectively through the public Algolia index for 29 of the 30 narrated
stories and a random 116 of the rest:

    narrated      median 125 points
    not narrated  median 116 points

Indistinguishable. Every threshold costs narrated stories in proportion to what
it saves: >=100 keeps 21 of 29 while cutting 41% of ingestion, >=150 keeps only
13 of 29 while cutting 56%. The stories it would take are the ones this listener
wants and HN does not vote for - "A Million Falcons Went Missing" at 78 points,
"Signing TLS handshakes inside a TPM" at 36. HN points measure HN's interests.
So `min_popularity` stays off here, and the 2.9% yield is simply what this
source costs - worth paying, because those 30 include the FBI driver-licence
probe and the GLP-1 infection finding that reached no other feed.

WHY BODIES MATTER SO MUCH HERE: an HN story with >=400 chars of fetched article
text scores a median 0.40; one without scores 0.10. 702 of the 1041 had no body,
mostly because the linked page is a hard block, a PDF or a repo - and
`article_attempts` correctly stops retrying after two. HN itself supplies no
summary for a link post, so there is nothing else to give the scorer.
"""
import html
import re
from datetime import datetime, timezone

import httpx

HN_TOP = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM = "https://hacker-news.firebaseio.com/v0/item/{}.json"


def _strip_html(text):
    """HN self-post text is HTML: <p>, <a href>, and entities."""
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(html.unescape(text).split())


def fetch_hackernews(max_items=30):
    resp = httpx.get(HN_TOP, timeout=10)
    story_ids = resp.json()[:max_items]

    stories = []
    for sid in story_ids:
        item = httpx.get(HN_ITEM.format(sid), timeout=10).json()
        if not item or item.get("type") != "story":
            continue
        # A self-post (Ask HN, Show HN, and any text submission) carries its
        # whole body in the API, and it was being thrown away: every HN story
        # reached the scorer with summary="" regardless. A scorer judging a bare
        # title is why this source averages 0.20.
        summary = _strip_html(item.get("text"))
        # `published` was hardcoded None, so HN was the one source that bypassed
        # the 72h freshness window in fetch_rss entirely - nothing could tell a
        # story that broke an hour ago from one that had been sitting on the
        # front page for three days.
        published = None
        if item.get("time"):
            try:
                published = datetime.fromtimestamp(item["time"], tz=timezone.utc)
            except (OSError, ValueError, OverflowError):
                published = None
        stories.append({
            "title": item.get("title", ""),
            "url": item.get("url", f"https://news.ycombinator.com/item?id={sid}"),
            "summary": summary,
            "published": published,
            # `popularity` is the GENERIC engagement field every fetcher can
            # populate - points here, and whatever the equivalent is elsewhere -
            # so the aggregator filters on one contract instead of knowing about
            # Hacker News. `hn_score` is kept for backwards compatibility.
            "popularity": item.get("score", 0),
            "popularity_comments": item.get("descendants", 0),
            "hn_score": item.get("score", 0),
        })
    return stories
