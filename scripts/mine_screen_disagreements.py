#!/usr/bin/env python3
"""Analyze, categorize, and promote screening disagreements from overnight M5 runs.

The overnight screen (scripts/overnight_screen.py) outputs JSONL records with
verdict='agree' or 'suspect'. This script analyzes the suspect disagreements,
separates retrieval errors (bad priors) from genuine prompt failures, and
enables promoting verified examples to LLMExample.label to unblock DSPy preflight.

Usage:
    python3 scripts/mine_screen_disagreements.py --file /app/data/screen_freshness.jsonl --summary
    python3 scripts/mine_screen_disagreements.py --file /app/data/screen_freshness.jsonl --list 10
    python3 scripts/mine_screen_disagreements.py --file /app/data/screen_freshness.jsonl --promote-stale-leaks --dry-run
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load_records(path):
    if not os.path.exists(path):
        sys.exit(f"File not found: {path}")
    records = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except Exception:
                continue
    return records


def detect_job(records):
    """Infer whether the records are freshness or dedup screening."""
    if not records:
        return "freshness"
    sample = records[0]
    if "screen_says_duplicate" in sample or "production_merged" in sample:
        return "dedup"
    if "screen_says_fresh" in sample or "production_said_fresh" in sample:
        return "freshness"
    return "unknown"


def categorize_disagreements(records, job=None):
    if not job or job == "auto":
        job = detect_job(records)

    suspects = [r for r in records if r.get("verdict") == "suspect"]

    if job == "dedup":
        false_merges = []   # prod merged, screen says separate
        false_splits = []   # prod separate, screen says duplicate
        other_suspects = []
        for r in suspects:
            merged = r.get("production_merged")
            screen_dup = r.get("screen_says_duplicate")
            if merged is True and screen_dup is False:
                false_merges.append(r)
            elif merged is False and screen_dup is True:
                false_splits.append(r)
            else:
                other_suspects.append(r)
        return {
            "job": "dedup",
            "total": len(records),
            "suspects": len(suspects),
            "false_merges": false_merges,
            "false_splits": false_splits,
            "other": other_suspects,
        }

    stale_leaks = []         # prod said fresh (narrated), screen said stale
    over_exclusions = []     # prod said stale (dropped), screen said fresh
    other_suspects = []

    for r in suspects:
        prod = r.get("production_said_fresh")
        screen = r.get("screen_says_fresh")
        if prod is True and screen is False:
            stale_leaks.append(r)
        elif prod is False and screen is True:
            over_exclusions.append(r)
        else:
            other_suspects.append(r)

    # Subdivide over-exclusions into distinct events vs updates to same event
    diff_event = [r for r in over_exclusions if not r.get("same_event")]
    same_event_update = [r for r in over_exclusions if r.get("same_event") and r.get("must_update")]

    return {
        "job": "freshness",
        "total": len(records),
        "suspects": len(suspects),
        "stale_leaks": stale_leaks,
        "over_exclusions": over_exclusions,
        "diff_event": diff_event,
        "same_event_update": same_event_update,
        "other": other_suspects,
    }


def print_summary(cat):
    total = cat["total"]
    sus = cat["suspects"]
    pct = 100 * sus / max(total, 1)

    print("=" * 65)
    print(f"SCREEN DISAGREEMENT SUMMARY ({cat.get('job', 'unknown').upper()}): {sus}/{total} ({pct:.1f}%) suspect")
    print("=" * 65)

    if cat.get("job") == "dedup":
        fm = len(cat["false_merges"])
        fs = len(cat["false_splits"])
        print(f"1. False Merges (Prod=Merged, Screen=Separate)       : {fm:5d} ({100*fm/max(sus,1):.1f}%)")
        print(f"2. False Splits (Prod=Separate, Screen=Duplicate)   : {fs:5d} ({100*fs/max(sus,1):.1f}%)")
        print("=" * 65)
        return

    leaks = len(cat["stale_leaks"])
    over = len(cat["over_exclusions"])
    diff = len(cat["diff_event"])
    upd = len(cat["same_event_update"])

    print(f"1. Potential Stale Leaks (Prod=Fresh, Screen=Stale) : {leaks:5d} ({100*leaks/max(sus,1):.1f}%)")
    print(f"2. Over-Exclusions (Prod=Stale, Screen=Fresh)       : {over:5d} ({100*over/max(sus,1):.1f}%)")
    print(f"   - Completely Different Specific Event            : {diff:5d} ({100*diff/max(over,1):.1f}%)")
    print(f"   - Same Event but Load-Bearing Update             : {upd:5d} ({100*upd/max(over,1):.1f}%)")
    print("=" * 65)


def list_examples(cat, limit=10):
    job = cat.get("job")
    if job == "dedup":
        print(f"\n--- Top {limit} False Merges (Prod=Merged, Screen=Separate) ---")
        for r in cat["false_merges"][:limit]:
            print(f"\n[Ex #{r.get('example_id')}]")
            print(f"  A:      {r.get('a', '')[:80]} ({r.get('a_topic')})")
            print(f"  B:      {r.get('b', '')[:80]} ({r.get('b_topic')})")
            print(f"  Why:    {r.get('reason', '')[:120]}")

        print(f"\n--- Top {limit} False Splits (Prod=Separate, Screen=Duplicate) ---")
        for r in cat["false_splits"][:limit]:
            print(f"\n[Ex #{r.get('example_id')}]")
            print(f"  A:      {r.get('a', '')[:80]} ({r.get('a_topic')})")
            print(f"  B:      {r.get('b', '')[:80]} ({r.get('b_topic')})")
            print(f"  Why:    {r.get('reason', '')[:120]}")
        return

    print(f"\n--- Top {limit} Stale Leak Candidates (Prod=Fresh, Screen=Stale) ---")
    for r in cat["stale_leaks"][:limit]:
        print(f"\n[Ex #{r.get('example_id')}] {r.get('title')[:80]}")
        print(f"  Topic: {r.get('topic')} | Days: {r.get('days')}")
        print(f"  Prior: {r.get('corrected_prior', '')[:80]}")
        print(f"  Why:   {r.get('reason', '')[:120]}")

    print(f"\n--- Top {limit} Over-Exclusion Candidates (Prod=Stale, Screen=Fresh) ---")
    for r in cat["over_exclusions"][:limit]:
        tag = "DIFFERENT EVENT" if not r.get("same_event") else "FACTUAL UPDATE"
        print(f"\n[{tag} Ex #{r.get('example_id')}] {r.get('title')[:80]}")
        print(f"  Topic: {r.get('topic')} | Days: {r.get('days')}")
        print(f"  Prior: {r.get('corrected_prior', '')[:80]}")
        print(f"  Why:   {r.get('reason', '')[:120]}")


def promote_labels(examples, label_fresh=None, label_verdict=None, dry_run=True):
    from models.db import get_session, LLMExample
    s = get_session()
    promoted = 0
    try:
        for r in examples:
            ex_id = r.get("example_id")
            if not ex_id:
                continue
            ex = s.query(LLMExample).filter_by(id=ex_id).first()
            if not ex or ex.label is not None:
                continue
            if label_verdict is not None:
                # Direct string label like 'bad' or 'good'
                if not dry_run:
                    ex.label = label_verdict
                    ex.label_source = "admin_verdict"
            else:
                label_data = {
                    "fresh": label_fresh,
                    "source": "m5_screen_consensus",
                    "same_event": r.get("same_event"),
                    "must_update": r.get("must_update"),
                    "reason": r.get("reason"),
                }
                if not dry_run:
                    ex.label = json.dumps(label_data)
            promoted += 1
        if not dry_run:
            s.commit()
            print(f"Successfully committed {promoted} labels to LLMExample table.")
        else:
            print(f"Dry run: would have labeled {promoted} rows.")
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser(description="Mine and promote screening disagreements")
    ap.add_argument("--file", default="/app/data/screen_freshness.jsonl",
                    help="Path to screen output JSONL")
    ap.add_argument("--job", choices=["auto", "freshness", "dedup"], default="auto",
                    help="Type of screening job (auto-detected if omitted)")
    ap.add_argument("--summary", action="store_true", help="Print summary counts")
    ap.add_argument("--list", type=int, default=0, help="Print N sample examples")
    ap.add_argument("--promote-stale-leaks", action="store_true",
                    help="Promote verified stale leak candidates (fresh=False) to LLMExample.label")
    ap.add_argument("--promote-over-exclusions", action="store_true",
                    help="Promote verified genuine updates/different events (fresh=True) to LLMExample.label")
    ap.add_argument("--dry-run", action="store_true", default=False,
                    help="Preview label promotions without writing to DB")
    a = ap.parse_args()

    # Fallback to local data dir if run outside container
    if not os.path.exists(a.file) and a.file.startswith("/app/"):
        local_alt = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 a.file[len("/app/"):])
        if os.path.exists(local_alt):
            a.file = local_alt

    records = load_records(a.file)
    cat = categorize_disagreements(records, job=a.job)

    if a.summary or (not a.list and not a.promote_stale_leaks and not a.promote_over_exclusions):
        print_summary(cat)

    if a.list > 0:
        list_examples(cat, a.list)

    if a.promote_stale_leaks:
        promote_labels(cat["stale_leaks"], label_fresh=False, dry_run=a.dry_run)

    if a.promote_over_exclusions:
        promote_labels(cat["over_exclusions"], label_fresh=True, dry_run=a.dry_run)


if __name__ == "__main__":
    main()
