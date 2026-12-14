import json
import re
import urllib.parse

import threading
import time
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from markdownify import markdownify

# A browser UA is required: Google News returns 400 to anything else.
# Requests to one publisher are spaced out. The scorer fetches thin summaries
# through a ThreadPoolExecutor, so eight workers can hit the same host at once -
# which is what earns a 429. phys.org and pbs.org both start refusing under that
# pattern, and they were 4 of the 9 stories behind short segments on 2026-09-03.
#
# Per HOST, not global: unrelated domains must still fetch in parallel, because
# the pool exists to hide network latency.
_MIN_HOST_INTERVAL = 1.5
# A host that answers 202/503 is saying "not now". Only a 429 used to trigger any
# backoff, so phys.org - which answers 202 under the load the scorer's own thread
# pool creates - was hammered at 1.5s forever and every fetch came back short.
# Measured 2026-09-09: two phys.org stories in EP390 stored 572 and 534 chars and
# narrated 76 and 72 words; re-fetched later with no load they return 8619 and
# 5051. The teaser upgrade was working and simply lost the race.
#
# The interval for a host DOUBLES on each transient response and decays back on
# success, so one slow host backs off without penalising the other 200.
_MAX_HOST_INTERVAL = 30.0
_host_interval = {}
_host_last = {}
_host_lock = threading.Lock()

# A host that answered 429 is left alone for this long. Without it the next
# batch walks straight back into the limit, and repeatedly ignoring a publisher's
# 429 is how an IP earns a real ban rather than a temporary one.
_RATE_LIMIT_COOLDOWN = 900.0
_host_cooldown = {}


def note_backoff(url):
    """A transient status: widen this host's spacing rather than stop calling."""
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return
    if not host:
        return
    with _host_lock:
        cur = _host_interval.get(host, _MIN_HOST_INTERVAL)
        _host_interval[host] = min(cur * 2, _MAX_HOST_INTERVAL)


def note_ok(url):
    """A clean response: relax this host's spacing back toward the default."""
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return
    if not host:
        return
    with _host_lock:
        cur = _host_interval.get(host)
        if cur and cur > _MIN_HOST_INTERVAL:
            _host_interval[host] = max(_MIN_HOST_INTERVAL, cur / 2)


def note_rate_limited(url):
    """Record that a host pushed back, so we stop calling it for a while."""
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return
    if host:
        with _host_lock:
            _host_cooldown[host] = time.monotonic() + _RATE_LIMIT_COOLDOWN


def _pace(url):
    """Block until this host may be called again; refuse if it is cooling down."""
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return
    if not host:
        return
    with _host_lock:
        until = _host_cooldown.get(host, 0.0)
        if until and time.monotonic() < until:
            raise HostCoolingDown(
                f"{host} returned 429 recently; not calling it for "
                f"{int(until - time.monotonic())}s")
        if until:
            _host_cooldown.pop(host, None)
    while True:
        with _host_lock:
            now = time.monotonic()
            interval = _host_interval.get(host, _MIN_HOST_INTERVAL)
            wait = interval - (now - _host_last.get(host, 0.0))
            if wait <= 0:
                _host_last[host] = now
                return
        time.sleep(min(wait, _MAX_HOST_INTERVAL))


# phys.org answers the Chrome impersonation with a 403 "Checking your
# connection" bot challenge (17.7 KB), which the extractor stored as ~158 chars
# of page furniture - 251 of 351 phys.org stories since 09-15 have no body, and
# phys.org is the #1 source of narrated body-less segments (119 in 2 weeks).
# The SAME URL fetched as an identified bot returns 200 with the full 160 KB
# article - their challenge page says identified bots are allowed.
# medicalxpress.com and techxplore.com are unaffected (200 both ways).
IDENTIFIED_BOT_UA = "PodBrief/1.0 (+https://github.com/daubman/podbrief)"
_IDENTIFIED_BOT_HOSTS = {"phys.org"}


