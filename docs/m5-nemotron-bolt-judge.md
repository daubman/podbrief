# Independent judge on the M5 for story labeling

## TL;DR

Use **`qwen3.8-27b`** (`ggml-org/Qwen3.8-27B-GGUF:Q4_K_M`) on the existing
authenticated `:9931` endpoint. It is a different family from production's
Gemma, is already resident, and measured **32.7 t/s decode / 82 t/s prefill**
on 2026-10-17.

Nemotron 3.5 Bolt (`nemotron-bolt`) is also registered on the same endpoint,
but it measured ~2 t/s here and should not be used for bulk work yet - see the
appendix.

## Why a second model at all

The labeling campaign needs a judge from a different family than the
production model - rule 8 in `AGENTS.md`. Production is `gemma4-26b`; a judge
sharing its lineage would reproduce its biases. Qwen is the independence.
Disagreements between the judge and production are informative; agreements
with a same-family model would be correlated noise.

## How to call it

Bearer auth, OpenAI-compatible under `/v1`. The judge lane already exists in
`scripts/lib_endpoint.py`:

```bash
export DSPY_JUDGE_BASE_URL="http://<m5-ip>:9931"     # same hosts as DSPY_TASK_LM_BASE_URL
export DSPY_JUDGE_MODEL="ggml-org/Qwen3.8-27B-GGUF:Q4_K_M"
```

`judge_lm_base()` probes `/health` (no auth needed for the probe) and
`judge_lm_model()` returns `DSPY_JUDGE_MODEL` when set. Scripts that build
their own headers need
`Authorization: Bearer $(cat secrets/m5-api-key.txt)`.

```python
from scripts.lib_endpoint import judge_lm_base, judge_lm_model, task_lm_headers
import json, urllib.request

base = judge_lm_base()
req = urllib.request.Request(
    f"{base}/v1/chat/completions",
    data=json.dumps({
        "model": judge_lm_model(base),
        "messages": [...],          # the exact production batch prompt
        "temperature": 0,           # freshness runs at 0; the judge validates at 0
        "reasoning_effort": "none", # or read message.reasoning_content
    }).encode(),
    headers=task_lm_headers(),
)
resp = json.load(urllib.request.urlopen(req, timeout=180))
msg = resp["choices"][0]["message"]
text = msg.get("content") or msg.get("reasoning_content") or ""
```

## Validation protocol (rule 8, before any bulk run)

1. Hand-label ~100 stories from the `freshness_batch` pool. Write them to disk
   BEFORE reading any model output.
2. Run the judge on those 100 at temperature 0 using the exact batch-shaped
   production prompt, byte-identical.
3. Agreement target: ~84% or better. That is the measured ceiling a 26B judge
   reached against hand labels, so demanding more asks the judge to beat the
   task itself. Two judges scored 75% and 71% on 2026-09-17 with opposite
   biases - record which way misses go, because the direction is part of the
   result.
4. On the disagreements only, run a third check with `nemotron-30b` (also on
   `:9931`, also a different family). Where judge and referee agree against
   the hand label, suspect the hand label; where they disagree, read the
   story.
5. Record agreement rate, malformed-output count, and per-disagreement
   resolution alongside the campaign name, the way the `opus_*` campaigns did.
6. Only then bulk-label. ~6.7k `freshness_batch` examples at a few stories per
   call should finish overnight at the measured rate.

## Limits and failure modes

- **Validate before believing it.** If Qwen misses the agreement bar, the
  fallback on the same endpoint is `nemotron-30b`, and the last resort is
  auditing a subset by hand and accepting a lower-confidence label pool.
- **The router runs `--models-max 2`.** Loading a model while two are
  resident evicts one; a reload costs ~20 s. Serialize campaign calls and let
  the judge stay warm. Do not run the campaign alongside a DSPy trial that
  alternates models.
- **Never during a pipeline.** Check `/api/pipeline/progress` first, launch
  detached, yield to production.
