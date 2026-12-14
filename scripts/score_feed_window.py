"""Score candidate feeds' 72h windows with the production scorer on the M5.

Method (matches 2026-09-11 homelab-source evaluation, with its recorded
correction applied): score what production would INGEST - entries inside the
72h window - not the feed's 20 most recent items. Liliputing scored 0.53 on
the wrong sample (its window is two roundup digests) and sits on probation for
exactly that reason.

Each feed's in-window entries pass through the scorer prompt on the same
weights production serves (gemma-4-26b on the M5), plus the local stage-1
title filters so a high-scoring feed the junk filters would eat is caught.

    python3 scripts/score_feed_window.py
"""
import datetime
import json
import os
import statistics
import sys
import time

import feedparser
import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
from lib_endpoint import task_lm_base, task_lm_headers, task_lm_model  # noqa: E402

M5 = task_lm_base()
MODEL = task_lm_model()

CANDIDATES = [
    ("MakeUseOf", "https://www.makeuseof.com/feed/"),
    ("Pocket-lint", "https://www.pocket-lint.com/feed/"),
    ("Android Police", "https://www.androidpolice.com/feed/"),
    ("Android Authority", "https://www.androidauthority.com/feed/"),
    ("CNX Software", "https://www.cnx-software.com/feed/"),
    ("selfh.st", "https://selfh.st/rss/"),
    ("Linuxiac", "https://linuxiac.com/feed/"),
    ("It's FOSS", "https://itsfoss.com/feed/"),
]

WINDOW = datetime.timedelta(hours=72)


def _in_window(entry):
    for key in ("published_parsed", "updated_parsed"):
        st = entry.get(key)
        if st:
            dt = datetime.datetime(*st[:6])
            return datetime.datetime.utcnow() - dt <= WINDOW
    return True  # undated items are ingested; keep them


def _survives_stage1(title, summary):
    from pipeline import scriptwriter as S
    for fn in (S._is_personal_blog, S._is_podcast_episode, S._is_advice_column,
               S._is_creator_content, S._is_product_review, S._is_selfhelp_content,
               S._is_product_listing, S._is_service_format, S._is_listicle_or_service,
               S._is_promo_deal, S._is_personnel_news, S._is_obituary_or_notice,
               S._is_content_mill, S._is_opinion_or_service, S._is_news_wrap,
               S._is_press_release):
        try:
            if fn(title, summary):
                return False
        except TypeError:
            if fn(title):
                return False
    return True


def _score_batch(items):
    story_list = [{"id": i, "title": t, "summary": s[:400]}
                  for i, (t, s) in enumerate(items)]
    prompt = (
        "Analyze each story for a daily news podcast. For each story return "
        "\"score\": 0.0 to 1.0 based on timeliness, significance, and "
        "uniqueness. Reply with JSON {\"stories\": [{\"id\": int, \"score\": "
        "float}]} only.\n\nStories:\n" + json.dumps(story_list, indent=1))
    if not M5:
        raise RuntimeError("no task-model endpoint reachable "
                           "(set DSPY_TASK_LM_BASE_URL)")
    resp = httpx.post(
        f"{M5}/v1/chat/completions",
        headers=task_lm_headers(),
        json={"model": MODEL,
              "messages": [{"role": "user", "content": prompt}],
              "temperature": 0.0, "max_tokens": 2000,
              "reasoning_effort": "none"},
        timeout=300)
    data = resp.json()
    content = (data["choices"][0]["message"].get("content")
               or data["choices"][0]["message"].get("reasoning_content") or "")
    m = content[content.find("{"):content.rfind("}") + 1]
    scores = {}
    for row in json.loads(m).get("stories", []):
        try:
            scores[int(row["id"])] = float(row["score"])
        except Exception:
            pass
    return scores


def main():
    out = {}
    for name, url in CANDIDATES:
        try:
            d = feedparser.parse(url)
        except Exception as e:
            out[name] = {"error": str(e)}
            continue
        window = [e for e in d.entries if _in_window(e)]
        kept = [(e.get("title", ""), e.get("summary", "")[:600])
                for e in window]
        survived = [(t, s) for t, s in kept if _survives_stage1(t, s)]
        scores = []
        for i in range(0, len(survived), 15):
            batch = survived[i:i + 15]
            try:
                got = _score_batch(batch)
                scores.extend(got.get(j, None) for j in range(len(batch)))
            except Exception as e:
                print(f"  {name} batch err: {e}")
        good = [s for s in scores if s is not None]
        out[name] = {
            "feed_items": len(d.entries),
            "in_window": len(window),
            "stage1_survivors": len(survived),
            "scored": len(good),
            "median": round(statistics.median(good), 2) if good else None,
            "mean": round(statistics.mean(good), 2) if good else None,
            "sample_titles": [t[:70] for t, _ in survived[:5]],
        }
        print(f"{name:18s} window={len(window):3d} stage1={len(survived):3d} "
              f"median={out[name]['median']} mean={out[name]['mean']}")
        time.sleep(1)
    ts = datetime.datetime.now().strftime("%Y-%m-%d")
    path = f"docs/experiments/{ts}-candidate-feed-scores.json"
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