def _rewrite_host_url(url):
    """Per-host URL rewrites, applied before fetching.

    npr.org article pages extract as 6-7 KB of page furniture (the audio
    player/nav wins container scoring) - 90 of 115 NPR stories since 09-15 have
    no body. text.npr.org/<id> returns the clean text version (893 words for
    nx-s1-5975517). NPR ids are the path segment matching nx-s1-*, g-s1-* or a
    bare 6+ digit number.
    """
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if host.endswith("npr.org") and host != "text.npr.org":
            for seg in parsed.path.split("/"):
                if re.match(r"^(nx-s1-\d+|g-s1-\d+|\d{6,})$", seg):
                    return f"https://text.npr.org/{seg}"
    except Exception:
        pass
    return url


def _http_get(url, timeout=20):
    """One page, fetched the way a browser fetches it.

    curl_cffi impersonates Chrome's TLS/JA3 and HTTP2 fingerprint. Sending
    Chrome's headers over Python's TLS stack is a contradiction that bot
    detection reads easily: measured 2026-09-03 on 18 real URLs that stored no
    body, curl_cffi recovered EIGHT domains httpx could not (nature 0 -> 10117,
    healthcaredive, highereddive, biopharmadive, wsj, nerdwallet, kxan, yahoo)
    and lost on none. HTTP/2 alone and a cookie-bearing session changed nothing,
    so it is the fingerprint and not the protocol or the cookies.

    A headless browser was considered and is NOT needed: the article text is in
    the HTML on every one of these, so Chrome would add startup cost and memory
    for no additional content.
    """
    # A subscriber session, if one is registered for THIS host. Scoped in
    # site_auth: the cookie is never attached to any other domain, and asking
    # for it consumes one unit of that credential's daily cap.
    cookie = None
    try:
        from sources.site_auth import cookie_for
        cookie = cookie_for(url)
    except Exception:
        cookie = None

    extra = {"Accept-Language": "en-US,en;q=0.9"}
    if cookie:
        from sources.site_auth import LOGGED_IN_HEADERS
        extra = dict(LOGGED_IN_HEADERS)
        extra["Cookie"] = cookie

    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        host = ""
    if host in _IDENTIFIED_BOT_HOSTS:
        resp = httpx.get(url, timeout=timeout, follow_redirects=True,
                         headers={"User-Agent": IDENTIFIED_BOT_UA,
                                  "Accept-Language": "en-US,en;q=0.9"})
        return resp.status_code, resp.text

    try:
        from curl_cffi import requests as _creq
        resp = _creq.get(url, impersonate="chrome", timeout=timeout,
                         headers=extra)
        status, text_body = resp.status_code, resp.text
        # Some WAFs invert the usual pattern: they challenge the Chrome
        # impersonation yet serve a plain non-browser TLS client. Measured
        # 2026-11-25: musicbusinessworldwide.com 403s curl_cffi but answers
        # plain httpx with the full article. One retry, only on 403.
        if status == 403 and not cookie:
            try:
                # NOT browser_headers(): a full Chrome header set over Python's
                # TLS stack is exactly the contradiction these WAFs flag.
                hdrs = {"User-Agent": "Mozilla/5.0",
                        "Accept-Language": "en-US,en;q=0.9"}
                resp2 = httpx.get(url, timeout=timeout, follow_redirects=True,
                                  headers=hdrs)
                if resp2.status_code == 200 and len(resp2.text) > len(text_body or ""):
                    status, text_body = resp2.status_code, resp2.text
            except Exception:
                pass
    except ImportError:
        hdrs = dict(browser_headers())
        if cookie:
            hdrs["Cookie"] = cookie
        resp = httpx.get(url, timeout=timeout, follow_redirects=True,
                         headers=hdrs)
        status, text_body = resp.status_code, resp.text

    if cookie:
        # A 200 that is still the paywall means the session is dead. Record it
        # so an expired cookie stops being replayed at the publisher forever.
        from sources.site_auth import record_result
        looks_paywalled = status != 200 or _is_paywall_stub(text_body)
        if looks_paywalled:
            # The cookie may be valid while the TLS fingerprint is not:
            # nytimes.com answers the Chrome impersonation with a DataDome 403
            # and never evaluates the session. A real browser is the last resort
            # before the failure is charged to the credential.
            bstatus, bbody = _browser_get(url, cookie)
            if bbody and (bstatus == 200 or len(bbody) > len(text_body or "")):
                status, text_body = bstatus, bbody
                looks_paywalled = status != 200 or _is_paywall_stub(text_body)
        record_result(url, not looks_paywalled)
    return status, text_body


