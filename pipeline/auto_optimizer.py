"""Auto-optimizer for DSPy prompt optimization.

Triggers:
- Weekly Sunday 22:00 UTC
- 50+ new labeled examples since last optimization
- 5+ flags of the same category on a prompt type
- New topics or sources added

Auto-approval gates:
- Improvement >= 3 percentage points
- Accuracy floor >= 65%
- Minimum 20 labeled examples

Auto-revert if flag rate increases 50%+ within 7 days of enabling.
"""
import difflib
from datetime import datetime, timezone, timedelta
from sqlalchemy import or_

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

MIN_IMPROVEMENT = 0.03
MIN_ACCURACY = 0.65
MIN_EXAMPLES = 20
RATING_THRESHOLD = 50
FLAG_THRESHOLD = 5
REVERT_WINDOW_DAYS = 7
# Share of traffic an auto-enabled prompt starts on. Raised by hand once
# a week of episodes shows no regression.
AUTO_ENABLE_START_PCT = 50
REVERT_FLAG_INCREASE = 0.5


def _last_optimization_time(session, prompt_key):
    from models.db import OptimizationRun
    run = session.query(OptimizationRun).filter(
        OptimizationRun.prompt_key == prompt_key,
        OptimizationRun.status == "completed",
    ).order_by(OptimizationRun.completed_at.desc()).first()
    if run and run.completed_at:
        since = run.completed_at
        if since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)
        return since
    return datetime(2020, 1, 1, tzinfo=timezone.utc)


def check_rating_threshold(session):
    from models.db import LLMExample, PromptConfig
    triggers = []
    for pc in session.query(PromptConfig).all():
        since = _last_optimization_time(session, pc.prompt_key)
        count = session.query(LLMExample).filter(
            LLMExample.prompt_key == pc.prompt_key,
            LLMExample.label.isnot(None),
            LLMExample.created_at > since,
        ).count()
        from pipeline.dspy_optimize import SLICE_LABELED_KEYS
        if pc.prompt_key in SLICE_LABELED_KEYS:
            # Batch examples carry no row label - their ground truth is in
            # slice rows, so count distinct examples that gained slices.
            from models.db import LLMExampleSliceLabel
            count += session.query(
                LLMExampleSliceLabel.example_id).filter(
                LLMExampleSliceLabel.prompt_key == pc.prompt_key,
                LLMExampleSliceLabel.created_at > since,
            ).distinct().count()
        if count >= RATING_THRESHOLD:
            triggers.append((pc.prompt_key, f"{count} new labeled examples since last optimization"))
    return triggers


def check_flag_accumulation(session):
    from models.db import StoryFeedback, PromptConfig
    triggers = []
    prompt_keys_checked = set()
    for pc in session.query(PromptConfig).all():
        since = _last_optimization_time(session, pc.prompt_key)
        flag_cats = [cat for cat, pk in FLAG_TO_PROMPT.items() if pk == pc.prompt_key]
        if not flag_cats:
            continue
        count = session.query(StoryFeedback).filter(
            StoryFeedback.flagged == True,
            # flag_category is comma-joined ("dupe,wrong_topic"); a plain
            # .in_() only matches single-category rows.
            or_(*[StoryFeedback.flag_category.contains(c)
                  for c in flag_cats]),
            StoryFeedback.created_at > since,
        ).count()
        if count >= FLAG_THRESHOLD and pc.prompt_key not in prompt_keys_checked:
            triggers.append((pc.prompt_key, f"{count} flags ({', '.join(flag_cats)}) since last optimization"))
            prompt_keys_checked.add(pc.prompt_key)
    return triggers


def check_source_topic_changes(session):
    from models.db import PromptConfig, LLMExample
    triggers = []
    for key in ["scorer", "relevance"]:
        pc = session.query(PromptConfig).filter_by(prompt_key=key).first()
        if not pc:
            continue
        since = _last_optimization_time(session, key)
        has_examples = session.query(LLMExample).filter(
            LLMExample.prompt_key == key, LLMExample.label.isnot(None)
        ).count() >= MIN_EXAMPLES
        if has_examples:
            days_since = (datetime.now(timezone.utc) - since).days
            if days_since >= 7:
                triggers.append((key, f"{days_since} days since last optimization"))
    return triggers


