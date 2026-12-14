#!/usr/bin/env python3
"""A/B the segment system prompt on stories that MEASURABLY lost their source.

The population is not a random sample. Screening 101 short-but-well-sourced
segments found 77 that dropped load-bearing specifics - the Dell earnings
segment omitted revenue of $46.97bn against $44.92bn expected, EPS of $7.04
against $4.92 and net income of $4.13bn, which is the entire story; a Northwest
Bank segment stated the qualifying requirement and never said the offer was
$400. Those are the cases a candidate has to fix.

The context budget was tested first and is NOT the cause: the suspect rate is
flat across tiers (75% at 1600 chars, 84% at 3200, 71% at 6000), so segments
handed 6000 characters still drop facts. That points at the prompt.

Both arms are generated from the SAME stored article, sliced with production's
own `context_budget`, so the comparison is not quietly running on different
inputs. Judging uses the checkable comparison - which load-bearing facts are
absent - rather than "which is better": a quality verdict scored 0.26 untuned
and 0.47 optimised, both below the 0.50 trivial line, because the model reads
brevity as quality and inverts.

Runs on the M5. Writes nothing to the database.

    python3 scripts/segment_ab.py --candidate cand.txt --limit 30
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib_endpoint import task_lm_headers, task_lm_model  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REQUEST_TIMEOUT = 240

# Per-story sd of the paired difference in dropped facts, measured over three
# completed runs (mech run 1, mech run 2, self-check) at one draw per cell.
MEASURED_PAIRED_SD = 1.18

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "dropped": {"type": "array", "items": {"type": "string"}},
        "invented": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["dropped", "invented"],
}

JUDGE_PROMPT = """Below is a SOURCE article and a NARRATION written from it for \
an audio news brief.

1. dropped: the LOAD-BEARING specifics present in the SOURCE but absent from the \
NARRATION - facts about the story's own subject that change what a listener \
takes away: what happened, to whom, how much, why, what was found, what happens \
next. IGNORE article furniture: the author, the outlet, the publication date, \
the firm or journal a quoted expert belongs to, and ages that are not the point.

2. invented: anything stated in the NARRATION that is NOT supported by the \
SOURCE. A longer paragraph that fabricates is worse than a short one.

SOURCE:
{source}

