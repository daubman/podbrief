"""Scrape blog/news sites that don't have RSS feeds.

Each source needs a URL (the blog listing page) and a config with:
- article_selector: CSS selector for article links (default: "a[href]")
- article_pattern: regex pattern that article URLs must match (optional)
- title_selector: CSS selector for title within an article page (default: "h1")
- summary_selector: CSS selector for article body text (default: "article, main, .post-content")
- max_items: max articles to fetch (default: 10)
- base_url: base URL for resolving relative links (auto-detected if not set)
"""

import re
import httpx
from bs4 import BeautifulSoup

from pipeline.article_cache import ARTICLE_FETCH_CHARS
from urllib.parse import urljoin

HEADERS = {"User-Agent": "PodBrief/1.0 (personal podcast generator)"}


def _apply_auth(headers, config):
    """Apply authentication from source config to request headers."""
    if not config or not config.get("auth_type"):
        return
    from sources.rss import _apply_auth as _rss_apply_auth
    _rss_apply_auth(headers, config)


def fetch_web_scrape(url, config=None):
    config = config or {}
    max_items = config.get("max_items", 10)
    article_selector = config.get("article_selector", "a[href]")
    article_pattern = config.get("article_pattern")
    # An inclusion pattern alone is not enough for a landing page that also
    # links its own section indexes. Anthropic Research matched /research/ and
    # so pulled in /research/team/frontier-red-team, /team/interpretability and
    # /team/societal-impacts - 9 of its 12 recent "stories" were team pages,
    # re-fetched every run and scored as news.
    exclude_pattern = config.get("exclude_pattern")
    title_selector = config.get("title_selector", "h1")
    summary_selector = config.get("summary_selector", "article, main, .post-content, .entry-content")
    base_url = config.get("base_url", url)

    try:
        resp = httpx.get(url, timeout=15, follow_redirects=True, headers=HEADERS)
        resp.raise_for_status()
    except Exception as e:
        print(f"[WebScrape] Failed to fetch listing page {url}: {e}")
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer"]):
        tag.decompose()

    links = soup.select(article_selector)
    article_urls = []
    seen = set()
    for link in links:
        href = link.get("href", "")
        if not href or href.startswith("#") or href.startswith("mailto:"):
            continue
        full_url = urljoin(base_url, href)
        if article_pattern and not re.search(article_pattern, full_url):
            continue
        if exclude_pattern and re.search(exclude_pattern, full_url):
            continue
        if full_url in seen:
            continue
        # Skip common non-article links
        if any(skip in full_url for skip in ["/tag/", "/category/", "/author/", "/page/", "/search", "/login", "/signup", "/subscribe"]):
            continue
        link_text = link.get_text(strip=True)[:200]
        if not link_text or len(link_text) < 10:
            continue
        if link_text.lower() in ("continue reading", "continue reading...", "read more", "learn more"):
            continue
        seen.add(full_url)
        article_urls.append((full_url, link_text))

    stories = []
    for article_url, link_text in article_urls[:max_items]:
        story = _fetch_article(article_url, link_text, title_selector, summary_selector)
        if story:
            stories.append(story)

    print(f"[WebScrape] Fetched {len(stories)} articles from {url}")
    return stories


def _fetch_article(url, fallback_title, title_selector, summary_selector):
    try:
        resp = httpx.get(url, timeout=15, follow_redirects=True, headers=HEADERS)
        resp.raise_for_status()
    except Exception:
        return None

    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
        tag.decompose()

    title_el = soup.select_one(title_selector)
    title = title_el.get_text(strip=True) if title_el else ""
    # Only try alternate selectors when the primary selector found nothing
    if not title or len(title) < 10:
        for alt_sel in [".post-title", ".entry-title", "[class*='title']", "h2"]:
            alt = soup.select_one(alt_sel)
            if alt and len(alt.get_text(strip=True)) > len(title):
                title = alt.get_text(strip=True)
                break
    if fallback_title and not title:
        title = fallback_title
    if not title or len(title) < 5:
        return None
    if len(title) > 200:
        title = title[:200].rsplit(" ", 1)[0]

    body_el = None
    for sel in summary_selector.split(","):
        body_el = soup.select_one(sel.strip())
        if body_el:
            break

    summary = ""
    body = ""
    if body_el:
        paragraphs = body_el.find_all("p")
        text_parts = [p.get_text(strip=True) for p in paragraphs if len(p.get_text(strip=True)) > 30]
        summary = " ".join(text_parts[:5])[:500]
        # We already fetched and parsed the whole page; keeping only the first
        # five paragraphs threw the rest away and left the pipeline to re-fetch
        # the SAME url later over HTTP, which fails outright for 25% of URLs.
        # The summary stays short because every prompt taking a summary expects
        # the short form; the full body goes to the article store.
        body = " ".join(text_parts)[:ARTICLE_FETCH_CHARS]

    if not summary:
        return None

    return {
        "title": title,
        "url": url,
        "summary": summary,
        # Below 400 chars this is a blurb, not an article, and storing it would
        # convince the cache the story is satisfied and suppress the real fetch.
        "article_text": body if len(body) >= 400 else "",
        "published": None,
    }
