#!/usr/bin/env python3
"""Head-to-head A/B on REAL production batches. The only test that has ever
caught a relevance regression.

Why this exists, and why it is a committed script rather than something written
into /tmp each time:

  - Every DSPy signature judges ONE story; production judges a BATCH of 60-100
    and returns exclude_indices. An offline win on the single-story signature is
    not evidence about production. The relevance candidate of 2026-09-05 won
    +11.2pp on val and +12.5pp on a 160-example holdout, then excluded 18% of a
    real batch against the baseline's 10% and removed real_estate - a SUBSCRIBED
    topic - from an episode entirely.
  - The label metric cannot see over-exclusion, because a short episode is not a
    labelled error. Only a head-to-head on the same real stories can.
  - Two ad-hoc runs of this comparison were lost because they lived in /tmp and
    the process did not survive. A measurement you cannot re-run is not a
    measurement.

Ground truth is deliberately NOT taken from output_text. That is what production
ANSWERED, and grading against it makes the objective "reproduce the previous
prompt" - relevance returned +0.0pp against a 79.9% baseline, run after run, for
exactly that reason. What this reports instead is the DISAGREEMENT SET: which
stories each arm uniquely drops, printed with titles so they can be judged by
hand. That is the artifact that caught the real_estate pathology.

Runs on the M5 (DSPY_TASK_LM_BASE_URL), never the server's own llama.cpp, so it
does not contend with a live pipeline. It must serve the SAME model production
does or the measurement stops transferring.

Usage:
    python3 scripts/batch_ab.py --prompt relevance --n 8
    python3 scripts/batch_ab.py --prompt relevance --n 8 --candidate cand.txt
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib_endpoint import task_lm_headers, task_lm_model  # noqa: E402

BATCH_SHAPED = {
    # prompt_key -> (output field holding the chosen indices, metadata list key)
    "relevance": ("exclude_indices", "stories"),
    # Production logs freshness in BOTH forms: per-story rows under "freshness"
    # for the DSPy signature, and the batch under "freshness_batch" for replay.
    # Only the batch form answers production's actual question.
    "freshness_batch": ("fresh_indices", "candidates"),
}

# The log key is not always the registry slot: freshness is logged twice, as
# per-story "freshness" rows for the DSPy signature and as "freshness_batch" for
# replay, but only "freshness" exists in prompt_registry. Looking up the log key
# returned None and every batch was skipped with "baseline text not found".
REGISTRY_SLOT = {
    "freshness_batch": "freshness",
}


def _endpoint():
    """The M5, or whatever DSPY_TASK_LM_BASE_URL points at. Never the server."""
    raw = os.getenv("DSPY_TASK_LM_BASE_URL", "").strip()
    if not raw:
        sys.exit("DSPY_TASK_LM_BASE_URL is unset. Refusing to run: falling back "
                 "to the server's llama.cpp would contend with the pipeline.")
    import httpx
    for cand in [c.strip().rstrip("/") for c in raw.split(",") if c.strip()]:
        try:
            if httpx.get(f"{cand}/health", timeout=6).status_code == 200:
                return cand
        except Exception:
            continue
    sys.exit(f"No candidate endpoint in {raw!r} answered /health.")


def load_batches(prompt_key, n):
    """Real logged batches, newest first. Returns (input_text, stories, logged)."""
    from models.db import LLMExample, get_session
    _, list_key = BATCH_SHAPED[prompt_key]
    s = get_session()
    try:
        rows = (s.query(LLMExample)
                 .filter(LLMExample.prompt_key == prompt_key)
                 .order_by(LLMExample.id.desc()).limit(600).all())
        out = []
        for r in rows:
            meta = r.metadata_json or {}
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    continue
            items = meta.get(list_key) or []
            # A single-story row is the WRONG shape for this harness - that is
            # the whole point of it. Skip rather than silently measure the easy
            # task.
            if len(items) < 20 or not r.input_text:
                continue
            try:
                logged = json.loads(r.output_text or "{}")
            except Exception:
                logged = {}
            out.append((r.input_text, items, logged))
            if len(out) >= n:
                break
        return out
    finally:
        s.close()


def run_arm(endpoint, prompt, field, valid_idx, temperature=0.7):
    """One batch through one arm. Returns a set of chosen indices, or None.

    `valid_idx` is the set of idx values the batch actually offered. It is NOT
    range(len(items)): relevance numbers its candidates 0..n-1, but freshness
    passes GLOBAL indices, so a 50-story freshness batch legitimately answers
    with 148, 150, 151. Guarding on range(n) silently discarded every one of
    them and reported 2.5% fresh against production's logged 38% - which looked
    like the M5 disagreeing with production and was entirely this harness.
    """
    import httpx
    schema = {
        "type": "object",
        "properties": {field: {"type": "array", "items": {"type": "integer"}}},
        "required": [field],
    }
    # Mirror pipeline.llm.llm_complete_json EXACTLY. A harness that calls the
    # model differently from production measures a different thing: dropping
    # "strict" and reasoning_effort here produced an empty content field on
    # every request and looked like a dead endpoint.
    body = {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 1500,
        "temperature": temperature,
        "reasoning_effort": "none",
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "response", "strict": True, "schema": schema},
        },
    }
    try:
        r = httpx.post(f"{endpoint}/v1/chat/completions", json=body, headers=task_lm_headers(), timeout=900)
        r.raise_for_status()
        data = r.json()
        choice = data["choices"][0]["message"]
        content = choice.get("content", "")
        # The model may put the answer in reasoning_content. Production handles
        # this; so must we, or a valid answer reads as a parse failure.
        if not content and choice.get("reasoning_content"):
            content = choice["reasoning_content"]
        content = re.sub(r"<think>.*?</think>", "", content or "", flags=re.S).strip()
        if data["choices"][0].get("finish_reason") == "length":
            print("    arm hit max_tokens - answer truncated, not comparable")
            return None
        idx = json.loads(content).get(field, [])
        # Guard against an out-of-range index rather than letting it silently
        # shift the disagreement set.
        return {i for i in idx if isinstance(i, int) and i in valid_idx}
    except Exception as e:
        print(f"    arm failed: {str(e)[:120]}")
        return None


def swap_anchor(input_text, anchor, replacement):
    """Replace an arbitrary verbatim span of the logged prompt.

    The registry's "instruction" mode only lets a candidate replace the
    PREAMBLE, which is spliced before the data section. But the rules that
    actually conflict live in the body production owns - the relevance filter
    says both "exclude foreign domestic issues with no global impact" and "keep
    stories newsworthy even if disturbing (mass events, disasters)", and no
    preamble can remove either.

    Measured three times now, adding a clarifying rule makes the model more
    conservative overall rather than more discriminating, so the experiment
    worth running is REMOVAL. This makes removal testable. Refuses when the
    anchor is not present verbatim, rather than testing an unknown prompt.
    """
    if not anchor or anchor not in input_text:
        return None
    return input_text.replace(anchor, replacement, 1)


def swap_instruction(input_text, prompt_key, candidate):
    """Replace the baseline instruction block inside a logged prompt.

    Production owns the data section and the output schema; only the
    instruction text is under test. If the baseline is not found verbatim we
    refuse rather than testing a prompt that differs in an unknown way.
    """
    from pipeline.prompt_registry import baseline_for
    base = baseline_for(REGISTRY_SLOT.get(prompt_key, prompt_key))
    if not base or base not in input_text:
        return None
    return input_text.replace(base, candidate, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="relevance", choices=sorted(BATCH_SHAPED))
    ap.add_argument("--n", type=int, default=8, help="how many real batches")
    ap.add_argument("--candidate", help="file with replacement instruction text")
    ap.add_argument("--anchor-file",
                    help="file whose contents are found VERBATIM in the logged "
                         "prompt and replaced by --replacement-file (empty file "
                         "= delete the rule). Use this to test REMOVING a rule; "
                         "--candidate can only replace the preamble.")
    ap.add_argument("--replacement-file",
                    help="text to substitute for --anchor-file; omit to delete")
    ap.add_argument("--self-check", action="store_true",
                    help="run the BASELINE against ITSELF to measure the noise "
                         "floor. Production runs at temperature 0.7, so a single "
                         "run per arm is not a measurement - any A/B difference "
                         "smaller than this spread is indistinguishable from noise.")
    ap.add_argument("--temp", type=float, default=0.7,
                    help="sampling temperature. Production hardcodes 0.7 in "
                         "llm_complete_json, which is why the default is 0.7 "
                         "and not 0 - the harness must match production.")
    args = ap.parse_args()

    field, _ = BATCH_SHAPED[args.prompt]
    endpoint = _endpoint()
    print(f"endpoint: {endpoint}  temperature: {args.temp}")

    batches = load_batches(args.prompt, args.n)
    if not batches:
        sys.exit(f"No batch-shaped {args.prompt} examples found.")
    print(f"{len(batches)} real batches\n")

    candidate_text = None
    if args.candidate:
        candidate_text = open(args.candidate).read().strip()
    anchor_text = replacement_text = None
    if args.anchor_file:
        anchor_text = open(args.anchor_file).read().strip("\n")
        replacement_text = (open(args.replacement_file).read().strip("\n")
                            if args.replacement_file else "")
        candidate_text = candidate_text or "(anchor swap)"

    tot_a = tot_b = tot_items = 0
    only_a, only_b = [], []
    for k, (input_text, items, logged) in enumerate(batches, 1):
        n = len(items)
        if args.self_check:
            prompt_b = input_text
        elif anchor_text is not None:
            prompt_b = swap_anchor(input_text, anchor_text, replacement_text)
        elif candidate_text:
            prompt_b = swap_instruction(input_text, args.prompt, candidate_text)
        else:
            prompt_b = None
        if (candidate_text or anchor_text) and not args.self_check and prompt_b is None:
            print(f"  [{k}] SKIP - baseline text not found verbatim in the log")
            continue

        valid = {c.get("idx") for c in items if isinstance(c, dict)
                 and isinstance(c.get("idx"), int)} or set(range(n))
        a = run_arm(endpoint, input_text, field, valid, args.temp)
        if a is None:
            continue
        b = run_arm(endpoint, prompt_b, field, valid, args.temp) if prompt_b else None

        tot_items += n
        tot_a += len(a)
        line = f"  [{k}/{len(batches)}] n={n:3d}  A={len(a):3d} ({100*len(a)/n:4.1f}%)"
        if b is not None:
            tot_b += len(b)
            line += f"  B={len(b):3d} ({100*len(b)/n:4.1f}%)"
            by_idx = {c.get("idx"): c for c in items if isinstance(c, dict)}
            for i in sorted(a - b):
                only_a.append(by_idx.get(i) or {"title": f"idx {i}"})
            for i in sorted(b - a):
                only_b.append(by_idx.get(i) or {"title": f"idx {i}"})
        # The logged answer is shown for context ONLY - it is not ground truth.
        if isinstance(logged, dict) and field in logged:
            line += f"  [logged {len(logged[field])}]"
        print(line)

    print("\n" + "=" * 68)
    print(f"stories judged: {tot_items}")
    print(f"  arm A (baseline)  chose {tot_a:4d}  ({100*tot_a/max(tot_items,1):.1f}%)")
    if candidate_text or args.self_check:
        who = "IDENTICAL prompt" if args.self_check else "candidate"
        print(f"  arm B ({who}) chose {tot_b:4d}  ({100*tot_b/max(tot_items,1):.1f}%)")
        if args.self_check:
            churn = len(only_a) + len(only_b)
            print(f"\n  NOISE FLOOR: {churn} of {tot_items} stories ({100*churn/max(tot_items,1):.1f}%) "
                  f"flipped between two runs of the SAME prompt.")
            print("  Any A/B gap below this is not evidence.")
            return
        print("\nDISAGREEMENTS - judge these by hand; the rate alone is not a verdict.")
        print(f"\n  Only A chose ({len(only_a)}):")
        for it in only_a[:25]:
            print(f"    [{it.get('topic','?'):<22}] {str(it.get('title',''))[:70]}")
        print(f"\n  Only B chose ({len(only_b)}):")
        for it in only_b[:25]:
            print(f"    [{it.get('topic','?'):<22}] {str(it.get('title',''))[:70]}")
        print("\nA candidate that drops MORE, or that drops a SUBSCRIBED topic, is")
        print("worse in production however well it scored on a holdout.")


if __name__ == "__main__":
    main()