NARRATION:
{narration}"""


def probe():
    raw = os.getenv("DSPY_TASK_LM_BASE_URL", "").strip()
    if not raw:
        sys.exit("DSPY_TASK_LM_BASE_URL unset - refusing to use the pipeline LLM.")
    import httpx
    for c in [x.strip().rstrip("/") for x in raw.split(",") if x.strip()]:
        try:
            if httpx.get(f"{c}/health", timeout=10).status_code == 200:
                return c
        except Exception:
            continue
    sys.exit(f"no endpoint in {raw!r} answered /health")


def _post(ep, body):
    import httpx
    r = httpx.post(f"{ep}/v1/chat/completions", json=body, headers=task_lm_headers(), timeout=REQUEST_TIMEOUT)
    r.raise_for_status()
    m = r.json()["choices"][0]["message"]
    return m.get("content") or m.get("reasoning_content") or ""


def write_segment(ep, system, prompt, temperature=0.7):
    return _post(ep, {
        "model": task_lm_model(),
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": prompt}],
        # Default matches production, which writes at 0.7. But a self-check at
        # 0.7 showed two runs of the IDENTICAL prompt disagreeing on the
        # dropped-fact count for a large share of stories, which makes a
        # candidate gap at this sample size uninterpretable. --temp 0 isolates
        # the prompt; it is a control, not a claim about what ships.
        "max_tokens": 900, "temperature": temperature,
        "reasoning_effort": "none",
    }).strip()


def judge(ep, source, narration):
    out = _post(ep, {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": JUDGE_PROMPT.format(
            source=source[:6000], narration=narration)}],
        "max_tokens": 400, "temperature": 0, "reasoning_effort": "none",
        "response_format": {"type": "json_schema", "json_schema":
                            {"name": "r", "strict": True, "schema": JUDGE_SCHEMA}},
    })
    return json.loads(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate")
    ap.add_argument("--queue", default="/app/data/screen_segment.jsonl")
    ap.add_argument("--population", choices=["suspect", "healthy"],
                    default="suspect",
                    help="'healthy' is the CONTROL: segments that already "
                         "carried their source. A candidate that helps starved "
                         "segments but bloats good ones is a regression - that "
                         "is exactly how v7 was caught.")
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--out", default="/app/data/segment_ab.jsonl")
    ap.add_argument("--draws", type=int, default=1,
                    help="generations per (story, arm), averaged. Generation is "
                         "the noise source - the judge re-scores identically "
                         "96.7%% of the time - so one draw per cell is a sample "
                         "of size 1 and the per-story sd of the paired "
                         "difference is 1.18. k draws cut that by sqrt(k), "
                         "which is what makes this population powerable at all.")
    ap.add_argument("--temp", type=float, default=0.7,
                    help="generation temperature for BOTH arms; production "
                         "writes at 0.7")
    ap.add_argument("--self-check", action="store_true",
                    help="run the BASELINE against ITSELF. Segments are written "
                         "at temperature 0.7, and regenerating two shipped "
                         "62w and 47w segments produced 98w and 111w - so part "
                         "of the short-segment population may be sampling, not "
                         "a prompt defect. Any candidate gap below this floor "
                         "is not evidence.")
    a = ap.parse_args()

    from models.db import Source, Story, decompress_text, get_session
    from pipeline.article_cache import clean_body
    from pipeline.segments import (SEGMENT_SYSTEM, _build_prompt,
                                   context_budget)

    ep = probe()
    print(f"endpoint {ep}", flush=True)
    candidate = (SEGMENT_SYSTEM if a.self_check
                 else open(a.candidate).read().strip())

    ids = []
    if a.population == "suspect":
        with open(a.queue) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("verdict") == "suspect" and r.get("story_id"):
                    ids.append(r["story_id"])
        label = "stories that measurably lost their source"
    else:
        # Control: segments of normal length that already carried their source.
        from models.db import StorySegment
        cs = get_session()
        try:
            rows = (cs.query(StorySegment.story_id)
                      .join(Story, StorySegment.story_id == Story.id)
                      .filter(Story.episode_date >= "2026-08-25",
                              StorySegment.word_count >= 90,
                              StorySegment.word_count <= 200,
                              Story.topic != "travel_points")
                      .order_by(StorySegment.id.desc()).limit(a.limit * 3).all())
            ids = [r[0] for r in rows]
        finally:
            cs.close()
        label = "CONTROL segments that already carried their source"
    ids = ids[:a.limit]
    print(f"{len(ids)} {label}", flush=True)

    # State the design's resolution BEFORE spending an hour, using the sd
    # measured across the runs already done. Every prior segment result was
    # argued over at 0.09-0.44 facts against a floor of ~0.38.
    try:
        from lib_exp import report_power
        report_power(MEASURED_PAIRED_SD, len(ids), a.draws, label="segment")
    except Exception:
        pass

    done = set()
    if os.path.exists(a.out):
        with open(a.out) as f:
            for line in f:
                try:
                    done.add(json.loads(line)["story_id"])
                except Exception:
                    continue

    s = get_session()
    tot = {"a_dropped": 0, "b_dropped": 0, "a_words": 0, "b_words": 0,
           "a_invented": 0, "b_invented": 0, "n": 0,
           "b_better": 0, "a_better": 0, "tie": 0, "diffs": []}
    try:
        for sid in ids:
            if sid in done:
                continue
            st = s.get(Story, sid)
            if not st:
                continue
            src = s.get(Source, st.source_id) if st.source_id else None
            body = clean_body(decompress_text(st.article_text) or "")
            if len(body) < 1000:
                continue
            # Production's own slice, so both arms see what shipped.
            article = body[:context_budget(st)]
            summary = (st.summary or "")[:1000]
            prompt = _build_prompt(st, src.name if src else "", summary, article)
            try:
                a_drop, b_drop, a_inv, b_inv, a_w, b_w = [], [], [], [], [], []
                for _ in range(max(1, a.draws)):
                    arm_a = write_segment(ep, SEGMENT_SYSTEM, prompt, a.temp)
                    arm_b = write_segment(ep, candidate, prompt, a.temp)
                    ja = judge(ep, article, arm_a)
                    jb = judge(ep, article, arm_b)
                    a_drop.append(len(ja.get("dropped") or []))
                    b_drop.append(len(jb.get("dropped") or []))
                    a_inv.append(len(ja.get("invented") or []))
                    b_inv.append(len(jb.get("invented") or []))
                    a_w.append(len(arm_a.split()))
                    b_w.append(len(arm_b.split()))
            except Exception as e:
                print(f"  {sid} failed: {str(e)[:90]}", flush=True)
                continue

            # Cell MEANS, not single draws.
            da, db = sum(a_drop)/len(a_drop), sum(b_drop)/len(b_drop)
            ia, ib = sum(a_inv)/len(a_inv), sum(b_inv)/len(b_inv)
            rec = {"story_id": sid, "title": st.title,
                   "source_chars": len(article),
                   "draws": len(a_drop),
                   "a_words": sum(a_w)/len(a_w), "b_words": sum(b_w)/len(b_w),
                   "a_dropped": da, "b_dropped": db,
                   "a_invented": ia, "b_invented": ib,
                   "a_text": arm_a, "b_text": arm_b,
                   "b_dropped_list": (jb.get("dropped") or [])[:6]}
            with open(a.out, "a") as f:
                f.write(json.dumps(rec) + "\n")
                f.flush()
                os.fsync(f.fileno())

            tot["diffs"].append(db - da)
            tot["n"] += 1
            tot["a_dropped"] += da
            tot["b_dropped"] += db
            tot["a_invented"] += ia
            tot["b_invented"] += ib
            tot["a_words"] += sum(a_w)/len(a_w)
            tot["b_words"] += sum(b_w)/len(b_w)
            # Fewer dropped facts wins, but ONLY if it did not invent more.
            if db < da and ib <= ia:
                tot["b_better"] += 1
            elif da < db and ia <= ib:
                tot["a_better"] += 1
            else:
                tot["tie"] += 1
            if tot["n"] % 5 == 0:
                print(f"  {tot['n']}/{len(ids)}  B better {tot['b_better']} / "
                      f"A better {tot['a_better']} / tie {tot['tie']}", flush=True)
    finally:
        s.close()

    n = max(tot["n"], 1)
    diffs = tot.get("diffs") or []
    print("\n" + "=" * 64)
    if len(diffs) > 2:
        import statistics as _st
        m = _st.mean(diffs); sd = _st.stdev(diffs); se = sd / (len(diffs) ** 0.5)
        print("  paired difference in dropped facts (B - A)")
        print(f"     mean {m:+.3f}   sd {sd:.2f}   95% CI "
              f"[{m - 1.96 * se:+.3f}, {m + 1.96 * se:+.3f}]")
        print(f"     -> {'excludes' if abs(m) > 1.96 * se else 'INCLUDES'} zero")
    print(f"n = {tot['n']}")
    print(f"  words     A mean {tot['a_words']/n:6.1f}   B mean {tot['b_words']/n:6.1f}")
    print(f"  dropped   A mean {tot['a_dropped']/n:6.2f}   B mean {tot['b_dropped']/n:6.2f}")
    print(f"  INVENTED  A mean {tot['a_invented']/n:6.2f}   B mean {tot['b_invented']/n:6.2f}")
    print("\n  FEWER DROPPED FACTS (and no more invention):")
    print(f"     candidate better {tot['b_better']}   baseline better "
          f"{tot['a_better']}   tie {tot['tie']}")
    print("\nA candidate that carries more specifics BY INVENTING them is a "
          "regression, which is why invention is counted separately and gates "
          "the win.")
    print(f"detail -> {a.out}")
    try:
        from lib_exp import manifest, paired_stats
        st = paired_stats(diffs) or {}
        mpath = manifest(
            a.out, experiment="segment_ab", population=a.population,
            draws=a.draws, temperature=a.temp, n=tot["n"],
            candidate_file=(a.candidate if not a.self_check else None),
            self_check=bool(a.self_check),
            mean_diff=st.get("mean"), ci_low=st.get("ci_low"),
            ci_high=st.get("ci_high"), excludes_zero=st.get("excludes_zero"),
            b_better=tot["b_better"], a_better=tot["a_better"], tie=tot["tie"])
        if mpath:
            print(f"manifest -> {mpath}")
    except Exception as e:
        print(f"(manifest not written: {e})")


if __name__ == "__main__":
    main()
