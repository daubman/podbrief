# CPU-MoE serving upgrade plan (handoff spec)

Status: spec for the podbrief agent. Nothing here is deployed or measured on
this box yet. Written 2026-10-14 from the companion personal-infrastructure
project's inference sweep; the relevant research is in that project's model
roster (2026-10-14 section) and roadmap.

## Goal

Use the 4GB GPU + `--cpu-moe` expert offload to (a) speed up the current
gemma4-26B deployment and (b) unlock bigger MoE models (60-100 GB) that are
today non-starters on CPU-only. The workload is scoring/enrichment plus
script and segment writing: throughput-heavy, deadline-bound, batched.

## Ground truth first

Current production (`compose.yaml`, `llm` service):

- `ghcr.io/ggml-org/llama.cpp:server`, gemma-4-26B-A4B-it QAT (~16 GB),
  **CPU-only** - no GPU flags anywhere in the command.
- cpuset `0,2,4,6,8,10` (six P-core threads), `-t 6 -tb 12`, `-b 2048 -ub 512`,
  `-c 32768`, flash-attn on, q8_0 KV, `--parallel 2`, mmap+mlock.
- mem_limit 64G; box has ~65G free after that + the embed container's 16G.
- Measured 2026-09-15: prefill ~45 tok/s, and 4096/2048 batch sizes changed
  nothing - CPU prefill is compute-bound, not batch-bound.
- gemma4-26b is **already an MoE** (A4B = ~4B active). `--cpu-moe` does not
  unlock it for capacity - it is already resident. The GPU play for the
  current model is only about speed, mostly prefill.

## The recipe (what the research says)

From the worked GLM-5.3-744B-on-a-workstation writeup and llama.cpp docs:

- `-ngl 999 -ot "exps=CPU"` (or `--cpu-moe` / `--n-cpu-moe N` on builds that
  spell it that way): put attention, dense FFN, shared experts and the KV
  cache on the GPU; keep routed experts in system RAM. Always-active parts
  on the fast memory, rarely-touched experts on the slow big pool.
- `--n-cpu-moe N` counts layers from the TOP of the stack down, and models
  with dense early layers (DeepSeek-style) offload slightly different counts
  than you expect. Verify what actually landed where in the load log - the
  `llm_load_tensors` lines name every buffer.
- Multi-GPU `--tensor-split` does not apply here; single 4GB card.

