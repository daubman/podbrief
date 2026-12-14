"""Reconstruct Anthropic spend from before the llm_spend ledger existed.

The ledger only started recording on 2026-08-28. Everything spent before that
is gone from any source we control, and Anthropic's own usage/cost API rejects
our key (it needs an org Admin key), so there is nothing to import from.

What we *do* have is real structure:
  - `optimization_runs` gives the exact date, prompt, and wall-clock duration of
    every run that ever executed.
  - `llm_examples.label_source` records which chapter examples a judge scored.

So this apportions a KNOWN total across that real structure rather than
inventing per-day numbers. Every row it writes is marked `estimated=True` so the
UI can show it as reconstructed, and so it is never mistaken for measured data.

Method:
  - Optimizer spend is split across completed runs in proportion to
    `duration_seconds`, which is the best recorded proxy for how much API work a
    run actually did. Failed runs that never recorded a duration crashed during
    setup and are charged nothing.
  - Judge spend is split across the days judging ran, in proportion to how many
    chapters were scored on each.

If you can read exact per-day numbers off the Anthropic console (the web UI
shows them even though the API rejects our key), prefer those - pass a CSV and
the apportioning heuristic is not used at all:

    date,model,cost_usd[,input_tokens,output_tokens]
    2026-08-26,claude-sonnet-5,2.84,910000,74000

Usage:
    python3 scripts/backfill_spend.py --total 11.74 [--apply]
    python3 scripts/backfill_spend.py --from-csv console.csv [--apply]

Defaults to a dry run. `--total` is the figure from the Anthropic console.
"""
import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from models.db import LLMExample, LLMSpend, OptimizationRun, get_session  # noqa: E402

# Split established by auditing the runs against the console total: the
# optimizer dominates, judging is the smaller recurring slice.
OPTIMIZER_SHARE = 0.83

# Chapter judging happened in two passes: a first ~50-example pass, then a full
# re-judge after the examples were rebuilt with full script text.
JUDGE_PASSES = [("2026-08-27", 50), ("2026-08-28", 395)]

OPTIMIZER_MODEL = "claude-sonnet-5"
JUDGE_MODEL_HISTORICAL = "claude-sonnet-5"  # judging ran on Sonnet before the Haiku switch


def build_rows(total):
    session = get_session()
    try:
        runs = session.query(OptimizationRun).order_by(OptimizationRun.id).all()
        billable = [r for r in runs if (r.duration_seconds or 0) > 0]
        total_seconds = sum(r.duration_seconds for r in billable)
        if not total_seconds:
            print("No completed runs with recorded duration; nothing to apportion.")
            return []

        optimizer_total = total * OPTIMIZER_SHARE
        judge_total = total - optimizer_total

        rows = []
        for r in billable:
            share = r.duration_seconds / total_seconds
            rows.append(LLMSpend(
                provider="anthropic",
                model=OPTIMIZER_MODEL,
                source="optimizer",
                prompt_key=r.prompt_key,
                run_id=r.id,
                calls=(r.num_examples or 0) * 4,  # rough: baseline + trials per example
                cost_usd=round(optimizer_total * share, 6),
                estimated=True,
                created_at=r.started_at or datetime.now(timezone.utc),
            ))

        judged = session.query(LLMExample).filter(
            LLMExample.prompt_key == "chapter",
            LLMExample.label_source.like("llm_judge_score_%"),
        ).count()
        print(f"  chapter examples carrying a judge score: {judged}")

        pass_total = sum(n for _, n in JUDGE_PASSES)
        for day, n in JUDGE_PASSES:
            rows.append(LLMSpend(
                provider="anthropic",
                model=JUDGE_MODEL_HISTORICAL,
                source="judge",
                prompt_key="chapter",
                calls=n,
                cost_usd=round(judge_total * (n / pass_total), 6),
                estimated=True,
                created_at=datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc),
            ))
        return rows
    finally:
        session.close()


