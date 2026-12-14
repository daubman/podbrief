"""Two per-host fetch rules measured on the production server (2026-09-22).

phys.org answers the Chrome impersonation with a 403 bot challenge; the SAME
url fetched as an identified bot returns the full article. npr.org article
pages extract as page furniture; text.npr.org/<id> returns clean text.
"""
import sys
import types

sys.path.insert(0, ".")

from sources import web_search as ws  # noqa: E402


def test_npr_nx_id_rewrites_to_text_host():
    assert ws._rewrite_host_url(
        "https://www.npr.org/2026/09/20/nx-s1-5975517/some-slug"
    ) == "https://text.npr.org/nx-s1-5975517"


def test_npr_g_id_rewrites_to_text_host():
    assert ws._rewrite_host_url(
        "https://www.npr.org/2026/09/21/g-s1-144231/some-slug"
    ) == "https://text.npr.org/g-s1-144231"


def test_npr_url_without_id_is_unchanged():
    url = "https://www.npr.org/sections/news/"
    assert ws._rewrite_host_url(url) == url


def test_text_npr_is_not_rewritten():
    url = "https://text.npr.org/nx-s1-5975517"
    assert ws._rewrite_host_url(url) == url


def test_other_hosts_are_unchanged():
    url = "https://example.com/2026/09/20/nx-s1-5975517/slug"
    assert ws._rewrite_host_url(url) == url


class _Resp:
    status_code = 200
    text = "ok"


def _no_auth(monkeypatch):
    fake = types.ModuleType("sources.site_auth")
    fake.cookie_for = lambda url: None
    fake.LOGGED_IN_HEADERS = {}
    fake.record_result = lambda url, ok: None
    monkeypatch.setitem(sys.modules, "sources.site_auth", fake)


def test_phys_org_fetches_as_identified_bot(monkeypatch):
    captured = {}

    def fake_get(url, **kw):
        captured["url"] = url
        captured["headers"] = kw.get("headers", {})
        return _Resp()

    monkeypatch.setattr(ws.httpx, "get", fake_get)
    _no_auth(monkeypatch)
    # If the impersonation path ran, this would record a call.
    impersonated = []
    fake_curl = types.ModuleType("curl_cffi")
    fake_curl.requests = types.SimpleNamespace(
        get=lambda *a, **k: impersonated.append(a) or _Resp())
    monkeypatch.setitem(sys.modules, "curl_cffi", fake_curl)

    status, body = ws._http_get("https://phys.org/news/2026-09-example.html")
    assert status == 200 and body == "ok"
    assert captured["headers"]["User-Agent"] == ws.IDENTIFIED_BOT_UA
    assert impersonated == [], "phys.org must not take the impersonation path"


def test_unlisted_host_still_impersonates(monkeypatch):
    _no_auth(monkeypatch)
    impersonated = []
    fake_curl = types.ModuleType("curl_cffi")
    fake_curl.requests = types.SimpleNamespace(
        get=lambda url, **k: impersonated.append(url) or _Resp())
    monkeypatch.setitem(sys.modules, "curl_cffi", fake_curl)

    status, _ = ws._http_get("https://example.com/a-story")
    assert status == 200
    assert impersonated == ["https://example.com/a-story"]
