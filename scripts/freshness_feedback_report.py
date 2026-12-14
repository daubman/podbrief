#!/usr/bin/env python3
"""Audit freshness filter tuning against real listener feedback (flags & skips).

Connects `UserStoryScore` freshness exclusions and `Story.related_to` priors
against downstream `StoryFeedback` (explicit flags) and `StoryEvent` (implicit skips).

Usage:
    ./scripts/freshness_feedback_report.py [--days 30] [--user-id 1] [--json]
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routes.insights import compute_freshness_health, wilson_interval

audit_freshness_feedback = compute_freshness_health
__all__ = ["audit_freshness_feedback", "wilson_interval", "compute_freshness_health"]


def print_report(data: dict, limit_leaks: int = 25):
    """Render formatted human-readable report."""
    print("=" * 78)
    print(f"PODBRIEF FRESHNESS & LISTENER FEEDBACK REPORT (Past {data['period_days']} Days)")
    print("=" * 78)

    lin = data["lineage_events"]
    flg = data["lineage_flags"]

    print("\n1. LINEAGE COMPARISON (Novel vs Follow-up Stories)")
    print("-" * 78)
    print(f"{'Lineage':16s} {'Stories':>8s} {'Listened':>9s} {'Skipped':>8s} {'Skip Rate (95% CI)':>22s} {'Dupe/Stale':>11s}")
    print("-" * 78)

    for k in ("novel", "has_prior"):
        label = "Novel (no prior)" if k == "novel" else "Follow-up"
        tot = lin[k]["total"]
        lis = lin[k]["listened"]
        sk = lin[k]["skipped"]
        sk_rate = lin[k]["skip_rate"] * 100
        ci = lin[k]["skip_ci95"]
        ds = flg[k]["dupe_stale"]
        print(f"{label:16s} {tot:8d} {lis:9d} {sk:8d} {sk_rate:6.2f}% [{ci[0]:4.1f}%, {ci[1]:4.1f}%] {ds:11d}")

    diff = (lin["has_prior"]["skip_rate"] - lin["novel"]["skip_rate"]) * 100
    print("-" * 78)
    print(f"Skip Rate Difference (Follow-up - Novel): {diff:+.2f} percentage points")
    if abs(diff) < 2.0:
        print("-> STATUS: HEALTHY. Follow-up skip rate is indistinguishable from baseline.")
    elif diff > 2.0:
        print("-> STATUS: ELEVATED. Follow-up skip rate exceeds novel baseline; inspect leaks below.")
    else:
        print("-> STATUS: FAVORABLE. Follow-up stories are skipped LESS than novel stories.")

    print("\n2. SUSPECTED STALE LEAKS (Follow-up Stories Flagged or Skipped)")
    print("-" * 78)
    leaks = data["leaks"]
    if not leaks:
        print("No stale leaks recorded in this period.")
    else:
        print(f"Found {len(leaks)} instances where a follow-up story received negative signal:\n")
        for i, l in enumerate(leaks[:limit_leaks]):
            note_str = f" | Note: \"{l['note']}\"" if l['note'] else ""
            print(f"[{i+1:02d}] {l['episode_date']} ({l['user_name']}) [{l['signal_type']}]{note_str}")
            print(f"     Story: {l['title'][:72]}")
            print(f"     Prior: {l['prior_title'][:72]} (ID {l['prior_id']})")
            print()
        if len(leaks) > limit_leaks:
            print(f"... and {len(leaks) - limit_leaks} more (use --limit-leaks to expand).")

    print("\n3. TOPIC FRESHNESS EXCLUSIONS (Over-Exclusion & Starvation Pressure)")
    print("-" * 78)
    print(f"{'Topic':24s} {'Evaluated':>10s} {'LLM Freshness Drops':>20s} {'Cut Rate':>10s}")
    print("-" * 78)
    topics = sorted(data["starvation_by_topic"].items(), key=lambda kv: kv[1]["freshness_excluded"], reverse=True)
    for t, stat in topics[:15]:
        print(f"{t:24s} {stat['total_evaluated']:10d} {stat['freshness_excluded']:20d} {stat['exclusion_rate']:9.1f}%")

    print("=" * 78)


def main():
    parser = argparse.ArgumentParser(description="Audit freshness filter tuning against listener feedback.")
    parser.add_argument("--days", type=int, default=30, help="Lookback window in days (default: 30, 0 for all)")
    parser.add_argument("--user-id", type=int, default=None, help="Filter by user ID")
    parser.add_argument("--limit-leaks", type=int, default=25, help="Max leaks to print (default: 25)")
    parser.add_argument("--json", action="store_true", help="Output JSON instead of formatted text")
    args = parser.parse_args()

    from models.db import get_session
    session = get_session()
    try:
        data = audit_freshness_feedback(session, days=args.days, user_id=args.user_id)
        if args.json:
            print(json.dumps(data, indent=2))
        else:
            print_report(data, limit_leaks=args.limit_leaks)
    finally:
        session.close()


if __name__ == "__main__":
    main()
