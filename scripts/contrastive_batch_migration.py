"""Contrastive validation for batch-native signature migrations.

Question answered: does asking production's OWN prompt at full batch size give
the same per-story answers as asking it one slice at a time? If yes, the
existing labeled pools (collected per-story / per-pair) still describe the
right task under a batch-native signature, and the slot can be un-skipped
without fresh labels. If no, batching changes the answer and the migration
needs its own labels.

Design (the Harness note's Propose-Probe-Compose):
  scorer: production batch prompt (N~20 stories) -> per-story scores; replay
          the SAME prompt with a 1-story list. Compare score and better_topic
          per story.
  dedup:  production batch prompt -> groups; replay the SAME prompt with a
          2-story list for each sampled pair. Compare same-group verdicts.

Both paths run the task model (gemma4-26b, production's weights) - this is
a fidelity question, not a family-independence one.

Usage (inside the container):
    python3 -u /tmp/contrastive_batch_migration.py /tmp/contrast_out.json
"""
import json
import random
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, "/app")

from sqlalchemy import text  # noqa: E402
from models.db import get_session  # noqa: E402
from scripts.lib_endpoint import task_lm_base, task_lm_headers  # noqa: E402

MODEL = "gemma4-26b"
SCORE_TOL = 0.15
MAX_PAIRS_PER_BATCH = 24
MAX_STORIES_PER_BATCH = 12

# The schemas production enforces by grammar. Without them the model answers
# the same prompt in markdown ("**Group 1** - idx: 25 ...") and the replay
# measures a format difference, not a batching effect.
CLUSTER_SCHEMA = {
    "type": "object",
    "properties": {
        "groups": {"type": "array",
                   "items": {"type": "array",
                             "items": {"type": "integer"}}}},
    "required": ["groups"],
}
ENRICHMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "stories": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "score": {"type": "number"},
                "entities": {"type": "array", "items": {"type": "string"}},
                "summary": {"type": "string"},
                "duplicate_of": {"type": ["integer", "null"]},
                "better_topic": {"type": ["string", "null"]},
                "secondary_topic": {"type": ["string", "null"]},
                "entity_relationships": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"child": {"type": "string"},
                                   "parent": {"type": "string"},
                                   "type": {"type": "string"}},
                    "required": ["child", "parent"]}},
            },
            "required": ["id", "score", "entities", "summary",
                         "duplicate_of", "better_topic", "secondary_topic"]}},
    },
    "required": ["stories"],
}


BASE = task_lm_base()
if not BASE:
    raise SystemExit("no M5 endpoint reachable")


def call(prompt, max_tokens=3000, timeout=300, retries=3, schema=None):
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": max_tokens,
        # Without this the whole budget goes to reasoning_content and content
        # comes back empty (finish_reason=length) - silent garbage downstream.
        "reasoning_effort": "none",
    }
    if schema:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "out", "schema": schema, "strict": True}}
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"{BASE}/v1/chat/completions", data=body,
        headers=task_lm_headers())
    last = None
    for attempt in range(retries):
        try:
            t0 = time.time()
            resp = json.load(urllib.request.urlopen(req, timeout=timeout))
            ch = resp["choices"][0]
            msg = ch["message"]
            return {"text": msg.get("content") or "",
                    "finish": ch.get("finish_reason"),
                    "secs": round(time.time() - t0, 1)}
        except Exception as e:
            last = e
            print(f"  [call] attempt {attempt+1} failed: {e}", flush=True)
            time.sleep(8)
    raise last


def split_prompt(input_text):
    """Production prompts end 'Stories:\n<json list>'. Return (head, stories)."""
    m = re.search(r"\nStories:\s*\n?(\[.*\])\s*$", input_text, re.S)
    if not m:
        return None, None
    try:
        stories = json.loads(m.group(1))
    except Exception:
        return None, None
    return input_text[:m.start()], stories


def with_stories(head, stories):
    return f"{head}\nStories:\n{json.dumps(stories, indent=1)}"


def parse_json(text):
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group())
            except Exception:
                pass
        m = re.search(r"\[.*\]", text, re.S)
        if m:
            try:
                return json.loads(m.group())
            except Exception:
                pass
    return None


def norm_topic(v):
    return (v or "").strip().lower().replace(" ", "_").replace("&", "and")


# ---------------- scorer ----------------

def _story_entries(out):
    """Extract the per-story result list from a scorer call's parsed output."""
    if isinstance(out, list):
        return out
    if isinstance(out, dict):
        lst = out.get("stories")
        if isinstance(lst, list):
            return lst
        if "score" in out or "entities" in out:
            return [out]
    return []


