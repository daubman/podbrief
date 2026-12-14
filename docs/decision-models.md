# Decision models - what podbrief should try and how

Written 2026-11-28. This file is the podbrief-actionable subset of the broader
decision-model landscape notes maintained in the companion
personal-infrastructure project. **Nothing here is measured on podbrief data
yet - every candidate needs the standard validation protocol before it touches
production.**

The M5 setup below is an example experiment lane, not a requirement. Any local
inference machine with enough memory can substitute, but the timings quoted
here are hardware-specific measurements from that example setup.

## Why this matters here specifically

Decision models answer typed questions - `choice`, `noul` (true/false
probability), `score` (ordered rubric levels) - over a state, returning
calibrated probabilities in **one forward pass with zero generated tokens**.
The production pipeline spends most of its LLM time generating short answers
to structured questions at CPU decode speed. A decision model pays only the
prefill. On the M5 Pro a 26B decision model answers in 0.84 s median; the
same machine class of work takes many seconds per story through gemma-4-26b
generation. 86% of pipeline LLM time is shared, decision-shaped work.

## The pipeline's decision-shaped tasks

| Pipeline step | Decision shape | Question type |
|---|---|---|
| story scoring | rubric levels | `score` |
| freshness keep/drop | yes/no | `noul` - **VALIDATED NEGATIVE 2026-12 (96 hand labels: 70% best accuracy, below the 75% majority baseline, no calibration). 9B zero-decode cannot do long-context relational integration. Dedup pairwise shapes DID pass. See experiments/2026-11-28-clef-freshness-validation.md** |
| dedup candidate pairs | yes/no per pair | `noul` |
| topic/section routing | pick from fixed topics | `choice` |
| geo filter (us vs world) | pick or yes/no | `choice`/`noul` |

One request can pack up to 64 questions against the same state, so a story
can be scored, freshness-checked and routed in a single call.

## The family rule - read before choosing anything

**bison-1 and groundhog-1 are post-trained from Gemma 4 - the SAME family as
production gemma-4-26b.** They are candidates to *replace* parts of
production scoring after validation, but they can **never** serve as the
independent judge of production output - same-family correlation invalidates
exactly what the judge exists to catch. The independent-family lane is the
Qwen-based models (clef, clef-flash, decider), the same structural role
nemotron-30b fills today.

## What to try, in order

### 1. clef-flash on the M5 - the validator (do this first)

Cloudflare's 9B Qwen3.5 fine-tune, Apache-2.0, vision-capable, 256K context.
Qwen-family, so independent of production Gemma. Two working paths on the M5:

- **Ollama (simplest):** `ollama pull clef-flash` (11 GB), then POST to
  `http://127.0.0.1:11434/v1/systemone`. NOTE: `:11434` has NO AUTH - fine for
  a LAN-only experiment script, never in shipping code (the test suite
  enforces this).
- **llama.cpp :9931 (shippable):** the `clef` architecture is native in the
  router's build. `llama serve -hf ggml-org/Clef-Flash-GGUF` shape; to run it
  on the authenticated router ask for a models.ini preset (M5-side change).
  VERIFY the GGUF architecture field says `clef` - some community conversions
  are plain qwen35 text models with no decision head.

Call shape (same everywhere):

```json
POST /v1/systemone
{
  "model": "clef-flash",
  "state": "<story title + body>",
  "questions": {
    "relevance": {"type": "score", "instructions": "...",
                  "criteria": ["not relevant", "...", "must hear"]},
    "fresh": {"type": "noul", "instructions": "Does this story contain new information beyond prior coverage?"},
    "topic": {"type": "choice", "instructions": "...",
              "criteria": {"us_news": null, "world_news": null, "tech": null}}
  }
}
```

### 2. groundhog-1 on the M5 - the production-shape experiment

