#!/usr/bin/env python3
"""Topic routing measured against the newsroom's own section.

The M5's earlier topic screen said 1.3% wrong, but that screen was the model
judging itself - the same circularity that made relevance score +0.0pp for
months. NYT publishes the section IT filed each story under, for ~66 of our
stories a day, and that is an outside answer.

This is a MEASUREMENT, not an A/B. It answers: does topic routing have a real
error rate, and if so where? Only sections with an unambiguous counterpart are
scored - "arts", "opinion" and "magazine" have no single home in our taxonomy,
and scoring a story against a mapping we do not believe would measure the
mapping.

Runs on the M5 only for the disagreement review; the agreement rate itself is
computed offline.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Only sections with ONE defensible counterpart. Anything ambiguous is skipped
# rather than forced, because a forced mapping measures itself.
SECTION_TO_TOPIC = {
    "world": {"world_news"},
    "us": {"us_news", "local_news"},
    "business": {"finance", "personal_finance_fire", "real_estate"},
    "technology": {"technology", "ai_technology", "cybersecurity", "gaming",
                   "wearables", "homelab"},
    "science": {"science_discovery", "space_astronomy", "animal_nature"},
    "health": {"longevity_health", "health_tech", "glp1_weight_loss"},
    "climate": {"climate_environment", "solar_energy", "electric_vehicles"},
    "realestate": {"real_estate"},
    "travel": {"travel_points"},
    "food": {"food_cooking"},
}
SKIP_SECTIONS = {"arts", "opinion", "magazine", "books", "movies", "theater",
                 "style", "fashion", "sports", "obituaries", "insider",
                 "upshot", "nyregion", "sundayreview", "well"}


def refresh(sections=None):
    """Cache url -> section from the Top Stories fronts."""
    from sources.nyt_api import SECTIONS, fetch_section, NYTRateLimited
    out = {}
    for sec in (sections or SECTIONS):
        try:
            for r in fetch_section(sec):
                url = (r.get("url") or "").strip()
                if url:
                    out[url] = {"section": (r.get("section") or sec).lower(),
                                "title": r.get("title")}
        except NYTRateLimited:
            break
    path = "/app/data/nyt_sections.json"
    prev = {}
    if os.path.exists(path):
        try:
            prev = json.load(open(path))
        except Exception:
            prev = {}
    prev.update(out)
    json.dump(prev, open(path, "w"))
    print(f"cached {len(out)} new, {len(prev)} total -> {path}")
    return prev


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--out", default="/app/data/topic_eval.jsonl")
    a = ap.parse_args()

    if a.refresh:
        refresh()
        return

    path = "/app/data/nyt_sections.json"
    if not os.path.exists(path):
        sys.exit("no section cache - run with --refresh first")
    sections = json.load(open(path))

    from models.db import Story, get_session
    s = get_session()
    try:
        rows = s.query(Story).filter(Story.url.in_(list(sections))).all()
    finally:
        s.close()

    agree = disagree = skipped = 0
    bad = []
    for st in rows:
        sec = (sections[st.url] or {}).get("section") or ""
        if sec in SKIP_SECTIONS or sec not in SECTION_TO_TOPIC:
            skipped += 1
            continue
        ok = st.topic in SECTION_TO_TOPIC[sec]
        if ok:
            agree += 1
        else:
            disagree += 1
            bad.append({"story_id": st.id, "title": st.title,
                        "our_topic": st.topic, "nyt_section": sec,
                        "acceptable": sorted(SECTION_TO_TOPIC[sec])})
    n = agree + disagree
    print("=" * 64)
    print(f"scored {n} stories ({skipped} skipped - section has no single "
          f"counterpart in our taxonomy)")
    print(f"  agrees with the newsroom's section: {agree} "
          f"({100*agree/max(n,1):.1f}%)")
    print(f"  disagrees:                          {disagree} "
          f"({100*disagree/max(n,1):.1f}%)")
    print()
    import collections
    print("disagreements by our topic:",
          collections.Counter(b["our_topic"] for b in bad).most_common(8))
    print("disagreements by NYT section:",
          collections.Counter(b["nyt_section"] for b in bad).most_common(8))
    print()
    for b in bad[:20]:
        print(f"  ours={b['our_topic']:<20s} nyt={b['nyt_section']:<12s} "
              f"{(b['title'] or '')[:52]}")
    with open(a.out, "w") as f:
        for b in bad:
            f.write(json.dumps(b) + "\n")
    from lib_exp import manifest
    manifest(a.out, experiment="topic_eval", n=n, agree=agree,
             disagree=disagree, agreement=agree / max(n, 1), skipped=skipped)


if __name__ == "__main__":
    main()
