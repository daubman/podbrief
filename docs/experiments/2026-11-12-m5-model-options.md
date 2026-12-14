# 2026-11-12 - M5 model options for PodBrief

Researched against the M5's actual constraints: llama.cpp router on
`<m5-ip>:9931`, models-max 2 resident, ~120 GB usable unified memory,
OpenAI-compatible chat-completions only. Every claim below is either from
the linked source or from PodBrief's own validation runs.

## The headline: `gemma-4-31B-it` - a same-family production upgrade candidate

`unsloth/gemma-4-31B-it-GGUF` (dense 30.7B, UD-Q4_K_XL ~18-20 GB, 256K ctx,
MTP drafter available) currently tops the OpenWeights Bench leaderboard at
99.3 overall / 94.7 on hard questions - the highest-ranked open-weight
model on that board. Production runs `gemma-4-26b-a4b` (MoE, 26B/4B active).
The 31B is the SAME family, so an A/B on production prompts is apples to
apples - unlike every judge experiment, family bias is not the concern here.

**Proposed experiment** (M5, no production impact):
1. Load `unsloth/gemma-4-31B-it-GGUF:UD-Q4_K_XL` on the router (~18 GB -
   co-resides with the 27B judge under models-max 2).
2. Score the 575 labeled scorer slices + the dedup pair-gold through the
   EXACT production prompts on both 26B-A4B and 31B at temperature 0.
3. Decide on agreement with hand labels, not vibes. Pre-register: 31B wins
   only if it clears 26B's number by a margin outside sampling noise.

**If it wins, the production swap is a real decision, not a free one**: the
26B-A4B is a 4B-active MoE; the 31B is fully dense - on the production CPU
box every token costs ~7x the compute of the MoE's active params. Expect
decode to slow roughly proportionally (the enrichment load-gate and the
pending `-tb 6` / interval-45 changes absorb some of it). Measure
`prompt eval time` t/s on the prod box before committing; the quality win
has to survive the wall-clock one.

## Judge lane - stop trying to buy past the freshness problem

Five families have now failed freshness judging (~80-84% ceiling, all
stale-ward). That is a threshold-definition problem, not a model problem -
no listed model will fix it. For tasks with sharper boundaries the roster
is already deep; candidates ranked for NEW judge validation:

| model | status | note |
|---|---|---|
| `ggml-org/Qwen3.8-Flash-Next-GGUF:IQ4_NL` | loaded, measured | 80.2% snap / 58.3% reasoning on freshness; fastest judge tested (3.5-12s/call); 176B MoE keeps whole router to itself (~102 GB) |
| `ggml-org/Qwen3.8-27B-GGUF:Q4_K_M` | loaded, registered fallback | the boring correct choice; ~11s/call |
| `incoai/Qwen3.8-27B-DFlash2-GGUF` | loaded, unmeasured | DFlash decode variant - same weights class, faster; a re-validation is cheap if the 27B lane is ever revisited |
| `unsloth/Mistral-Small-4-119B-2603-GGUF:Q4_K_M` | loaded, unmeasured | newest family on the roster; genuinely independent of Gemma AND Qwen - worth one validation batch (~10 min) the next time a judge is needed |
| `ggml-org/gpt-oss-120b-GGUF:MXFP4` | loaded, measured | prior best freshness score (81.3%); OpenAI-leaning weights, still third family |
| `nvidia/NVIDIA-Nemotron-3.5-Bolt-74B-A9B-24GB-GGUF` | loaded | needs the non-NVFP4 build on Metal (Mamba layers CPU-fallback otherwise); ~45 t/s achievable on M5 per published Mac measurements |
| `ggml-org/MiMo-V2.6-Distill-Qwen-9B-GGUF:Q8_0` | loaded | small referee/tiebreak lane |
| `Qwen/Qwen3-Embedding-4B-GGUF:Q4_K_M` | loaded | embeddings, not a judge - see below |

