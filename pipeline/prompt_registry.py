"""Single source of truth for which prompt text production actually serves.

The problem this exists to prevent
----------------------------------
DSPy optimises a COMPLETE standalone prompt. Production splices the managed text
into a larger template that supplies the data section and the output schema. On
2026-09-03 every stored candidate was unservable for that reason: `scorer` and
`relevance` each carried four `{story_title}`-style placeholders that would reach
the model literally (the text is interpolated into an f-string, so braces inside
it are never substituted), and all three carried their own output spec, which
contradicts the one production appends.

Worse, two of the six optimisable prompts were not wired to production at all -
`segment` (296 labelled examples, and it writes every word the listener hears)
and `dedup` (209). Optimising them produced an artifact that could never be
served.

The contract
------------
Each key declares a SLOT describing how production consumes the text:

  "system"      the entire system prompt, passed verbatim (segment).
  "instruction" a complete instruction block spliced BEFORE the data section.
                Production owns the data and the output schema, so the candidate
                must not carry either.

`validate_candidate` enforces the contract, and `render_preview` shows what
production would actually send - which is what an offline evaluation must score
if its numbers are to transfer.
"""
import re

# A lowercase identifier in braces is an unsubstituted template field. JSON
# examples like {"exclude": true} are legitimate and must not trip this.
_PLACEHOLDER = re.compile(r"\{[a-z][a-z0-9_]{2,}\}")

# Phrases that mean the candidate is trying to own the output format. Production
# appends its own schema (and for the JSON paths, enforces one by grammar), so a
# second spec only contradicts it.
_OUTPUT_SPEC_MARKERS = (
    "### output format",
    "output format:",
    "your output must be",
    "return only a json",
    "respond with json",
)

SLOTS = {
    "scorer": {
        "mode": "instruction",
        "optimisable": True,
        "mismatch": None,
        "call_site": "pipeline/scorer.py",
        "baseline": "Analyze each story for a daily news podcast.",
        "note": (
            "Spliced before the numbered scoring criteria and the story list. "
            "Contrastive replay (2026-10-20): score output transfers across "
            "batch sizes at 85% within +/-0.15, but better_topic is strongly "
            "context-dependent (27% correction agreement, n=84) - signal "
            "measured on seeded 1-story examples may not transfer for the "
            "topic fields."
        ),
    },
    "relevance": {
        "mode": "instruction",
        "optimisable": True,
        "mismatch": None,
        "call_site": "pipeline/scriptwriter.py",
        "baseline": (
            "You are an editorial filter for a personalized daily news podcast. "
            "Evaluate each story and identify those that should be EXCLUDED."
        ),
        "note": (
            "Production appends the CALIBRATION block, the listener's subscribed "
            "topics, geography and preferences. A candidate that re-states "
            "exclusion rules without those will over-exclude: the metric cannot "
            "see over-exclusion, because a short episode is not a labelled error."
        ),
    },
    "freshness": {
        "mode": "instruction",
        "optimisable": False,
        "mismatch": ("production judges a BATCH - 'Return the idx values of FRESH "
                     "stories only' over ~50 candidates with up to 40 coverage lines - "
                     "while CheckFreshness judges one story against one prior. "
                     "Measured: the SAME prompt scores 90% one-at-a-time on examples "
                     "where production erred 27% of the time"),
        "call_site": "pipeline/scriptwriter.py",
        "baseline": (
            "You are a news editor filtering your wire feed for duplicate coverage. "
            "Your editorial team relies on you to identify which stories represent "
            "genuinely novel developments versus rehashed coverage."
        ),
        "note": "Production appends recent coverage and the numbered criteria.",
    },
    "dedup": {
        "mode": "instruction",
        "optimisable": True,
        "mismatch": None,
        "call_site": "pipeline/dedup.py",
        "baseline": (
            "Group these news stories by the specific event they cover.\n\n"
            "RULES:\n"
            "- Group stories covering the EXACT SAME event from different sources.\n"
            "- Do NOT group stories just because they share a topic, entity, or person.\n"
            "- Single stories get their own group."
        ),
        "note": (
            "Production appends the story list. Measured 90% on 50 hand-verified "
            "pairs; a rules rewrite scored 82%, so extra rules made it more "
            "conservative rather than more discriminating. Contrastive replay "
            "(2026-10-20): pair agreement 98% overall but pair calls are more "
            "conservative than batch context (4/7 positive pairs) - the seeded "
            "pairwise pool under-represents merges a batch performs."
        ),
    },
    # --- entity prompts -----------------------------------------------------
    # These three had NO logging and NO management until 2026-09-03: they could
    # not be optimised, A/B tested, or even audited. Alias resolution in
    # particular is load-bearing - `_days_running` and cross-day linking both
    # compare RESOLVED entities, and mis-resolution was the root cause of the
    # freshness errors reviewed that day.
    "entity_alias": {
        "mode": "instruction",
        "optimisable": False,
        "mismatch": "no DSPy signature exists yet; examples are being collected",
        "call_site": "pipeline/entities.py",
        "baseline": None,  # resolved from entities.ENTITY_ALIAS_INSTRUCTION
        "note": "Production appends the entity list. Drives dedup and freshness overlap.",
    },
    "entity_type": {
        "mode": "instruction",
        "optimisable": False,
        "mismatch": "no DSPy signature exists yet; examples are being collected",
        "call_site": "pipeline/entities.py",
        "baseline": None,
        "note": "Production appends the names to classify.",
    },
    "story_concepts": {
        "mode": "instruction",
        "optimisable": False,
        "mismatch": "no DSPy signature exists yet; examples are being collected",
        "call_site": "pipeline/entities.py",
        "baseline": None,
        "note": "Production appends the story list. Concepts drive preference learning.",
    },
    "segment": {
        "mode": "system",
        "optimisable": False,
        "mismatch": ("production WRITES the paragraph; the WriteSegment signature "
                     "JUDGES whether a paragraph used its source. Optimising it "
                     "improves a judge prompt production never runs"),
        "call_site": "pipeline/segments.py",
        "baseline": None,  # resolved lazily from segments.SEGMENT_SYSTEM
        "note": (
            "The whole system prompt, passed verbatim. This is the prompt that "
            "writes the audio, so it is the single largest quality lever. Bump "
            "SEGMENT_PROMPT_VERSION when it changes or cached segments go stale."
        ),
    },
}


