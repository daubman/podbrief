# clef-flash freshness validation (negative result)

2026-11-28. Second decision-model validation after the dedup gold
(`2026-11-28-dedup-prompt-tightening.md`, clef addendum). Question: does
`clef-flash` (9B decision model, zero generated tokens) make freshness
decisions well enough to serve as the independent-family judge or a cheap
triage lane for the freshness_batch stage?

## Protocol

- Gold: the 96 hand labels from `2026-10-18-freshness-batch-hand-labels.json`
  (72 FRESH / 24 STALE). Same labels the original judge validation graded
  against, same caveats: draft labels, one batch context, skewed class balance.
- Input construction per measurement rule 6: state = the batch's verbatim
  prior-coverage block + candidate title + entities, reconstructed from the
  logged `llm_examples` input_text of each label's source batch. Production
  candidates carry no summary, so neither did the test.
- Two instruction variants, both `noul` ("true = FRESH"):
  1. compressed paraphrase of the freshness rubric - run first, discarded
     as input-faithfulness failure (medians FRESH 0.54 / STALE 0.51,
     no separation at all)
  2. **verbatim production rubric** extracted from the logged batch prompt,
     minimally edited from batch-return to single-story form - results below.
- clef-flash via Ollama on the LAN, experiment-only. Nothing ships against
  `:11434`.

## Results (verbatim rubric, n=96, mean latency 0.99s)

| threshold | fresh recall | stale detection | overall accuracy |
|---|---|---|---|
| 0.3 | 83% | 29% | 70% |
| 0.4 | 68% | 46% | 62% |
| 0.5 | 50% | 67% | 54% |
| 0.6 | 29% | 88% | 44% |
| 0.7 | 14% | 100% | 35% |

The majority-class baseline (always answer FRESH) is **75%**. clef at its
best operating point is below it. There is no threshold where both directions
clear the floor.

Calibration is absent where it mattered in dedup:

| noul prob | n | actually fresh |
|---|---|---|
| 0.0-0.2 | 12 | **50%** |
| 0.2-0.4 | 22 | 77% |
| 0.4-0.6 | 38 | 74% |
| 0.6-0.8 | 22 | 86% |
| 0.8-1.0 | 2 | 100% |

p<0.2 should mean confident-stale; half of those were hand-labeled FRESH.
Compare dedup, where p<0.1 was never wrong in 71 cases. The probability
carries almost no task information here - FRESH median 0.50, STALE median
0.43.

## Error shape

The confident misses are mostly **new threads** - stories with no related
prior coverage at all, which should be trivially fresh: the quantum-entangled
atom necklace (0.16), teachers-as-coaches letter (0.13), personal ChatGPT
spending essay (0.17), GLP-1 employer coverage (0.19). Meanwhile confident
passes include already-covered science explainers (deep-Earth oxygen 0.69,
supercluster 0.62). The pattern says clef is classifying on story *type*
(evergreen explainer / opinion / essay reads as "not novel") instead of
performing the relational test against the prior-coverage list.

## Why dedup passed and freshness failed

Dedup is a symmetric pairwise comparison: both pieces of evidence sit
compactly in the state, and the task is matching. Freshness is relational
integration over a long list - the answer depends on which of dozens of prior
items, if any, the candidate updates. At 9B with one forward pass and no
decode, that integration does not happen. The errors are exactly where the
relational reasoning would be needed.

Honest caveats: 96 labels, draft quality, and even good generative judges are
mediocre on this gold (gpt-oss-120b batch best was 81.3%; production gemma
agrees with hand 65.6%; measured ceiling ~84%). The task is genuinely hard.
But clef is not merely below the ceiling - it is below the majority baseline,
and its probabilities are uninformative, so no labeling noise argument
rescues it.

## Consequences for the decision-model program

- clef-flash is **validated for pairwise-comparison decision shapes**
  (dedup-style) and **invalidated for long-context relational shapes**
  (freshness-style) on podbrief data. Scoring/routing sit somewhere in
  between and need their own gold before any claims.
- The freshness_batch stage keeps its generative judge. No clef lane, no
  triage redesign. Do not port this result forward as "decision models don't
  work" - the dedup calibration finding stands; the correct statement is that
  zero-decode decisions fail when the answer requires integrating many items
  in the state rather than comparing two.
- Cost note: at 0.99s/decision this would have been cheap - but freshness is
  per-listener-batch-shaped and small in the cost profile anyway. Nothing
  production-relevant was lost by invalidating it.