26B/4B-active MoE post-trained from Gemma-4-26B-A4B (production's base),
MIT/Apache. Proven Apple Silicon port: `pratikgx/groundhog-1-MLX-4bit`
(13.2 GB, includes the decision engine code), 0.84 s/decision on a weaker
M5 Pro, 30/30 agreement with Baseten's hosted API. Runs via mlx-lm, NOT the
:9931 router - it is a separate MLX process, so coordination with the
experiment-machine operator is needed before loading 13 GB next to other jobs.
Validation target: does it reproduce production gemma scores closely enough
to be a drop-in, and where it diverges, which is right per hand labels?
Because it is same-family, agreement is NOT evidence of correctness - grade
against the hand labels, not against production.

### 3. clef-flash GGUF on the podbrief server CPU - the endgame if it works

llama.cpp serves clef natively, and the server already runs
`ghcr.io/ggml-org/llama.cpp:server`. A 9B decision forward pass at CPU prefill
rates (production measures ~45 tok/s prefill on the 26B; a 9B should run
roughly 2-3x that) puts a ~1K-token story decision in the 4-10 s range with
zero decode. That is not obviously better than the current batched scoring -
**measure one forward pass against real story shapes before designing anything
around it.** Memory footprint ~11-12 GB at q8 plus KV, within the 64G limit.

### 4. bison-1 - only if accuracy beats speed

31B dense, the #1 open decision model in the world (75.9 AA Decision Index,
best measured calibration). 16.1 GB MLX port exists, 1.54 s/decision on M5
Pro. Same Gemma family - same judging prohibition as groundhog.

### New since 2026-11-28

- **Nemotron 3.5 Decision 8B - releases Dec 15** (NVIDIA, open weights):
  Ministral-3 bidirectional encoder, text-only, 262K positions. The only
  decision model designed to be POST-TRAINED on your own labeled examples
  (NeMo AutoModel recipes ship with it; the training side is CUDA-oriented,
  but base inference should run anywhere). Neither Gemma nor Qwen family -
  a true third-family referee, and podbrief's existing hand-labeled sets
  are exactly its fine-tuning input. Evaluate when weights land.
- **v1.1.1 API rework (verified in release notes):** pool spans and
  attention spans REPLACE the decision order/group batch fields - write any
  new integration against the pool-span API, not the old fields. v1.1.1 also
  fixes the clef-flash load crash on ARM CPUs and reworks SWA cell reuse
  (touches gemma sliding-window serving).
- **clef-omni** (Cloudflare, audio+video+image+text input): now servable in
  llama.cpp 1.1.1. No podbrief use case today (text pipeline), noted for
  completeness.

### Not worth it right now

- **pplx-decider v1.3** (Qwen-family, would be a strong independent judge):
  needs a patched llama.cpp build (protocol v4). M5-side project, parked.
  Its unique `locate` primitive (verbatim span extraction) has no podbrief use.
- **tev1 / nimble** (small, CPU-cheap): bottom-tier accuracy. Only interesting
  if a high-volume low-stakes gate emerges.
- **Hosted APIs** (jev-1.14 $0.042/M, d1.3-ultra, Baseten hosted): story text
  is third-party copyrighted content plus listener-personalized context -
  keep it local. Exception: Baseten hosts the SAME bison/groundhog weights
  ($0.035-0.10/M), useful as an agreement reference when validating the local
  port, using only already-public test data.

## Validation protocol (non-negotiable, per project measurement discipline)

**2026-12 methodological correction, measured on production dedup gold:**
independent-family hosting is not enough - gemma and qwen miss the SAME hard
arc pairs, so their errors correlate and majority vote amplifies instead of
correcting (gpt-oss-120b alone: 90%; the 3-model ensemble: 83%). Validation
must measure PER-ERROR-CLASS independence, not headline agreement: compare
WHICH items two candidates miss, not just how many. Also measured: nemotron-
3.5-lightning is REJECTED as a judge - it answers "same" to every pair
through the production-shape NEWDEV prompt at temp 0 (prompt-shape-specific
degeneracy; correct in simplified shapes, but the production shape is what
the lane must serve).

1. Hand-label ~100 real scored stories (score + freshness + topic) and write
   them to disk BEFORE reading any decision-model output.
2. Run the exact production question shapes at the production temperature
   equivalent (decision models have no temperature - probabilities instead).
3. Grade against the hand labels, never against production answers - "agrees
   with gemma" is a null result for a same-family model and circular for any.
4. Check calibration, not just accuracy: bucket the probabilities and compare
   hit rates. Vendor calibration does not transfer to our data (llama.cpp's
   own docs warn about this).
5. Use clef/clef-flash (Qwen) as the referee when a Gemma-family candidate
   diverges - never the reverse.

## Status

2026-11-28: research complete, nothing downloaded or measured yet. The
experiment-machine operator decides what loads there; the CPU experiment needs
a quiet window (gate on pipeline activity as always).
