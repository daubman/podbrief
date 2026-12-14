"""A subscriber session is a bearer credential for a real person's account.

Keyed on DOMAIN and consumed by the shared fetch path, so a story is still
fetched ONCE for everybody rather than once per listener.
"""
from sources import site_auth as A


def test_matches_a_host_and_its_subdomains():
    assert A._matches("nytimes.com", "nytimes.com")
    assert A._matches("nytimes.com", "www.nytimes.com")
    assert A._matches("nytimes.com", "cooking.nytimes.com")


def test_never_matches_a_suffix_coincidence():
    """The whole point of scoping is that the cookie cannot leak sideways."""
    assert not A._matches("nytimes.com", "notnytimes.com")
    assert not A._matches("nytimes.com", "nytimes.com.evil.example")
    assert not A._matches("nytimes.com", "example.com")
    assert not A._matches("", "nytimes.com")
    assert not A._matches("nytimes.com", "")


def test_host_of_handles_junk():
    assert A.host_of("https://WWW.NYTimes.com/x") == "www.nytimes.com"
    assert A.host_of("not a url") == ""
    assert A.host_of("") == ""


def test_no_credential_returns_none_not_an_error(monkeypatch):
    """Every refusal degrades to an anonymous fetch."""
    class S:
        def query(self, *a, **k):
            return self

        def filter(self, *a, **k):
            return self

        def all(self):
            return []

        def commit(self):
            pass

        def close(self):
            pass
    import models.db as D
    monkeypatch.setattr(D, "get_session", lambda: S())
    assert A.cookie_for("https://www.nytimes.com/x") is None


def test_paywall_stub_detection_catches_a_200_login_wall():
    from sources.web_search import _is_paywall_stub
    assert _is_paywall_stub("<html>Subscribe to continue reading</html>")
    assert _is_paywall_stub("")
    assert not _is_paywall_stub("The Federal Reserve said on Tuesday " * 60)


def test_failure_threshold_is_bounded():
    """An expired cookie must stop being replayed at the publisher."""
    assert 1 < A.MAX_CONSECUTIVE_FAILURES <= 10


def test_logged_in_headers_look_like_a_navigation():
    h = A.LOGGED_IN_HEADERS
    assert h["Sec-Fetch-Mode"] == "navigate"
    assert "text/html" in h["Accept"]
    assert "Cookie" not in h, "the cookie is attached per request, never a constant"
