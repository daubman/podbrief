from datetime import datetime, timezone
from flask import Blueprint, jsonify, request
from models.db import get_session, LLMExample, PromptConfig, OptimizationRun
from routes.helpers import require_admin

prompts_bp = Blueprint('prompts', __name__)


@prompts_bp.route("/api/prompts", methods=["GET"])
@require_admin
def list_prompts():
    session = get_session()
    try:
        configs = session.query(PromptConfig).all()
        result = []
        for pc in configs:
            total = session.query(LLMExample).filter(LLMExample.prompt_key == pc.prompt_key).count()
            good = session.query(LLMExample).filter(LLMExample.prompt_key == pc.prompt_key, LLMExample.label == "good").count()
            bad = session.query(LLMExample).filter(LLMExample.prompt_key == pc.prompt_key, LLMExample.label == "bad").count()
            result.append({
                "id": pc.id,
                "prompt_key": pc.prompt_key,
                "display_name": pc.display_name,
                "description": pc.description,
                "enabled": pc.enabled,
                "ab_test_pct": pc.ab_test_pct or 0,
                "optimized_at": pc.optimized_at.isoformat() if pc.optimized_at else None,
                "accuracy_baseline": pc.accuracy_baseline,
                "accuracy_optimized": pc.accuracy_optimized,
                "examples_total": total,
                "examples_good": good,
                "examples_bad": bad,
                "examples_unlabeled": total - good - bad,
            })
        return jsonify(result)
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/examples", methods=["GET"])
@require_admin
def get_examples(prompt_key):
    session = get_session()
    try:
        label_filter = request.args.get("label")
        limit = request.args.get("limit", 50, type=int)
        offset = request.args.get("offset", 0, type=int)
        q = session.query(LLMExample).filter(LLMExample.prompt_key == prompt_key)
        if label_filter:
            if label_filter == "unlabeled":
                q = q.filter(LLMExample.label.is_(None))
            else:
                q = q.filter(LLMExample.label == label_filter)
        total = q.count()
        examples = q.order_by(LLMExample.created_at.desc()).offset(offset).limit(limit).all()
        return jsonify({
            "total": total,
            "examples": [{
                "id": ex.id,
                "prompt_key": ex.prompt_key,
                "input_preview": ex.input_text[:200],
                "output_preview": ex.output_text[:200],
                "input_len": len(ex.input_text or ""),
                "output_len": len(ex.output_text or ""),
                "label": ex.label,
                "label_source": ex.label_source,
                "episode_date": ex.episode_date,
                "story_ids": ex.story_ids,
                "user_id": ex.user_id,
                "metadata": ex.metadata_json,
                "created_at": ex.created_at.isoformat() if ex.created_at else None,
            } for ex in examples],
        })
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/examples/<int:example_id>", methods=["GET"])
@require_admin
def get_example_detail(prompt_key, example_id):
    session = get_session()
    try:
        ex = session.get(LLMExample, example_id)
        if not ex or ex.prompt_key != prompt_key:
            return jsonify({"error": "Not found"}), 404
        return jsonify({
            "id": ex.id,
            "prompt_key": ex.prompt_key,
            "input_text": ex.input_text,
            "output_text": ex.output_text,
            "system_prompt": ex.system_prompt,
            "label": ex.label,
            "label_source": ex.label_source,
            "episode_date": ex.episode_date,
            "story_ids": ex.story_ids,
            "user_id": ex.user_id,
            "metadata": ex.metadata_json,
            "created_at": ex.created_at.isoformat() if ex.created_at else None,
        })
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/examples/<int:example_id>/label", methods=["POST"])
@require_admin
def label_example(prompt_key, example_id):
    session = get_session()
    try:
        data = request.json
        label = data.get("label")
        if label not in ("good", "bad", None):
            return jsonify({"error": "label must be 'good', 'bad', or null"}), 400
        ex = session.get(LLMExample, example_id)
        if not ex or ex.prompt_key != prompt_key:
            return jsonify({"error": "Not found"}), 404
        ex.label = label
        ex.label_source = "admin_manual"
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/config", methods=["PUT"])
@require_admin
def update_prompt_config(prompt_key):
    session = get_session()
    try:
        data = request.json
        pc = session.query(PromptConfig).filter_by(prompt_key=prompt_key).first()
        if not pc:
            return jsonify({"error": "Not found"}), 404
        if "enabled" in data:
            pc.enabled = bool(data["enabled"])
        if "ab_test_pct" in data:
            pc.ab_test_pct = max(0, min(100, int(data["ab_test_pct"])))
        pc.updated_at = datetime.now(timezone.utc)
        session.commit()
        from pipeline.prompt_manager import invalidate_cache
        invalidate_cache(prompt_key)
        return jsonify({"ok": True})
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/revert", methods=["POST"])
@require_admin
def revert_prompt(prompt_key):
    session = get_session()
    try:
        pc = session.query(PromptConfig).filter_by(prompt_key=prompt_key).first()
        if not pc:
            return jsonify({"error": "Not found"}), 404
        pc.enabled = False
        pc.optimized_prompt = None
        pc.optimized_system = None
        pc.optimized_few_shots = None
        pc.optimized_at = None
        pc.accuracy_optimized = None
        pc.updated_at = datetime.now(timezone.utc)
        session.commit()
        from pipeline.prompt_manager import invalidate_cache
        invalidate_cache(prompt_key)
        return jsonify({"ok": True})
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/rollback", methods=["POST"])
@require_admin
def rollback_prompt(prompt_key):
    """Rollback to the previous optimized prompt version."""
    session = get_session()
    try:
        pc = session.query(PromptConfig).filter_by(prompt_key=prompt_key).first()
        if not pc:
            return jsonify({"error": "Not found"}), 404
        if not pc.previous_prompt:
            return jsonify({"error": "No previous version to rollback to. Use Revert for baseline."}), 400
        pc.optimized_prompt, pc.previous_prompt = pc.previous_prompt, pc.optimized_prompt
        pc.optimized_few_shots, pc.previous_few_shots = pc.previous_few_shots, pc.optimized_few_shots
        pc.accuracy_optimized, pc.previous_accuracy = pc.previous_accuracy, pc.accuracy_optimized
        pc.auto_enabled = False
        pc.updated_at = datetime.now(timezone.utc)
        session.commit()
        from pipeline.prompt_manager import invalidate_cache
        invalidate_cache(prompt_key)
        return jsonify({"ok": True, "message": f"Rolled back to previous version (accuracy {pc.accuracy_optimized:.0%})" if pc.accuracy_optimized else "Rolled back"})
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/runs", methods=["GET"])
@require_admin
def get_runs(prompt_key):
    session = get_session()
    try:
        runs = session.query(OptimizationRun).filter(
            OptimizationRun.prompt_key == prompt_key
        ).order_by(OptimizationRun.created_at.desc()).limit(10).all()
        return jsonify([{
            "id": r.id,
            "status": r.status,
            "optimizer": r.optimizer,
            "num_examples": r.num_examples,
            "metric_before": r.metric_before,
            "metric_after": r.metric_after,
            "duration_seconds": r.duration_seconds,
            "error_message": r.error_message,
            "optimized_prompt": r.optimized_prompt,
            "optimized_few_shots": r.optimized_few_shots,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        } for r in runs])
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/estimate", methods=["GET"])
@require_admin
def estimate_optimization(prompt_key):
    """Estimate cost before running optimization."""
    session = get_session()
    try:
        total = session.query(LLMExample).filter(
            LLMExample.prompt_key == prompt_key, LLMExample.label.isnot(None)
        ).count()
        good = session.query(LLMExample).filter(
            LLMExample.prompt_key == prompt_key, LLMExample.label == "good"
        ).count()
        bad = session.query(LLMExample).filter(
            LLMExample.prompt_key == prompt_key, LLMExample.label == "bad"
        ).count()
        from config import ANTHROPIC_API_KEY
        has_key = bool(ANTHROPIC_API_KEY)
        calls_est = min(total, 100) * 8 if has_key else min(total, 100) * 3
        cost_est = calls_est * 0.002 if has_key else 0
        return jsonify({
            "examples": total,
            "good": good,
            "bad": bad,
            "ready": total >= 10 and good >= 3 and bad >= 3,
            "optimizer": "MIPROv2 (Claude Haiku)" if has_key else "BootstrapFewShot (local Gemma)",
            "estimated_api_calls": calls_est,
            "estimated_cost_usd": round(cost_est, 2),
            "has_api_key": has_key,
        })
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/optimize", methods=["POST"])
@require_admin
def trigger_optimization(prompt_key):
    import threading
    from pipeline.dspy_optimize import run_optimization, get_optimization_status
    status = get_optimization_status()
    if status["running"]:
        return jsonify({"error": "Optimization already running"}), 409
    # Only a genuine endpoint clash blocks: production uses the server's llama.cpp,
    # DSPy uses the M5 or Anthropic. Different machines can run in parallel.
    import os as _os
    if status.get("llm_busy") and not _os.getenv("DSPY_TASK_LM_BASE_URL", "").strip():
        return jsonify({"error": "No separate DSPy endpoint configured; optimisation "
                                 "would compete with the running pipeline."}), 409
    force = bool((request.json or {}).get("force"))
    if not force:
        from pipeline.dspy_optimize import preflight_check
        pre = preflight_check(prompt_key)
        if not pre.get("ready"):
            return jsonify({"error": pre.get("reason"), "preflight": pre}), 409
    def _run():
        run_optimization(prompt_key, force=force)
    threading.Thread(target=_run, daemon=True).start()
    return jsonify({"ok": True, "message": f"Optimization started for {prompt_key}"})


