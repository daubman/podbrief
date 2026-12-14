"""Short chapters keep their own topic instead of being merged.

The "Quick Hits" chapter absorbed everything under 120 words. Over 14 such
chapters it held 25 stories, and the topics it swallowed were exactly the niche
ones the listener had chosen. The merged chapter's topic was the literal string
"quick_hits", which appears in no TOPIC_LABELS, no TopicWeight and no category
ordering - so those stories lost their spoken header, their place in the running
order, and their topic chip. It also dropped every story_id, leaving 190-280
spoken words per episode that could not be rated, played or shared.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import TOPIC_LABELS


def test_scriptwriter_no_longer_builds_a_quick_hits_chapter():
    src = (ROOT / "pipeline" / "scriptwriter.py").read_text()
    assert '"topic": "quick_hits"' not in src
    assert "SHORT_CHAPTER_THRESHOLD" not in src


def test_quick_hits_was_never_a_real_topic():
    """Which is why chapters carrying it fell out of every topic-keyed system."""
    assert "quick_hits" not in TOPIC_LABELS


def test_every_emitted_chapter_topic_is_real_or_structural():
    """Chapter topics must be a subscribable topic or intro/signoff."""
    src = (ROOT / "pipeline" / "scriptwriter.py").read_text()
    import re
    emitted = set(re.findall(r'"topic":\s*"([a-z_]+)"', src))
    allowed = set(TOPIC_LABELS) | {"intro", "signoff"}
    assert emitted <= allowed, f"unexpected chapter topics: {emitted - allowed}"
