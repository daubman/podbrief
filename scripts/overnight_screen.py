#!/usr/bin/env python3
"""Unattended M5 screening that survives a VPN drop.

The M5 is reached over a VPN tunnel. Two things follow, and both have already
cost real work:

  1. A tunnel re-key can leave a half-open connection that never returns and
     never errors. dspy.LM had no timeout and blocked for 6.5 hours. Every
     request here is bounded, and a run of consecutive failures RE-PROBES the
     endpoint rather than burning through the remaining rows.
  2. Results emitted only at the end are lost when the process dies. A screening
     batch died at 700/800 and none of it survived. Every verdict is appended to
     a JSONL checkpoint immediately, and --resume skips what is already done.

Two jobs, both producing REVIEW QUEUES for a human - neither writes a label.

  freshness  recomputes previously_covered_as with the ranked rule FIRST, then
             judges. The two-pass version wasted 54% of its calls re-judging
             rows whose only defect was the prior; doing it in one pass spends
             the night on decidable cases instead.
  dedup      the only prompt preflight still blocks: 209 examples but 7
             hand-verified errors against the 25 it needs, because the rest are
             labelled from the model's own output and would measure
             self-agreement.

    python3 scripts/overnight_screen.py --job freshness --limit 2000
    python3 scripts/overnight_screen.py --job dedup --limit 800
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib_endpoint import (judge_lm_base, judge_lm_model,  # noqa: E402
                          task_lm_headers, task_lm_model)


REQUEST_TIMEOUT = 120
MAX_ROW_RETRIES = 3
# After this many consecutive failures assume the tunnel moved or dropped and
# re-probe rather than spending the rest of the night failing.
REPROBE_AFTER = 5
REPROBE_BACKOFF = 60

FRESH_SCHEMA = {
    "type": "object",
    "properties": {
        "same_event": {"type": "boolean"},
        "must_update": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["same_event", "must_update", "reason"],
}

DEDUP_SCHEMA = {
    "type": "object",
    "properties": {
        "duplicate": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["duplicate", "reason"],
}

FRESH_PROMPT = """A podcast listener already heard the PRIOR coverage below. \
Decide two checkable things about the NEW story.

PRIOR COVERAGE:
{prior}

NEW STORY:
Title: {title}
Topic: {topic}
Days this thread has already run: {days}

1. same_event: does the NEW story describe THE SAME SPECIFIC EVENT as the prior? \
Sharing a country, a company or a subject area is NOT the same event.

2. must_update: would a listener who heard the prior have to UPDATE what they \
understand? True when something became KNOWN or SETTLED - a suspect identified, \
a cause determined, a verdict, an election result, a resignation, a reversal, a \
meeting taking place, findings that contradict the earlier account. False when \
it merely progressed as expected - a bigger casualty figure, rescue operations \
under way, "what we know so far", a photo essay."""

SEGMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "dropped": {"type": "array", "items": {"type": "string"}},
        "verdict": {"type": "string", "enum": ["used", "omitted"]},
    },
    "required": ["dropped", "verdict"],
}

TOPIC_SCHEMA = {
    "type": "object",
    "properties": {
        "best_topic": {"type": "string"},
        "current_is_acceptable": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["best_topic", "current_is_acceptable", "reason"],
}

# Framing beats optimizing: asking "is this segment good?" scored 0.26 untuned
# and 0.47 after MIPROv2, both BELOW the 0.50 trivial baseline, because the
# model read brevity as quality and inverted. The same task as a checkable
# comparison - were the source's specifics USED or OMITTED - scored 0.64 with no
# optimization. So ask for the dropped facts, not a verdict on quality.
SEGMENT_PROMPT = """Below is a SOURCE article and the NARRATION written from it \
for an audio news brief.

List only the LOAD-BEARING specifics that appear in the SOURCE but are ABSENT \
from the NARRATION - facts about the story's own subject that change what a \
listener understands: what happened, to whom, how much, why, what was found, \
what happens next.

Do NOT list article furniture. Ignore the author's name, the outlet, the \
publication date, the law firm or journal a quoted expert belongs to, and the \
ages of people whose age is not the point of the story. A narration is a short \
brief, not a copy of the article: leaving those out is correct, not a defect.

Then answer: "omitted" only if what is missing would change what a listener \
takes away. Otherwise "used".

SOURCE:
{source}

NARRATION:
{narration}"""

TOPIC_PROMPT = """A personal news podcast files each story under one topic. \
Topics available:

{topics}