@prompts_bp.route("/api/segments", methods=["GET"])
@require_admin
def list_segments():
    """Cached per-story segments, worst-scored first by default.

    Segments are the unit that actually ships to listeners, so this is where
    quality problems are cheapest to catch - one story in, one paragraph out.
    """
    from models.db import StorySegment, Story
    session = get_session()
    try:
        limit = max(1, min(200, request.args.get("limit", 40, type=int)))
        order = request.args.get("order", "worst")
        q = session.query(StorySegment)
        version = request.args.get("version")
        if version:
            q = q.filter(StorySegment.prompt_version == version)
        if order == "worst":
            q = q.order_by(StorySegment.judge_score.asc().nulls_last(),
                           StorySegment.word_count.asc())
        elif order == "shortest":
            q = q.order_by(StorySegment.word_count.asc())
        else:
            q = q.order_by(StorySegment.id.desc())
        rows = q.limit(limit).all()
        story_ids = [r.story_id for r in rows]
        stories = {x.id: x for x in session.query(Story).filter(Story.id.in_(story_ids)).all()} if story_ids else {}
        return jsonify([{
            "id": r.id,
            "story_id": r.story_id,
            "version": r.prompt_version,
            "text": r.text,
            "word_count": r.word_count,
            "judge_score": r.judge_score,
            "judge_notes": r.judge_notes,
            "reuse_count": r.reuse_count,
            "story_title": (stories.get(r.story_id).title if stories.get(r.story_id) else None),
            "story_summary": ((stories.get(r.story_id).clean_summary or stories.get(r.story_id).summary or "")[:300]
                              if stories.get(r.story_id) else None),
            "story_score": (stories.get(r.story_id).base_score if stories.get(r.story_id) else None),
        } for r in rows])
    finally:
        session.close()