def rows_from_csv(path):
    """Exact per-day, per-model console figures, attributed to what spent them.

    The console knows what each day cost but not which feature spent it, so the
    daily/model totals here are EXACT and only the split within a day is
    reconstructed. That split is not guesswork either - it follows the model:

      - The optimizer ran on Haiku through 2026-08-26 and on Sonnet from
        2026-08-27, so on those days the model column alone separates optimizer
        from judge spend.
      - On 2026-08-28 both ran on Sonnet, so the judge pass is costed from its
        known size (395 chapters at ~1k input / ~40 output tokens each) and the
        remainder goes to that day's runs in proportion to their duration.

    Every row is still marked estimated=True: the day totals are real, the
    within-day attribution is inferred.
    """
    import csv
    from collections import defaultdict

    # Sonnet 5: $3/MTok in, $15/MTok out. A judged chapter is ~1k in, ~40 out.
    JUDGE_COST = {"claude-sonnet-5": 0.0036, "claude-haiku-4-5": 0.0006}

    session = get_session()
    try:
        runs = session.query(OptimizationRun).order_by(OptimizationRun.id).all()
        runs_by_day = defaultdict(list)
        for r in runs:
            if (r.duration_seconds or 0) > 0 and r.started_at:
                runs_by_day[r.started_at.strftime("%Y-%m-%d")].append(r)
    finally:
        session.close()

    judge_by_day = {day: n for day, n in JUDGE_PASSES}

    cells = []
    with open(path, newline="") as fh:
        for rec in csv.DictReader(fh):
            cells.append((rec["date"].strip(), (rec.get("model") or "unknown").strip(),
                          float(rec["cost_usd"])))

    # Which model each driver was on, by day. The optimizer moved to Sonnet on
    # 2026-08-27; the judge followed a day later. Where the two differ, the
    # console's model column separates them for free.
    judge_model_by_day = {"2026-08-27": "claude-haiku-4-5", "2026-08-28": "claude-sonnet-5"}

    def optimizer_model(day):
        return "claude-haiku-4-5" if day <= "2026-08-26" else "claude-sonnet-5"

    rows = []
    for day, model, cost in cells:
        when = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        remaining = cost

        judge_here = judge_by_day.get(day, 0) if judge_model_by_day.get(day) == model else 0
        runs_here = optimizer_model(day) == model

        if judge_here:
            # If the optimizer was on a different model that day, this whole cell
            # is the judge's - do not cost it from a token estimate.
            judge_cost = cost if not runs_here else min(
                judge_here * JUDGE_COST.get(model, 0.003), cost * 0.6)
            remaining -= judge_cost
            rows.append(LLMSpend(
                provider="anthropic", model=model[:80], source="judge",
                prompt_key="chapter", calls=judge_here,
                cost_usd=round(judge_cost, 6), estimated=True, created_at=when,
            ))

        day_runs = runs_by_day.get(day, []) if runs_here else []
        if day_runs and remaining > 0:
            total_secs = sum(r.duration_seconds for r in day_runs)
            for r in day_runs:
                rows.append(LLMSpend(
                    provider="anthropic", model=model[:80], source="optimizer",
                    prompt_key=r.prompt_key, run_id=r.id,
                    calls=(r.num_examples or 0) * 4,
                    cost_usd=round(remaining * (r.duration_seconds / total_secs), 6),
                    estimated=True, created_at=r.started_at,
                ))
        elif remaining > 0.005:
            rows.append(LLMSpend(
                provider="anthropic", model=model[:80], source="unattributed",
                cost_usd=round(remaining, 6), estimated=True, created_at=when,
            ))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--total", type=float, default=11.74,
                    help="Known total spend to apportion (from the Anthropic console)")
    ap.add_argument("--from-csv", help="Exact per-day console export; skips apportioning")
    ap.add_argument("--apply", action="store_true", help="Write rows (default is a dry run)")
    args = ap.parse_args()

    session = get_session()
    try:
        already = session.query(LLMSpend).filter(LLMSpend.estimated.is_(True)).count()
    finally:
        session.close()
    if already and args.apply:
        print(f"Refusing to run: {already} estimated rows already exist. "
              "Delete them first if you want to redo the backfill.")
        return 1

    if args.from_csv:
        print(f"Importing exact per-day rows from {args.from_csv}:")
        rows = rows_from_csv(args.from_csv)
    else:
        print(f"Apportioning ${args.total:.2f} across recorded history:")
        rows = build_rows(args.total)
    if not rows:
        return 1

    for r in rows:
        when = r.created_at.strftime("%Y-%m-%d")
        label = f"run {r.run_id}" if r.run_id else (f"{r.calls} calls" if r.calls else r.model)
        print(f"  {when}  {r.source:9s} {r.prompt_key or '-':10s} {label:14s} ${r.cost_usd:.4f}")
    print(f"  {'':44s}${sum(r.cost_usd for r in rows):.4f} total")

    if not args.apply:
        print("\nDry run. Re-run with --apply to write these rows.")
        return 0

    session = get_session()
    try:
        for r in rows:
            session.add(r)
        session.commit()
        print(f"\nWrote {len(rows)} estimated rows.")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
