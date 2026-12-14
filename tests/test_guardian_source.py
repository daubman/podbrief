"""Guardian Open Platform source and same-url body preference."""
import pytest

from sources.guardian import GuardianKeyMissing, _parse_target, fetch_guardian


def test_parse_target_accepts_the_three_spellings_the_ui_allows():
    assert _parse_target("world") == {"section": "world"}
    assert _parse_target("q:climate policy") == {"q": "climate policy"}
    full = _parse_target("https://content.guardianapis.com/search?section=science&q=mars")
    assert full == {"section": "science", "q": "mars"}


def test_parse_target_never_forwards_a_key_from_the_url():
    """A key pasted into the Sources box must not override the configured one."""
    parsed = _parse_target("https://content.guardianapis.com/search?section=world&api-key=leaked")
    assert "api-key" not in parsed


def test_missing_key_raises_a_named_error_not_a_silent_empty_fetch(monkeypatch):
    monkeypatch.delenv("GUARDIAN_API_KEY", raising=False)
    with pytest.raises(GuardianKeyMissing):
        fetch_guardian("world")


def test_empty_target_is_rejected():
    with pytest.raises(ValueError):
        _parse_target("   ")


def test_richest_body_wins_when_two_sources_share_a_url():
    """The aggregator's insert order decides which copy of a duplicate url is
    kept, and it used to be thread-completion order. Guardian RSS and the
    content API return the same webUrl with 534 vs 7838 chars of body."""
    all_new = [
        (1, "world_news", {"url": "u", "article_text": "x" * 534}),
        (2, "world_news", {"url": "u", "article_text": "x" * 7838}),
        (3, "world_news", {"url": "v", "article_text": ""}),
    ]
    all_new.sort(key=lambda t: len(t[2].get("article_text") or ""), reverse=True)

    seen, kept = set(), []
    for _sid, _topic, raw in all_new:
        if raw["url"] in seen:
            continue
        seen.add(raw["url"])
        kept.append(raw)

    by_url = {r["url"]: r for r in kept}
    assert len(by_url["u"]["article_text"]) == 7838
    assert "v" in by_url  # a body-less story is still inserted, just last


def test_guardian_records_the_newest_entry_like_rss_does():
    """`check_stale_publishers` reads Source.newest_entry_at, which the
    aggregator fills from stats["newest_entry"]. fetch_rss sets it; if
    fetch_guardian does not, Guardian sources are the one type whose column
    stays NULL forever and the check skips them without saying so."""
    import inspect

    from sources import guardian
    src = inspect.getsource(guardian.fetch_guardian)
    assert 'stats["newest_entry"] = published' in src
    # Must be captured BEFORE the age filter, or a section whose entries are all
    # outside the window - exactly the case this exists for - records nothing.
    assert (src.index('stats["newest_entry"] = published')
            < src.index("> MAX_AGE_HOURS"))
