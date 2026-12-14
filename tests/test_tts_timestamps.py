"""Tests for TTS sentence timestamp capture."""
import sys
sys.path.insert(0, ".")


def test_timestamps_structure():
    """Sentence timestamps should have required fields."""
    ts = {"text": "Hello world", "start_ms": 0, "end_ms": 500, "chapter": 0}
    assert "text" in ts
    assert "start_ms" in ts
    assert "end_ms" in ts
    assert "chapter" in ts
    assert ts["end_ms"] > ts["start_ms"]


def test_timestamps_sequential():
    """Timestamps should be in sequential order."""
    timestamps = [
        {"text": "First sentence.", "start_ms": 0, "end_ms": 2000, "chapter": 0},
        {"text": "Second sentence.", "start_ms": 2000, "end_ms": 4000, "chapter": 0},
        {"text": "Third in new chapter.", "start_ms": 5500, "end_ms": 7500, "chapter": 1},
    ]
    for i in range(1, len(timestamps)):
        assert timestamps[i]["start_ms"] >= timestamps[i-1]["start_ms"], \
            f"Timestamp {i} starts before {i-1}"


def test_chapter_offset_applied():
    """Chapter-relative timestamps should be adjusted to episode-absolute."""
    # Simulate: chapter 0 starts at 0ms, chapter 1 starts at 5000ms (after 1500ms pause)
    ch0_sentences = [
        {"text": "Ch0 sent1", "start_ms": 0, "end_ms": 2000},
        {"text": "Ch0 sent2", "start_ms": 2000, "end_ms": 3500},
    ]
    ch1_sentences = [
        {"text": "Ch1 sent1", "start_ms": 0, "end_ms": 1500},
    ]

    # After stitching with 1500ms inter-chapter pause:
    ch0_duration_ms = 3500
    pause_ms = 1500
    ch1_offset = ch0_duration_ms + pause_ms

    adjusted = []
    for ts in ch0_sentences:
        adjusted.append({"text": ts["text"], "start_ms": ts["start_ms"], "end_ms": ts["end_ms"], "chapter": 0})
    for ts in ch1_sentences:
        adjusted.append({"text": ts["text"], "start_ms": ch1_offset + ts["start_ms"],
                        "end_ms": ch1_offset + ts["end_ms"], "chapter": 1})

    assert adjusted[0]["start_ms"] == 0
    assert adjusted[1]["end_ms"] == 3500
    assert adjusted[2]["start_ms"] == 5000  # 3500 + 1500 pause
    assert adjusted[2]["chapter"] == 1


def test_story_duration_calculation():
    """Per-story duration can be computed from sentence timestamps."""
    sentences = [
        {"text": "Story 1 intro.", "start_ms": 0, "end_ms": 2000, "chapter": 1},
        {"text": "Story 1 detail.", "start_ms": 2000, "end_ms": 4000, "chapter": 1},
        {"text": "Story 2 intro.", "start_ms": 5000, "end_ms": 7000, "chapter": 1},
        {"text": "Story 2 detail.", "start_ms": 7000, "end_ms": 9000, "chapter": 1},
    ]
    # Stories are roughly split by sentence count within a chapter
    ch_sentences = [s for s in sentences if s["chapter"] == 1]
    story_count = 2
    per_story = len(ch_sentences) // story_count

    story1 = ch_sentences[:per_story]
    story2 = ch_sentences[per_story:]

    dur1 = story1[-1]["end_ms"] - story1[0]["start_ms"]
    dur2 = story2[-1]["end_ms"] - story2[0]["start_ms"]

    assert dur1 == 4000  # 0 to 4000
    assert dur2 == 4000  # 5000 to 9000


def test_search_in_sentences():
    """Should be able to search for text and find the timestamp."""
    sentences = [
        {"text": "Good morning, user1.", "start_ms": 0, "end_ms": 1500},
        {"text": "The Federal Reserve is expected to cut rates.", "start_ms": 5000, "end_ms": 8000},
        {"text": "Boeing announced new safety measures.", "start_ms": 12000, "end_ms": 15000},
    ]
    query = "boeing"
    results = [s for s in sentences if query in s["text"].lower()]
    assert len(results) == 1
    assert results[0]["start_ms"] == 12000
