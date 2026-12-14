"""Most "hard blocks" were a request that did not look like a browser.

Measured 2026-09-03 against the nine sources behind short segments, minimal
headers (User-Agent only) vs a full browser header set:

    wsj.com          401 -> 200 (577 KB)
    marketwatch.com  401 -> 200 (567 KB)
    nature.com       200 (3 KB) -> 200 (240 KB)
    healthcaredive   403 -> 200 (324 KB)
    highereddive     403 -> 200 (292 KB)
    axios.com        403 -> 200 (29 KB)

End to end, 4 of the 9 starved stories recovered (WSJ, MarketWatch x2, Nature
at 7543 chars) with ZERO regressions across 16 domains that already worked.
Only nytimes.com is a genuine block.

The rest answer 429/202 - a rate limit we cause ourselves, because the scorer
fetches through a thread pool with no per-host pacing.
"""
import time

import pytest

import sources.web_search as ws
from pipeline.article_cache import fetch_only


@pytest.fixture(autouse=True)
def _reset_fetch_state():
    """Per-host pacing and cooldown are module-level state. Without a reset the
    429 test leaves example.com on cooldown and poisons every later test - which
    is itself proof the cooldown works."""
    ws._host_last.clear()
    ws._host_cooldown.clear()
    yield
    ws._host_last.clear()
    ws._host_cooldown.clear()


def test_browser_headers_are_not_just_a_user_agent():
    h = ws.browser_headers()
    assert h.get("User-Agent")
    for required in ("Accept", "Accept-Language"):
        assert required in h, f"{required} missing - sending only a UA is the bot signal"
    assert len(h) >= 5


def test_transient_statuses_are_distinguished_from_blocks():
    assert 429 in ws._TRANSIENT_STATUS and 503 in ws._TRANSIENT_STATUS
    assert 202 in ws._TRANSIENT_STATUS, "202 is a challenge page, not content"
    assert 403 not in ws._TRANSIENT_STATUS, "403 is a real block; retrying wastes attempts"


def test_a_transient_status_raises_rather_than_returning_empty(monkeypatch):
    class Resp:
        status_code = 429
        text = ""

    monkeypatch.setattr(ws.httpx, "get", lambda *a, **k: Resp())
    monkeypatch.setattr(ws, "resolve_google_news_url", lambda u: u)
    with pytest.raises(ws.TransientFetchError):
        ws.fetch_article_text("https://example.com/a")


def test_fetch_only_reports_transient_without_text(monkeypatch):
    def _boom(*a, **k):
        raise ws.TransientFetchError("429")
    monkeypatch.setattr(ws, "fetch_article_text", _boom)
    assert fetch_only("https://example.com/a", story_id=1) == ("", True)


def test_requests_to_one_host_are_paced(monkeypatch):
    """Eight pool workers hitting one publisher at once is what earns the 429."""
    monkeypatch.setattr(ws, "_MIN_HOST_INTERVAL", 0.05)
    ws._host_last.clear()
    start = time.monotonic()
    for _ in range(3):
        ws._pace("https://example.com/x")
    assert time.monotonic() - start >= 0.09, "requests to one host were not spaced"


def test_pacing_is_per_host_not_global(monkeypatch):
    monkeypatch.setattr(ws, "_MIN_HOST_INTERVAL", 0.2)
    ws._host_last.clear()
    start = time.monotonic()
    for host in ("a.com", "b.com", "c.com", "d.com"):
        ws._pace(f"https://{host}/x")
    assert time.monotonic() - start < 0.15, (
        "unrelated domains must still fetch in parallel; the pool exists to hide latency")


def test_jsonld_article_body_is_used_when_the_markup_defeats_extraction():
    from bs4 import BeautifulSoup
    html = ('<html><body><script type="application/ld+json">'
            '{"@type":"NewsArticle","articleBody":"' + ("A real sentence. " * 40) +
            '"}</script></body></html>')
    body = ws._jsonld_article_body(BeautifulSoup(html, "html.parser"))
    assert len(body) > 400 and "A real sentence." in body


def test_a_429_puts_the_host_on_cooldown_without_further_requests():
    """Repeatedly ignoring a publisher's 429 is how an IP earns a real ban
    rather than a temporary one. After a 429 we stop calling that host at all
    for a while, instead of walking the next batch straight back into it."""
    ws._host_cooldown.clear()
    ws._host_last.clear()
    ws.note_rate_limited("https://phys.org/news/x")
    with pytest.raises(ws.HostCoolingDown):
        ws._pace("https://phys.org/news/y")
    # a different publisher is unaffected
    ws._pace("https://example.com/z")


def test_cooldown_expires(monkeypatch):
    ws._host_cooldown.clear()
    ws._host_last.clear()
    monkeypatch.setattr(ws, "_RATE_LIMIT_COOLDOWN", 0.01)
    ws.note_rate_limited("https://phys.org/news/x")
    time.sleep(0.05)
    ws._pace("https://phys.org/news/y")  # must not raise
    assert "phys.org" not in ws._host_cooldown


def test_cooldown_is_a_transient_error_so_attempts_are_not_spent():
    """HostCoolingDown must inherit TransientFetchError, or skipping a
    rate-limited host would permanently strand the story."""
    assert issubclass(ws.HostCoolingDown, ws.TransientFetchError)


def test_fetcher_falls_back_to_httpx_when_impersonation_is_unavailable(monkeypatch):
    """curl_cffi needs an image rebuild. Until then the code must still run."""
    import builtins
    real_import = builtins.__import__

    def _no_curl(name, *a, **k):
        if name.startswith("curl_cffi"):
            raise ImportError("not installed")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", _no_curl)

    class Resp:
        status_code = 200
        text = "<html><p>" + ("word " * 40) + "</p></html>"

    monkeypatch.setattr(ws.httpx, "get", lambda *a, **k: Resp())
    status, body = ws._http_get("https://example.com/a")
    assert status == 200 and "word" in body


def test_npr_storytext_wins_over_the_player_markup(monkeypatch):
    """npr.org puts the audio player in <article> and the body in #storytext.

    The density score picks the player copy (measured: 0/18 recent NPR World
    stories had a usable body on 2026-10-17); the site map must take
    precedence.
    """
    body_text = ("Hundreds of protests took place in cities across France. "
                 "Most of them were peaceful but some turned chaotic and "
                 "violent in the late evening. " * 3)
    player_text = ("Click the play button above to listen to this story. "
                   "The audio version of this story is available at the top "
                   "of the page for your convenience. " * 2)
    html = f"""<html><body>
      <article class="story"><p>{player_text}</p></article>
      <div id="storytext" class="storytext"><p>{body_text}</p></div>
    </body></html>"""

    class Resp:
        status_code = 200
        text = html

    monkeypatch.setattr(ws.httpx, "get", lambda *a, **k: Resp())
    monkeypatch.setattr(ws, "resolve_google_news_url", lambda u: u)
    out = ws.fetch_article_text("https://www.npr.org/2026/10/17/x/story")
    assert "protests took place" in out
    assert "play button" not in out

