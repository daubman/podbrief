"""Admin API for Anthropic token usage and cost."""
from flask import Blueprint, jsonify, request

from models.db import get_session, LLMSpend, OptimizationRun
from routes.helpers import require_admin

spend_bp = Blueprint("spend", __name__)


@spend_bp.route("/api/spend", methods=["GET"])
@require_admin
def spend_summary():
    """Local ledger: daily cost/token trend, plus breakdowns by source and model."""
    from pipeline.spend_tracker import daily_summary
    days = max(1, min(365, request.args.get("days", 30, type=int)))
    return jsonify(daily_summary(days))


@spend_bp.route("/api/spend/anthropic", methods=["GET"])
@require_admin
def spend_anthropic():
    """Org-wide numbers straight from Anthropic. Needs an Admin API key."""
    from pipeline.spend_tracker import anthropic_cost, anthropic_usage
    days = max(1, min(31, request.args.get("days", 30, type=int)))
    return jsonify({"usage": anthropic_usage(days), "cost": anthropic_cost(days)})


@spend_bp.route("/api/spend/runs", methods=["GET"])
@require_admin
def spend_by_run():
    """What each optimization run actually cost, newest first.

    This is the view that answers "was that run worth it" - cost next to the
    accuracy it bought and whether the candidate was promoted.
    """
    limit = max(1, min(100, request.args.get("limit", 20, type=int)))
    session = get_session()
    try:
        runs = session.query(OptimizationRun).order_by(
            OptimizationRun.id.desc()).limit(limit).all()
        run_ids = [r.id for r in runs]
        spend_rows = session.query(LLMSpend).filter(
            LLMSpend.run_id.in_(run_ids)).all() if run_ids else []
        by_run = {}
        for sp in spend_rows:
            b = by_run.setdefault(sp.run_id, {"cost_usd": 0.0, "calls": 0, "cached_calls": 0})
            b["cost_usd"] += sp.cost_usd or 0
            b["calls"] += sp.calls or 0
            b["cached_calls"] += sp.cached_calls or 0

        return jsonify([{
            "run_id": r.id,
            "prompt_key": r.prompt_key,
            "status": r.status,
            "optimizer": r.optimizer,
            "trigger_source": r.trigger_source,
            "num_examples": r.num_examples,
            "metric_before": r.metric_before,
            "metric_after": r.metric_after,
            "auto_approved": r.auto_approved,
            "gate_reason": r.gate_reason,
            "error_message": r.error_message,
            "duration_seconds": r.duration_seconds,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "cost_usd": round(by_run.get(r.id, {}).get("cost_usd", 0.0), 4),
            "calls": by_run.get(r.id, {}).get("calls", 0),
            "cached_calls": by_run.get(r.id, {}).get("cached_calls", 0),
        } for r in runs])
    finally:
        session.close()
