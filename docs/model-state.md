# Model state - experiment machine and podbrief server (shareable overview)

Written 2026-11-28, updated 2026-12-08. This is the single orientation doc
for what inference capacity exists, where, and what is worth trying. Deeper
detail lives in:

- `docs/decision-models.md` (this repo) - decision models, the biggest open
  opportunity for this pipeline
- `docs/cpu-moe-upgrade-plan.md` (this repo) - server GPU-offload spec
- `docs/m5-nemotron-bolt-judge.md` (this repo) - the judge-lane protocol
- the companion personal-infrastructure project's model roster - every
  experiment-machine measurement, dated
- the same project's decision-model notes - the full decision-model landscape

The M5 Max laptop below is an example experiment machine, not a dependency or
a requirement. Any authenticated OpenAI-compatible inference machine with
enough memory can play the same role; production must fail open when it is
absent. Measurements marked M5 are hardware-specific results from that example
setup.

## The two machines

| | M5 Max-class laptop (`<m5-ip>`, DHCP in this example) | podbrief server (`<server-ip>` in this deployment) |
|---|---|---|
| Memory | 128 GB unified, 610 GB/s, GPU-resident inference | 123 GB RAM, ~70 available, CPU-only inference today |
| Role | experiments, judges, validation, burst capacity | production pipeline, 4 runs/day, unattended |
| Availability | a laptop - best-effort, never blocking (M5_SCREEN fails open) | household production - do not add load outside the plan |
| Constraint | --models-max 2, ~112 GB practical ceiling | 64G container limit, 6 P-core threads for the LLM |

## What the M5 offers right now

All router models are OpenAI-compatible at `http://<m5-ip>:9931/v1` with the
bearer key (server .env already has it as DSPY_TASK_LM_BASE_URL). Only 2
models resident at a time; first call after idle pays the load (30s-2min).
**Never call during an active pipeline** - production scoring already uses
this router for gemma4-26b overflow and experiments share the GPU.

| Alias | Size/speed measured | What it is for |
|---|---|---|
| `gemma4-26b` | ~16 GB, production-identical weights | A/B arms that must ship. `task_lm_model()` requires it |
| `qwen4-35b` | **104-121 t/s decode, 1769 t/s prefill, measured 2026-12-08** | THE PRIMARY model on this router since 2026-12-08 (bake-off passed: equal correctness to the 27B at 2-5x speed and 2-4x fewer tokens). Vision-capable. Judge revalidation per protocol still pending - speed is not agreement |
| `qwen3.8-27b` | 36-53 t/s decode | Fallback independent-family lane (validated path in m5-nemotron-bolt-judge.md) |
| `nemotron-30b` | fast MoE | **REJECTED as judge 2026-12** (answers "same" to every pair through the production NEWDEV prompt shape) - do not use for judging; other uses unproven |
| `mistral-small4-119b` | 119B MoE, newly registered, partially benchmarked | Candidate quality/judge tier - evaluation incomplete, treat as unproven |
| `gemma4-31b` | dense 31B | Larger gemma for capacity questions; same family as production |
| `devstral2-24b` | 29-108 t/s (embedded draft) | coding-side experiments |
| `gpt-oss-120b` | large, slow on this hardware | mostly historical - do not build on it |
| `qwen3-embedding` | small, always-on | embeddings for any experiment |
| `mimo9b`, `xing4-29b`, `nemotron-bolt`, `pplx-decider` | parked | broken speed, broken MTP, or broken protocol - do not use (reasons in the companion model roster) |

Outside the router, on-demand only (the experiment-machine operator starts them):

- **Edge0-145B** - REDUNDANT as of 2026-12-08 (qwen4-35b matches its speed
  class in mainline llama.cpp without a separate engine). Frozen, kept
  installed. Do not build on it.
- **Inkling 2 Mini** - lane closed 2026-12-08 (slower than qwen4-35b,
  reasoning-forward leaks planning into output, weaker DeepSWE). Historical.

## What the podbrief server runs, and what it could run

Production today: gemma-4-26B-A4B QAT CPU-only, ~45 tok/s prefill, plus a
Qwen3-Embedding-4B container. The CPU-MoE upgrade plan (spec written, not
deployed) adds the 4GB GPU for expert offload - read cpu-moe-upgrade-plan.md
before touching it.

The server's most interesting new option is **decision models on CPU**:
a decision costs one prefill and zero decode, and CPU decode is the exact
bottleneck production pays today. clef-flash (9B) is natively served by the
same llama.cpp build already deployed. See decision-models.md, experiment 3 -
measure one forward pass against real story shapes before designing around it.

## Decision models - the short version (full detail in decision-models.md)

| Candidate | Family | Where | Role |
|---|---|---|---|
| clef-flash 9B | Qwen (independent) | M5 today, server CPU testable | validator/judge candidate, then maybe production decisions |
| groundhog-1 26B | **Gemma - same as production** | M5 (MLX port proven) | production-shape experiment; NEVER a judge of gemma output |
| bison-1 31B | Gemma | M5 | accuracy ceiling, same judging prohibition |
| tev1/nimble small | mixed | anywhere | low-stakes gates only |

## December update - two things changed

- **Qwen4-35B-A3B is THE PRIMARY on the M5 as `qwen4-35b`** (promoted
  2026-12-08 after a bake-off): measured 104-121 t/s decode and 1769 t/s
  prefill, correct JSON on judge-shaped prompts, clean direct answers at
  effort-none, vision working, MTP drafting embedded. Correctness equal to
  qwen3.8-27b on execution-verified tasks at 2-5x the speed and 2-4x fewer
  reasoning tokens. Before using it as a judge: the same hand-labeled
  validation as any candidate - speed does not imply agreement. Longer term it is also a candidate for a production refresh on
  the server CPU (3B-active MoE + hybrid linear attention is the cheapest
  quality-per-CPU-cycle shape yet seen - but a production model change
  invalidates every calibrated threshold, so treat it as a measurement
  project, never a swap).
- **Nemotron 3.5 Decision 8B releases Dec 15**: open, and uniquely
  POST-TRAINABLE on your own labeled examples - the hand-labeled validation
  sets this project already produces are exactly its input. Neither
  Gemma nor Qwen family, so it can referee even where clef judges.

## Suggested experiment order for the podbrief agent

1. **clef-flash freshness validation is DONE and negative** (2026-12, 96
   hand labels: below the majority baseline, no calibration) - freshness is
   OFF the decision-model order. Pairwise dedup DID pass. Scoring and
   routing remain untested either way.
2. **Measure one clef decision forward-pass on the server CPU** against real
   story shapes - decides whether CPU decision models are worth designing for.
   Target the v1.1.1 pool-span API, not the old order/group batch fields.
3. **groundhog-1 production-shape comparison** on the M5 - graded against the
   SAME hand labels, never against production answers.
4. Only then: whether decision calls replace any production scoring stage,
   with the usual pre-registration and control group.

Methodological correction now in force: judge validation must compare
PER-ERROR-CLASS independence (which items each candidate misses), not
headline agreement - measured 2026-12: gemma and qwen miss the same hard
pairs, so family independence alone does not buy error independence.

## Hard rules recap

- Never run experiments against the production endpoint during a pipeline.
- Never reference :11434 (Ollama, no auth) in shipping code.
- The M5 is best-effort: unreachable means skip, never block.
- Nothing on this page is validated on podbrief data yet. The measurement
  discipline in AGENTS.md applies to every candidate above.
