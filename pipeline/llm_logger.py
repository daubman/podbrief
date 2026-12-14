"""LLM call logging for DSPy prompt optimization.

Captures every LLM call's input/output as a labeled training example.
Logging is async (background thread) to avoid slowing the pipeline.
"""
import hashlib
import json
import threading

_log_queue = []
# RLock, not Lock: a nested acquire here hangs the whole pipeline
# rather than raising, and the failure is invisible (0% CPU, no log).
_log_lock = threading.RLock()
_flush_timer = None


def log_llm_call(prompt_key, input_text, output_text, system_prompt=None,
                 episode_date=None, story_ids=None, user_id=None, metadata=None):
    input_hash = hashlib.sha256(input_text.encode()).hexdigest()
    entry = {
        "prompt_key": prompt_key,
        "input_text": input_text,
        "input_hash": input_hash,
        "output_text": output_text if isinstance(output_text, str) else json.dumps(output_text),
        "system_prompt": system_prompt,
        "episode_date": episode_date,
        "story_ids": story_ids,
        "user_id": user_id,
        "metadata_json": metadata,
    }
    # Drain INSIDE the lock, dispatch OUTSIDE it. Calling _flush_now() from
    # here deadlocked the process: _log_lock is a plain, non-reentrant Lock and
    # _flush_now acquires it again, so the 10th queued entry blocked forever
    # while still holding the lock - which then blocked every other thread that
    # logged anything. It stayed latent for as long as entries trickled in
    # slowly enough for the 5s timer to drain them first; logging one example
    # per freshness candidate writes 10+ rows in a tight loop and hit it on the
    # first run, hanging the pipeline for 66 minutes at 0% CPU.
    batch = None
    with _log_lock:
        _log_queue.append(entry)
        if len(_log_queue) >= 10:
            batch = list(_log_queue)
            _log_queue.clear()
    if batch:
        threading.Thread(target=_insert_batch, args=(batch,), daemon=True).start()
    else:
        _schedule_flush()


def _schedule_flush():
    global _flush_timer
    if _flush_timer and _flush_timer.is_alive():
        return
    _flush_timer = threading.Timer(5.0, _flush_now)
    _flush_timer.daemon = True
    _flush_timer.start()


def _flush_now():
    with _log_lock:
        if not _log_queue:
            return
        batch = list(_log_queue)
        _log_queue.clear()
    threading.Thread(target=_insert_batch, args=(batch,), daemon=True).start()


def _insert_batch(batch):
    def _write():
        from models.db import get_session, LLMExample
        session = get_session()
        try:
            for entry in batch:
                session.add(LLMExample(**entry))
            session.commit()
        finally:
            session.close()
    try:
        from models.db import run_with_lock_retry
        run_with_lock_retry(_write)
    except Exception as e:
        from pipeline.progress import log
        log(f"[LLMLogger] Failed to insert {len(batch)} examples: {e}")


def flush_pending():
    _flush_now()


# Prompt keys whose logged output is a per-story binary decision embedded in
# a batch (relevance -> exclude_indices). For these, a story-level label
# means "the story deserved that verdict or not" - so slice correctness is
# computed against the logged verdict, never copied from the passed label.
_SLICE_BINARY_VERDICT = {"relevance"}


def _slice_logged_excluded(example, story_id):
    """True/False if the logged batch verdict for this story is recoverable."""
    sids = example.story_ids or []
    try:
        idx = sids.index(story_id)
    except ValueError:
        return None
    try:
        out = example.output_text
        out = json.loads(out) if isinstance(out, str) else out
        excl = {i for i in (out or {}).get("exclude_indices", [])
                if isinstance(i, int)}
        return idx in excl
    except Exception:
        return None


def _write_slice(session, example, story_id, label, label_source, detail=None):
    """Upsert one slice row. Correctness semantics mirror LLMExample.label."""
    from models.db import LLMExampleSliceLabel
    row = session.query(LLMExampleSliceLabel).filter_by(
        example_id=example.id, story_id=story_id,
        prompt_key=example.prompt_key).first()
    if row:
        row.label = label
        row.label_source = label_source
        row.detail = detail
    else:
        session.add(LLMExampleSliceLabel(
            example_id=example.id, prompt_key=example.prompt_key,
            story_id=story_id, label=label, label_source=label_source,
            detail=detail))


def label_story_slices(story_id, prompt_key, label, label_source,
                       detail=None, limit=200):
    """Write a per-story slice label on every logged example that judged it.

    The adjudication-path counterpart to backfill_label: a verified decision
    about one story (a retag, a demote, a confirmed flag) attaches to that
    story's slice inside every batch that judged it, so review work feeds
    optimisation instead of evaporating. For binary-verdict prompts the
    passed label is the WANT (bad = should have been excluded) and the
    stored slice label is correctness against the logged verdict; for other
    keys the passed label is stored as-is (same convention as example labels).
    """
    try:
        from models.db import get_session, LLMExample
        session = get_session()
        try:
            examples = (session.query(LLMExample)
                        .filter(LLMExample.prompt_key == prompt_key)
                        .order_by(LLMExample.created_at.desc())
                        .limit(limit).all())
            updated = 0
            for ex in examples:
                sids = ex.story_ids or []
                if story_id not in sids:
                    continue
                if len(sids) == 1:
                    if ex.label is None:
                        ex.label = label
                        ex.label_source = label_source
                        updated += 1
                    continue
                if ex.prompt_key in _SLICE_BINARY_VERDICT:
                    was = _slice_logged_excluded(ex, story_id)
                    if was is None:
                        continue
                    want = (label == "bad")
                    _write_slice(session, ex, story_id,
                                 "good" if was == want else "bad",
                                 label_source,
                                 detail or ("want_exclude" if want
                                            else "want_include"))
                else:
                    _write_slice(session, ex, story_id, label, label_source,
                                 detail)
                updated += 1
            if updated:
                session.commit()
            return updated
        finally:
            session.close()
    except Exception:
        return 0


def backfill_label(story_id, label, label_source, prompt_keys=None):
    """Update labels on LLMExample rows that involved a given story."""
    try:
        from models.db import get_session, LLMExample
        session = get_session()
        try:
            query = session.query(LLMExample).filter(
                LLMExample.label.is_(None),
            )
            if prompt_keys:
                query = query.filter(LLMExample.prompt_key.in_(prompt_keys))
            examples = query.order_by(LLMExample.created_at.desc()).limit(200).all()
            updated = 0
            for ex in examples:
                sids = ex.story_ids or []
                if story_id not in sids:
                    continue
                if len(sids) > 1:
                    # A rating describes ONE story. Batch examples take a
                    # per-story SLICE label - the example stays unlabeled as
                    # a whole because the other stories' verdicts are unknown.
                    if ex.prompt_key in _SLICE_BINARY_VERDICT:
                        was = _slice_logged_excluded(ex, story_id)
                        if was is None:
                            continue
                        want = (label == "bad")
                        _write_slice(session, ex, story_id,
                                     "good" if was == want else "bad",
                                     label_source,
                                     "want_exclude" if want else "want_include")
                    else:
                        _write_slice(session, ex, story_id, label,
                                     label_source)
                    updated += 1
                    continue
                ex.label = label
                ex.label_source = label_source
                updated += 1
            if updated:
                session.commit()
            return updated
        finally:
            session.close()
    except Exception:
        return 0