def baseline_for(prompt_key):
    """The text production uses today for this slot."""
    slot = SLOTS.get(prompt_key)
    if not slot:
        return None
    if slot["baseline"] is not None:
        return slot["baseline"]
    if prompt_key == "segment":
        from pipeline.segments import SEGMENT_SYSTEM
        return SEGMENT_SYSTEM
    lazy = {
        "entity_alias": "ENTITY_ALIAS_INSTRUCTION",
        "entity_type": "ENTITY_TYPE_INSTRUCTION",
        "story_concepts": "STORY_CONCEPTS_INSTRUCTION",
    }
    if prompt_key in lazy:
        import pipeline.entities as _ent
        return getattr(_ent, lazy[prompt_key])
    return None


def validate_candidate(prompt_key, text):
    """Is this candidate servable in its slot? Returns (ok, reason)."""
    slot = SLOTS.get(prompt_key)
    if slot is None:
        return False, f"'{prompt_key}' is not a managed prompt slot"
    if not text or not text.strip():
        return False, "empty"

    found = sorted(set(_PLACEHOLDER.findall(text)))
    if found:
        return False, (
            f"unsubstituted placeholders would reach the model: {found[:4]}. "
            "Production supplies the data section; the candidate must not "
            "template it."
        )

    if slot["mode"] == "instruction":
        low = text.lower()
        hit = [m for m in _OUTPUT_SPEC_MARKERS if m in low]
        if hit:
            return False, (
                f"candidate declares its own output format ({hit[0]!r}); "
                "production appends the schema and the two would conflict"
            )
    return True, ""


def render_preview(prompt_key, text, data_section="<DATA SECTION>"):
    """What production would actually send, for offline evaluation.

    An offline score only transfers if it was measured on this string rather
    than on the candidate in isolation.
    """
    slot = SLOTS.get(prompt_key)
    if slot is None:
        return text
    if slot["mode"] == "system":
        return text
    return f"{text}\n\n{data_section}"


def wired_keys():
    """Keys whose optimised prompt can actually reach production."""
    return sorted(SLOTS)


def task_mismatch(prompt_key):
    """Why an optimised candidate for this slot must not be promoted, or "".

    A candidate is only shippable if the DSPy signature models the SAME task
    production runs. Verified 2026-09-03, three of them did not: `segment`
    optimises a JUDGE while production WRITES; `dedup` optimised a PAIRWISE
    question while production clusters a list; `scorer` optimised a
    single-story subset of a batch call that also produces clean_summary and
    duplicate_of. Scorer and dedup signatures were rewritten batch-native on
    2026-10-20 (contrastive validation measured in
    docs/experiments/2026-10-20-scorer-dedup-batch-migration.md); `segment`
    remains mismatched. Optimising a mismatched slot measures something real
    - it just is not the artifact production would serve.
    """
    slot = SLOTS.get(prompt_key) or {}
    if slot.get("optimisable", False):
        return ""
    return slot.get("mismatch") or f"'{prompt_key}' is not marked optimisable"


# Section headings a proposer adds when it writes a COMPLETE prompt rather than
# the slot production consumes. Everything from the first of these onward is the
# proposer describing the data and the response format - both of which
# production supplies itself.
_SECTION_CUTS = (
    "### input metadata", "### input", "input metadata:", "inputs:",
    "### output format", "output format:", "### response format",
    "**example output", "example output:",
)


def sanitize_for_slot(prompt_key, text):
    """Trim a proposer's complete prompt down to the slot production serves.

    MIPROv2 optimises a standalone prompt, so a winning candidate arrives with
    an "Input Metadata" block full of `{story_title}` placeholders and its own
    output spec. Both are production's job. Cutting them turns an unservable
    candidate into a servable one - but the score then belongs to the ORIGINAL
    text, so the caller must RE-EVALUATE the sanitized version before promoting
    it. Measuring one artifact and shipping another is the whole reason holdout
    gains did not transfer.
    """
    slot = SLOTS.get(prompt_key)
    if not text or slot is None:
        return text
    if slot["mode"] == "system":
        return text.strip()

    low = text.lower()
    cut = len(text)
    for marker in _SECTION_CUTS:
        at = low.find(marker)
        if at != -1:
            cut = min(cut, at)
    body = text[:cut]

    # Any straggling placeholder line is data templating too.
    kept = [ln for ln in body.split("\n") if not _PLACEHOLDER.search(ln)]
    out = "\n".join(kept).strip()
    # Trailing section headers left dangling once their body is gone.
    out = re.sub(r"\n#+\s*\w[\w ]*:?\s*$", "", out).strip()
    return out
