"""The headless-Chromium path exists for one reason: nytimes.com serves a
DataDome challenge to curl_cffi's Chrome impersonation and never evaluates the
subscriber cookie (measured 2026-09-30). Headed Chromium passes it. Everything
here guards the properties that make running a real browser inside the fetch
path safe: credential scoping, bounded concurrency, fail-open on absence.
"""
import threading

from sources import browser_fetch as B


def test_cookie_objects_scope_to_the_credential_domain():
    """The cookie belongs to nytimes.com, not to wherever the URL wandered."""
    cookies = B._cookie_objects("NYT-S=abc123; nyt-a=xyz", "nytimes.com")
    assert {c["name"] for c in cookies} == {"NYT-S", "nyt-a"}
    for c in cookies:
        assert c["domain"] == ".nytimes.com"
        assert c["path"] == "/"
        assert c["secure"] is True


def test_antibot_cookies_are_stripped():
    """Measured 2026-09-30: replaying a stale `datadome` token flags the
    browser session instead of authenticating it. The gate mints a fresh one
    once the browser passes; the stored copy must not be replayed."""
    cookies = B._cookie_objects("NYT-S=abc; datadome=STALE; nyt-a=x", "nytimes.com")
    assert {c["name"] for c in cookies} == {"NYT-S", "nyt-a"}


def test_cookie_objects_survive_junk():
    assert B._cookie_objects("", "nytimes.com") == []
    assert B._cookie_objects("noequals; k=v", "nytimes.com") == [
        {"name": "k", "value": "v", "domain": ".nytimes.com",
         "path": "/", "secure": True, "sameSite": "Lax"}]


def test_no_credential_no_browser():
    """Without a credential there is nothing worth a browser launch for."""
    assert B.get("https://nytimes.com/x", "", "nytimes.com") == (0, "")
    assert B.get("https://nytimes.com/x", "a=b", "") == (0, "")


def test_challenge_page_is_tiny_and_self_labelling():
    assert B._is_challenge('<html><script src="captcha-delivery.js">')
    big = "x" * 30000 + "datadome"
    assert not B._is_challenge(big), "a real page can mention datadome"
    assert B._is_challenge("")


def test_missing_playwright_fails_open(monkeypatch):
    """A box without the package must degrade to the pre-browser behaviour."""
    import builtins
    real_import = builtins.__import__

    def fake(name, *a, **k):
        if name.startswith("playwright"):
            raise ImportError("no playwright")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    st, html = B.get("https://nytimes.com/x", "a=b", "nytimes.com")
    assert st == 0 and html == ""


def test_browser_runs_one_at_a_time():
    """The scorer's thread pool must never launch a stack of Chromiums."""
    assert isinstance(B._lock, type(threading.Semaphore()))


def test_http_get_tries_browser_before_charging_the_credential(monkeypatch):
    """Order matters: the cheap path first, the browser only on failure, and
    record_result sees the OUTCOME of both, not the first failure alone."""
    import sources.web_search as W

    calls = []

    monkeypatch.setattr("sources.site_auth.cookie_for",
                        lambda url: "NYT-S=abc")
    monkeypatch.setattr("sources.site_auth.domain_for",
                        lambda url: "nytimes.com")

    class Resp:
        status_code = 403
        text = "<html>captcha-delivery</html>"

    monkeypatch.setattr("sources.web_search.httpx.get", lambda *a, **k: Resp())

    import sys
    import types
    fake_creq = types.SimpleNamespace(
        get=lambda *a, **k: types.SimpleNamespace(status_code=403,
                                                  text="<html>dd</html>"))
    monkeypatch.setitem(sys.modules, "curl_cffi",
                        types.SimpleNamespace(requests=fake_creq))

    monkeypatch.setattr(
        B, "get",
        lambda url, cookie, domain: calls.append((url, domain)) or
        (200, "<html>" + "real article " * 200 + "</html>"))
    monkeypatch.setattr("sources.site_auth.record_result",
                        lambda url, ok: calls.append(("record", ok)))

    status, body = W._http_get("https://www.nytimes.com/2026/09/30/x")
    assert status == 200
    assert "real article" in body
    assert ("record", True) in calls


def test_browser_failure_still_records_the_failure(monkeypatch):
    import sources.web_search as W
    recorded = []
    monkeypatch.setattr("sources.site_auth.cookie_for", lambda url: "a=b")
    monkeypatch.setattr("sources.site_auth.domain_for",
                        lambda url: "nytimes.com")
    import sys
    import types
    monkeypatch.setitem(sys.modules, "curl_cffi",
                        types.SimpleNamespace(
                            requests=types.SimpleNamespace(
                                get=lambda *a, **k: types.SimpleNamespace(
                                    status_code=403, text="x"))))
    monkeypatch.setattr(B, "get", lambda *a: (403, "<html>dd</html>"))
    monkeypatch.setattr("sources.site_auth.record_result",
                        lambda url, ok: recorded.append(ok))
    status, body = W._http_get("https://www.nytimes.com/x")
    assert status == 403
    assert recorded == [False]