@prompts_bp.route("/api/segments/<int:segment_id>/label", methods=["POST"])
@require_admin
def label_segment(segment_id):
    """Record a human verdict on a segment and store it as a training example.

    An admin judgement is worth more than the local judge's, which scored 112 of
    146 segments a perfect 5 - useful as a screen, not as a source of labels.
    """
    import json as _json
    from models.db import StorySegment, Story
    session = get_session()
    try:
        label = (request.json or {}).get("label")
        if label not in ("good", "bad"):
            return jsonify({"error": "label must be 'good' or 'bad'"}), 400
        seg = session.get(StorySegment, segment_id)
        if not seg:
            return jsonify({"error": "Not found"}), 404
        story = session.get(Story, seg.story_id)
        seg.judge_notes = f"admin:{label}" + (f" ({seg.judge_notes})" if seg.judge_notes else "")
        session.add(LLMExample(
            prompt_key="segment",
            input_text=_json.dumps({
                "title": story.title if story else "",
                "summary": ((story.clean_summary or story.summary or "") if story else "")[:400],
                "source": (story.source.name if story and story.source else ""),
            }),
            output_text=_json.dumps({
                "faithful": label == "good",
                "padded": label == "bad",
                "complete": label == "good",
                "length_fits_source": label == "good",
            }),
            label=label, label_source="admin_manual",
            episode_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        ))
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@prompts_bp.route("/api/segments/<int:segment_id>/regenerate", methods=["POST"])
@require_admin
def regenerate_segment(segment_id):
    from models.db import StorySegment, Story
    from pipeline.segments import get_segment
    session = get_session()
    try:
        seg = session.get(StorySegment, segment_id)
        if not seg:
            return jsonify({"error": "Not found"}), 404
        story = session.get(Story, seg.story_id)
        if not story:
            return jsonify({"error": "Story missing"}), 404
    finally:
        session.close()
    text, _ = get_segment(story, force=True)
    if not text:
        return jsonify({"error": "Regeneration produced nothing usable"}), 500
    return jsonify({"ok": True, "text": text, "word_count": len(text.split())})


