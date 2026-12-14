"""Verify that a story's cross-day prior is the same THREAD before freshness sees it.

`related_to` becomes `previously_covered_as`, the one field the freshness
decision turns on. A prior describing a DIFFERENT event does not weaken that
judgement - it asks a different question, and a good story is dropped as stale.

MEASURED, not assumed. 179 real linked pairs sampled across all 8
(shared_entities, title_overlap) buckets and judged at temperature 0, reweighted
to the production mix of 6961 links: **58.8% of priors are a SEPARATE story**,
not a continuation. The judge was validated against 30 pairs hand-labelled before
any judge output was read - 92.9% agreement - so this is not the model grading
itself, the failure mode that made relevance score +0.0pp for months.

A DETERMINISTIC GATE WAS TRIED FIRST AND REJECTED. Six thresholds over the two
link features were pre-registered against "remove >=50% of SEPARATE while losing
<15% of CONTINUES". Only `shared+title >= 3` met it on the point estimate
(53.1% / 12.8%) and its bootstrap CI spans both limits - [47.3, 59.9] and
[6.1, 19.7] - so the pre-registered answer is that the features do not separate.
They really do not: the (3,0) bucket, the most entity-overlap with no shared
title word, is 42% SEPARATE, and contains "Trump's threat to push ahead on
settlement fund" linked to "Vote on Blanche in Doubt".

Verdicts are CACHED on the story (`related_verified`), so a pair is judged once
ever rather than once per run per listener.
"""
import json

from pipeline.llm import has_llm_key, llm_complete_json
from pipeline.progress import log
from pipeline.llm_usage import tagged

# Judged together to bound the cost. The batch form was validated against the
# one-pair-at-a-time form that carries the 92.9% hand agreement - see
# scripts/prior_batch_check.py - because a signature that judges ONE item while
# production judges a BATCH is the documented root cause of every offline win
# in this project that failed to reproduce.
BATCH = 20
MAX_VERIFY = 200

SCHEMA = {
    "type": "object",
    "properties": {"continues_indices": {"type": "array",
                                         "items": {"type": "integer"}}},
    "required": ["continues_indices"],
}

PROMPT = """Each item below pairs a LATER news story with an EARLIER one.

For each, decide whether a listener who already heard the EARLIER story would \
recognise the LATER one as a continuation of that same ongoing story - the same \
incident, case, negotiation, launch or disaster, developing further.

It CONTINUES if the later story reports on the same specific matter, even if it \
adds only a new detail, a casualty figure, a next procedural step or a reaction.

It is SEPARATE if it is a different specific matter that merely shares a company, \
a country, a person or a subject area. Two different products from one company \
are SEPARATE. Two different incidents in one country are SEPARATE. Two different \
court cases involving one person are SEPARATE.

Return the idx values of the pairs that CONTINUE only.

{pairs}"""


def _render(pairs):
    out = []
    for i, p in enumerate(pairs):
        out.append({"idx": i,
                    "earlier": p["prior_title"],
                    "earlier_summary": (p.get("prior_summary") or "")[:300],
                    "later": p["title"],
                    "later_summary": (p.get("summary") or "")[:300]})
    return json.dumps(out, indent=1)


# Cosine pre-filter, measured 2026-09-15 on 1,200 labelled pairs.
#
# A REPLICATION of the deterministic gate rejected on 2026-09-10, with one
# variable changed: cosine of `qwen3-embedding` (2560 dims) in place of entity
# and title overlap. Same population, same labels, same bar.
#
#     entity + title overlap   53.1% of SEPARATE removed / 12.8% of CONTINUES
#                              lost, bootstrap CI spanning BOTH limits -> rejected
#     cosine at 0.58           74.1% removed / 8.4% lost
#                              CI [71.0, 77.5] and [6.0, 11.0] -> spans NEITHER
#
# AUC 0.907. The threshold is 0.58 rather than the higher-scoring 0.60 because
# at 0.60 the loss CI is [9.5, 15.1], breaching the 15% limit - it looked fine
# at 832 pairs and failed at 1,200.
#
# OFF IN PRODUCTION, and the two reasons it was built are both gone (2026-09-16).
#
# "The real win is the cap": LLM verification stops at MAX_VERIFY per run, so
# most links were supposedly never judged. But verdicts CACHE on
# `related_verified`, and 89.6% of 9,893 cross-day links now carry one; runs ask
# about 36-230 pairs, so the cap barely binds.
#
# "Affordable at a quarter of the volume": measured on both sides, it is not.
# The gate's own ledger row (llm_spend, source prior_gate) is 53 calls / 3,631s
# / 20 pairs per call = 3.40 s/pair. The local embedder over a full 1,200-pair
# run is 5.70 s/pair, pinned to the four E-cores - which is not optional,
# because this gate runs DURING the pipeline and an unpinned embedder competes
# with Gemma for the P-cores it is bottlenecked on.
#
#     LLM gate alone                        3.40 s/pair
#     pre-filter 5.70 + 0.26 x 3.40         6.58 s/pair   +93%
#
# So it would pay 93% more to lose 9.8% of real CONTINUES links. `EMBED_BASE_URL`
# defaults to empty and the gate runs LLM-only. On a GPU the arithmetic inverts;
# the place for this is the afternoon runs, when the M5 is awake.
#
# 0.56, NOT the 0.58 measured on the M5. A threshold belongs to a SERVING STACK,
# not to a model name. The same model and size (Qwen3-Embedding-4B, 2560 dims)
# re-measured on the same 1,200 pairs scores AUC 0.891 under llama.cpp Q4_K_M
# against 0.907 under the M5's Ollama, and 0.58 there loses 13.9% of CONTINUES -
# brushing the pre-registered 15% limit. 0.56 is the value whose bootstrap holds
# on BOTH stacks (local 67.5%/9.8%, CI [64.1,70.8] and [7.3,12.5]; M5 ~67%/5%),
# so whichever endpoint `_embed` reaches, the gate is inside its bar.
COSINE_SEPARATE_BELOW = 0.56
EMBED_MODEL = "qwen3-embedding"
EMBED_BATCH = 32


