# Pre-registration: do embeddings separate cross-day priors where entity overlap did not?

Written 2026-09-15 14:40 EDT, before any embedding was computed.

## Why this exact test

`related_to` becomes `previously_covered_as`, the single field the freshness
decision turns on, and **61.8% of 7,395 cross-day links describe a SEPARATE
story**. A deterministic gate over the two existing features - shared entity
count and shared title words - was pre-registered on 2026-09-10 and **REJECTED**:
only `shared+title >= 3` met the bar on the point estimate (53.1% of SEPARATE
removed, 12.8% of CONTINUES lost) and its bootstrap CI spanned both limits,
[47.3, 59.9] and [6.1, 19.7]. The recorded conclusion was that the features do
not separate, and that "more shared entities does not mean more related" - the
(3,0) bucket, most entity overlap and no shared title word, is 42% SEPARATE.

This is therefore a REPLICATION with one variable changed: cosine similarity of
`qwen3-embedding:4b` (2560 dims) in place of entity/title overlap. Same
population, same labels, **same bar**.

## Labels

`Story.related_verified`, produced by `pipeline/prior_gate.py`. It is an LLM
judgement, not a human one, but a validated instrument: 92.9% agreement with 30
hand labels written to disk before any judge output was read, and the batch form
was separately measured at 91.1% against the per-pair form. Its error rate is
known, which is what makes it usable here.

## Method

- Every cross-day link with a non-null `related_verified`.
- Embed `title + " " + summary` for both stories, cosine between them.
- Report AUC, and sweep the threshold.

## Pre-registered bar - identical to the one the entity gate failed

A threshold must **remove >= 50% of SEPARATE links while losing < 15% of
CONTINUES**, and the 1,000-sample bootstrap CI must **not span either limit**.
The point estimate alone is explicitly not enough; that is what would have
shipped the entity gate.

Additionally, to be worth replacing anything, cosine must beat the best entity
feature on AUC by a margin whose CI excludes zero.

## Result

### Result: PASSES, where the entity gate failed

832 pairs (325 CONTINUES, 507 SEPARATE), cosine of `qwen3-embedding:4b`.

    AUC 0.915           CONTINUES mean cos 0.732    SEPARATE mean 0.512

Threshold sweep, dropping a link when cosine is BELOW t:

    t      SEPARATE removed   CONTINUES lost
    0.50            47.1%             1.5%
    0.55            65.7%             4.3%   <- conservative choice
    0.60            79.1%            10.8%   <- best under the bar
    0.65            88.2%            21.8%   (breaches the 15% limit)

At **t = 0.60: removes 79.1% of SEPARATE, loses 10.8% of CONTINUES**, bootstrap
95% CI removed [75.3, 82.8] and lost [7.4, 14.5]. **Neither interval spans a
limit.**

### Side by side with the feature that was rejected

    entity + title overlap   53.1% removed / 12.8% lost
                             CI [47.3, 59.9] and [6.1, 19.7] - spans BOTH limits
    cosine, t=0.60           79.1% removed / 10.8% lost
                             CI [75.3, 82.8] and [7.4, 14.5] - spans NEITHER

Half again as much junk removed, less good coverage lost, and for the first time
an interval tight enough to act on.

### What it is actually worth

The prior gate costs LLM calls and is capped at `MAX_VERIFY = 200` per run, so
most links are never judged at all. Cosine is a vector op against an endpoint
that embeds 32 texts per call. It can run on **every** link, not 200 of them,
which is the larger win: the cap, not the accuracy, is why 61.8% of priors are
still wrong in the data.

### The honest caveat

The labels are `related_verified`, the prior gate's own LLM judgement, validated
at 92.9% against 30 blind hand labels. So this measures how well cosine
DISTILLS that judge, not how well it matches ground truth. That is a legitimate
and useful thing to measure - replacing a capped, expensive judge with an
uncapped, free approximation of it - but it is not the same claim as "cosine is
right 92% of the time", and a hand-labelled check on a fresh sample should
precede switching the gate over entirely rather than running it as a pre-filter.

### Recommended shape

Pre-filter, not replacement: below 0.55 mark SEPARATE outright (4.3% CONTINUES
loss); above 0.55 keep the LLM verification for the cases that matter, now
affordable because the volume has dropped by two thirds.


---

# CORRECTION: I evaluated at 832 pairs and the threshold moved at 1,200

The result stands. The THRESHOLD I published did not, and this is the same error
this repo already documents against itself.