@prompts_bp.route("/api/prompts/preflight", methods=["GET"])
@require_admin
def optimization_preflight():
    """Which prompts have data worth spending API tokens on. Costs nothing."""
    from pipeline.dspy_optimize import preflight_check
    session = get_session()
    try:
        keys = [pc.prompt_key for pc in session.query(PromptConfig).all()]
    finally:
        session.close()
    return jsonify([preflight_check(k) for k in keys])


@prompts_bp.route("/api/prompts/cancel", methods=["POST"])
@require_admin
def cancel_optimization():
    """Stop the running optimization.

    Without this the only way to stop a run was to restart the container, which
    also killed every other job in it. A run whose candidates are all below the
    trivial baseline cannot produce a promotable prompt, so there is no reason
    to let it finish.
    """
    from pipeline.dspy_optimize import request_cancel

    if request_cancel():
        return jsonify({"ok": True, "message": "Cancellation requested; the run "
                                               "stops at its next metric call"})
    return jsonify({"ok": False, "message": "No optimization is running"}), 409


@prompts_bp.route("/api/prompts/status", methods=["GET"])
@require_admin
def optimization_status():
    from pipeline.dspy_optimize import get_optimization_status, get_live_status
    status = get_optimization_status()
    status["live"] = get_live_status()
    return jsonify(status)


@prompts_bp.route("/api/prompts/<prompt_key>/review-queue", methods=["GET"])
@require_admin
def review_queue(prompt_key):
    """Get examples needing review: unlabeled, or with low-confidence labels."""
    session = get_session()
    try:
        import json
        label_filter = request.args.get("label", "all")
        limit = request.args.get("limit", 30, type=int)

        q = session.query(LLMExample).filter(LLMExample.prompt_key == prompt_key)
        if label_filter == "unlabeled":
            q = q.filter(LLMExample.label.is_(None))
        elif label_filter == "judge_labeled":
            q = q.filter(LLMExample.label_source.like("llm_judge%"))
        elif label_filter != "all":
            q = q.filter(LLMExample.label == label_filter)

        examples = q.order_by(LLMExample.created_at.desc()).limit(limit).all()
        result = []
        for ex in examples:
            meta = ex.metadata_json or {}
            try:
                input_data = json.loads(ex.input_text) if isinstance(ex.input_text, str) else ex.input_text
            except Exception:
                input_data = {}

            item = {
                "id": ex.id,
                "prompt_key": ex.prompt_key,
                "label": ex.label,
                "label_source": ex.label_source,
                "episode_date": ex.episode_date,
                "story_ids": ex.story_ids,
                "metadata": meta,
                "created_at": ex.created_at.isoformat() if ex.created_at else None,
            }

            if prompt_key == "chapter":
                item["story_titles"] = input_data.get("story_titles", meta.get("story_titles", []))
                item["topic"] = input_data.get("topic", meta.get("topic", ""))
                item["n_stories"] = input_data.get("n_stories", meta.get("n_stories", 0))
                try:
                    out = json.loads(ex.output_text) if isinstance(ex.output_text, str) else ex.output_text
                    item["script_preview"] = out.get("script_preview", "")[:2000]
                    item["n_paragraphs"] = out.get("n_paragraphs", 0)
                    item["words"] = out.get("words", 0)
                except Exception:
                    item["script_preview"] = ""
                item["judge_score"] = meta.get("judge_score")
                item["judge_reasoning"] = meta.get("judge_reasoning")
            elif prompt_key == "dedup":
                item["story_a"] = input_data.get("story_a", {})
                item["story_b"] = input_data.get("story_b", {})
            elif prompt_key in ("scorer", "relevance", "freshness"):
                item["title"] = input_data.get("title", "")
                item["topic"] = input_data.get("topic", "")
                item["source"] = input_data.get("source", "")

            result.append(item)

        total = q.count()
        return jsonify({"total": total, "examples": result})
    finally:
        session.close()


@prompts_bp.route("/api/prompts/<prompt_key>/batch-label", methods=["POST"])
@require_admin
def batch_label(prompt_key):
    """Batch update labels on multiple examples."""
    session = get_session()
    try:
        data = request.json
        updates = data.get("updates", [])
        updated = 0
        for u in updates:
            ex = session.get(LLMExample, u["id"])
            if ex and ex.prompt_key == prompt_key:
                if u.get("label") in ("good", "bad", None):
                    ex.label = u["label"]
                    ex.label_source = u.get("label_source", "admin_manual")
                    updated += 1
        session.commit()
        return jsonify({"ok": True, "updated": updated})
    finally:
        session.close()


