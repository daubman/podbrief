"""Replay production freshness_batch prompts through the M5 judge and compare
per-story verdicts against the hand labels written to disk before this ran.

Usage (inside the podbrief container):
    python3 scripts/judge_validation_freshness.py /tmp/labels.json /tmp/judge_out.json

The judge replays each example's byte-identical input_text at temperature 0 -
the exact question production asked. Labels compare on the per-story verdict:
idx in fresh_indices -> fresh, else stale.
"""
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, "/app")

from sqlalchemy import text  # noqa: E402
from models.db import get_session  # noqa: E402
from scripts.lib_endpoint import task_lm_base, task_lm_headers  # noqa: E402


def judge_call(base, model, prompt, timeout=600, retries=3):
    effort = os.getenv("JUDGE_REASONING", "").strip()
    if effort:
        # Light-reasoning path (gpt-oss style): no prefill, the model thinks
        # briefly in reasoning_content then answers. A different judge than
        # the snap-mode prefill - the point of running both is to measure
        # whether deliberation changes the verdicts.
        messages = [{"role": "user", "content": prompt}]
        extra = {"reasoning_effort": effort, "max_tokens": 6000}
    else:
        # Assistant prefill forces an immediate answer: without it Qwen
        # reasons ~7k+ tokens (unbounded - truncation risk at any budget),
        # with it the call is ~10s. This is a different judge than the
        # deliberating one - the validation exists to measure whether the
        # fast path is good enough.
        messages = [
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": "{\"fresh_indices\": [",
             "prefix": True},
        ]
        extra = {"max_tokens": 500}
    body = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": 0,
        **extra,
    }).encode()
    req = urllib.request.Request(
        f"{base}/v1/chat/completions", data=body,
        headers=task_lm_headers())
    last = None
    for attempt in range(retries):
        t0 = time.time()
        try:
            resp = json.load(urllib.request.urlopen(req, timeout=timeout))
            break
        except Exception as e:
            last = e
            print(f"[judge] attempt {attempt+1} failed: {e}", flush=True)
            time.sleep(10)
    else:
        raise last
    dt = time.time() - t0
    msg = resp["choices"][0]["message"]
    out = msg.get("content") or msg.get("reasoning_content") or ""
    usage = resp.get("usage", {})
    return out, dt, usage


def parse_fresh_indices(text):
    # Strict: the prefill guarantees clean JSON. A regex fallback over prose
    # once matched bracketed numbers inside reasoning narration and scored
    # them as verdicts - garbage that looked like data.
    try:
        d = json.loads(text)
    except Exception:
        # content arrives prefixed by our partial: '{"fresh_indices": ['
        try:
            d = json.loads('{"fresh_indices": [' + text)
        except Exception:
            return None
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
    model = os.getenv("DSPY_JUDGE_MODEL", "qwen3.8-27b")
    print(f"[judge] {model} at {base}")

    needed_ids = sorted({v["example_id"] for v in labels.values()})
    s = get_session()
    prompts = {}
    for r in s.execute(text(
            "SELECT id, input_text, output_text, metadata_json FROM llm_examples "
            f"WHERE id IN ({','.join(map(str, needed_ids))})")):
        prompts[r[0]] = {"input": r[1], "output": r[2],
                         "meta": r[3] if isinstance(r[3], dict) else json.loads(r[3])}
    s.close()

    judge_fresh = {}   # example_id -> set(fresh idx) or None
    call_stats = []
    raw_path = out_path.replace(".json", "-raw.jsonl")
    with open(raw_path, "w") as raw:
        for eid in needed_ids:
            prompt = prompts[eid]["input"]
            out, dt, usage = judge_call(base, model, prompt)
            raw.write(json.dumps({"example_id": eid, "out": out}) + "\n")
            raw.flush()
            fi = parse_fresh_indices(out)
            judge_fresh[eid] = fi
            call_stats.append({"example_id": eid, "secs": round(dt, 1),
                               "completion_tokens": usage.get("completion_tokens"),
                               "malformed": fi is None})
            print(f"[judge] example {eid}: {dt:.1f}s, "
                  f"{len(fi) if fi is not None else 'MALFORMED'} fresh indices",
                  flush=True)
            time.sleep(1)

    rows, agree, disagree, malformed = [], 0, 0, 0
    for k, lab in sorted(labels.items(), key=lambda kv: int(kv[0])):
        eid, idx = lab["example_id"], lab["idx"]
        fi = judge_fresh.get(eid)
        if fi is None:
            malformed += 1
            verdict = "MALFORMED"
            ok = None
        else:
            jv = "FRESH" if idx in fi else "STALE"
            ok = (jv == lab["hand"])
            verdict = jv
            if ok:
                agree += 1
            else:
                disagree += 1
        rows.append({"k": k, "example_id": eid, "idx": idx,
                     "title": lab["title"], "hand": lab["hand"],
                     "judge": verdict, "agree": ok,
                     "why": lab.get("why", "")})

    scored = agree + disagree
    result = {
        "model": model, "base": base,
        "n_labeled": len(labels), "scored": scored,
        "malformed_items": malformed,
        "agree": agree, "disagree": disagree,
        "agreement": round(agree / scored, 4) if scored else None,
        "direction": {
            "judge_fresh_hand_stale": sum(1 for r in rows
                if r["judge"] == "FRESH" and r["hand"] == "STALE"),
            "judge_stale_hand_fresh": sum(1 for r in rows
                if r["judge"] == "STALE" and r["hand"] == "FRESH"),
        },
        "call_stats": call_stats,
        "rows": rows,
    }
    with open(out_path, "w") as f:
        json.dump(result, f, indent=1)
    print(f"[judge] agreement {agree}/{scored} = {result['agreement']}, "
          f"direction {result['direction']}, malformed {malformed}")


if __name__ == "__main__":
    main()
