"""Per-story freshness judging: production's own prompt at batch size 1.

The batch judges failed validation (58%, 45%, 81%, 72% across four paths).
The label the campaign needs is per-story though - so ask the same question
with a one-story candidate list: identical instruction, identical coverage
block, only N changes.

Usage (inside the podbrief container):
    DSPY_JUDGE_MODEL=gpt-oss-120b python3 -u scripts/judge_validation_perstory.py \
        /tmp/labels.json /tmp/judge_out_perstory.json
"""
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, "/app")

from sqlalchemy import text  # noqa: E402
from models.db import get_session  # noqa: E402
from scripts.lib_endpoint import task_lm_base, task_lm_headers  # noqa: E402


def call(base, model, prompt, timeout=300, retries=3):
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": "{\"fresh_indices\": [",
             "prefix": True},
        ],
        "temperature": 0,
        "max_tokens": 500,
    }).encode()
    req = urllib.request.Request(
        f"{base}/v1/chat/completions", data=body,
        headers=task_lm_headers())
    last = None
    for attempt in range(retries):
        try:
            t0 = time.time()
            resp = json.load(urllib.request.urlopen(req, timeout=timeout))
            msg = resp["choices"][0]["message"]
            return (msg.get("content") or msg.get("reasoning_content") or "",
                    round(time.time() - t0, 1))
        except Exception as e:
            last = e
            print(f"  [call] attempt {attempt+1} failed: {e}", flush=True)
            time.sleep(8)
    raise last


def split_prompt(input_text):
    m = re.search(r"\nStories:\s*\n?(\[.*\])\s*$", input_text, re.S)
    if not m:
        return None, None
    try:
        return input_text[:m.start()], json.loads(m.group(1))
    except Exception:
        return None, None


def parse_fresh(text):
    for cand in (text, '{"fresh_indices": [' + text):
        try:
            d = json.loads(cand)
        except Exception:
            continue
        if isinstance(d, dict):
            return set(int(i) for i in d.get("fresh_indices", []))
        if isinstance(d, list):
            return set(int(i) for i in d)
    return None


def main():
    labels_path, out_path = sys.argv[1], sys.argv[2]
    labels = json.load(open(labels_path))["labels"]

    base = task_lm_base()
    if not base:
        raise SystemExit("no M5 endpoint reachable")
    model = os.getenv("DSPY_JUDGE_MODEL", "gpt-oss-120b")
    print(f"[judge-1] {model} at {base}", flush=True)

    needed_ids = sorted({v["example_id"] for v in labels.values()})
    s = get_session()
    prompts = {}
    for r in s.execute(text(
            "SELECT id, input_text FROM llm_examples "
            f"WHERE id IN ({','.join(map(str, needed_ids))})")):
        head, stories = split_prompt(r[1])
        prompts[r[0]] = (head, {c.get("idx"): c for c in (stories or [])})
    s.close()

    rows = []
    agree = dis = malformed = 0
    for k, lab in sorted(labels.items(), key=lambda kv: int(kv[0])):
        eid, idx = lab["example_id"], lab["idx"]
        head, cands = prompts.get(eid, (None, {}))
        cand = cands.get(idx)
        if head is None or cand is None:
            rows.append({"k": k, "example_id": eid, "idx": idx,
                         "hand": lab["hand"], "judge": "NO_CAND",
                         "agree": None, "why": lab.get("why", "")})
            continue
        prompt = f"{head}\nStories:\n{json.dumps([cand], indent=1)}"
        out, secs = call(base, model, prompt)
        fi = parse_fresh(out)
        if fi is None:
            malformed += 1
            jv, ok = "MALFORMED", None
        else:
            jv = "FRESH" if idx in fi else "STALE"
            ok = jv == lab["hand"]
            if ok:
                agree += 1
            else:
                dis += 1
        rows.append({"k": k, "example_id": eid, "idx": idx,
                     "title": lab["title"], "hand": lab["hand"],
                     "judge": jv, "agree": ok, "secs": secs,
                     "why": lab.get("why", "")})
        print(f"[judge-1] {k}: {jv} hand={lab['hand']} ({secs}s)", flush=True)

    scored = agree + dis
    result = {
        "model": model, "base": base, "mode": "per-story snap prefill",
        "n_labeled": len(labels), "scored": scored,
        "malformed_items": malformed,
        "agree": agree, "disagree": dis,
        "agreement": round(agree / scored, 4) if scored else None,
        "direction": {
            "judge_fresh_hand_stale": sum(1 for r in rows
                if r["judge"] == "FRESH" and r["hand"] == "STALE"),
            "judge_stale_hand_fresh": sum(1 for r in rows
                if r["judge"] == "STALE" and r["hand"] == "FRESH"),
        },
        "rows": rows,
    }
    with open(out_path, "w") as f:
        json.dump(result, f, indent=1)
    print(f"[judge-1] agreement {agree}/{scored} = {result['agreement']}, "
          f"direction {result['direction']}, malformed {malformed}", flush=True)


if __name__ == "__main__":
    main()