def should_auto_approve(run, config):
    if not run or not run.metric_before or not run.metric_after:
        return False, "Missing metrics"

    # A candidate that cannot be SERVED must never be auto-enabled, whatever it
    # scored. DSPy optimises a complete standalone prompt while production
    # splices the text into a template that owns the data section and the output
    # schema, so a winning candidate routinely carries `{story_title}`
    # placeholders that would reach the model literally.
    #
    # This gate previously did not exist, and the ONLY thing preventing a
    # broken prompt from going live at 100% was that `metric_before`/
    # `metric_after` happened to be NULL on past runs - an accident, not a
    # safeguard. Verified 2026-09-03: every stored candidate was unservable.
    from pipeline.prompt_registry import task_mismatch, validate_candidate

    mismatch = task_mismatch(run.prompt_key)
    if mismatch:
        return False, f"Signature does not model production's task: {mismatch}"[:200]

    # Validate the candidate THIS run produced, not whatever is stored on the
    # config. The config text can be a stale fossil from a pre-gate era - the
    # scorer's was a single-story-shaped candidate from 2026-09-02 that every
    # later run then failed against, masking the real promote-block reason
    # (candidate below the always-majority trivial baseline) for weeks.
    candidate = getattr(run, "optimized_prompt", None) or (
        config.optimized_prompt if config else None)
    if candidate:
        servable, why = validate_candidate(run.prompt_key, candidate)
        if not servable:
            return False, f"Not servable in its slot: {why}"[:200]

    improvement = run.metric_after - run.metric_before
    if improvement < MIN_IMPROVEMENT:
        return False, f"Improvement {improvement:.1%} below {MIN_IMPROVEMENT:.0%} threshold"

    if run.metric_after < MIN_ACCURACY:
        return False, f"Accuracy {run.metric_after:.0%} below {MIN_ACCURACY:.0%} floor"

    if (run.num_examples or 0) < MIN_EXAMPLES:
        return False, f"Only {run.num_examples} examples, need {MIN_EXAMPLES}+"

    return True, f"Passed: +{improvement:.0%}, accuracy {run.metric_after:.0%}, {run.num_examples} examples"


def _snapshot_current(session, prompt_key):
    from models.db import PromptConfig
    pc = session.query(PromptConfig).filter_by(prompt_key=prompt_key).first()
    if pc and pc.optimized_prompt:
        pc.previous_prompt = pc.optimized_prompt
        pc.previous_few_shots = pc.optimized_few_shots
        pc.previous_accuracy = pc.accuracy_optimized
        session.commit()


def _generate_diff(old_text, new_text):
    if not old_text and not new_text:
        return ""
    old_lines = (old_text or "(baseline)").splitlines()
    new_lines = (new_text or "(baseline)").splitlines()
    diff = difflib.unified_diff(old_lines, new_lines, fromfile="previous", tofile="optimized", lineterm="")
    return "\n".join(list(diff)[:30])


def check_quality_regression(session):
    from models.db import PromptConfig, StoryFeedback
    reverted = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=REVERT_WINDOW_DAYS)
    for pc in session.query(PromptConfig).filter(
        PromptConfig.enabled == True,
        PromptConfig.auto_enabled == True,
        PromptConfig.auto_enabled_at.isnot(None),
        PromptConfig.auto_enabled_at > cutoff,
    ).all():
        flag_cats = [cat for cat, pk in FLAG_TO_PROMPT.items() if pk == pc.prompt_key]
        if not flag_cats:
            continue
        post_flags = session.query(StoryFeedback).filter(
            StoryFeedback.flagged == True,
            or_(*[StoryFeedback.flag_category.contains(c)
                  for c in flag_cats]),
            StoryFeedback.created_at > pc.auto_enabled_at,
        ).count()
        pre_flags = session.query(StoryFeedback).filter(
            StoryFeedback.flagged == True,
            or_(*[StoryFeedback.flag_category.contains(c)
                  for c in flag_cats]),
            StoryFeedback.created_at <= pc.auto_enabled_at,
            StoryFeedback.created_at > pc.auto_enabled_at - timedelta(days=REVERT_WINDOW_DAYS),
        ).count()
        if post_flags >= 3 and pre_flags > 0 and post_flags / max(pre_flags, 1) > (1 + REVERT_FLAG_INCREASE):
            pc.enabled = False
            pc.auto_enabled = False
            if pc.previous_prompt:
                pc.optimized_prompt = pc.previous_prompt
                pc.optimized_few_shots = pc.previous_few_shots
                pc.accuracy_optimized = pc.previous_accuracy
            session.commit()
            reverted.append(pc.prompt_key)
            log(f"[AutoOptimize] Reverted {pc.prompt_key}: {post_flags} flags vs {pre_flags} pre-optimization")
            from pipeline.prompt_manager import invalidate_cache
            invalidate_cache(pc.prompt_key)
    return reverted


