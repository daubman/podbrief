# LLM Model Selection Guide

*Updated July 29, 2026. Model landscape changes fast - verify benchmarks before committing.*

PodBrief needs an LLM for three tasks: story scoring/entity extraction (structured JSON), event clustering/dedup (structured JSON), and podcast script writing (free-form text). The model must handle all three well.

## Quick Recommendations

| Hardware | Model | Quantization | Speed | RAM/VRAM |
|----------|-------|-------------|-------|----------|
| **CPU, 32GB+ RAM** | Gemma 4 26B-A4B-IT | Q4_K_M | ~9-14 tok/s | ~16GB |
| **CPU, 16GB RAM** | Gemma 4 12B-IT | Q4_K_M | ~6-8 tok/s | ~8GB |
| **CPU, 8GB RAM** | Phi-4 Mini 3.8B | Q6_K | ~12 tok/s | ~3GB |
| **RTX 3090 (24GB)** | Gemma 4 26B-A4B-IT | Q6_K | ~40-60 tok/s | ~20GB |
| **RTX 3090 (24GB)** | Qwen 3.6 27B | Q4_K_M | ~30-40 tok/s | ~17GB |
| **RTX 4090 (24GB)** | Qwen 3.6 27B | Q6_K | ~50-70 tok/s | ~20GB |
| **Dual GPU (48GB)** | Qwen 3 32B | Q6_K | ~40-50 tok/s | ~24GB |
| **Mac M-series (32GB+)** | Gemma 4 26B-A4B-IT | Q6_K | ~15-25 tok/s | ~20GB |

## Why MoE Models Win on CPU

Mixture of Experts (MoE) models like Gemma 4 26B-A4B have many total parameters but only activate a fraction per token. The 26B-A4B activates 3.8B parameters per token despite having 26B total. This means:

- **CPU inference is fast** because the CPU only computes ~4B params worth of math per token
- **RAM usage is moderate** because the full 26B weights must be in memory, but the compute is cheap
- **Quality is high** because the model has 26B params worth of knowledge to draw from

Dense models (like Gemma 4 12B) activate ALL parameters per token, so a 12B dense model is slower than a 26B MoE despite being "smaller."

## Model Details

### Gemma 4 26B-A4B-IT (Recommended for CPU)

PodBrief's default model. Best balance of speed and quality for CPU inference.

- **Architecture**: MoE, 26B total, 3.8B active per token
- **License**: Apache 2.0
- **Strengths**: Excellent instruction following, reliable JSON output, good summarization
- **Context**: 128K native
- **Download**: `huggingface.co/unsloth/gemma-4-26B-A4B-it-GGUF`
- **Quantizations**: UD-Q4_K_XL (17GB, recommended), UD-Q4_K_M (17GB), Q6_K (20GB for GPU)

**Configuration** (compose.yaml):
```yaml
command:
  - "-m"
  - "/models/gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf"
  - "-t"
  - "6"          # match your P-core count
  - "-tb"
  - "6"
  - "-c"
  - "16384"
  - "--flash-attn"
  - "on"
  - "--cache-type-k"
  - "q8_0"
  - "--cache-type-v"
  - "q8_0"
  - "--load-mode"
  - "mlock"
  - "--parallel"
  - "2"
  - "--cont-batching"
```

### Gemma 4 12B-IT (Budget / Low RAM)

Good fallback for systems with limited RAM or where speed is less critical.

- **Architecture**: Dense, 12B all active
- **License**: Apache 2.0
- **Speed**: ~4 tok/s on i5-14400 CPU
- **Download**: `huggingface.co/google/gemma-4-12B-it-GGUF` (Q6_K ~10GB)

### Qwen 3.6 27B (GPU Recommended)

Best quality in the 27B class but dense architecture makes it slow on CPU. Ideal for GPU inference.

- **Architecture**: Dense, 27B all active
- **License**: Apache 2.0
- **Speed**: ~1.5-2 tok/s on CPU (too slow), ~30-40 tok/s on RTX 3090
- **Context**: 262K native

### Qwen3-30B-A3B-Instruct-2507 (Alternative MoE)

Brand new (July 2026). Instruct-only by design - no thinking mode to disable.

- **Architecture**: MoE, 30.5B total, 3.3B active
- **License**: Apache 2.0
- **Speed**: Comparable to Gemma 4 26B-A4B on CPU (~10-14 tok/s estimated)
- **Advantage**: No `reasoning_effort=none` needed, just works

## CPU Optimization Tips

### Intel Hybrid CPUs (12th gen+)

Pin llama.cpp to P-cores only. E-cores reduce throughput by 20-30% due to synchronization bottlenecks.

```yaml
# compose.yaml
cpuset: "0-11"    # P-cores only (adjust for your CPU)
```

Thread count should match physical P-core count, not HT thread count:
- `-t 6` for 6 P-cores (generation threads)
- `-tb 6` for batch processing threads

### Memory Locking

Lock the model in RAM to prevent swapping:
```yaml
cap_add:
  - IPC_LOCK
ulimits:
  memlock:
    soft: -1
    hard: -1
command:
  - "--load-mode"
  - "mlock"
```

### JSON Schema Enforcement

PodBrief uses `response_format` with `json_schema` for structured output. This uses llama.cpp's GBNF grammar enforcement to guarantee valid JSON, eliminating parse failures. This adds ~10% overhead but removes all retry logic.

## Switching Models

1. Download the new GGUF file into `./llm-models/`
2. Set `LLM_MODEL_FILE` in `.env` (or override in compose.yaml)
3. Set `LLM_MODEL` to a descriptive name
4. Restart: `docker compose up -d --force-recreate llm`

The old model stays on disk as a fallback. To revert, just change the env var back.

## Models NOT Recommended

| Model | Reason |
|-------|--------|
| Kimi K2/K2.6 (1T params) | Needs 350GB+ RAM even at 2-bit quant |
| Mistral Small 4 (119B MoE) | 60GB+ at Q4, too large for consumer hardware |
| Gemma 4 31B (dense) | Under 1 tok/s on consumer CPUs |
| Qwen 3 14B (dense) | Older gen, lateral move from Gemma 12B |
| Phi-4 14B (dense) | 16K context limit |

## Staying Current

The LLM landscape moves fast. These resources help track new models and benchmarks:

- **r/LocalLLaMA** (reddit.com/r/LocalLLaMA) - Community benchmarks, new model announcements, quantization comparisons. The single best source for "what should I run on my hardware."
- **HuggingFace Open LLM Leaderboard** (huggingface.co/spaces/open-llm-leaderboard) - Standardized benchmarks across models
- **Artificial Analysis** (artificialanalysis.ai) - Intelligence Index, speed benchmarks, cost comparisons
- **llama.cpp GitHub releases** (github.com/ggml-org/llama.cpp) - New model support, performance improvements, backend changes
- **Unsloth** (huggingface.co/unsloth) - Best GGUF quantizations (UD dynamic quants preserve quality better than standard)
- **LocalAI benchmarks** (localai.io) - Multi-backend comparisons

Key things to watch for:
- New MoE models in the 20-35B total / 3-5B active range (sweet spot for CPU)
- llama.cpp speculative decoding improvements (can 2-3x throughput)
- Flash attention and KV cache optimizations in new llama.cpp releases
- New quantization methods (AQLM, HQQ) that improve quality-per-bit