@prompts_bp.route("/api/prompts/judge-spot-check", methods=["POST"])
@require_admin
def judge_spot_check():
    """Re-judge a sample with Sonnet to confirm Haiku still agrees.

    Haiku does the volume judging; this measures whether that is safe.
    Reports exact agreement and mean absolute deviation on 1-5 scores.
    """
    import json
    from pipeline.dspy_optimize import llm_judge_chapter, JUDGE_MODEL_SPOT_CHECK
    session = get_session()
    try:
        n = int((request.json or {}).get("sample_size", 30))
        rows = session.query(LLMExample).filter(
            LLMExample.prompt_key == "chapter",
            LLMExample.label.isnot(None),
        ).order_by(LLMExample.created_at.desc()).limit(200).all()

        def _stored_score(ex):
            """Historical judge scores live in label_source, not metadata_json.

            The original judge-chapters handler mutated metadata_json in place and
            reassigned the same object, which SQLAlchemy does not see as a change,
            so no judge_score was ever written. label_source ('llm_judge_score_4')
            is the surviving record for those runs.
            """
            score = (ex.metadata_json or {}).get("judge_score")
            if score:
                return int(score)
            src = ex.label_source or ""
            if src.startswith("llm_judge_score_"):
                try:
                    return int(src.rsplit("_", 1)[1])
                except ValueError:
                    return None
            return None

        graded = [(r, _stored_score(r)) for r in rows]
        graded = [(r, sc) for r, sc in graded if sc]
        if not graded:
            return jsonify({"error": "No judge-scored examples to spot-check"}), 400

        import random
        sample = random.Random(42).sample(graded, min(n, len(graded)))

        agree = 0
        deltas = []
        rows_out = []
        for ex, cheap in sample:
            meta = ex.metadata_json or {}
            try:
                inp = json.loads(ex.input_text) if isinstance(ex.input_text, str) else {}
                out = json.loads(ex.output_text) if isinstance(ex.output_text, str) else {}
            except Exception:
                continue
            titles = inp.get("story_titles") or meta.get("story_titles") or []
            text = out.get("script_full") or out.get("script_preview") or ""
            if not titles or len(text) < 100:
                continue

            strong, _ = llm_judge_chapter(titles, text, model=JUDGE_MODEL_SPOT_CHECK)
            deltas.append(abs(strong - cheap))
            if strong == cheap:
                agree += 1
            rows_out.append({"id": ex.id, "haiku": cheap, "sonnet": strong})

        if not deltas:
            return jsonify({"error": "No comparable examples in sample"}), 400

        n_cmp = len(deltas)
        return jsonify({
            "ok": True,
            "compared": n_cmp,
            "exact_agreement": round(agree / n_cmp, 3),
            "within_one_point": round(sum(1 for d in deltas if d <= 1) / n_cmp, 3),
            "mean_abs_deviation": round(sum(deltas) / n_cmp, 2),
            "rows": rows_out,
        })
    finally:
        session.close()


@prompts_bp.route("/api/prompts/judge-chapters", methods=["POST"])
@require_admin
def judge_chapters():
    """Run LLM-as-judge on recent chapter examples to improve labels.

    Skips examples that already carry a judge score - re-judging them costs
    real tokens and returns the same answer. Pass force=true to re-score.
    """
    from pipeline.dspy_optimize import llm_judge_chapter
    body = request.json or {}
    force = bool(body.get("force"))
    limit = int(body.get("limit", 50))
    session = get_session()
    try:
        examples = session.query(LLMExample).filter(
            LLMExample.prompt_key == "chapter",
            LLMExample.label.isnot(None),
        ).order_by(LLMExample.created_at.desc()).limit(limit).all()

        if not force:
            examples = [e for e in examples if not (e.metadata_json or {}).get("judge_score")]

        judged = 0
        for ex in examples:
            import json
            meta = ex.metadata_json or {}
            input_data = json.loads(ex.input_text) if isinstance(ex.input_text, str) else {}
            titles = input_data.get("story_titles", [])
            output_data = json.loads(ex.output_text) if isinstance(ex.output_text, str) else {}
            script_text = output_data.get("script_full") or output_data.get("script_preview", "")

            if not titles or not script_text:
                continue

            score, reasoning = llm_judge_chapter(titles, script_text)
            new_label = "good" if score >= 4 else "bad" if score <= 2 else ex.label
            if new_label != ex.label:
                ex.label = new_label
                ex.label_source = f"llm_judge_score_{score}"
                judged += 1

            meta["judge_score"] = score
            meta["judge_reasoning"] = reasoning
            ex.metadata_json = dict(meta)

        session.commit()
        return jsonify({"ok": True, "relabeled": judged, "scored": len(examples)})
    finally:
        session.close()