def _scripts_on_path():
    import os
    import sys
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in ("/app/scripts", os.path.join(here, "scripts")):
        if cand not in sys.path:
            sys.path.insert(0, cand)


def _embed(texts):
    """Embeddings from the LOCAL service, falling back to the M5, or None.

    Local first, and this is the whole point: the M5 is a LAPTOP. Measured
    unreachable from the host, the server and the container at 07:00 on
    2026-09-16, while the morning pipeline runs 00:15-06:15. An M5-only
    pre-filter no-ops during exactly the runs that matter, and does it silently
    because the fail-open path looks identical to "nothing was SEPARATE".

    Both serve Qwen3-Embedding-4B at Q4_K_M and 2560 dims, so the measured 0.58
    threshold transfers between them. The M5 remains a fallback for the case
    where the local container is down but the laptop happens to be awake.

    Never the unauthenticated :11434: no auth of any kind, and its bind
    disappears off the home network.
    """
    import json as _json
    import os
    import urllib.request

    def _try(base, headers, model):
        out = []
        for i in range(0, len(texts), EMBED_BATCH):
            body = _json.dumps({"model": model,
                                "input": texts[i:i + EMBED_BATCH]}).encode()
            req = urllib.request.Request(f"{base}/v1/embeddings", data=body,
                                         headers=headers, method="POST")
            r = _json.load(urllib.request.urlopen(req, timeout=120))
            out.extend(d["embedding"] for d in r["data"])
        return out

    local = (os.getenv("EMBED_BASE_URL") or "").strip().rstrip("/")
    if local:
        try:
            return _try(local, {"Content-Type": "application/json"}, EMBED_MODEL)
        except Exception as e:
            log(f"[PriorGate] local embeddings unavailable "
                f"({type(e).__name__}); trying the M5")
    try:
        _scripts_on_path()
        from lib_endpoint import task_lm_base, task_lm_headers
        base = task_lm_base()
        if not base:
            raise RuntimeError("no task LM endpoint")
        return _try(base, task_lm_headers(), EMBED_MODEL)
    except Exception as e:
        log(f"[PriorGate] embeddings unavailable ({type(e).__name__}); "
            f"cosine pre-filter skipped")
        return None


def _cos(u, v):
    du = sum(x * x for x in u) ** 0.5
    dv = sum(x * x for x in v) ** 0.5
    return sum(x * y for x, y in zip(u, v)) / (du * dv + 1e-9)


def cosine_prefilter(pairs):
    """Split pairs into (separate_indices, remaining_indices).

    Fails OPEN in the same direction as the rest of this module: on any problem
    nothing is marked SEPARATE and every pair goes to the LLM, which is exactly
    today's behaviour.
    """
    if not pairs:
        return set(), set()
    # A pair is ONE dict carrying both sides - `title`/`summary` for the later
    # story and `prior_title`/`prior_summary` for the earlier one - not a
    # 2-tuple. Assuming the tuple shape is what the existing gate tests caught.
    texts = []
    for p in pairs:
        texts.append(f"{p.get('prior_title', '')} "
                     f"{p.get('prior_summary') or ''}"[:600])
        texts.append(f"{p.get('title', '')} {p.get('summary') or ''}"[:600])
    embs = _embed(texts)
    if not embs or len(embs) != len(texts):
        return set(), set(range(len(pairs)))
    sep = {i for i in range(len(pairs))
           if _cos(embs[2 * i], embs[2 * i + 1]) < COSINE_SEPARATE_BELOW}
    return sep, set(range(len(pairs))) - sep


@tagged("prior_gate")
def verify_pairs(pairs):
    """Indices of pairs whose prior is a genuine continuation.

    On any failure the pair is treated as CONTINUING - that is the current
    production behaviour, so a failed call changes nothing rather than silently
    unlinking everything.
    """
    if not pairs or not has_llm_key():
        return set(range(len(pairs)))

    # Cheap pass first. What it calls SEPARATE needs no LLM call at all, and
    # what remains is small enough that MAX_VERIFY stops truncating the work.
    sep, remaining = cosine_prefilter(pairs)
    if sep:
        log(f"[PriorGate] cosine marked {len(sep)}/{len(pairs)} SEPARATE "
            f"(below {COSINE_SEPARATE_BELOW}); {len(remaining)} to the LLM")
    order = sorted(remaining)
    keep = set()
    for start in range(0, min(len(order), MAX_VERIFY), BATCH):
        sl = order[start:start + BATCH]
        chunk = [pairs[i] for i in sl]
        try:
            # temperature 0: this is a pure selection prompt, and it was
            # VALIDATED at 0. The first real batch ran at production's hardcoded
            # 0.7 and dropped 4 of 40 links where the measurement said ~59%.
            result = llm_complete_json(PROMPT.format(pairs=_render(chunk)),
                                       schema=SCHEMA, max_tokens=400,
                                       temperature=0)
            idx = {i for i in (result.get("continues_indices") or [])
                   if isinstance(i, int) and 0 <= i < len(chunk)}
        except Exception as e:
            log(f"[PriorGate] batch failed, keeping links as-is: {e}")
            idx = set(range(len(chunk)))
        keep |= {sl[i] for i in idx}
    # Anything past MAX_VERIFY was never asked about; leave it alone. This now
    # indexes into the REMAINING list, so the cap bites far later than it did.
    keep |= set(order[min(len(order), MAX_VERIFY):])
    return keep
