"""Implicit signal must leave a per-story record, not just move a score.

Before StoryEvent existed, a skip called _implicit_upsert and vanished: the
source/entity/concept scores drifted and nothing recorded WHICH story caused
it. That made the most abundant negative signal we have both unauditable (you
could see "Al Jazeera" trending negative but not why) and unusable as training
data - it could never become a label.

It is deliberately a SEPARATE table from StoryFeedback. That table holds
deliberate acts (ratings, flags) and is what backfill_label reads; mixing
implicit events into it would quietly change what "a label" means, which is
precisely how the relevance pool became circular.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")

ROOT = Path(__file__).resolve().parent.parent
EPISODES = (ROOT / "routes" / "episodes.py").read_text()


def test_the_model_exists_and_is_separate_from_feedback():
    from models.db import StoryEvent, StoryFeedback
    assert StoryEvent.__tablename__ == "story_events"
    assert StoryFeedback.__tablename__ == "story_feedback"
    cols = {c.name for c in StoryEvent.__table__.columns}
    for needed in ("user_id", "story_id", "episode_id", "kind", "reason",
                   "weight", "created_at"):
        assert needed in cols, needed


def test_a_skip_records_which_story_and_how():
    body = EPISODES[EPISODES.index("def record_story_skipped"):]
    assert "StoryEvent(" in body, "a skip still leaves no per-story record"
    assert 'kind="skipped"' in body
    assert "reason=reason" in body, "the skip kind must be retained"
    assert "weight=weight" in body, "a held 'jumped' is half evidence; keep that"


def test_a_listen_records_the_story_too():
    body = EPISODES[EPISODES.index("def record_story_listened"):]
    body = body[:body.index("def record_story_skipped")]
    assert "StoryEvent(" in body
    assert 'kind="listened"' in body


def test_recording_never_breaks_the_endpoint():
    """Losing the audit record must not cost the user their signal."""
    for fn in ("record_story_listened", "record_story_skipped"):
        body = EPISODES[EPISODES.index(f"def {fn}"):]
        # Bound the slice at the NEXT endpoint, not the first `return jsonify`
        # (which is the 404 guard and sits above the StoryEvent write).
        nxt = body.find("\n@episodes_bp.route", 1)
        body = body[:nxt if nxt != -1 else len(body)]
        seg = body[body.index("StoryEvent("):]
        assert re.search(r"except Exception:\s*\n\s*pass", seg), \
            f"{fn}: the StoryEvent write is not fault-isolated"


def test_the_three_skip_kinds_are_still_weighted_apart():
    body = EPISODES[EPISODES.index("def record_story_skipped"):]
    assert 'weight = 0.5 if reason == "jumped" else 1.0' in body, \
        "a jumped-over story is weaker evidence and must stay so"
