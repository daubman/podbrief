# Dedup prompt-tightening eval (2026-11-28)

**Status: prompt lever measured and REJECTED per pre-registered criterion.
Model comparison still running at time of writing.**

## Pre-registered design

- Gold: 131 DIFFERENT pairs (admin-verdict over-merges unmerged over two
  weeks of M5-screen audits) + 40 SAME pairs (unanimous-judge correct merges).
- 10 pairs per synthetic batch in exact production scorer format: verbatim
  prompt, ENRICHMENT_SCHEMA grammar, temp 0.7, max_tokens 7000,
  `reasoning_effort: none` (without it the M5 gemma build burns the whole
  budget on reasoning and returns empty content - the documented failure).
- Control: verbatim production item-4 duplicate_of instruction.
  Treatment: same instruction plus the four observed failure classes
  (different studies, different projects/deals, different developments in
  an arc, event vs reaction/explainer).
- Ship criterion fixed before running: treatment improves different-
  accuracy >=10pp on gemma-4-26b with <=5pp loss on same-accuracy.

## Results (gemma-4-26b, production weights)

| metric | baseline | treatment |
|---|---|---|
| different-accuracy (131 pairs) | 88.5% | 93.9% (+5.4pp) |
| same-accuracy (40 pairs) | 85.0% | 75.0% (-10.0pp) |
| batch latency | 16.2s | 17.4s |

**Fails the ship criterion on both arms.** The +5.4pp separation gain is
below the 10pp bar, and the -10pp merge loss is double the 5pp tolerance.

## The nuance that matters

Pair-level inspection of the losses:

- The treatment's 7 fixed over-merges are ALL clean wins (event vs
  reaction/timeline, live-vs-preview, distinct breaches, lawsuit vs bill)
  with ZERO previously-correct separations broken.
- The treatment's 4 dropped merges are mostly gold noise: unanimous-judge
  "same" pairs include borderline arc-coverage the judges themselves
  over-merged (the COP31 straight-report vs opinion angle is the one clear
  real regression; the GTA-PC-port and Huang-post-scandal pairs are
  genuinely arguable). The -10pp overstates the true cost.

So the tightened prompt moves along the precision/recall tradeoff curve
rather than dominating the baseline. This matches the standing lesson
from judge validation: dedup is a threshold task, not an error-rate task.

## Where the over-merges actually come from

Title-overlap distribution across the 131 gold pairs: 99 of 131 (76%) sit
below 0.35 overlap - far outside deterministic `_titles_match` territory.
The production over-merge problem is the LLM's in-batch decisions, not
the deterministic passes, so the prompt was the right lever to test. It
is simply a weak lever: gemma-4-26b already separates 88.5% correctly in
isolation, and the residual errors are the hardest borderline cases where
any instruction strong enough to catch them also catches true merges.

## Conclusion

Do not ship the tightened prompt. Pass C (auto-unmerge at 95% measured
precision, force_separate-pinned) remains the correct repair mechanism;
it operates downstream with judge consensus and a title-overlap guard,
which is a strictly better precision position than a single upstream
prompt decision. The marginal value of also fixing upstream is small
because pass C already catches the same pairs hours later.

## Model comparison (complete)

Baselines, same batches and gold, no prompt changes:

| model | diff-accuracy | same-accuracy | latency/batch |
|---|---|---|---|
| gemma-4-26b-A4B (production) | 88.5% | **85.0%** | **16.2s** |
| gemma-4-31b | 90.8% | 75.0% | 73.4s |
| qwen3.8-27b | 85.5% | 77.5% | 81.7s |
| mistral-small-4-119b | **93.9%** | 65.0% | 69.0s |

**The tradeoff is invariant across architectures.** Every model that
separates better merges worse: mistral is the best separator (93.9% -
matching the tightened-prompt gemma26b with no prompt change at all) and
the worst merger (65%). gemma-4-26b has the best merge recall of the
fleet AND competitive separation at 4-5x lower latency. There is no
dominating model because dedup is a threshold task; each architecture
just sits at a different point on the same curve.

Decisions this supports:

1. **Production scorer stays gemma-4-26b.** Nothing approaches its
   cost/quality frontier; the 4-5x latency premium of every alternative
   buys worse merge recall, and no separation gain matters enough to
   compensate while pass C already repairs the separation-side errors
   downstream at 95% precision. No case for change.
2. **No screen-fleet change.** The ensemble's unanimous-vote design
   means the most separation-prone judge sets the false-positive floor.
   Mistral's 65% merge recall would vote 'new'/'different' on true
   merges constantly - useful for nothing in the confirmation direction
   and redundant in the detection direction, where pass C already runs
   at 95% measured precision with the overlap guard.
3. The eval gold + harness (`/tmp/dedup_eval.py` on the M5, results in
   `/tmp/dedup_eval_results.jsonl`) is the standing benchmark for any
   future model or prompt candidate. New models should be run through it
   before anyone argues about architecture.

## Operational notes

- `reasoning_effort: "none"` is mandatory for gemma on the M5 router at
  max_tokens 7000: without it content returns empty with finish_reason
  "length" and 24k chars of hidden reasoning. First eval run lost every
  batch to this.
- gpt-oss-120b answers one-word labels fine at max_tokens 200 in direct
  probe (0.5-38s depending on cache); the screen's "unparseable" noise is
  prompt-shape-specific, not fundamental to the model.


## Addendum: clef-flash (decision model) on the same gold

Following `docs/decision-models.md` step 1: clef-flash 9B (Qwen-family
decision model, independent of production Gemma) run against the same 171
pairs via Ollama `/v1/systemone`, one `noul` question per pair.

| | diff-acc | same-acc | latency |
|---|---|---|---|
| clef-flash 9B | 90.8% | 72.5% | **0.33s/decision** |
| gemma-4-26b (best generative recall) | 88.5% | 85.0% | 16.2s/batch |

Accuracy sits on the same invariant tradeoff curve as every generative
model - no dominance. The errors concentrate on genuinely hard arc-angle
cases (Fiona the hippo's hat-removal vs mourning, Gomez ethics probe vs
resignation), several of which are borderline gold.

**The differentiator is calibrated probabilities.** Bucketed hit rates:

| noul prob | n | actual-same |
|---|---|---|
| 0.0-0.1 | 71 | 0% |
| 0.1-0.2 | 27 | 15% |
| 0.2-0.3 | 17 | 6% |
| 0.3-0.5 | 15 | 40% |
| 0.5-0.8 | 24 | 58% |
| 0.8-1.0 | 17 | ~88% |

The extremes are trustworthy: p<0.1 meant NEVER the same event in 71
cases; p>0.8 meant same ~88% of the time. Generative judges cannot
produce this - they emit a bare label. A triage architecture is now
measurable: clef at 0.33s/pair decides the confident 60%+, and only the
uncertain middle (0.1-0.8, ~45% of pairs here) needs the generative
ensemble. That is a candidate redesign for pass C/E adjudication,
NOT yet validated end-to-end - the operating points need their own
measurement before anything ships.

Also confirmed architecturally: `output_tokens: 0` on every response -
the zero-decode claim is real, and per-decision cost is one prefill only.
Ollama `:11434` was used per the experiment-only rule; nothing here is
shipped or referenced in production code.
