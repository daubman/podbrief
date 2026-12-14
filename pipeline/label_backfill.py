"""Rebuild slice/example labels from adjudication signals.

User feedback stopped producing labels after 2026-08-26: backfill_label
could only attach to single-story examples and every production call is
batched. With per-story slice labels (llm_example_slice_labels) the same
signals attach to the story's slice inside every batch that judged it.

Sources of truth replayed here:
- story_feedback ratings: -1 means the story was not worth serving, +1 means
  it was. Maps to "want exclude"/"want include" on binary prompts and to the
  class convention on scorer.
- story_feedback flags: label the mapped prompt's slice 'bad' ONLY when the
  story carries corroborating corrective state (demoted or merged) - a flag
  the review rejected describes a story production served correctly, and
  writing 'bad' there mislabels the slice.
- demoted stories (llm_score <= 0.05): verified "should not have ranked"
  even without a feedback row, so they carry admin_verdict weight.
"""

from pipeline.progress import log

FLAG_TO_PROMPT = {
    "dupe": "dedup",
    "wrong_topic": "scorer",
    "ad": "relevance",
    "irrelevant": "relevance",
    "not_local": "relevance",
    "celebrity": "relevance",
    "not_news": "relevance",
    "stale": "freshness",
    "garbled": "chapter",
}


def backfill_slice_labels(dry_run=False):
    """Replay all feedback + corrective state onto logged examples.

    Returns {source: slices_written}. Safe to re-run: slice rows upsert.
    """
    from models.db import get_session, StoryFeedback, Story
    from pipeline.llm_logger import label_story_slices

    counts = {}
    session = get_session()
    try:
        demoted = {s.id for s in session.query(Story).filter(
            Story.llm_score <= 0.05).all()}
        duped = {s.id for s in session.query(Story).filter(
            Story.duplicate_of.isnot(None)).all()}

        work = []
        for fb in session.query(StoryFeedback).all():
            if fb.rating is not None:
                want = "bad" if fb.rating < 0 else "good"
                work.append((fb.story_id, "relevance", want, "user_rating"))
                work.append((fb.story_id, "scorer", want, "user_rating"))
            for cat in (fb.flag_category or "").split(","):
                cat = cat.strip()
                key = FLAG_TO_PROMPT.get(cat)
                if not key:
                    continue
                if fb.story_id in demoted or fb.story_id in duped:
                    work.append((fb.story_id, key, "bad", f"flag_{cat}"))
        for sid in demoted:
            work.append((sid, "relevance", "bad", "admin_verdict"))
            work.append((sid, "scorer", "bad", "admin_verdict"))

        for sid, key, label, src in work:
            n = 0 if dry_run else label_story_slices(
                sid, key, label, src)
            counts[src] = counts.get(src, 0) + n
    finally:
        session.close()
    log(f"[Labels] backfill wrote {sum(counts.values())} slice labels: {counts}")
    return counts