- **Read `reasoning_content` when `content` is empty.** Pass
  `reasoning_effort: "none"` for bulk labels or the token budget goes to
  thinking.
- **First call is slow.** The router loads ~17 GB of weights on first touch;
  budget ~60 s for the initial request, then calls are fast while it stays
  resident.

## What this does NOT fix

A better judge creates labels; whether they feed the optimizer depends on the
plumbing, which moved while this was written (2026-10-17, `3363b50`):

- **Fixed tonight:** per-story slice labels (`llm_example_slice_labels`) exist
  and `backfill_label` writes them - a label on one story inside a 20-story
  batch now lands; previously the call was refused. relevance gained a batch-native
  signature and is un-skipped. Judge output written as slice labels feeds the
  loop directly.
- **Still open:** scorer and dedup stay skipped pending the same batch-native
  treatment; `freshness_batch` still has no DSPy signature, and
  `entity_alias`/`entity_type`/`story_concepts` sit in the registry as
  non-optimisable for the same reason. Labels on those pools accumulate but
  have nothing to optimize until signatures exist.

## Appendix: Nemotron 3.5 Bolt, registered but benched

`nemotron-bolt` (NVIDIA Nemotron 3.5 Bolt 74B-A9B, ~22 GB vendor quant, its
own LiLiCorr drafter) is registered and serving on `:9931` - it loads, the
draft engages, and output is correct. It is parked on speed:

Bolt routes **9 experts per token**. llama.cpp's Metal `mul_mm_id` kernel
ships instantiations for ne20 in {1,2,4,5,6,8,10,16,32,60,64,128,160,256} -
never 9 - so the expert matmul falls back to CPU. Measured 2026-10-17: ~2 t/s
decode, ~10 t/s prefill on llama.cpp 0.7.0, and the same ~3 t/s through
Ollama's bundled llamacpp runner. At that rate a 6.7k-example campaign is
days, not overnight.

Retest triggers: an upstream `ne20=9` kernel instantiation (same one-line
shape as PR #18667), or an Ollama release that runs Bolt on the MLX runner -
0.40.6's manifest accepted the model but routed it to llamacpp.

## Sources

- Judge-validation precedent: `AGENTS.md` rule 8; the 2026-09-17 two-judge
  split in `CLAUDE.md`
- Endpoint contract: `scripts/lib_endpoint.py` (`judge_lm_base`,
  `judge_lm_model`, `task_lm_key`)
- Model detail: `nvidia/NVIDIA-Nemotron-3.5-Bolt-74B-A9B-24GB-GGUF` on HF
## Optional judge upgrade: `qwen-flash-next` on the same :9931 endpoint

```bash
export DSPY_JUDGE_MODEL="ggml-org/Qwen3.8-Flash-Next-GGUF:IQ4_NL"
```

- Qwen3.8-Flash-Next: 125B total / 6B active (the Qwen4-architecture
  preview), IQ4_NL, ~102 GB resident. Same OpenAI-compatible call shape,
  same helper lane - only the model id changes.
- Measured tonight on this machine: 68-80 t/s decode with MTP drafting
  (~2.5x the 27B), correct output at temperature 0.
- Still a different family than production gemma-4-26b - the independence
  requirement holds. Nemotron (`nemotron-30b`) stays the disagreement
  referee.

Plan around:

- **Exclusive residency.** At ~102 GB it evicts every other model under
  the router's models-max 2. That fits the campaign - calls are already
  serialized - but nothing else can run on the M5 endpoint while it is
  loaded, so treat a flash-next campaign as the only thing the router
  does that night. First call after idle pays the load (~1-2 min at this
  size).
- **Validation is still mandatory.** Same protocol: ~100 hand-labeled
  stories, exact batch prompt, temp 0, ~84% agreement bar, nemotron
  referee. If it misses the bar, drop back to qwen3.8-27b - that lane is
  unchanged and still registered.

Suggested order if the campaign has not started: validate flash-next
first (it is the stronger and faster judge if it passes), keep
qwen3.8-27b as the fallback.
