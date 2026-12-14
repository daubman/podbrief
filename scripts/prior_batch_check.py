#!/usr/bin/env python3
"""Does the BATCH prior gate agree with the per-pair form that carries the labels?

The 92.9% hand agreement was earned by a signature that judges ONE pair.
Production would judge a BATCH, to bound cost. Deploying the batch form on the
strength of the per-pair measurement is exactly the substitution documented as
the root cause of every offline win here that failed to reproduce - so it is
measured instead of assumed, over the SAME 179 pairs.

Reports batch-vs-per-pair agreement, and batch-vs-HAND on the 30 pairs labelled
blind. If batch-vs-hand falls materially below the per-pair 92.9%, the batch form
is not usable and the gate runs one pair at a time at 4.4s each.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

JUDGED = "/app/data/prior_judged.jsonl"
HAND = "/app/data/prior_hand_labels.json"
OUT = "/app/data/prior_batch.jsonl"


def main():
    import httpx

    from pipeline.prior_gate import BATCH, PROMPT, SCHEMA, _render
    from lib_endpoint import task_lm_base, task_lm_headers, task_lm_model
    base = task_lm_base()
    if not base:
        sys.exit("run on the M5")
    rows = [json.loads(x) for x in open(JUDGED)]
    verdicts = {}
    for start in range(0, len(rows), BATCH):
        chunk = rows[start:start + BATCH]
        body = {"model": task_lm_model(), "temperature": 0, "max_tokens": 600,
                "reasoning_effort": "none",
                "messages": [{"role": "user",
                              "content": PROMPT.format(pairs=_render(chunk))}],
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": "v", "strict": True, "schema": SCHEMA}}}
        try:
            m = httpx.post(f"{base}/v1/chat/completions", json=body, headers=task_lm_headers(),
                           timeout=600).json()["choices"][0]["message"]
            idx = set(json.loads(m.get("content") or m.get("reasoning_content")
                                 or "{}").get("continues_indices") or [])
        except Exception as e:
            print(f"   chunk {start} failed: {e}")
            continue
        for i, r in enumerate(chunk):
            verdicts[r["story_id"]] = "CONTINUES" if i in idx else "SEPARATE"
        print(f"   {min(start+BATCH, len(rows))}/{len(rows)}")

    both = [r for r in rows if r["story_id"] in verdicts]
    if not both:
        sys.exit("no chunk returned a verdict - nothing to compare")
    agree = sum(1 for r in both if verdicts[r["story_id"]] == r["verdict"])
    bsep = sum(1 for r in both if verdicts[r["story_id"]] == "SEPARATE")
    psep = sum(1 for r in both if r["verdict"] == "SEPARATE")
    print("=" * 64)
    print(f"batch vs per-pair: {agree}/{len(both)} agree "
          f"({100*agree/max(len(both),1):.1f}%)")
    print(f"  SEPARATE rate  per-pair {100*psep/max(len(both),1):.1f}%   "
          f"batch {100*bsep/max(len(both),1):.1f}%")

    if os.path.exists(HAND):
        hand = json.load(open(HAND))
        hb = [r for r in both if str(r["story_id"]) in hand]
        ha = sum(1 for r in hb if verdicts[r["story_id"]] == hand[str(r["story_id"])])
        pa = sum(1 for r in hb if r["verdict"] == hand[str(r["story_id"])])
        print(f"\nagainst the {len(hb)} BLIND hand labels:")
        print(f"  per-pair {pa}/{len(hb)} ({100*pa/max(len(hb),1):.1f}%)")
        print(f"  batch    {ha}/{len(hb)} ({100*ha/max(len(hb),1):.1f}%)")
        print("\n  " + ("batch is usable" if hb and ha >= pa - 2 else
                        "BATCH IS WORSE - run one pair at a time"))
    with open(OUT, "w") as f:
        for r in both:
            f.write(json.dumps({**r, "batch_verdict": verdicts[r["story_id"]]}) + "\n")


if __name__ == "__main__":
    main()
