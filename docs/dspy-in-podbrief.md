# DSPy in PodBrief

How prompt optimization actually works here, what we got wrong, and what the
evidence for each decision is.

Companion to `docs/prompt-optimization.md` (which covers the UI, spend tracking
and the auto-optimizer schedule). This document is about the *method*.

Last substantially revised 2026-08-31.

---

## 1. What is optimized

Four prompts, each a single `dspy.Predict` module wrapping one signature:

| Prompt | Job | Metric |
|---|---|---|
| `scorer` | Score 0-1, extract entities/concepts, write a summary, flag duplicates | accuracy |
| `freshness` | FRESH or STALE against previous episodes | accuracy |
| `relevance` | Exclude low-relevance stories | **balanced accuracy** |
| `dedup` | Are two stories the same event | accuracy |

`chapter` is retired: chapters are assembled from per-story segments, so that
prompt only runs as a whole-topic fallback. A `segment` key exists but has no
labelled examples yet.

**Model split.** The proposer writes candidate instructions; the task model runs
them. These are different jobs and use different models:

- **Proposer**: local Gemma on the M5 (`DSPY_PROPOSER=local`). Free.
- **Task model**: Gemma 4 26B on the M5 (`DSPY_TASK_LM_BASE_URL`). Must be the
  model that ships, or the numbers describe a system we do not run.
- **Production inference** stays on the server (`LLAMACPP_BASE_URL=http://llm:8080`).
  The M5 is for optimization only; it is not always available and daily episode
  generation must not depend on it.

---

## 2. Where labels come from

`llm_examples` rows, labelled `good` / `bad` from several sources:

| `label_source` | Meaning |
|---|---|
| `opus_bulk`, `opus_review` | Hand-labelled in bulk by Claude with the full story text |
| `user_upvoted` / `user_downvoted` | Listener thumbs |
| `flag_<category>` | Listener flags, mapped per category in `routes/ratings.py` |
| `pattern_match` | Deterministic rules |

Flag mapping matters: `irrelevant`, `ad`, `celebrity` and `not_news` all become
**bad relevance** examples, `dupe` becomes bad dedup, `wrong_topic` bad scorer,
`stale` bad freshness. This is the main way listener feedback reaches the
optimizer, so a flag category with no mapping is feedback thrown away.

---

## 3. The central tension, and how it is resolved

> A **balanced** pool is measurable but teaches the wrong prior.
> A **production-shaped** pool teaches the right prior but is unmeasurable with plain accuracy.

This is not theoretical. A run on a 50/50 pool produced a "+14pp winner" that
wanted to exclude **33%** of a real batch, against a production rate of ~18%.
The pool had taught it that half of everything should be dropped.

The resolution has two halves and both are required:

1. **Sample the pool to match production** (`PRODUCTION_PRIORS`, currently
   `relevance: (0.18, 1.6)`). `_load_examples` draws 18% bad / 82% good so the
   few-shot demos and the proposer's view of the data carry production's shape.
2. **Score with balanced accuracy** (`make_class_weights` + `weighted_metric`).
   Weighting each example by `1 / (2 * size of its class)` turns DSPy's mean
   into the mean of per-class recall. Its trivial baseline is **0.5 at any
   skew**, so "always keep" scores 50%, not 82%.