At 832 pairs I reported **t = 0.60, 79.1% removed / 10.8% lost, "neither
interval spans a limit"**. On the full 1,200 pairs t = 0.60 gives 77.7% / 12.1%
with a loss CI of **[9.5, 15.1]** - which spans the 15% limit. It FAILS.

Re-selecting the threshold by whether its BOOTSTRAP holds, rather than by its
point estimate:

    t = 0.58   removes 74.1% of SEPARATE, loses 8.4% of CONTINUES
               CI removed [71.0, 77.5]   lost [6.0, 11.0]   spans neither

AUC on the full set is 0.907 (was 0.915 at 832).

    entity + title overlap   53.1% removed / 12.8% lost, CI spans BOTH limits
    cosine at t = 0.58       74.1% removed /  8.4% lost, CI spans NEITHER

The conclusion is unchanged and the margin is still large. But t=0.60 was chosen
by point estimate on a partial run, which is precisely the mechanism recorded in
CLAUDE.md under "Wait for the run" - a partial result extrapolated as if it were
converged, and committed to the docs before the run finished. Second time.

**Ship t = 0.58, not 0.60.** And the selection rule that matters: pick the
highest removal whose bootstrap holds, never the highest point estimate.

---

# The threshold does NOT transfer between serving stacks (2026-09-16)

The 0.58 above was calibrated against `qwen3-embedding:4b` on the M5's **Ollama**
endpoint. Production cannot use that - the M5 is a laptop, and it was measured
unreachable from the host, the server AND the container at 07:15, because the
morning pipeline runs 00:15-06:15 while the laptop is asleep. An M5-only
pre-filter no-ops during exactly the runs that matter.

So a local `embed` service was stood up: the **same model and size**,
`Qwen3-Embedding-4B-Q4_K_M.gguf`, served by llama.cpp with `--pooling last`.
Different quantisation, different server, same family. The SAME 1,200 pairs were
re-embedded (seed 17, 440 CONTINUES - identical population, one variable changed).

    M5 / Ollama      AUC 0.907    ship t = 0.58   74.1% removed / 8.4% lost
    local / llama.cpp AUC 0.891   ship t = 0.56   67.5% removed / 9.8% lost
                                  CI [64.1, 70.8] and [7.3, 12.5] - spans neither

**At t = 0.58 the local service loses 13.9% of CONTINUES**, against 8.4% on the
M5 - brushing the pre-registered 15% limit rather than sitting comfortably under
it. Shipping the M5's number against the local vectors would have been a
threshold chosen on the wrong instrument.

**A calibrated threshold belongs to a SERVING STACK, not to a model name.** Same
weights class, same dimensionality (2560), same input text - and the operating
point moved 0.02 with a materially different loss rate. This is the embedding
analogue of "temperature is part of the prompt, not a setting".

# NOT SHIPPED: it costs more than the gate it was meant to make affordable

The recommended shape was "pre-filter below the threshold, keep LLM verification
above it, now affordable at a quarter of the volume". Both premises fail on this
hardware.

**Cost, measured on both sides.** The LLM gate's own ledger row (`llm_spend`,
source `prior_gate`): 53 calls, 3,631s, 20 pairs per call = **3.40 s/pair**.
The local embedder over the full 1,200-pair run: 6,844s = **5.70 s/pair**, pinned
to the four E-cores - which is not optional, because the prior gate runs DURING
the pipeline and an unpinned embedder competes with Gemma for the P-cores it is
bottlenecked on.

    LLM gate alone                          3.40 s/pair
    pre-filter: 5.70 embed + 0.26 x 3.40    6.58 s/pair    +93%

**The cap is no longer the binding constraint either.** The original case rested
on "the cap, not the accuracy, is why 61.8% of priors are still wrong" - but
verdicts cache on `Story.related_verified`, and **89.6% of 9,893 cross-day links
now carry one**. Runs ask about 36-230 pairs, so `MAX_VERIFY = 200` barely binds.

So the pre-filter would pay 93% more to lose 9.8% of real CONTINUES links, on a
pipeline whose two runs that morning finished 124 and 168 minutes EARLY. Not
enabled. `EMBED_BASE_URL` is unset in production, so the gate runs LLM-only.

**Where it would still pay: a GPU.** On the M5 the embedding is effectively free
and the numbers above invert. If the pre-filter is ever wanted, the place for it
is the AFTERNOON runs, when the laptop is awake - and then the M5's own 0.58 is
the right threshold, because it is that stack's calibration.
