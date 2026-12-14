"""Local news used a keyword search that returned only archives.

The notification dedup that ships alongside this is verified against the real
database rather than here: mocking SQLAlchemy's query/filter chain tests the
mock, not the behaviour.
"""
from urllib.parse import unquote

from pipeline.aggregator import (_build_google_news_local_search_url,
                                 _build_google_news_local_url)


def test_local_news_uses_the_geo_section_not_a_keyword_search():
    """`"<town>" news` returned 100 entries with a MEDIAN age of 15,319
    hours - about 1.7 years - so every one failed the 72h window and
    local_news shipped nothing for ten consecutive runs. geo/<town> returns
    70 entries, all within 72h."""
    url = _build_google_news_local_url("Andover", "Massachusetts")
    assert "/headlines/section/geo/" in url
    assert "search?q=" not in url
    assert "Andover, Massachusetts" in unquote(url)


def test_the_place_is_url_encoded():
    url = _build_google_news_local_url("San Luis Obispo", "California")
    assert " " not in url.split("?")[0]


def test_no_city_falls_back_to_a_generic_query():
    assert "local+news" in _build_google_news_local_url("", "")


def test_the_keyword_search_is_still_available_as_a_fallback():
    """Kept for places the geo section does not recognise."""
    url = _build_google_news_local_search_url("Andover")
    assert "search?q=" in url and "obituary" in unquote(url)