**Do NOT use ik_llama.cpp.** The folklore says it is the hybrid-offload
engine; current upstream issues (#1699, #1765) show it ~2x slower on prompt
processing and 1.5-4.4x slower on token generation than mainline on
Qwen3/Gemma4 MoE CPU-offload. Use the mainline image we already ship.

## GPU identification (do this first)

Unknown whether the 4GB card is NVIDIA or something else, and the i5-14400
also has a UHD 730 iGPU. On the host:

```bash
lspci | grep -iE "vga|3d|display"     # what GPUs exist
ls /dev/dri                            # render nodes (Intel/AMD/any-Vulkan)
nvidia-smi 2>/dev/null | head -15      # if NVIDIA, is the driver sane
```

Then the image choice changes:

- NVIDIA card: `ghcr.io/ggml-org/llama.cpp:server-cuda` +
  nvidia-container-toolkit on the host, `deploy.resources` GPU reservation
  or `devices: [nvidia.com/gpu=all]`-style passthrough.
- Intel iGPU or other: `server-intel` or `server-vulkan` image,
  `devices: [/dev/dri]` passthrough. The UHD 730 is slow but real; a 4GB
  discrete card is the better target.

## Step 1 - measure the GPU on the current model (small, reversible)

Add to the `llm` command, in a branch/dry-run compose, NOT deployed:

```
- "-ngl"
- "999"
- "--cpu-moe"
```

If the image does not recognize `--cpu-moe`, use `-ot "exps=CPU"` or
`--n-cpu-moe <layers>` per the build's `--help`. Watch the load log for
which buffers went to GPU vs CUDA_Host/CPU.

Measure with `llama-bench`-equivalent load (or three manual scoring-shaped
prompts: ~2K in, ~200 out) and record PP/TG vs the CPU-only baseline
(~45 tok/s prefill is the number to beat). If the GPU is a 4GB GTX-1650
class card, expect prefill to move a lot and decode to move little - decode
stays RAM-bandwidth-bound by design.

## Step 2 - candidate models for quality headroom

The judge/enrichment task saturated at 27B (gemma4-26b agreement ~84%);
a bigger MoE buys headroom only if the 128GB RAM box can still feed it.
Candidates, in order of fit:

| Model | Total/active | Size | Expected on this box | Note |
|---|---|---|---|---|
| Qwen3.6-35B-A3B | 35B/3B | ~22 GB Q4 | fast, ~15-25 t/s TG | lateral, not an upgrade - same class as current |
| GLM-4.5-Air | 106B/12B | ~60 GB Q4 | ~5-12 t/s TG est | best general-quality-per-GB fit; real headroom |
| DeepSeek V4 Flash | 284B/13B | ~71 GB IQ2 | ~5-10 t/s TG est | frontier-class, tight fit |
| Step-3.5-Flash | 196B/11B | ~75-110 GB | ~5-10 t/s est | vendor ships Q4_K_S for 128GB targets |
| GLM-5.3-Flash | 320B/18B | ~90-101 GB IQ1/IQ2 | marginal, RAM-tight | needs Unsloth fork until `glm5next` lands upstream - wait |

Not candidates: Qwen3-Coder-Next and KAT-Coder (coding-tuned, wrong task),
GLM-5.3 full 744B (~240 GB, does not fit).

Memory check before any download: `mem_limit` 64G must rise to cover model
+ KV + headroom; the embed container's 16G and podbrief itself still count.
A 60-71 GB model is comfortable; 90+ GB means re-budgeting all three.

## Step 3 - the A/B protocol (repo rules apply)

Per AGENTS.md measurement discipline and the same-weights shipping rule:

1. Hand-label a sample to disk BEFORE reading any candidate's output
   (rule 8 - a judge that agrees with your hypothesis is suspect).
2. Temperature is part of the prompt: score/enrich runs at the pipeline's
   configured temps, not the model card defaults.
3. Control group: same story batch through gemma4-26b on the same day.
4. Any winner that ships must then be re-validated as production weights;
   a model that wins on a 50-story slice can still lose on a 1,100-story
   Monday.
5. Never point a test at `llm:8080` while a pipeline is in flight
   (02:00, ~04:45, ~11:45, ~16:00); check `/api/pipeline/progress/{1,2}/<date>`
   first, and run experiments on a second service/port or off-hours.
6. Long jobs detached; deploys only via `./scripts/safe-deploy.sh --all`.

## Compose sketch (Step 2 config, after Step 1 measurement)

```yaml
  llm:
    image: ghcr.io/ggml-org/llama.cpp:server-vulkan   # or -cuda / -intel per GPU finding
    devices:
      - /dev/dri                                     # Intel/Vulkan path
    command:
      - "-m"
      - "/models/${LLM_MODEL_FILE:-gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf}"
      - "--host" - "0.0.0.0" - "--port" - "8080"
      - "-t" - "6" - "-tb" - "12"
      - "-b" - "2048" - "-ub" - "512" - "-c" - "32768"
      - "--flash-attn" - "on"
      - "--cache-type-k" - "q8_0" - "--cache-type-v" - "q8_0"
      - "-ngl" - "999"
      - "--cpu-moe"          # or -ot "exps=CPU" / --n-cpu-moe N
      - "--load-mode" - "mmap+mlock"
      - "--parallel" - "2" - "--cont-batching" - "--metrics"
```

Keep every existing measured knob (cpuset, batch sizes, q8_0 KV, mlock) -
the only deltas are the image, the device passthrough, and the offload
flags. mem_limit moves with model size.

## What to report back

- `lspci`/`/dev/dri` finding and which image family the GPU needs.
- Step-1 PP/TG delta vs the ~45 tok/s prefill baseline, with the load log's
  buffer-placement lines pasted (proof of what offloaded).
- For any candidate tried: model, quant, resident GB, PP/TG, peak RSS vs
  mem_limit, and the hand-label-vs-model agreement numbers.
- Anything that crashed or OOM'd verbatim - especially container `oom`
  events, which here are container-limit problems, not machine sizing.

## Report back - Step 0/1 measured 2026-10-14

**GPU ground truth**: Intel Arc A310 (DG2, pdev 03:00.0, renderD129, 4GB)
plus UHD 730 iGPU (00:02.0, renderD128). No NVIDIA. The right image family
is `server-vulkan` + `devices: [/dev/dri]`; llama.cpp picks the A310 (the
iGPU got enumerated but stayed at 0 resident - pdev in fdinfo proves it).

**Step 1 result: negative.** Ran `server-vulkan` b11610 in a side container
(`llm-vk-test`, port 8081, `/dev/dri` passthrough, `-ngl 999 -cmoe`,
same model file and flags otherwise). Verified the offload worked:
2.69GB resident in A310 local VRAM, `drm-engine-render` ticking.
Measured on P-core sibling threads (1,3,5,7,9,11; production holds the
thread0s) and once on E-cores (12-15):

| config | PP t/s | TG t/s |
|---|---|---|
| CPU-only prod (b11610, 6x P-thread0) | 47.5 cold, 39-41 under load | ~7-12.7 |
| Vulkan -cmoe on P-sibling threads | 29.8 cold | 7.3-7.7 |
| Vulkan -cmoe on 4 E-cores | 25.8 | 4.1 |

The A310 adds nothing for this model: 80% of the weights are CPU-resident
experts either way (A4B), so the card only ever held the ~2.7GB
dense/attention/KV slice, and its compute does not beat the P-cores even
for that slice. TG is RAM-bound by construction - unchanged, as predicted.
PP came out *slower* than pure CPU. Container removed; production `llm`
(CPU-only, now b11610) untouched throughout.

**Implication for Step 2**: a bigger MoE would shift even more weight to
system RAM; the A310's role would be the same prefill slice it just lost
at. The realistic path to a bigger model is CPU-only with more RAM
budget, i.e. GLM-4.5-Air at ~60GB is a `mem_limit` question, not a GPU
question. The A/B gate for it must still be end-to-end pipeline
throughput - decode at 5-10 t/s estimated for GLM-4.5-Air vs ~10-12
measured for gemma4-26b could blow the morning window even at better
quality.
