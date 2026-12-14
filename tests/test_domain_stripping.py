"""Test domain name stripping from titles and script text."""
import sys
sys.path.insert(0, ".")
import re
from pipeline.scriptwriter import _strip_tts_artifacts


def _strip_rss_suffix(title):
    """Reproduce the RSS suffix stripping logic from rss.py."""
    return re.sub(r'\s+[-–|]\s+[A-Za-z0-9][A-Za-z0-9.-]*\.(com|org|net|io|co|us|edu|gov)\s*$', '', title)


def test_strip_google_news_suffix():
    assert _strip_rss_suffix("OpenAI fires back at Apple - Fortune") == "OpenAI fires back at Apple - Fortune"
    assert _strip_rss_suffix("Story title - energytech.com") == "Story title"
    assert _strip_rss_suffix("Story title - about.gitlab.com") == "Story title"


def test_strip_preserves_normal_titles():
    assert _strip_rss_suffix("Trump vs. Biden debate") == "Trump vs. Biden debate"
    assert _strip_rss_suffix("U.S. economy grows 3%") == "U.S. economy grows 3%"


def test_strip_domain_in_script():
    text = "According to energytech.com, the project is proceeding."
    result = _strip_tts_artifacts(text)
    assert "energytech.com" not in result
    assert "Energytech" in result


def test_strip_preserves_x_dot_com():
    text = "The announcement was made on X.com by the CEO."
    result = _strip_tts_artifacts(text)
    assert "X.com" in result


def test_strip_about_gitlab():
    text = "GitLab announced the feature on about.gitlab.com this week."
    result = _strip_tts_artifacts(text)
    assert "about.gitlab.com" not in result
    assert "Gitlab" in result


def test_strip_urls():
    text = "Read more at https://example.com/article/123 for details."
    result = _strip_tts_artifacts(text)
    assert "https://" not in result