def scorer_example(head, stories, meta):
    """Batch call + one call per sampled story."""
    b = call(with_stories(head, stories), max_tokens=7000,
             schema=ENRICHMENT_SCHEMA)
    bj = parse_json(b["text"])
    batch_parsed = bj is not None
    by_id = {str(s.get("id")): s for s in _story_entries(bj or {})
             if isinstance(s, dict)}
    by_idx = {str(s.get("idx")): s for s in _story_entries(bj or {})
              if isinstance(s, dict)}

    sample = stories if len(stories) <= MAX_STORIES_PER_BATCH else \
        random.Random(3).sample(stories, MAX_STORIES_PER_BATCH)

    def single(st):
        r = call(with_stories(head, [st]), max_tokens=1500,
                 schema=ENRICHMENT_SCHEMA)
        return st, parse_json(r["text"]), r["secs"], r["finish"], r["text"][:300]

    rows = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda t: single(t), sample))
    for pos, (st, out, secs, fin, raw) in enumerate(results):
        lst = _story_entries(out)
        sj = lst[0] if lst and isinstance(lst[0], dict) else {}
        bid = str(st.get("id"))
        bs = by_id.get(bid)
        join = "id" if bs else None
        if bs is None and st.get("idx") is not None:
            bs = by_idx.get(str(st.get("idx")))
            join = "idx" if bs else None
        if bs is None:
            entries = _story_entries(bj or {})
            bpos = next((i for i, x in enumerate(stories) if x is st), pos)
            if bpos < len(entries) and isinstance(entries[bpos], dict):
                bs, join = entries[bpos], "pos"
            else:
                bs = {}
        b_score, s_score = bs.get("score"), sj.get("score")
        row = {"id": bid, "title": st.get("title", "")[:70], "join": join,
               "batch_score": b_score, "single_score": s_score,
               "batch_topic": bs.get("better_topic"),
               "single_topic": sj.get("better_topic"),
               "single_finish": fin, "single_raw": raw if not sj else None,
               "score_ok": None, "topic_ok": None}
        if isinstance(b_score, (int, float)) and isinstance(s_score, (int, float)):
            row["dscore"] = abs(b_score - s_score)
            row["score_ok"] = row["dscore"] <= SCORE_TOL
        bt, stp = norm_topic(bs.get("better_topic")), norm_topic(sj.get("better_topic"))
        # null==null counts as agreement (both propose no correction) but is
        # reported separately from corrections-matched.
        row["topic_ok"] = (bt == stp)
        row["topic_corr"] = bool(bt or stp)  # a correction was proposed by >=1 side
        rows.append(row)
    return {"batch_secs": b["secs"], "batch_finish": b["finish"],
            "batch_parsed": batch_parsed,
            "batch_raw": b["text"][:400] if not batch_parsed else None,
            "rows": rows}


# ---------------- dedup ----------------

def _groups_of(out):
    gs = out.get("groups") if isinstance(out, dict) else out
    if not isinstance(gs, list):
        return []
    return [set(g) for g in gs if isinstance(g, list)]


def dedup_example(head, stories):
    """Batch call + one 2-story call per sampled pair."""
    bresp = call(with_stories(head, stories), max_tokens=1500,
                 schema=CLUSTER_SCHEMA)
    bj = parse_json(bresp["text"])
    groups = _groups_of(bj)

    idxs = [s.get("idx") for s in stories]
    by_idx = {s.get("idx"): s for s in stories}

    def same_group(a, b):
        return any(a in g and b in g for g in groups)

    pairs = []
    pos = [(a, b) for g in groups if len(g) > 1
           for i, a in enumerate(g) for b in list(g)[i + 1:]]
    neg = [(a, b) for i, a in enumerate(idxs) for b in idxs[i + 1:]
           if not same_group(a, b)]
    rng = random.Random(5)
    rng.shuffle(neg)
    pairs = pos + neg[:max(0, MAX_PAIRS_PER_BATCH - len(pos))]

    def pair_call(a, b):
        st = [by_idx[a], by_idx[b]]
        r = call(with_stories(head, st), max_tokens=400,
                 schema=CLUSTER_SCHEMA)
        gs = _groups_of(parse_json(r["text"]))
        together = any(a in g and b in g for g in gs)
        return a, b, together, r["finish"], r["text"][:200]

    rows = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for a, b, together, fin, raw in ex.map(lambda p: pair_call(*p), pairs):
            rows.append({"a": a, "b": b, "batch_same": same_group(a, b),
                         "pair_same": together, "pair_finish": fin,
                         "agree": same_group(a, b) == together,
                         "ta": by_idx[a].get("title", "")[:60],
                         "tb": by_idx[b].get("title", "")[:60]})
    return {"batch_secs": bresp["secs"], "batch_finish": bresp["finish"],
            "batch_parsed": bj is not None, "n_groups": len(groups),
            "rows": rows}