## The underused asset: `Qwen3-Embedding-4B`

Already resident, never used by PodBrief. The dedup miss class measured
twice now (GLP-1 recall, Binance hack, the Florida jet pair 133842/135202)
is STRUCTURAL: same-event pairs that never share a batch are never
compared. An embedding pre-pass - cosine-similarity over title+summary
embeddings, flag the top-k pairs across topics for the dedup batcher -
would close that gap cheaply. Embeddings run on the same :9931 endpoint;
the call shape is one POST per story batch. This is the highest-leverage
new capability the M5 roster offers today.

## Not worth chasing

- **Bigger freshness judges.** gpt-oss-120b (81.3%), Flash-Next (80.2%),
  qwen-27b, MiMo, production gemma all landed in the same band. The hand
  labels say the boundary itself is contested.
- **300B+ GGUFs** (GLM-5.3, DeepSeek V4, Kimi-class). They exist at IQ1/IQ2
  in the 90-110 GB range, would own the whole router for one lane, and
  llama.cpp support for the newest archs lags upstream. Flash-Next already
  demonstrates the exclusive-residency cost for marginal judge gain.
- **NVFP4-native builds on Metal.** Nemotron Bolt needs the GGUF Q4_0
  variant (already the one loaded) - the NVFP4 Mamba layers fall back to
  CPU and lose ~5x decode speed.

## Recommended order

1. **gemma-4-31B scorer A/B** (the only option that could improve
   production output itself). ~18 GB, co-resident, exact production prompts,
   existing gold. One evening on the M5.
2. **Embedding-assisted dedup spike** - `Qwen3-Embedding-4B` is already
   there; a script that flags cross-topic near-duplicate pairs for the
   batcher closes the measured structural gap.
3. **Mistral-Small-4 judge validation** - only when a judge is actually
   needed; ten minutes against the existing 72-label blotter set is the
   cheapest possible check.

---

## Results added 2026-11-12 (both experiments run)

### 1. gemma-4-31B scorer A/B - REJECTED for production scorer

15 production scorer batches replayed verbatim on the M5 router at temp 0
with `ENRICHMENT_SCHEMA` grammar (the production call shape - discovered
two gotchas: enrichment uses `max_tokens=7000` not 1500, and
`response_format` json_schema is required or output comes back fenced
and truncated).

| | 26B-A4B (prod) | 31B-it |
|---|---|---|
| parse rate | 15/15 | 15/15 |
| batch latency (M5) | median 18.8s | median 89.1s (~4.7x) |
| score MAE vs prod output | 0.038 | 0.081 |

Dedup: the 31B merged MORE, and on hand-check its extra merges were
mostly correct same-event clusters production missed (Anthropic IPO
trio, the full 4-story DC shooting cluster, an Etihad bonus pair, a
Euclid pair) with no observed over-merges. Its "missed" merges were
links to stories outside the batch, not real misses.

Verdict: modest dedup-quality edge, but ~4.7x slower on the M5 and the
production box is CPU-only where the A4B MoE's 4B-active decode
advantage compounds - a dense 31B scorer is infeasible there at current
batch sizes. The 31B stays registered on the M5 as an offline
judge/adjudicator, where its stronger merge instinct is a feature.
Model + MTP drafter downloaded to `~/llm-models/`, preset added to
`~/.config/llama/models.ini` (SIGHUP the router to register).

### 2. Embedding-assisted dedup - validated as candidate generator

Full spike and adjudication in `2026-11-12-embedding-dedup-spike.md`.
Summary: 33,722 stories embedded in 764s; ~1.2% of stories have a
cross-topic NN at cosine >= 0.90; confirmed 12 same-event groups through
a 31B adjudication pass and wrote 9 `duplicate_of` merges prod had
missed. Hard false-positive floor from recurring series titles means
embeddings can only GENERATE candidates for an LLM adjudicator -
recommended shape is an offline periodic job, not a live pipeline stage.