External support: evaluation literature is clear that a test set should reflect
the deployment distribution, and that balancing it produces "too optimistic
results leading to wrong expectations of the impact in industrial applications"
([On Model Evaluation under Non-constant Class Imbalance](https://arxiv.org/pdf/2001.05571),
[Bumble Tech on unbalanced production data](https://medium.com/bumble-tech/evaluation-of-classification-models-on-unbalanced-production-data-ae5735229410)).
The same literature warns that balanced accuracy is skew-invariant *by
construction*, so it answers "is this model better at both classes" and not
"does this maximise utility at the production rate". We accept that: for a news
filter, over-excluding and under-excluding are both bad and we do not have a
defensible cost ratio between them.

**So: production-shaped pool, class-weighted metric. Never balance the pool.**

---

## 4. Splits

Stratified by label with a fixed seed (42). Examples are inserted in
label-grouped batches — a bulk backfill marks a block good, a curation pass
marks a block bad — so a naive time-ordered split produced **single-class
validation sets** where "always guess the majority" scored 100%. Every accuracy
number from before that fix is meaningless.

**`TRAIN_FRACTION = 0.25`** — 25% train, 75% validation. This is deliberately
the inverse of a conventional ML split, and it matches DSPy's own design. When
MIPROv2 is handed no valset it does:

```python
valset_size = min(1000, max(1, int(len(trainset) * 0.80)))   # mipro_optimizer_v2.py
```

i.e. 20% train / 80% val. Prompt optimizers overfit a small trainset quickly,
and the valset is what *ranks candidates*, so stability there matters more than
volume in training.

---

## 5. Bugs found on 2026-08-31

All four were silently degrading or blocking runs.

### 5.1 The valset was never passed to `compile()`

We computed a careful stratified, production-shaped split and then called
`optimizer.compile(student, trainset=trainset, ...)` **without `valset=`**.
MIPROv2 therefore re-split our trainset 80/20 internally and ranked every
candidate on an unstratified slice of it. Net effect: the effective trainset was
`0.75 * 0.20 = 15%` of the pool, and the split we had reasoned about influenced
only our own before/after numbers, never which prompt won.

Fixed: `valset=valset` is passed explicitly.

### 5.2 The readiness guard contradicted the metric

Both `preflight_check` and a second copy of the guard inside `run_optimization`
compared against the **always-majority** baseline:

```
relevance: not ready - "always-majority baseline is 79%, label ~40 more 'bad'"
```

while the database held **497 labelled bad examples**. 144 of them had been
sampled *on purpose* by `_load_examples` to match the 18% production rate — and
that prompt is scored with balanced accuracy, whose trivial baseline is 0.5.
The guard was refusing the run for exactly the skew the loader creates by design,
and it was blocking the single prompt most tied to listener complaints (72
`irrelevant` flags, 38 of them world news).

Fixed: a prompt in `PRODUCTION_PRIORS` is judged on its real baseline (0.5) and
must instead hold at least `MIN_MINORITY_VAL` (25) minority examples in the
validation set. The strict majority-baseline guard still applies to unweighted
prompts, where a lopsided valset genuinely does make a win unmeasurable.

### 5.3 Minibatches too small for the minority class

`minibatch=True` with DSPy's default `minibatch_size=35`. At an 18% minority
rate that is ~6 bad examples per trial batch, each worth a twelfth of a balanced
accuracy score — trial ranking was substantially sampling luck.

Fixed: `_minibatch_size()` sizes the batch so the minority count is ~12+
(66 for relevance), clamped to never exceed the valset, and left at DSPy's
default for unweighted prompts.

### 5.4 No fixed seed

`MIPROv2(seed=...)` defaults to 9 and reseeds its own sampling. Two runs over
identical labels were not comparable, so part of every observed delta was noise.
Fixed: `DSPY_SEED = 42` on both the constructor and `compile()`.

---

## 6. Guards that must not be removed

- **Promotion guard.** A candidate that does not beat the trivial baseline by
  `_required_margin(n_val)` (two standard errors) never overwrites
  `PromptConfig.optimized_prompt`. Without it a gated, rejected prompt still
  served production traffic.
- **Preflight before spending.** `GET /api/prompts/preflight` costs nothing and
  aborts hopeless runs for free.
- **Task model must be the shipping model.** Optimizing against a stronger model
  produces instructions the production model cannot follow.
- **Do not restart the container during a run.** An optimization is a background
  thread; a restart kills it mid-trial and leaves the run row behind. Check
  `GET /api/prompts/status` (`running`) first. Learned the hard way.

---

## 7. Current state (2026-08-31)

| Prompt | Ready | Metric | Val size | Val minority |
|---|---|---|---|---|
| scorer | yes | accuracy | 248 | 114 good / 134 bad |
| freshness | yes | accuracy | 92 | 62 / 30 |
| relevance | yes | **balanced accuracy** | 522 | 414 / **108** |
| dedup | yes | accuracy | 232 | 138 / 94 |

Relevance previously had 36 minority examples in validation; the split change
took it to 108.

**Important caveat on historical numbers.** Every accuracy figure recorded
before the stratified-split fix came from runs that could have had single-class
validation sets. All six prompts were "enabled" on those numbers, so none has
validated evidence of beating its hand-written baseline. Treat the run history
as unreliable prior to 2026-08-31 and re-establish baselines from here.

---

## 8. The `segment` label set

Built 2026-08-31. This is the prompt that writes every word the listener hears,
so it matters more than the other four combined.

**What it optimizes.** A *judge*, not the writer: given the source (name, title,
summary) and the narration paragraph, decide whether the paragraph is faithful,
complete, unpadded and not a teaser. A working judge is what lets segment
quality be measured continuously instead of discovered from listener complaints
days later.

The signature was broken before this: `WriteSegment` asked the model to assess a
narration paragraph but the paragraph **was not one of its input fields**. It
was being asked whether text it could not see was faithful and complete. Fixed
by adding `segment_text`, and a `teaser` verdict was added because that is the
single most common real defect.

**How the labels were made.** 220 shipped segments drawn at random across the
whole history (seeded shuffle) and judged one at a time, with the source title
and summary alongside each paragraph. Not sampled toward suspected failures -
random, so the resulting rate IS the production prior rather than an assumption.

The rule applied, made explicit so it can be re-applied consistently:

> **bad** if the paragraph drops the majority of the specifics its source
> offers, or commits a defect: teases information it never gives, contradicts
> its source, pads with a sentence that adds no fact, garbles a name or number,
> or restates the headline and reports nothing.
>
> **good** if it is faithful and keeps what the source gave - *including* when
> that is only two sentences, because a thin source earns a short paragraph.

That last clause matters. Short is not itself a defect; short *when the source
was rich* is. Several 20-word paragraphs are labelled good because their source
was a single line, and several 25-word paragraphs are labelled bad because their
source ran 160 words.

**Result: 38 bad / 182 good = 17.3%**, registered as
`PRODUCTION_PRIORS["segment"] = (0.173, 1.6)` so the pool is sampled to
production shape and scored with balanced accuracy, exactly like relevance.

Defect breakdown across the 38:

| Defect | Count (approx) | Example |
|---|---|---|
| Majority of source specifics dropped | 18 | a 169-word Hormuz story reduced to its headline |
| Contentless restatement | 8 | "A tool called Spark has been introduced to provide sparklines" |
| Roundup narrated as one item | 3 | "…and other news from around the world" |
| Garbled name or numeral | 3 | "according to Phys.", "five00 million dollars" |
| Contradicts its own source | 2 | summary says 165 killed, paragraph says 270 |
| Padding | 2 | second sentence restates the first |
| Unspeakable attribution | 1 | a Cyrillic masthead |
| Teaser | 1 | the flagged Roth IRA paragraph |

**Caveat.** The sample is 160 v3, 31 v1, 28 v2 and a single v5 segment, so
17.3% describes output from *before* the v5 prompt (SPEND THE SOURCE, NEVER
TEASE) and before thin segments started losing their slot. Re-measure after v5
has produced several days of episodes; the prior should fall, and if it does the
judge's training pool should be resampled to the new rate.

## 9. Framing beats optimizing

The single most useful thing learned on 2026-08-31, and it is not about DSPy's
knobs at all.

The segment judge's first signature asked for a quality verdict: four booleans
(`faithful`, `padded`, `complete`, `teaser`) summarising whether a narration
paragraph was any good. Measured against the 220 hand-labelled segments:

| Framing | Untuned | After MIPROv2 |
|---|---|---|
| "is this GOOD or BAD" (4 booleans) | 0.259 | 0.468 |
| "were the source's specifics USED or OMITTED" | **0.636** | pending |

Both numbers in the first row are **below the 0.500 trivial baseline**, so the
optimizer spent two hours on a task that could never produce a promotable
prompt. The second row is a hand-written instruction with no optimization at
all.

**Why the first framing failed.** Probing the raw output showed it was clean -
three characters, "BAD", no reasoning leakage, so nothing was mis-parsed. It was
systematically *inverted*: BAD for the paragraphs labelled good, GOOD for the
ones labelled bad. The good segments are the long ones (median 92 words against
24), and the model reads brevity as quality. Asked for a value judgement it
answered a different question than the one the labels encode.

**Why the second works.** "Did the specifics in the summary survive into the
narration" is *checkable*. The model can list what the summary offers and look
for it, rather than forming an aesthetic opinion. Same model, same examples,
same metric - only the question changed.

Two rules follow:

1. **Ask a checkable comparison, never a quality verdict.** If a human labeller
   needed a rule to apply consistently, put that rule in the signature. The
   labelling rule here was "does it drop the majority of the specifics the
   source offers"; the signature now says exactly that.
2. **Establish a hand-written score before optimizing.** A baseline below the
   trivial line means the task is mis-specified, not that it is hard. Optimizing
   from there wastes the run - MIPROv2 improved the broken framing by 21pp and
   still could not clear chance.

This also explains the relevance result in section 7 from the other direction:
its hand-written prompt scores 79.9% and no candidate beat it. In both cases the
instruction mattered more than the search over instructions.

## 10. Label hygiene (audited 2026-09-01)

Three problems found by auditing the pool rather than the code.

**Train/val leakage from duplicate rows.** 35 duplicate examples (scorer 3,
freshness 32) meant a duplicated example could be drawn into BOTH splits, so the
optimizer was scored partly on something it had been shown. Removed; leakage is
now 0 across all five prompts, verified by fingerprinting each example on its
own `INPUT_FIELDS`.

Verify the instrument first: the initial audit fingerprinted a fixed field list
and reported dedup as one 309-way collision, because dedup's fields
(`story_a_title`, `story_b_title`) were not in it. That was a bug in the audit,
not the data.

**Circular labels.** `pipeline_detected` supplied 100 dedup examples, every one
labelled "good" - the pipeline's own decision recorded as ground truth, with no
counter-examples. Optimizing against it rewards reproducing current behaviour.
Unlabelled (kept for review); the dedup pool is now 209 verified examples from
`opus_review`, `review_corrected` and `review_identified`.

**A label that appealed to outside knowledge.** Two segments were marked bad for
"contradicting the source" because their death tolls exceeded the RSS summary's.
The tolls ran 165 -> 270 -> 389 -> 903 over several days: the segments were
using a NEWER fetched article, which is better information. Relabelled, and the
prior moved 17.3% -> 16.4%.

The general risk is worth stating: this assistant's training data predates most
of what the system reports on, so a factual objection based on its own knowledge
is not evidence. Judge a segment against the source in the record, never against
recall. A faithful segment marked as a hallucination poisons the pool.

Split verification after the cleanup:

| prompt | loaded | train | val | bad rate train/val | leakage |
|---|---|---|---|---|---|
| scorer | 326 | 80 | 246 | 0.537 / 0.537 | 0 |
| freshness | 120 | 29 | 91 | 0.310 / 0.330 | 0 |
| relevance | 695 | 173 | 522 | 0.208 / 0.207 | 0 |
| dedup | 209 | 52 | 157 | 0.598 / 0.599 | 0 |
| segment | 220 | 55 | 165 | 0.164 / 0.164 | 0 |

## 12. The objective itself was circular (2026-09-01)

Section 10 found circular *labels* in one pool. The larger problem was the
*metric*, and it affected every binary prompt.

`_freshness_metric`, `_relevance_metric` and `_dedup_metric` graded a candidate
by comparing it to `example.judgment`, which is `llm_examples.output_text` -
**what production answered**, not what was true. So the objective was "reproduce
the previous prompt", whose ceiling is the previous prompt. This is exactly the
circularity already removed from the scorer's `better_topic` grading ("A
reviewed label is ground truth; a logged one is not"), which had driven that
measured baseline down to 21%. It survived everywhere else.

It explains the results we kept getting and kept explaining away:

| prompt | reported |
|---|---|
| relevance | candidate 79.9% vs baseline 79.9% = **+0.0pp**, repeatedly |
| freshness | +6.6pp against a 10pp noise threshold |

Perfect self-agreement is what +0.0pp looks like.

**The labels were circular too, and worse than section 10 suspected.** Checking
`label` against the recorded output showed the two were the same fact:

| prompt | correspondence |
|---|---|
| freshness | `good` iff `fresh=true` - 81/81 and 38/39 |
| relevance | `good` iff `exclude=false` - 551/551 and 497/497 |
| dedup | `good` iff `duplicate=true` - 84/84 and 125/125 |

1048 "labelled" relevance examples contained no human judgment at all. Nobody
had ever recorded a disagreement, so no run could learn one. A perfect 1048/1048
correspondence is not a review; it is a restatement.

### What changed

**`label` now means "was production's answer correct?"** for prompts reviewed
under the new convention, matching what `_segment_metric` and the scorer already
do. `_binary_target()` returns the logged answer, negated when a reviewed label
says it was wrong.

**Only `opus_review_v2` / `admin_verdict` may flip a target.** Legacy labels
restate the output, so flipping on them would invent disagreements nobody
recorded - a strictly worse corruption than leaving them alone. Legacy rows
still target the logged answer; they dilute the objective rather than poisoning
it, and they get replaced as review coverage grows.

**`_load_examples` orders reviewed rows first.** Ground truth is scarce, and
ordering by recency alone let newer self-agreement rows crowd it out entirely.

**Preflight gates on verified errors, not pool size.** A binary prompt needs
`MIN_MINORITY_VAL` (25) hand-verified errors *in the val set* before it will
run. Pool size is not evidence: relevance looked abundant at 1048 examples and
was worth nothing. Runs cost ~$1.50 and this one is free to check.

### Measured true error rates

Reviewing examples by hand - reading the story against the rule, not against the
model's answer - gives the first real accuracy numbers this project has had:

| prompt | reviewed | verified errors | true accuracy |
|---|---|---|---|
| freshness | 120 | 9 | **92.5%** |
| relevance | 490 | 40 | **91.8%** |

Both prompts are far better than their DSPy-measured "78-80% baseline", which
was mostly frame mismatch and sampling noise rather than error. The headroom is
real but small, which is itself the finding: **freshness is now correctly
refused** (92.3% trivial baseline, 7 known errors in val - there is nothing to
learn from that), and relevance only became runnable after 490 hand reviews
produced 40 errors.

The relevance errors are **inconsistency, not bias**. The same rule is applied
both ways:

- an AmEx offer is excluded but an Accor points promotion is kept
- Runner's World training guides are excluded but a Jeff Nippard video is kept
- Inman brokerage advice is excluded but the same trade talk from HousingWire is kept

and two clusters are systematically wrong:

- **listicle form read as low value**: every "5 Things to Know About
  <Senate candidate>" was excluded, though they are ordinary race coverage. Same
  for "5 things to know about Suno's BMG licensing deal".
- **a subscribed niche read as evidence of irrelevance**: Psychology Today
  relationship pieces were excluded even though `relationships` is a topic the
  listeners chose deliberately. This is the same failure the relevance
  calibration anchor was added to fix, still present in a narrower form.

Both are fixable by prompt, which is what makes a run worth paying for now.

### What this invalidates

Every accuracy figure for freshness, relevance and dedup recorded before
2026-09-01, including the numbers in sections 5 and 7. They measured agreement
with a previous prompt. The three prompts were enabled on those numbers.

## 11. Not done

- **Optimizing the segment WRITER, not just the judge.** Section 8 tunes a judge.
  Tuning the writer needs a scalar metric over free text - either the judge once
  it is validated, or deterministic checks (specificity retention, no dangling
  references, no filler). Deterministic checks are free and reproducible but
  invite Goodharting; the judge is more faithful but costs a call per candidate.
- **Cost-sensitive metric.** Balanced accuracy weights over- and under-exclusion
  equally. If listener flags ever show a clear asymmetry, an F-beta or explicit
  cost matrix would reflect utility better.
- **`num_threads=1`.** Runs are serial against the M5. Raising it would shorten
  wall-clock but needs checking against the M5's parallel slot count.

---

## Sources

- [MIPROv2 API reference](https://dspy.ai/api/optimizers/MIPROv2/)
- [Choosing a DSPy optimizer](https://dspy.ai/diving-deeper/choosing-an-optimizer/)
- [MIPROv2 deep dive](https://github.com/stanfordnlp/dspy/blob/main/docs/docs/learn/optimization/overview.md)
- [On Model Evaluation under Non-constant Class Imbalance](https://arxiv.org/pdf/2001.05571)
- [Evaluation of classification models on unbalanced production data](https://medium.com/bumble-tech/evaluation-of-classification-models-on-unbalanced-production-data-ae5735229410)
- [A Comparative Study of DSPy Teleprompter Algorithms](https://arxiv.org/pdf/2412.15298)

The 20/80 train/val figure was **verified in the installed DSPy source**
(`dspy/teleprompt/mipro_optimizer_v2.py`, `_set_and_validate_datasets`), not
taken from a blog. Community posts asserting it as an official recommendation
could not be traced to the official documentation.