def main():
    out_path = sys.argv[1]
    only = sys.argv[2] if len(sys.argv) > 2 else None
    s = get_session()
    res = {}
    scorer_rows = []
    if only != "dedup":
        # --- scorer: batches of >=12 stories
        rows = s.execute(text(
            "SELECT id, input_text, metadata_json FROM llm_examples "
            "WHERE prompt_key='scorer' AND json_array_length(story_ids)>=12 "
            "ORDER BY id DESC LIMIT 200")).fetchall()
        rng = random.Random(11)
        rng.shuffle(rows)
        picked = rows[:8]
        print(f"[contrast] scorer: {len(picked)} examples")
        for r in picked:
            head, stories = split_prompt(r[1])
            if head is None:
                continue
            res_e = scorer_example(head, stories, r[2])
            scorer_rows.append({"example_id": r[0],
                                "batch_secs": res_e["batch_secs"],
                                "batch_finish": res_e["batch_finish"],
                                "batch_parsed": res_e["batch_parsed"],
                                "batch_raw": res_e["batch_raw"],
                                "rows": res_e["rows"]})
            print(f"[contrast] scorer ex {r[0]}: {len(res_e['rows'])} slices "
                  f"(batch {res_e['batch_secs']}s, "
                  f"parsed={res_e['batch_parsed']})", flush=True)

    scored = [x for e in scorer_rows for x in e["rows"] if x["score_ok"] is not None]
    topicd = [x for e in scorer_rows for x in e["rows"] if x["topic_ok"] is not None]
    corrd = [x for x in topicd if x["topic_corr"]]
    res["scorer"] = {
        "n_examples": len(scorer_rows),
        "n_batch_parsed": sum(1 for e in scorer_rows if e["batch_parsed"]),
        "n_slices": len(scored),
        "score_within_tol": sum(1 for x in scored if x["score_ok"]),
        "score_agreement": (sum(1 for x in scored if x["score_ok"]) / len(scored)
                            if scored else None),
        "mean_dscore": (round(sum(x["dscore"] for x in scored) / len(scored), 3)
                        if scored else None),
        "topic_agreement": (sum(1 for x in topicd if x["topic_ok"]) / len(topicd)
                            if topicd else None),
        "correction_agreement": (
            sum(1 for x in corrd if x["topic_ok"]) / len(corrd)
            if corrd else None),
        "n_corrections": len(corrd),
        "examples": scorer_rows,
    }
    print(f"[contrast] scorer agreement: {res['scorer']['score_agreement']} "
          f"(n={len(scored)}), topic {res['scorer']['topic_agreement']} "
          f"(corr {res['scorer']['correction_agreement']} n={len(corrd)})",
          flush=True)

    # --- dedup: batches of 8..25 stories. ~95% of logged batches have zero
    # multi-member groups, which makes the contrast vacuous (every pair is
    # negative). Prefer examples production actually grouped something in.
    rows = s.execute(text(
        "SELECT id, input_text, output_text, metadata_json FROM llm_examples "
        "WHERE prompt_key='dedup' AND json_array_length(story_ids) BETWEEN 8 AND 25 "
        "ORDER BY id DESC LIMIT 400")).fetchall()
    multi, plain = [], []
    for r in rows:
        try:
            o = json.loads(r[2])
        except Exception:
            continue
        g = o.get("groups") if isinstance(o, dict) else o
        (multi if any(isinstance(x, list) and len(x) > 1 for x in (g or []))
         else plain).append(r)
    rng = random.Random(11)
    rng.shuffle(multi)
    rng.shuffle(plain)
    picked = multi[:6] + plain[:2]
    print(f"[contrast] dedup: {len(picked)} examples")
    dedup_rows = []
    for r in picked:
        head, stories = split_prompt(r[1])
        if head is None:
            continue
        res_e = dedup_example(head, stories)
        dedup_rows.append({"example_id": r[0], "batch_secs": res_e["batch_secs"],
                           "batch_finish": res_e["batch_finish"],
                           "batch_parsed": res_e["batch_parsed"],
                           "n_groups": res_e["n_groups"],
                           "rows": res_e["rows"]})
        print(f"[contrast] dedup ex {r[0]}: {len(res_e['rows'])} pairs "
              f"(batch {res_e['batch_secs']}s, groups={res_e['n_groups']})",
              flush=True)

    pairs = [x for e in dedup_rows for x in e["rows"]]
    pos = [x for x in pairs if x["batch_same"]]
    neg = [x for x in pairs if not x["batch_same"]]
    res["dedup"] = {
        "n_examples": len(dedup_rows),
        "n_batch_parsed": sum(1 for e in dedup_rows if e["batch_parsed"]),
        "n_pairs": len(pairs),
        "pair_agreement": (sum(1 for x in pairs if x["agree"]) / len(pairs)
                           if pairs else None),
        "pos_pair_agreement": (sum(1 for x in pos if x["agree"]) / len(pos)
                               if pos else None),
        "neg_pair_agreement": (sum(1 for x in neg if x["agree"]) / len(neg)
                               if neg else None),
        "examples": dedup_rows,
    }
    print(f"[contrast] dedup agreement: {res['dedup']['pair_agreement']} "
          f"pos {res['dedup']['pos_pair_agreement']} "
          f"neg {res['dedup']['neg_pair_agreement']}", flush=True)

    with open(out_path, "w") as f:
        json.dump(res, f, indent=1)
    print(f"[contrast] wrote {out_path}", flush=True)


if __name__ == "__main__":
    main()