def run_auto_optimization_check():
    """Main entry point, called by APScheduler."""
    from pipeline.dspy_optimize import get_optimization_status, run_optimization
    from models.db import get_session, PromptConfig, OptimizationRun
    from routes.helpers import _create_notification
    from config import ANTHROPIC_API_KEY
    from pipeline.prompt_manager import invalidate_cache

    status = get_optimization_status()
    if status["running"]:
        return

    if not ANTHROPIC_API_KEY:
        return

    session = get_session()
    try:
        triggers = []
        triggers.extend(check_rating_threshold(session))
        triggers.extend(check_flag_accumulation(session))
        triggers.extend(check_source_topic_changes(session))
    finally:
        session.close()

    # Exclude prompts whose metrics are unreliable for auto-optimization
    from pipeline.dspy_optimize import RETIRED_PROMPTS
    # dedup metrics are still too noisy for unattended promotion; chapter is
    # retired outright.
    skip_auto = {"dedup"} | RETIRED_PROMPTS

    # A prompt the promotion gate will REFUSE must not be started at all. This
    # check existed only at the END: `task_mismatch` blocks promotion when the
    # DSPy signature models a different task than production runs, and all five
    # wired slots are currently `optimisable: False`. So an event trigger could
    # spend hours of task-model time and then have the result discarded by
    # design - on 2026-09-14 six accumulated wrong_topic flags launched a
    # `scorer` run that was still on baseline_eval, 0 of 13 trials, two hours in.
    #
    # Worse, those particular flags had already been diagnosed and fixed at the
    # SOURCE - a keyword filter admitting bare company names, and a local story
    # filed under real_estate - so no scorer prompt could have addressed them.
    #
    # The gate belongs at the trigger. Manual runs are unaffected: measuring a
    # barred prompt on purpose is legitimate, it just must not happen unattended.
    from pipeline.prompt_registry import task_mismatch
    for key, _reason in list(triggers):
        blocker = task_mismatch(key)
        if blocker:
            log(f"[AutoOptimize] Skipping {key}: {blocker}")
            skip_auto.add(key)
    seen = {}
    for key, reason in triggers:
        if key not in seen and key not in skip_auto:
            seen[key] = reason

    if not seen:
        # Still check for regression even with no new triggers
        session = get_session()
        try:
            reverted = check_quality_regression(session)
            for key in reverted:
                _create_notification("optimization",
                    f"Auto-reverted {key} prompt (quality regression)",
                    detail=f"Flag rate increased >{REVERT_FLAG_INCREASE:.0%} since optimization. Reverted to previous version.",
                    level="warning")
        finally:
            session.close()
        return

    for prompt_key, reason in seen.items():
        log(f"[AutoOptimize] Triggered for {prompt_key}: {reason}")

        session = get_session()
        try:
            _snapshot_current(session, prompt_key)
            pc = session.query(PromptConfig).filter_by(prompt_key=prompt_key).first()
            old_prompt = pc.optimized_prompt if pc else None
        finally:
            session.close()

        result = run_optimization(prompt_key, trigger_source=reason[:50])

        if not result.get("ok"):
            _create_notification("optimization",
                f"Auto-optimization failed: {prompt_key}",
                detail=result.get("error", "Unknown error"),
                level="warning")
            continue

        session = get_session()
        try:
            run = session.get(OptimizationRun, result["run_id"])
            pc = session.query(PromptConfig).filter_by(prompt_key=prompt_key).first()

            if not run or not pc:
                continue

            run.trigger_source = reason[:50]
            approved, gate_reason = should_auto_approve(run, pc)
            run.auto_approved = approved
            run.gate_reason = gate_reason

            diff_text = _generate_diff(old_prompt, pc.optimized_prompt)
            delta = (run.metric_after - run.metric_before) * 100
            improvement = (f"{run.metric_before:.0%} to {run.metric_after:.0%} "
                           f"({delta:+.0f}pp)")

            if approved:
                pc.enabled = True
                # Start at a SHARE of traffic, not all of it. A metric win is
                # measured on labelled examples; it says nothing about episode
                # quality, which is what `check_quality_regression` watches over
                # the following week. Going straight to 100% removed the only
                # window in which that watch could catch a bad prompt against a
                # live control group.
                pc.ab_test_pct = AUTO_ENABLE_START_PCT
                pc.auto_enabled = True
                pc.auto_enabled_at = datetime.now(timezone.utc)
                session.commit()
                invalidate_cache(prompt_key)

                detail_parts = [
                    f"Accuracy: {improvement}",
                    f"Examples: {run.num_examples}",
                    f"Trigger: {reason}",
                    f"Gate: {gate_reason}",
                ]
                if diff_text:
                    detail_parts.append(f"Diff:\n{diff_text}")
                _create_notification("optimization",
                    f"Auto-enabled optimized {pc.display_name}",
                    detail=" | ".join(detail_parts[:4]) + ("\n" + detail_parts[4] if len(detail_parts) > 4 else ""),
                    level="info")
            else:
                session.commit()
                # Never invite someone to enable a candidate that got worse.
                # This previously said "ready for review ... Enable in Prompts
                # tab" for a prompt that had regressed 92% to 12%.
                if delta < 0:
                    _create_notification("optimization",
                        f"Optimized {pc.display_name} REGRESSED - not deployed",
                        detail=(f"Accuracy: {improvement}. Rejected: {gate_reason}. "
                                f"The live prompt is unchanged; do not enable this candidate."),
                        level="warning")
                else:
                    _create_notification("optimization",
                        f"Optimized {pc.display_name} did not clear the gate",
                        detail=(f"Accuracy: {improvement}. Rejected: {gate_reason}. "
                                f"The live prompt is unchanged. Review in the Prompts tab "
                                f"before enabling."),
                        level="info")
        finally:
            session.close()

    # Check regression on existing enabled prompts
    session = get_session()
    try:
        reverted = check_quality_regression(session)
        for key in reverted:
            _create_notification("optimization",
                f"Auto-reverted {key} prompt (quality regression)",
                detail=f"Flag rate increased >{REVERT_FLAG_INCREASE:.0%} since optimization. Reverted to previous version.",
                level="warning")
    finally:
        session.close()
