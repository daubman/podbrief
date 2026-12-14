# Open-model learnings, measured in production

Everything here was measured against hand-labeled data in PodBrief's actual
workloads, not benchmark tables. The experiment writeups in
`docs/experiments/` carry the full data; this is the digest. The ensemble/judge
findings generalize beyond this project - they are about how small open
models behave as evaluators, which is the least well-documented part of
using them.

## 1. Dedup-style binary judgment is a threshold tradeoff, invariant across architectures

Measured 2026-11-28 across four generative models on 171 adjudicated
same/different story pairs, exact production prompt shape:

| model | separation accuracy | merge recall | latency |
|---|---|---|---|
| gemma-4-26b (production) | 88.5% | **85.0%** | 16s/batch |
| gemma-4-31b | 90.8% | 75.0% | 73s |
| qwen3.8-27b | 85.5% | 77.5% | 82s |
| mistral-small-4-119b | **93.9%** | 65.0% | 69s |

**Every model that separates better merges worse.** There is no dominant
model - each architecture sits at a different point on the same
separation/recall curve, and the production model happens to sit at the
best point *for its latency class*. A prompt tightening moved the same
model along the curve in exactly the same way (+5.4pp separation, -10pp
recall). Before arguing about architectures, decide which side of the
tradeoff your application can afford. For us a missed merge is repairable
downstream and a false merge silences a story entirely, and the fleet
still barely nets out - that's how steep the curve is.

## 2. Ensembles can underperform their best member - family diversity is not error independence

Measured 2026-12-08, 30 hand-labeled production pairs:

| lane | accuracy |
|---|---|
| gpt-oss-120b alone | **90%** |
| 3-model majority (gemma+qwen+gpt-oss) | 83% |
| qwen3.8-27b | 77% |
| gemma-4-26b | 70% |

gemma and qwen miss *the same hard pairs* (arc-angle cases where two
stories share people but cover different events). Majority vote therefore
amplifies their correlated error instead of cancelling it. The ensemble
was designed for family diversity and the families are genuinely different
- but the failure modes correlate anyway. If you build a model panel,
validate it per error class: which items does each member miss, not just
how often. Two models from different families that fail the same way are
one vote, not two.

## 3. Decision models (zero-decode) work for pairwise comparison, fail long-context relational judgment

clef-flash 9B, a decision model that answers typed questions with
calibrated probabilities in one forward pass (zero decode, 0.33-1s per
decision, verified `output_tokens: 0`):

- **Dedup (pairwise comparison): PASS.** 90.8% separation / 72.5% recall at
  0.33s/decision - accuracy on the same tradeoff curve as generative
  judges, but the *calibrated probabilities* are the differentiator:
  p<0.1 was never wrong in 71 cases. Generative judges emit bare labels;
  a calibrated confidence enables triage.
- **Freshness (integrating dozens of prior-coverage items): FAIL.**
  Best accuracy at any threshold 70%, *below the 75% majority-class
  baseline*. No calibration (the "confident" bucket was still 50% wrong).
  At 9B in one forward pass, integrating many evidence items does not
  happen; the model falls back to classifying story type.

The scope rule: zero-decode decision models are viable for compact
symmetric comparisons where all evidence fits in a small state, not for
relational judgment over long contexts. Test your own shape before
believing either direction.

## 4. Triage is the architecture calibrated probabilities enable

Simulated on the gold: clef decides pairs outside [0.2, 0.8] confidence,
the generative ensemble takes the uncertain middle. Result: **exactly
matches pure-ensemble accuracy while deciding 43% of pairs at prefill-only
cost** (~60% of the compute). Narrower confidence bands degrade accuracy -
the midrange is genuinely uncertain and must escalate. The ceiling is the
ensemble's own quality, so this compounds with finding 2: fix the panel
first.

## 5. Small models have prompt-shape degeneracies that benchmarks never show

nemotron-3.5-lightning-30b, through the production pairwise-dedup prompt,
answered "same" for 30/30 pairs including obviously unrelated ones.
Bisected (full repro in the upstream llama.cpp issue): the prompt's
duplicate-framing ("was marked as a duplicate") and the strict-output line
("Answer with ONLY the single word") are each harmless alone and fatal
together - the framing anchors toward confirming the dedup system's
judgment and the strict line removes the token budget needed to reason off
the anchor. The same model answers correctly in a compressed prompt shape.
Lesson: **validate a judge on the verbatim production prompt shape, not a
paraphrase.** A model can look fine in every probe and be broken in the
one shape that ships.

## 6. Reasoning behavior is per-model and mostly undocumented

- **gemma-4 on llama.cpp**: pass `reasoning_effort: "none"` or the entire
  token budget goes to hidden reasoning and content returns empty. This
  failure looks like a parse error, not a reasoning error - an eval lost
  every batch to it before the cause was found.
- **gpt-oss-120b**: ignores all reasoning-effort controls and reasons
  anyway; the reasoning length scales with problem difficulty. A small
  max_tokens truncates mid-reasoning and the verdict never lands.
  Generation stops at EOS regardless, so over-budgeting costs nothing -
  set max_tokens high for judge tasks.
- **Token-budget truncation corrupts downstream output in ways length
  checks miss**: a long deliberation truncated a narrated paragraph
  mid-sentence, and assembly concatenated the next story straight onto
  the dangling clause. Guard for sentence completeness, not just length.

## 7. Serving-stack version effects are real but smaller than release notes suggest

The llama.cpp gemma4 multi-sequence prefill optimization (~2.5x in
upstream benchmarks) delivered **15-28%** in production scoring rounds -
decode dominates the workload, so prefill gains help less than hoped.
Measure your own workload shape before expecting benchmark numbers. That
said, take the updates: the same release fixed sliding-window-attention
cell reuse and KV rotation bugs that touch production's exact serving
path, and a truncations-at-temp-0 class.

## 8. Judge validation discipline

Every number above exists because of one rule: hand-label a sample and
write it to disk BEFORE reading any model output, then grade the model
against the labels - never against what production or another model
answered. Two validated judges once scored 75% and 71% against the same
hand labels *with opposite biases* - which is itself the finding: these
tasks are thresholds, not error rates. If your judge disagrees with
production in the same direction as your hypothesis, suspect the judge.