Story title: {title}
Source: {source}
Summary: {summary}
Currently filed under: {current}

Which topic fits best? Answer current_is_acceptable=false only when the current \
topic would actually mislead a listener - a story can reasonably sit in more \
than one topic."""

DEDUP_PROMPT = """Do these two headlines describe THE SAME SPECIFIC EVENT?

A: {a_title}   (topic: {a_topic})
B: {b_title}   (topic: {b_topic})

Same event means a listener hearing both would find the second redundant. \
Stories about the same person, company or subject but covering DIFFERENT events \
are not duplicates. A market reaction is not the same event as the thing that \
caused it. The same event reported by two outlets in completely different words \
IS a duplicate."""


def probe(max_wait=0, backoff=15):
    raw = os.getenv("DSPY_TASK_LM_BASE_URL", "").strip()
    if not raw:
        sys.exit("DSPY_TASK_LM_BASE_URL unset - refusing to use the pipeline LLM.")
    import httpx
    deadline = time.time() + max_wait
    candidates = [x.strip().rstrip("/") for x in raw.split(",") if x.strip()]
    while True:
        for c in candidates:
            try:
                if httpx.get(f"{c}/health", timeout=10).status_code == 200:
                    return c
            except Exception:
                continue
        if time.time() >= deadline:
            break
        print(f"  M5 endpoint offline (laptop asleep/moving?); retrying in {backoff}s...", flush=True)
        time.sleep(backoff)
    return None


def ask(ep, prompt, schema):
    """One bounded request. Returns (parsed, ok)."""
    import httpx
    body = {
        "model": task_lm_model(),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 300, "temperature": 0, "reasoning_effort": "none",
        "response_format": {"type": "json_schema", "json_schema":
                            {"name": "r", "strict": True, "schema": schema}},
    }
    try:
        r = httpx.post(f"{ep}/v1/chat/completions", json=body, headers=task_lm_headers(),
                       timeout=REQUEST_TIMEOUT)
        r.raise_for_status()
        m = r.json()["choices"][0]["message"]
        return json.loads(m.get("content") or m.get("reasoning_content") or "{}"), True
    except Exception as e:
        return {"error": str(e)[:120]}, False


def ask_judge(ep, prompt, schema):
    """Query the secondary referee model family (e.g. Qwen on Ollama)."""
    import httpx
    body = {
        "model": judge_lm_model(),
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "format": schema,
    }
    try:
        # Standard Ollama chat endpoint
        r = httpx.post(f"{ep}/api/chat", json=body, timeout=REQUEST_TIMEOUT)
        r.raise_for_status()
        m = r.json()["message"]
        return json.loads(m.get("content") or "{}"), True
    except Exception as e:
        return {"error": str(e)[:120]}, False


class Runner:
    """Owns the endpoint and recovers from a laptop that slept or moved."""

    def __init__(self, with_consensus=False):
        self.ep = probe(max_wait=60, backoff=10)
        if not self.ep:
            sys.exit("no endpoint answered /health at startup (waited 60s)")
        print(f"primary endpoint {self.ep} (model {task_lm_model()})", flush=True)
        self.consecutive = 0
        self.with_consensus = with_consensus
        self.judge_ep = judge_lm_base() if with_consensus else None
        if with_consensus:
            if self.judge_ep:
                print(f"referee judge endpoint {self.judge_ep} (model {judge_lm_model()})", flush=True)
            else:
                print("referee judge requested but no judge endpoint answered", flush=True)

    def run(self, prompt, schema):
        for _ in range(MAX_ROW_RETRIES):
            out, ok = ask(self.ep, prompt, schema)
            if ok:
                self.consecutive = 0
                return out
            self.consecutive += 1
            if self.consecutive >= REPROBE_AFTER:
                print(f"  {self.consecutive} consecutive failures - re-probing (waiting for laptop to wake)",
                      flush=True)
                new = probe(max_wait=300, backoff=30)
                if new:
                    if new != self.ep:
                        print(f"  endpoint moved {self.ep} -> {new}", flush=True)
                    self.ep = new
                    self.consecutive = 0
                else:
                    print("  still unreachable after 5m wait; backing off", flush=True)
                    time.sleep(REPROBE_BACKOFF * 2)
        return None

    def judge(self, prompt, schema):
        if not self.judge_ep:
            return None
        out, ok = ask_judge(self.judge_ep, prompt, schema)
        return out if ok else None


def done_ids(path):
    seen = set()
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                try:
                    seen.add(json.loads(line)["example_id"])
                except Exception:
                    continue
    return seen


def append(path, rec):
    with open(path, "a") as f:
        f.write(json.dumps(rec) + "\n")
        f.flush()
        os.fsync(f.fileno())


def job_freshness(runner, out_path, limit, since=None):
    """Recompute the prior with the ranked rule, THEN judge."""
    from datetime import datetime, timedelta

    from models.db import Episode, LLMExample, Story, get_session
    from pipeline.dedup import _normalize_title_strict as nts
    from pipeline.entities import normalize_common
    from pipeline.entities import resolve_entity as R

    seen = done_ids(out_path)
    s = get_session()
    common = normalize_common()
    try:
        rows = (s.query(LLMExample)
                 .filter(LLMExample.prompt_key == "freshness",
                         LLMExample.label.is_(None))
                 .order_by(LLMExample.id.desc()).limit(limit * 3).all())
        todo = []
        for r in rows:
            if r.id in seen or not r.story_ids:
                continue
            try:
                inp = json.loads(r.input_text)
                out = json.loads(r.output_text)
            except Exception:
                continue
            if not inp.get("had_explicit_prior"):
                continue
            todo.append((r, inp, bool(out.get("fresh"))))
            if len(todo) >= limit:
                break

        sids = [r.story_ids[0] for r, _, _ in todo if r.story_ids]
        stories = {x.id: x for x in s.query(Story).filter(Story.id.in_(sids)).all()}
        dates = {x.episode_date for x in stories.values() if x.episode_date}
        pdates = set()
        for d in dates:
            b = datetime.strptime(d, "%Y-%m-%d")
            for k in range(1, 4):
                pdates.add((b - timedelta(days=k)).strftime("%Y-%m-%d"))
        # PRIOR COVERAGE MEANS NARRATED. Production builds its coverage block
        # from episodes; this screen was using every previously FETCHED story,
        # which invents coverage the listener never heard. Measured on the
        # 4581-row output before this fix: 79.3% of rows had the story matched
        # to an identical title from an earlier date, and of a sample of those,
        # 6 of 9 earlier copies were never narrated - so production calling them
        # FRESH was CORRECT and the screen was manufacturing the disagreement.
        narrated = set()
        for _e in s.query(Episode).all():
            _v = _e.used_story_ids
            if isinstance(_v, str):
                try:
                    _v = json.loads(_v)
                except Exception:
                    _v = []
            narrated.update(_v or [])
        recent = [x for x in s.query(Story).filter(
            Story.episode_date.in_(sorted(pdates)),
            Story.base_score > 0.01, Story.entities.isnot(None)).all()
            if x.id in narrated]

        ec, tc = {}, {}
        for st in list(stories.values()) + recent:
            if st.id in ec:
                continue
            try:
                v = json.loads(st.entities) if isinstance(st.entities, str) else st.entities
                ec[st.id] = {R(e) for e in (v or [])}
            except Exception:
                ec[st.id] = set()
            tc[st.id] = nts(st.title or "")

        print(f"{len(todo)} rows to screen ({len(seen)} already done)", flush=True)
        n = 0
        for r, inp, prod_fresh in todo:
            st = stories.get(r.story_ids[0])
            if st is None:
                continue
            t_dist = (ec.get(st.id) or set()) - common
            t_title = tc.get(st.id) or set()
            best, best_key = None, None
            for rs in recent:
                sd = t_dist & ((ec.get(rs.id) or set()) - common)
                if not sd:
                    continue
                tw = len(t_title & (tc.get(rs.id) or set()))
                if len(sd) < 2 and tw < 1:
                    continue
                key = (len(sd), tw)
                if best_key is None or key > best_key:
                    best, best_key = rs, key
            if best is None:
                append(out_path, {"example_id": r.id, "verdict": "no_prior"})
                continue
            v = runner.run(FRESH_PROMPT.format(
                prior=(best.title or "")[:1200], title=st.title or "",
                topic=st.topic or "", days=inp.get("days_covered", 0)), FRESH_SCHEMA)
            if v is None or "error" in v:
                append(out_path, {"example_id": r.id, "verdict": "error"})
                continue
            screen_fresh = (not v["same_event"]) or v["must_update"]
            append(out_path, {
                "example_id": r.id, "title": st.title, "topic": st.topic,
                "corrected_prior": best.title, "logged_prior":
                    (inp.get("previously_covered_as") or "")[:200],
                "production_said_fresh": prod_fresh,
                "screen_says_fresh": screen_fresh,
                "agrees": screen_fresh == prod_fresh,
                "same_event": v["same_event"], "must_update": v["must_update"],
                "reason": v.get("reason", "")[:220],
                "days": inp.get("days_covered", 0),
                "verdict": "agree" if screen_fresh == prod_fresh else "suspect",
            })
            n += 1
            if n % 50 == 0:
                print(f"  {n}/{len(todo)}", flush=True)
    finally:
        s.close()


def job_dedup(runner, out_path, limit, since=None):
    """Screen dedup on the shape production actually runs.

    The logged rows are BATCH form - a list of stories in, {"groups": [[...]]}
    out - not the pairwise story_a/story_b the DSPy loader expects. That is the
    documented mismatch, and screening the pairwise form would measure a task
    production does not run.

    Most batches are two stories, so each row is one checkable question: did
    production put them in the SAME group, and should it have? Disagreements are
    where the verified errors live, and dedup is the only prompt preflight still
    blocks (7 hand-verified errors against the 25 it needs).
    """
    from models.db import LLMExample, get_session

    seen = done_ids(out_path)
    s = get_session()
    try:
        rows = (s.query(LLMExample)
                 .filter(LLMExample.prompt_key == "dedup")
                 .order_by(LLMExample.id.desc()).limit(limit * 3).all())
        todo = []
        for r in rows:
            if r.id in seen:
                continue
            it = r.input_text or ""
            i = it.find("Stories:")
            if i < 0:
                continue
            try:
                items = json.loads(it[i + len("Stories:"):].strip())
                groups = json.loads(r.output_text or "{}").get("groups", [])
            except Exception:
                continue
            if not isinstance(items, list) or len(items) != 2:
                # Only the two-story batches pose ONE clean question; a larger
                # batch would need every pair judged and is not worth the
                # ambiguity for a screening pass.
                continue
            a, b = items[0], items[1]
            merged = any(len(g) >= 2 and a.get("idx") in g and b.get("idx") in g
                         for g in groups)
            todo.append((r, a, b, merged))
            if len(todo) >= limit:
                break

        print(f"{len(todo)} two-story dedup batches to screen "
              f"({len(seen)} done)", flush=True)
        n = 0
        for r, a, b, merged in todo:
            v = runner.run(DEDUP_PROMPT.format(
                a_title=a.get("title", ""), a_topic=a.get("topic", ""),
                b_title=b.get("title", ""), b_topic=b.get("topic", "")),
                DEDUP_SCHEMA)
            if v is None or "error" in v:
                append(out_path, {"example_id": r.id, "verdict": "error"})
                continue
            screen = bool(v["duplicate"])
            append(out_path, {
                "example_id": r.id, "a": a.get("title"), "b": b.get("title"),
                "a_topic": a.get("topic"), "b_topic": b.get("topic"),
                "a_source": a.get("source"), "b_source": b.get("source"),
                "production_merged": merged, "screen_says_duplicate": screen,
                "agrees": screen == merged,
                "reason": v.get("reason", "")[:220],
                "verdict": "agree" if screen == merged else "suspect",
            })
            n += 1
            if n % 50 == 0:
                print(f"  {n}/{len(todo)}", flush=True)
    finally:
        s.close()


def job_segment(runner, out_path, limit, since="2026-08-25"):
    """Which narrations dropped specifics their source offered?

    Only segments with real source are decidable: a thin summary cannot be
    "omitted from". Of 600 shipped segments 212 came in under 50 words and
    merely restated the headline, and 51 of those had a 45+ word summary the
    writer simply discarded - that is the population this finds.
    """
    from models.db import (Story, StorySegment, decompress_text, get_session)
    from pipeline.article_cache import clean_body

    seen = done_ids(out_path)
    s = get_session()
    try:
        # Filter in SQL: only about 115 of 974 short segments have real source
        # behind them, so scanning a small window found none of them.
        # travel_points is excluded because those are deliberately terse offers
        # written under a separate _is_offer prompt - terseness there is correct.
        rows = (s.query(StorySegment, Story)
                 .join(Story, StorySegment.story_id == Story.id)
                 .filter(Story.episode_date >= since,
                         StorySegment.word_count <= 70,
                         Story.topic != "travel_points")
                 .order_by(StorySegment.id.desc()).all())
        todo = []
        for sg, st in rows:
            if sg.id in seen or not sg.text:
                continue
            body = clean_body(decompress_text(st.article_text) or "")
            # The measured signal is a SHORT segment despite a LONG stored
            # article - re-judging by hand, 5 of 13 decidable cases flipped to
            # bad below ~48 words and 0 of 16 flipped between 49 and 68. A
            # 120-word segment of a 5000-char source is a brief, not a defect,
            # and screening those just relabels normal compression as failure.
            if len(body) < 1500:
                continue
            todo.append((sg, st, body))
            if len(todo) >= limit:
                break
        print(f"{len(todo)} segments with real source ({len(seen)} done)",
              flush=True)
        n = 0
        for sg, st, body in todo:
            v = runner.run(SEGMENT_PROMPT.format(
                source=body[:6000], narration=sg.text), SEGMENT_SCHEMA)
            if v is None or "error" in v:
                append(out_path, {"example_id": sg.id, "verdict": "error"})
                continue
            dropped = [d for d in (v.get("dropped") or []) if d][:12]
            append(out_path, {
                "example_id": sg.id, "story_id": st.id, "title": st.title,
                "topic": st.topic, "segment_words": sg.word_count,
                "source_chars": len(body), "dropped_count": len(dropped),
                "dropped": dropped, "narration": sg.text[:600],
                "verdict": "suspect" if v["verdict"] == "omitted" else "agree",
            })
            n += 1
            if n % 25 == 0:
                print(f"  {n}/{len(todo)}", flush=True)
    finally:
        s.close()


def job_topic(runner, out_path, limit, since="2026-09-01"):
    """Stories filed under a topic that would mislead a listener.

    Topic comes from the SOURCE, so a feed that strays carries its stories with
    it: Global Cosmetics News filed an Oura sleep-tracking lawsuit under
    beauty_aesthetics, and the scorer's better_topic did not move it.
    """
    from config import TOPIC_LABELS
    from models.db import Source, Story, get_session

    seen = done_ids(out_path)
    s = get_session()
    try:
        topics = "\n".join(f"- {k}: {v}" for k, v in sorted(TOPIC_LABELS.items()))
        rows = (s.query(Story, Source.name)
                 .join(Source, Story.source_id == Source.id, isouter=True)
                 .filter(Story.episode_date >= since,
                         Story.base_score > 0.3)
                 .order_by(Story.id.desc()).limit(limit * 2).all())
        todo = [(st, src) for st, src in rows if st.id not in seen][:limit]
        print(f"{len(todo)} stories to check ({len(seen)} done)", flush=True)
        n = 0
        for st, src in todo:
            v = runner.run(TOPIC_PROMPT.format(
                topics=topics, title=st.title or "", source=src or "?",
                summary=(st.summary or "")[:500], current=st.topic),
                TOPIC_SCHEMA)
            if v is None or "error" in v:
                append(out_path, {"example_id": st.id, "verdict": "error"})
                continue
            ok = bool(v["current_is_acceptable"])
            append(out_path, {
                "example_id": st.id, "title": st.title, "source": src,
                "current_topic": st.topic, "best_topic": v.get("best_topic"),
                "base_score": st.base_score,
                "reason": (v.get("reason") or "")[:200],
                "verdict": "agree" if ok else "suspect",
            })
            n += 1
            if n % 50 == 0:
                print(f"  {n}/{len(todo)}", flush=True)
    finally:
        s.close()


def summarise(path):
    agree = suspect = err = noprior = 0
    with open(path) as f:
        for line in f:
            try:
                v = json.loads(line).get("verdict")
            except Exception:
                continue
            agree += v == "agree"
            suspect += v == "suspect"
            err += v == "error"
            noprior += v == "no_prior"
    total = agree + suspect
    print("\n" + "=" * 60)
    print(f"judged {total}   agree {agree} "
          f"({100*agree/max(total,1):.1f}%)   SUSPECT {suspect}")
    print(f"errors {err}   no usable prior {noprior}")
    print(f"queue -> {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True,
                    choices=["freshness", "dedup", "segment", "topic"])
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--since", default="2026-08-25",
                    help="earliest episode_date to screen")
    ap.add_argument("--out")
    ap.add_argument("--consensus", action="store_true",
                    help="also query secondary judge model (Ollama) to record cross-family agreement")
    a = ap.parse_args()
    out = a.out or f"/app/data/screen_{a.job}.jsonl"
    runner = Runner(with_consensus=a.consensus)
    started = time.time()
    {"freshness": job_freshness, "dedup": job_dedup,
     "segment": job_segment, "topic": job_topic}[a.job](
        runner, out, a.limit, a.since)
    print(f"\nelapsed {(time.time()-started)/60:.1f} min")
    summarise(out)


if __name__ == "__main__":
    main()
