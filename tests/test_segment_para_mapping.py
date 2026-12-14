"""The paragraph -> story map the UI relies on must survive assembly.

`story_para_counts` tells the transcript view and the seek logic exactly which
paragraphs belong to which story. It is only correct if `assemble_chapter`
preserves one paragraph per segment - adding a connective must not split or
merge a paragraph. When this broke, the UI fell back to matching sentence
vocabulary against story titles, which kept a story highlighted while the next
one played and made the play button seek to a story two rows above.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.segments import assemble_chapter


def _paragraphs(text):
    return [p for p in text.split("\n\n") if p.strip()]


def test_one_paragraph_per_segment():
    segments = [f"Story number {i} happened today and here is what it means." for i in range(7)]
    chapter = assemble_chapter(segments)
    assert len(_paragraphs(chapter)) == len(segments)


def test_paragraph_order_follows_story_order():
    segments = [
        "Alpha Corporation announced a merger this morning.",
        "Beta Industries reported quarterly earnings.",
        "Gamma Limited opened a new factory.",
    ]
    paras = _paragraphs(assemble_chapter(segments))
    assert "Alpha" in paras[0]
    assert "Beta" in paras[1]
    assert "Gamma" in paras[2]


def test_single_segment_chapter():
    paras = _paragraphs(assemble_chapter(["Only one story ran in this chapter today."]))
    assert len(paras) == 1


def test_tts_paragraph_split_sees_the_same_count():
    """TTS splits on any newline and keeps paragraphs over 30 characters.

    Segment paragraphs must clear that bar, or the sentence `para` indices stop
    lining up with the counts and every story in the chapter shifts.
    """
    segments = [f"Story number {i} happened today and here is what it means." for i in range(5)]
    chapter = assemble_chapter(segments)
    tts_paras = [p for p in chapter.split("\n") if p.strip() and len(p.strip()) > 30]
    assert len(tts_paras) == len(segments)


def test_thin_segments_lose_their_slot_to_fuller_stories():
    """A one-sentence entry should not take a slot a real story could use."""
    from pipeline.segments import select_for_budget

    class St:
        def __init__(self, name): self.id = name; self.title = name

    thin = "Something happened somewhere, according to a wire service."
    full = " ".join(["A substantial development occurred today with real detail"] * 8)
    stories = [St("thin1"), St("full1"), St("full2")]
    texts = {"thin1": thin, "full1": full, "full2": full}
    _, chosen, _, _ = select_for_budget(
        stories, word_max=200, max_stories=2,
        fetch=lambda s: (texts[s.id], False))
    assert [c.id for c in chosen] == ["full1", "full2"]


def test_thin_segment_still_used_when_nothing_else_fits():
    """Better a short chapter than an empty one."""
    from pipeline.segments import select_for_budget

    class St:
        def __init__(self, name): self.id = name; self.title = name

    thin = "Something happened somewhere, according to a wire service."
    stories = [St("thin1")]
    _, chosen, _, _ = select_for_budget(
        stories, word_max=200, max_stories=3,
        fetch=lambda s: (thin, False))
    assert [c.id for c in chosen] == ["thin1"]


def test_fetch_budget_bounds_generation_when_everything_is_thin():
    """A topic of paywalled sources must not write a segment for every story."""
    from pipeline.segments import select_for_budget

    class St:
        def __init__(self, n): self.id = n; self.title = str(n)

    calls = []

    def fetch(s):
        calls.append(s.id)
        return "One short sentence about something, according to a wire.", False

    stories = [St(i) for i in range(40)]
    select_for_budget(stories, word_max=500, max_stories=5, fetch=fetch)
    assert len(calls) <= 8, f"generated {len(calls)} segments"


def test_tts_preprocessing_can_push_a_header_past_the_paragraph_filter():
    """Why the paragraph offset must come from the stamped indices, not a rebuild.

    TTS preprocesses the whole chapter and only then splits and applies its
    ">30 characters" paragraph filter, so the filter sees the EXPANDED text.
    A spoken header can therefore survive in TTS's paragraph list while a naive
    rebuild from the raw script drops it - which shifted every story in the
    chapter by one.
    """
    from pipeline.tts import _preprocess_for_tts

    header = "Now, in GLP-1 & Weight Loss."
    assert len(header) <= 30                      # dropped by a naive rebuild
    assert len(_preprocess_for_tts(header).strip()) > 30   # kept by TTS


def test_counts_are_verified_against_the_assembled_chapter():
    """Counts are computed from segment texts BEFORE the chapter is cleaned.

    Cleaning can empty a segment, leaving the counts describing text that no
    longer exists. EP356's longevity_health chapter shipped four counts against
    three real paragraphs, and the consumer saw a negative offset. The map must
    be verified against the assembled text, not just against the story count.
    """
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "scriptwriter.py").read_text()
    block = src[src.index("story_para_counts = None"):]
    block = block[:block.index("chapters.append(")]
    assert "sum(seg_para_counts) == actual" in block, "counts must be checked against the real text"
    assert "paragraph map discarded" in block, "a discarded map must be logged, not silent"


def test_segment_generation_stays_sequential():
    """Measured, not assumed: 4 segments took 142s sequentially and 151s with
    two workers against the real server. Gemma is CPU-bound and llama.cpp's two
    slots share the same cores, so concurrency buys nothing and costs a little.
    """
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "segments.py").read_text()
    assert "ThreadPoolExecutor" not in src, "segment generation must not be parallelised"
    assert "0.94x" in src, "keep the measurement that decided this"