def _browser_get(url, cookie):
    """Render the page in real Chromium. (0, "") when unavailable/failed."""
    try:
        from sources import browser_fetch
        from sources.site_auth import domain_for
        return browser_fetch.get(url, cookie, domain_for(url))
    except Exception:
        return 0, ""


_PAYWALL_MARKERS = (
    "subscribe to continue", "already a subscriber", "create your free account",
    "you have reached your article limit", "log in to continue reading",
    "thank you for reading the times",
)


def _is_paywall_stub(body):
    """Cheap check that a 200 actually carried the article.

    A dead session returns the login wall with a 200, so status alone cannot
    tell us the credential still works.
    """
    if not body:
        return True
    low = body[:6000].lower()
    return any(m in low for m in _PAYWALL_MARKERS)


class TransientFetchError(Exception):
    """The publisher declined THIS request, not every request.

    429 (rate limited), 202 (challenge accepted, come back) and 503 all mean the
    article may well be there next time. `article_cache` must not spend one of
    the story's two permanent attempts on one.
    """


_TRANSIENT_STATUS = frozenset({202, 429, 503})


class HostCoolingDown(TransientFetchError):
    """This host asked us to slow down recently. Skip without a request."""



def browser_headers():
    """Headers a real browser sends.

    Sending ONLY a User-Agent is itself the bot signal. Measured 2026-09-03 on
    the domains that were yielding nothing, minimal headers vs this set:

        wsj.com          401  ->  200 (577 KB)
        marketwatch.com  401  ->  200 (567 KB)
        nature.com       200 (3 KB) -> 200 (240 KB)
        healthcaredive   403  ->  200 (324 KB)
        highereddive     403  ->  200 (292 KB)
        axios.com        403  ->  200 (29 KB)

    Six of the nine sources behind short segments were never hard blocks - they
    were refusing a request that did not look like a browser. nytimes.com stays
    403 and is a genuine block.
    """
    return {
        "User-Agent": _BROWSER_UA,
        "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                   "image/avif,image/webp,*/*;q=0.8"),
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
    }


def _jsonld_article_body(soup):
    """schema.org articleBody, which survives on pages whose visible body is
    gated or whose markup defeats container scoring. PBS ships 7032 characters
    of it on a story our extractor returned nothing for."""
    import json as _json
    best = ""
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = _json.loads(tag.string or "{}")
        except Exception:
            continue
        nodes = data if isinstance(data, list) else [data]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            for key in ("articleBody", "description"):
                val = node.get(key)
                if isinstance(val, str) and len(val) > len(best):
                    best = val
    return best


_BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")

_gnews_cache = {}


def resolve_google_news_url(url, timeout=20):
    """Resolve a Google News RSS redirect to the publisher's article URL.

    4,073 stories in the corpus carry `news.google.com/rss/articles/CBMi...`
    stubs. They do NOT redirect over HTTP, the page body contains no link to the
    destination, and the id decodes to Google's opaque `AU_yqLO...` token rather
    than a URL - so every fetch of one returned nothing and those stories were
    stuck with a 16-20 word RSS summary forever.

    The article page does embed the parameters needed to ask Google's
    batchexecute endpoint for the real URL. Returns the original url on any
    failure; a resolution problem must never lose the story.
    """
    if not url or "news.google.com" not in url:
        return url
    if url in _gnews_cache:
        return _gnews_cache[url]
    try:
        page = httpx.get(url, timeout=timeout, follow_redirects=True,
                         headers={"User-Agent": _BROWSER_UA})
        html = page.text
        sig = re.search(r'data-n-a-sg="([^"]+)"', html)
        ts = re.search(r'data-n-a-ts="([^"]+)"', html)
        if not (sig and ts):
            _gnews_cache[url] = url
            return url
        art_id = url.rsplit("/", 1)[-1].split("?")[0]
        inner = json.dumps([
            "garturlreq",
            [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1,
              None, None, None, None, None, 0, 1],
             "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
            art_id, int(ts.group(1)), sig.group(1),
        ])
        payload = json.dumps([[["Fbv4je", inner, None, "generic"]]])
        resp = httpx.post(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            timeout=timeout,
            headers={"User-Agent": _BROWSER_UA,
                     "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
            content="f.req=" + urllib.parse.quote(payload),
        )
        m = re.search(r'https?://(?!news\.google)[^\\"]{15,}', resp.text)
        out = m.group(0) if m else url
        _gnews_cache[url] = out
        return out
    except Exception:
        _gnews_cache[url] = url
        return url


def _text_density(node):
    """Total characters of real prose in a candidate container.

    Only <p> blocks over 40 characters count. Nav lists, bylines, share
    widgets and photo credits are all short, so they contribute nothing and
    a card full of headlines scores near zero.
    """
    total = 0
    for p in node.find_all("p"):
        t = p.get_text(" ", strip=True)
        if len(t) > 40:
            total += len(t)
    return total


def _best_container(soup):
    """Pick the container holding the story.

    `soup.find("article")` returns the FIRST <article>, which on phys.org,
    canarymedia and thehackernews is a related-story card - measured 12-23
    words extracted from pages carrying 400+. Score every plausible container
    by prose density and take the winner instead.
    """
    candidates = []
    candidates.extend(soup.find_all("article"))
    candidates.extend(soup.find_all("main"))
    for attr in ("class", "id"):
        candidates.extend(soup.find_all(
            attrs={attr: re.compile(r"(article|story|post|entry|content|body)", re.I)}
        ))
    if soup.body:
        candidates.append(soup.body)

    best, best_score = None, 0
    for node in candidates:
        score = _text_density(node)
        if score > best_score:
            best, best_score = node, score
    return best, best_score


# Known-good body containers for sites whose density score reliably picks the
# wrong block. npr.org wraps the article in #storytext while its <article>
# element holds the audio-player markup - measured 2026-10-17: 0 of 18 recent
# NPR World stories produced a usable body, and the quality-gate rejects the
# player copy rather than storing it, so the stories went body-less.
_SITE_BODY = {
    "npr.org": "#storytext",
    # nerdwallet.com prepends an advertiser-disclosure block that trips the
    # prose gate; [data-article-body] is the article alone - 8K chars clean.
    "nerdwallet.com": "[data-article-body]",
    # utilitydive.com reported 0/8 with body on 2026-10-17 while density
    # extraction worked on a probe URL - markup varies page to page, so pin
    # the known-good container rather than trusting the heuristic.
    "utilitydive.com": ".article-body",
    # pbs.org/newshour pages wrap article text in multiple .body-text
    # blocks (lede, then body) - the densest-node pick below takes the
    # body; select_one would return the 557-char lede. 11/83 stories had
    # a body before this, measured 2026-11-16.
    "pbs.org": ".body-text",
}


def _all_paragraphs(soup):
    """Last resort: every substantial <p> on the page, in document order."""
    parts = [
        p.get_text(" ", strip=True)
        for p in soup.find_all("p")
        if len(p.get_text(" ", strip=True)) > 40
    ]
    return "\n\n".join(parts)


def _reddit_json_url(url):
    """www.reddit.com returns 403 to every non-browser client, including its
    own .json view. old.reddit.com still answers 200 - measured, not assumed."""
    m = re.match(r"https?://(?:www\.|old\.|np\.)?reddit\.com(/r/[^?#]+)", url)
    if not m:
        return None
    return "https://old.reddit.com" + m.group(1).rstrip("/") + "/.json"


def _fetch_reddit(url, max_chars):
    jurl = _reddit_json_url(url)
    if not jurl:
        return ""
    try:
        resp = httpx.get(jurl, timeout=15, follow_redirects=True,
                         headers={"User-Agent": _BROWSER_UA})
        data = resp.json()
        post = data[0]["data"]["children"][0]["data"]
        parts = [post.get("title", ""), post.get("selftext", "")]
        # A link post carries no body; the top comments are the substance.
        if len(" ".join(parts).split()) < 60 and len(data) > 1:
            for c in data[1]["data"]["children"][:5]:
                body = c.get("data", {}).get("body", "")
                if body and body != "[deleted]":
                    parts.append(body)
        return "\n\n".join(x for x in parts if x)[:max_chars]
    except Exception:
        return ""


def fetch_article_text(url, max_chars=5000):
    try:
        url = resolve_google_news_url(url)
        url = _rewrite_host_url(url)
        if "reddit.com" in url:
            return _fetch_reddit(url, max_chars)
        _pace(url)
        status, body = _http_get(url)
        if status in _TRANSIENT_STATUS:
            # 429/202/503 mean "not now", not "never". Treated as a permanent
            # failure they burn one of the two fetch attempts a story ever gets.
            if status == 429:
                note_rate_limited(url)
            else:
                # 202/503: back off this host, but keep calling it.
                note_backoff(url)
            raise TransientFetchError(f"{status} from {url}")
        note_ok(url)
        soup = BeautifulSoup(body, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form"]):
            tag.decompose()

        article, score = None, 0
        host = urlparse(url).netloc.lower()
        sel = _SITE_BODY.get(host) or next(
            (s for d, s in _SITE_BODY.items() if host.endswith("." + d)), None)
        if sel:
            nodes = soup.select(sel)
            if nodes:
                # Densest match, not first: some sites repeat the selector
                # (pbs.org's .body-text is lede-then-body), and the first
                # match can be a stub. Single-match sites are unaffected.
                node = max(nodes, key=_text_density)
                article, score = node, _text_density(node)
        if article is None:
            article, score = _best_container(soup)
        if article is None:
            return ""
        text = markdownify(str(article), strip=["img", "a"])

        # A thin winner means the page nests its prose somewhere the scorer did
        # not reach. Falling back to raw paragraphs recovers it.
        if score < 400:
            flat = _all_paragraphs(soup)
            if len(flat) > len(text):
                text = flat

        # Structured data is the last resort and often the best one: it is the
        # publisher's own copy of the article, immune to whatever the visible
        # markup does.
        if len(text.strip()) < 400:
            ld = _jsonld_article_body(soup)
            if len(ld) > len(text):
                text = ld

        # Strip web boilerplate
        text = re.sub(r'(?:Please )?[Ee]nable (?:JS|JavaScript)[^.\n]*\.?', '', text)
        text = re.sub(r'(?:Please )?(?:[Dd]isable|[Tt]urn off)[^.\n]*ad ?block[^.\n]*\.?', '', text)
        text = re.sub(r'(?:Subscribe|Sign up) to (?:continue|unlock|read|access)[^.\n]*\.?', '', text)
        text = re.sub(r'(?:Already a subscriber|Log in|Sign in)[^.\n]*\.?', '', text)
        # Strip photo captions with credits
        text = re.sub(r'Photograph:?[^.\n]+(?:Shutterstock|Getty|Reuters|AP)[^.\n]*\.?', '', text, flags=re.IGNORECASE)
        return text[:max_chars]
    except TransientFetchError:
        raise
    except Exception:
        return ""
