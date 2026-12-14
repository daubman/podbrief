"""A host that says "not now" should be spaced out, not hammered or abandoned.

Only a 429 used to trigger any backoff. phys.org answers 202 under the load the
scorer's own thread pool creates, so it was called every 1.5s forever and every
fetch came back short: two phys.org stories in EP390 stored 572 and 534 chars
and narrated 76 and 72 words, where an unloaded re-fetch returns 8619 and 5051.
The teaser upgrade was working; it lost the race.
"""
import sources.web_search as W


def setup_function():
    W._host_interval.clear()
    W._host_cooldown.clear()
    W._host_last.clear()


def test_a_transient_response_doubles_only_that_host():
    W.note_backoff("https://phys.org/news/x")
    assert W._host_interval["phys.org"] == W._MIN_HOST_INTERVAL * 2
    assert "bbc.co.uk" not in W._host_interval


def test_backoff_compounds_but_is_capped():
    for _ in range(12):
        W.note_backoff("https://phys.org/news/x")
    assert W._host_interval["phys.org"] == W._MAX_HOST_INTERVAL


def test_success_relaxes_the_interval_back():
    W.note_backoff("https://phys.org/a")
    W.note_backoff("https://phys.org/b")
    widened = W._host_interval["phys.org"]
    W.note_ok("https://phys.org/c")
    assert W._MIN_HOST_INTERVAL <= W._host_interval["phys.org"] < widened


def test_success_never_goes_below_the_floor():
    for _ in range(6):
        W.note_ok("https://bbc.co.uk/x")
    assert W._host_interval.get("bbc.co.uk", W._MIN_HOST_INTERVAL) >= W._MIN_HOST_INTERVAL


def test_a_429_still_stops_calls_entirely():
    """Backoff is for "not now"; a 429 is a harder signal and keeps its cooldown."""
    W.note_rate_limited("https://phys.org/x")
    import pytest
    with pytest.raises(W.HostCoolingDown):
        W._pace("https://phys.org/y")


def test_malformed_urls_are_ignored():
    W.note_backoff("not a url")
    W.note_ok("")
    assert not W._host_interval
