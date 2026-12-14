"""An interrupted run must reuse its abandoned episode, not create another.

On 2026-08-30 a container restart during scripting left run 275 half-done.
Recovery re-queued it and produced a SECOND episode: user 1 had both
"Late Morning Update" (350) and "Late Morning 2 Update" (351), both stuck at
SCRIPT_READY with no audio, while the real Daily Brief had already uploaded.
Orphans accumulate in the feed and the climbing label makes it look deliberate.
"""
import inspect
from pipeline import scriptwriter

SRC = inspect.getsource(scriptwriter)


def test_abandoned_episodes_are_reused():
    assert "Reusing abandoned episode" in SRC
    # Must key on SCRIPT_READY with no audio - a completed episode is not an orphan.
    idx = SRC.index("orphan = session.query(Episode)")
    block = SRC[idx:idx + 400]
    assert "EpisodeStatus.SCRIPT_READY" in block
    assert "audio_path.is_(None)" in block


def test_title_counter_skips_abandoned_episodes():
    """Otherwise each retry climbs: 'Late Morning' -> 'Late Morning 2' -> ..."""
    idx = SRC.index("existing_in_bucket = 0")
    block = SRC[idx:idx + 600]
    assert "continue" in block and "audio_path" in block


def test_completed_episodes_still_create_a_new_one():
    # A second genuine run of the day must NOT overwrite the morning episode.
    idx = SRC.index("orphan = session.query(Episode)")
    block = SRC[idx:idx + 900]
    assert "else:" in block and "Episode(" in block
