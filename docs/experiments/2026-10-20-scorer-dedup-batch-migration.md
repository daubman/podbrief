# Scorer/dedup batch-native migration - contrastive validation

Date: 2026-10-20. Status: **migration implemented; contrast measured;
scorer score field transfers, better_topic and dedup positive pairs are
shape-sensitive.**

## What changed

`pipeline/dspy_optimize.py` now models the tasks production actually runs:

- `ScoreStoryBatch`: input `stories` (JSON list), output `results`
  (`{"stories": [{id, score, entities, summary, duplicate_of, better_topic,
  secondary_topic, entity_relationships}]}`). The signature docstring is the
  managed preamble only ("Analyze each story for a daily news podcast.") -
  the fixed criteria stay in the field description, matching the slot
  contract in `prompt_registry`.
- `ClusterDuplicatesBatch`: input `stories`, output `groups`
  (`{"groups": [[idx, ...]]}`), docstring = production's RULES block
  verbatim.
- `_scorer_metric` scores the fraction of LABELED slices correct, gated on
  structural soundness (parse, entity list <=12 with >=1 usable non-blocked
  entity, numeric score). Slice gold kinds: `score` (rating/demote ->
  0.45 boundary class), `topic` (wrong_topic flag -> emit a different
  non-null reroute), `topic_match` (reviewed correction -> emit it).
- `_dedup_metric` scores pair-level gold: `_pair_gold[(i,j)] = want_same`,
  plus `_must_group` (a 'bad' slice on a story production left alone).
- Loader renders seeded single-story rows as 1-item batches, seeded pairwise
  dedup rows as 2-item batches, and logged batch rows whole with slice/pair
  gold attached. `SLICE_LABELED_KEYS = {relevance, scorer, dedup}`;
  `auto_optimizer.check_rating_threshold` counts slice labels for all of
  them. 1410 tests green.

Example pool as loaded: scorer 372 (73 real batches, 299 seeded singles),
dedup 209 (all seeded pairs - logged dedup batches have zero slice labels
so far; the new slice-label plumbing is what will fill them).

## Method (pre-registered)

Replay logged production prompts through `gemma4-26b` on the M5 at
temperature 0 with production's `response_format` JSON schema, once at full
batch size and once reduced (scorer: 1 story; dedup: 2 stories). Any
per-slice difference is a batching effect - instruction, schema and story
text are held constant. This measures whether labels and behaviour recorded
at small batch size transfer to production's real batch size. It says
nothing about correctness.

Two replay bugs caught before trusting any output:

1. `reasoning_effort: "none"` is required - without it the entire token
   budget goes to `reasoning_content` and `content` returns empty
   (`finish_reason: length`). The first run's score comparisons were
   computed on reasoning text (n=0 joined slices).
2. The production JSON schema must go in `response_format` - without it the
   dedup model answers in markdown (`**Group 1** - idx: 25 ...`), which
   parses to zero groups and produced a vacuous 100% agreement (all
   negatives). With the schema it reproduced production's logged merges.

## Results

### Scorer (8 logged batches x 12 sampled slices = 96 slices)

| measure | value |
|---|---|
| score within +/-0.15 | **85.4%** (82/96), mean |Δ| 0.078, p90 0.20, max 0.20 |
| better_topic agreement (all slices) | 36.5% |
| better_topic correction agreement (either side proposed one) | **27.4%** (23/84) |
| corrections proposed | batch 71/96, single 49/96 |

The score field is mostly stable across batch sizes. `better_topic` is not:
batch context roughly doubles the correction rate and the two shapes agree
on a specific correction only about a quarter of the time. Topic output is
strongly context-dependent (seeing the rest of the batch's topic
distribution changes what a story gets rerouted to).

### Dedup (8 logged batches, 192 pairs - 6 batches selected for logged
multi-member groups, 2 plain)

| measure | value |
|---|---|
| pair agreement overall | **98.4%** (189/192) |
| positive pairs (batch grouped them) | 4/7 agreed |
| negative pairs | 185/185 = 100% |
| pair-call merge rate | 4/192 vs batch 7/192 |

Isolation is the more conservative judge: two-story calls split 3 of the 7
pairs the batch merged and never over-merged. Direction matches the
freshness finding - context changes the threshold.

## Interpretation

- The migration itself is correct regardless: production IS the batch task,
  and the old signatures measured a different task. The contrast answers a
  narrower question - how much of the seeded label pool still describes the
  batch task.
- **Scorer score gold transfers** (85% within tolerance). Ratings/demotes
  collected per story still mean the same thing most of the time.
- **Scorer topic gold is partially shape-sensitive.** The `topic` kind is a
  negative constraint ("not the logged reroute") which survives reshaping;
  `topic_match` (exact reviewed target) is the component most exposed to
  the 27% correction agreement. Reviewed topic corrections remain valid
  truth - the check evaluates the candidate's batch output - but a
  candidate whose topic behaviour was tuned on 1-item batches may not
  transfer. Optimization signal on singles (80% of the scorer pool) should
  be read accordingly.
- **Dedup pair gold transfers on negatives, weakly evidenced on positives**
  (57%, n=7). Seeded pairwise truth is still truth for the pair - the risk
  is coverage: the pool says little about merges batch context performs.
  Batch-level pair gold (slice labels on logged dedup examples, which the
  new plumbing now writes) is what closes this.

## Decision

Bar was >=85% slice/pair agreement. Scorer meets it on the score field and
fails on better_topic; dedup clears it overall with a thin positive sample.
Recommended: flip both slots `optimisable: True` - the documented blocker
(signature models a different task than production runs) is resolved - and
carry the better_topic caveat in the registry note. Whether to RUN
optimization is a separate gate: dedup's entire gold pool is 2-story
batches and scorer's is 80% singles, both with the transfer caveats above.

## First scorer run under the new signature (run 55, 2026-10-20)

MIPROv2 on the enriched pool (453 examples after the adjudication sweep;
151 good / 177 bad). Baseline prompt scored **12.4%** of labeled slices,
candidate **51.5%** (+40pp holdout 11.1% -> 51.1%) - and the gate correctly
refused: the always-majority floor is 67%, because the gold pool is ~67%
"deserved below 0.45" (demotes and wrong_topic flags are adversarial to
the baseline by construction - they exist because production erred). A
+40pp win that still sits under the trivial floor says the pool measures
correction coverage, not prompt quality. Live prompt unchanged, $0 spend.

This is the expected early state for a correctness-gold pool: the metric
only gains headroom as positive-class slice labels accumulate (the sweep
added 20 'good' batch-side verdicts, but 'bad' still dominates). It is not
evidence the scorer prompt is 12% good - it is evidence the labeled pool
is 88% corrections by design.

## Artifacts

- `scripts/contrastive_batch_migration.py` - the harness (`dedup` argv
  skips the scorer section; saves raw outputs on parse failure)
- `/tmp/contrast_v3.json` in container - full per-slice/per-pair rows
- `/tmp/contrast_v3.log`
- OptimizationRuns run_id 55 in the DB
