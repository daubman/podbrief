#!/usr/bin/env python3
"""Find entity pairs split only by a trailing generic class word, and adjudicate.

"GLP-1" and "GLP-1 drugs" reached the UI as two chips on one story because each
normalises to its own canonical, so `dedupe_entities` had nothing to collapse.
They are one drug class.

The existing discovery cannot find this. `resolve_entities_batch` groups
UNKNOWN entities against each other within a batch and skips anything already
aliased or fuzzy-matched; "GLP-1" was a known entity, so "GLP-1 drugs" arrived
with nothing to be grouped against. Existing canonicals are never compared.

CANDIDATE RULE, deliberately narrow. A pair qualifies only when stripping
trailing CLASS words ("drugs", "industry", "technology", "sector") from one
canonical yields the other exactly. The obvious generalisation - one token set
being a subset of the other - produces 1344 pairs and is dominated by
parent/child relationships that must NOT merge: `israel` vs `israel katz`,
`china` vs `south china morning post`, `apple` vs `apple music`. The narrow rule
gives 93.

93 is still not clean, which is why a judge runs over them rather than a bulk
apply: `virginia` vs `virginia tech` is a state and a university, and
`smartwatch` vs `smartwatch app` are different things.

Suggestions are written as PENDING aliases for human review, never applied.
Runs on the M5.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CLASS_WORDS = {
    "drug", "drugs", "medication", "medications", "agonist", "agonists",
    "product", "products", "device", "devices", "model", "models", "tool",
    "tools", "app", "apps", "service", "services", "platform", "platforms",
    "system", "systems", "technology", "tech", "software", "hardware",
    "company", "companies", "firm", "firms", "maker", "makers", "stock",
    "stocks", "share", "shares", "price", "prices", "market", "markets",
    "industry", "sector", "program", "programs", "programme", "treatment",
    "treatments", "therapy", "therapies", "vaccine", "vaccines", "chip",
    "chips",
}

SCHEMA = {"type": "object",
          "properties": {"same_indices": {"type": "array",
                                          "items": {"type": "integer"}}},
          "required": ["same_indices"]}

PROMPT = """Each item pairs a SHORTER entity name with a LONGER one that adds only a \
generic word.

Decide which pairs name the SAME real-world thing, such that a news story could \
use either name interchangeably.

SAME: the longer name just adds a category word to the same subject.
  "GLP-1" / "GLP-1 drugs" - one drug class
  "healthcare" / "healthcare industry" - one subject
  "wearable" / "wearable technology" - one category

DIFFERENT: the longer name is a distinct entity that merely starts with the \
shorter one.
  "Virginia" / "Virginia Tech" - a US state and a university
  "smartwatch" / "smartwatch app" - a device and software that runs on it
  "Apple" / "Apple Music" - a company and one of its products

Return the idx values of the SAME pairs only.

{pairs}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="write confirmed pairs as PENDING aliases for review")
    a = ap.parse_args()

    import httpx

    from models.db import Entity, EntityAlias, EntityRelationship, get_session
    from pipeline.entities import _get_all_aliases

    from lib_endpoint import task_lm_base, task_lm_headers, task_lm_model
    base = task_lm_base()
    if not base:
        sys.exit("DSPY_TASK_LM_BASE_URL unset - run on the M5")

    s = get_session()
    ents = [e for e in s.query(Entity).all() if (e.mention_count or 0) >= 2]
    al = _get_all_aliases()
    rel = set()
    for r in s.query(EntityRelationship).all():
        rel.add((r.source_entity_id, r.target_entity_id))
        rel.add((r.target_entity_id, r.source_entity_id))
    by = {e.canonical: e for e in ents}

    pairs = []
    for e in ents:
        toks = e.canonical.split()
        if len(toks) < 2:
            continue
        i = len(toks)
        while i > 0 and toks[i - 1] in CLASS_WORDS:
            i -= 1
        if i == len(toks) or i == 0:
            continue
        b = by.get(" ".join(toks[:i]))
        if not b or b.id == e.id or (e.id, b.id) in rel:
            continue
        if al.get(e.canonical) == b.canonical:
            continue
        pairs.append((b, e))

    print(f"{len(pairs)} candidate pairs")
    if not pairs:
        return

    listing = [{"idx": i, "shorter": b.canonical, "longer": e.canonical}
               for i, (b, e) in enumerate(pairs)]
    body = {"model": task_lm_model(), "temperature": 0, "max_tokens": 900,
            "reasoning_effort": "none",
            "messages": [{"role": "user", "content": PROMPT.format(
                pairs=json.dumps(listing, indent=1))}],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "r", "strict": True, "schema": SCHEMA}}}
    m = httpx.post(f"{base}/v1/chat/completions", json=body, headers=task_lm_headers(),
                   timeout=900).json()["choices"][0]["message"]
    same = {i for i in json.loads(m.get("content") or m.get("reasoning_content")
                                  or "{}").get("same_indices") or []
            if isinstance(i, int) and 0 <= i < len(pairs)}

    print(f"judged SAME: {len(same)}   DIFFERENT: {len(pairs) - len(same)}\n")
    print("SAME (would become pending aliases):")
    for i in sorted(same):
        b, e = pairs[i]
        print(f"   {e.canonical:32s} -> {b.canonical}")
    print("\nDIFFERENT (left alone):")
    for i in range(len(pairs)):
        if i not in same:
            b, e = pairs[i]
            print(f"   {e.canonical:32s} vs {b.canonical}")

    if not a.apply:
        print("\ndry run - pass --apply to queue them for review")
        return
    n = 0
    for i in sorted(same):
        b, e = pairs[i]
        if s.query(EntityAlias).filter(EntityAlias.variant == e.canonical).first():
            continue
        s.add(EntityAlias(variant=e.canonical, canonical=b.canonical,
                          source="class_word_screen", status="pending"))
        n += 1
    s.commit()
    print(f"\nqueued {n} pending aliases for review")


if __name__ == "__main__":
    main()
