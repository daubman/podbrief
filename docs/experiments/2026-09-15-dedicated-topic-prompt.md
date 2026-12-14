# Pre-registration: does a dedicated topic prompt route better than the combined one?

Written 2026-09-15 11:30 EDT, before any output was read.

## Why this and not the build

The latency case for splitting the scorer is CLOSED - measured break-even. So
the split has to earn its place on ROUTING QUALITY alone, and that is a claim
with three pieces of indirect evidence and zero direct evidence:

- "Adding a rule makes the model more conservative, not more discriminating",
  measured three times on three prompts. The scorer does five jobs in one.
- Adding ONE output field (`foreign_domestic`) moved `better_topic` on **18% of
  76 stories** - additive, touching nothing else by construction. That is the
  closest thing to direct evidence that the fields interfere.
- Routing errors are the mechanism behind a real listener complaint: User 2 got
  io_uring and Ubuntu-installer stories because homelab widened into technology.

Indirect evidence is how the relevance candidate got shipped and then reverted.
So: measure the claim directly before building anything.

## Question

On the SAME real stories, does a dedicated topic-only prompt route more
accurately than the `better_topic` field of the current combined prompt?

## Method

- **Population**: 150 real stories from the last 7 days, stratified to
  over-sample the niche topics where routing errors are known to bite
  (homelab, cybersecurity, wearables, ai_technology, health_tech,
  running_weightlifting, sex_sexuality, relationships).
- **Arm A**: the CURRENT production scorer prompt, verbatim, taking its
  `better_topic`. Not a replica - the real artifact, the way the freshness
  extraction had to be done after three VOIDed replica runs.
- **Arm B**: a topic-only prompt over the same batch shape, with room for the
  full topic list, the source's declared topic as evidence, and the
  narrow-don't-widen rule stated rather than patched afterwards.
- Both at **temperature 0**, on the M5's `gemma4-26b` - the same weights
  production serves.
- **Judge**: `qwen3.8:27b-mlx`, a different model family, with the two arms'
  answers presented in randomised order and the judge blind to which is which.
- **Hand labels**: 30 written to disk BEFORE any judge output is read.

## Pre-registered decision rule

Let A and B be each arm's share of stories routed to the topic a listener would
expect.

- **B - A >= 8pp** -> the split is justified on quality. Build it, staged, and
  re-measure on real batches before enabling.
- **B - A <= 2pp** -> the combined prompt is not costing routing accuracy. Do
  NOT build. The interference evidence is real but does not reach routing.
- **in between** -> report both, build nothing, and look at WHICH topics moved.

**VOID conditions**: hand-label agreement with the judge below 80%; or arm A
failing to reproduce production's own recorded `better_topic` on at least 65% of
the sample, which would mean the harness is not running what production runs.

The second one matters. A replica that does not reproduce production is the
documented failure mode that VOIDed five prior-gate runs.

## Result

### Both VOID gates passed

    arm A reproduces production's recorded better_topic on  75.6%  (needed >=65%)
    hand labels, 29 decidable:  arm A 86%   arm B 97%

Arm A is running what production runs, so the comparison is valid.

### Result: B - A = +12.7pp. The pre-registered bar was 8pp.

The arms agree on 115 of 134 stories and disagree on 19. An independent judge
(`qwen3.8:27b-mlx`, different model family, options in randomised order, blind
to which arm produced which) scored the disagreements:

    arm B won 18 of 19

That is +17 stories on 134 = **+12.7pp**, and the hand labels independently say
+11pp. Two estimates, different methods, same answer.

### What arm A gets wrong is exactly what the code already patches

Three of the 19 are GTK 4.24, Ubuntu firmware HWE and Linux 7.4 kernel builds -
all widened from homelab into technology. **That is the precise failure
`GENERIC_PARENT` exists to undo after the fact.** The dedicated prompt never
produces the error, so the guard would have nothing to catch.

Others: "Trump's approval rating is plummeting" routed to finance; a Tewksbury
9/11 memorial to us_news instead of local_news; Medicare Advantage industry news
to longevity_health, which is the exact drain measured this morning.

### Three more signals, none of them the thing being measured

- **Arm A over-moves.** It re-topics 26% of stories against arm B's 15% and
  production's own 20%. The focused prompt is not merely more conservative - its
  hand-label accuracy is HIGHER - so it is more discriminating, which is the
  opposite of what adding rules to a prompt does.
- **Arm A emitted an invalid topic**, `"glp-1_and_weight_loss,"`, trailing comma
  and all. Arm B emitted none.
- **Arm A lost a whole batch.** It returned 135 of 150 stories against arm B's
  149. The combined prompt failed to answer for 10% of the sample.

### Decision: BUILD IT

Quality clears the pre-registered bar twice over. Note what this does NOT say:
the latency case stays closed, so the split has to be built in the shape that
makes the extra call nearly free - identical system message, data first, task
last - or it costs ~68 s of re-prefill per batch for a 12.7pp routing gain.

### A harness bug worth recording

The first run returned ZERO for both arms. The harness omitted
`reasoning_effort: "none"`, which production sets; without it Gemma spent ~700
tokens per story reasoning and returned empty content. A replica that differs
from production in one field produces a result that looks like data and is not.


---

# COST, and why it is not shipping today (2026-09-15 12:10)

The quality result stands. The affordable IMPLEMENTATION does not exist yet.

Measured on the production server, 20 real stories:

    dedicated topic call, title + summary + source   96 s   = +49% on a scorer batch
    LEAN variant, title + source only                49 s   = +25%

And the lean variant costs accuracy:

    arm A (production combined prompt)   87% hand-label accuracy   10 niche->technology widenings
    LEAN B   (title + source)            93%                        1 widening
    FULL B   (title + summary + source)  97%                        0

So the two options are **+12.7pp for +49%** or **+6pp for +25%**, and +6pp sits
inside the pre-registered "report, build nothing" band. Neither is shippable:
one is too slow, the other does not clear the bar it was measured against.

**The version that is both good and affordable is FULL B in the cached shape** -
identical system message, story block first, task last - which makes the second
call's prefill nearly free (proven: 32.4 s -> 5.1 s, cached_tokens 1428 of 1442).
That costs only the extra decode, about 11 s per batch, or +5%.

**It requires reordering the SCORER prompt so the two calls share a prefix, and
that invalidates the scorer's other four outputs until they are re-measured.**
score, entities, clean_summary and duplicate_of were never validated under a
reordered prompt, and this project has a documented history of prompt changes
that look inert and are not - one added output FIELD moved better_topic on 18%
of stories.

## The next step, concretely

1. Reorder the scorer prompt to `[system][stories][task]` with no wording change.
2. Re-measure its four remaining outputs against the current prompt on the same
   real batches at temperature 0. Pre-register what counts as unchanged.
3. Only then add the topic call sharing that prefix, and confirm
   `cached_tokens` is actually high in production.
4. Ship behind `SCORER_TOPIC_STAGE`, enable for one listener, compare.

## What shipped today from this line of work

**Nothing.** The scorer is unchanged, production is byte-identical, and the
afternoon runs are scheduled normally at 18:30 and 21:30. The deliverable is the
measurement: the split is justified on quality, at a price that is only
acceptable in a shape that has not been validated yet.
