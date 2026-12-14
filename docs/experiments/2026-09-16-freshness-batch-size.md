# Pre-registration: does the freshness BATCH SIZE change what survives?

Written 2026-09-16 ~23:00 EDT, before any arm was run.

## Why this question

`llm_freshness` is the largest filter in the pipeline by a wide margin. Measured
over today's runs:

    2026-09-15 22:42   kept 494/875   56.5%
    2026-09-16 04:19   kept 507/997   50.9%
    2026-09-16 07:32   kept  96/255   37.6%
    2026-09-16 09:16   kept 108/247   43.7%
    2026-09-16 23:16   kept 361/755   47.8%   (EP420)

Episode length is the standing listener complaint, and this one stage removes
roughly half of everything that reaches it.

`CLAUDE.md` already records that "the batch is the problem, not the prompt" -
the same production prompt asked ONE story at a time scores 90% on hand-verified
cases, on a pool where production itself was wrong 27% of the time. **But nobody
has measured the size curve.** Production uses `batch_size = 50` with up to 40
coverage lines, and that number appears to have been chosen to fit a context
window ("~50 candidates + relevant coverage = fits in 16K"), not measured.

## The mechanism that makes size plausibly load-bearing

The prompt ends "Return the idx values of FRESH stories only", and the caller is
`batch_fresh = set(result.get("fresh_indices", []))`. **Omission is exclusion.**
A candidate the model simply fails to enumerate is dropped as STALE, silently
and indistinguishably from a deliberate judgement.

That predicts a size effect, because enumerating 50 of 50 indices is a harder
instruction-following task than enumerating 10 of 10. It also predicts the
direction: SMALLER batches should keep MORE.

Supporting observation, same run (EP420, User 1, 559 stories reaching the stage):

    WITH a prior   144 dropped of 283   50.9%
    NO prior       155 dropped of 276   56.2%

A story with no prior coverage cannot be a rehash, yet it is dropped at a HIGHER
rate than one with a documented prior. That is hard to explain as judgement and
easy to explain as omission.

## Method

- Real candidates from EP420's freshness stage, grouped BY TOPIC exactly as
  production groups them, with the same coverage block.
- The REAL production prompt via `build_freshness_prompt`, unmodified.
- `gemma-4-26b` on the M5 `:9931` - the same weights production serves. Fidelity
  is required because the winner would ship; `task_lm_model()` raises rather
  than substituting.
- **Temperature 0.7**, because that is what production runs (`llm_complete_json`
  defaults to it and the freshness call passes no override). A prompt validated
  at one temperature must be measured at the one it runs at.

## Arms

    A1   batch 50   (production)     draw 1
    A2   batch 50   (production)     draw 2     <- the NOISE FLOOR
    B    batch 25
    C    batch 10

Identical stories and coverage in every arm; only the chunking changes.

## Pre-registered criterion

**A1 vs A2 is the control and it is the whole point.** `CLAUDE.md` records that a
single draw per arm at temperature 0.7 measures sampling, not the prompt - the
relevance A/B showed 18% of stories flipping between two runs of an IDENTICAL
prompt, and a 2.1pp treatment effect that vanished against an 11.7% control.

So: the keep-rate difference between a smaller batch and batch 50 must **exceed
the A1-vs-A2 churn**, and a bootstrap CI on the difference must exclude zero.
A point estimate alone does not qualify - that is what would have shipped the
entity gate.

**If the effect is real and in the predicted direction**, the remedy is a config
change (`batch_size`), not a prompt change, which makes it cheap to ship and
cheap to revert. **If A1 vs A2 churn swamps it**, the answer is that batch size
is not the lever and the 42-58% drop rate has to be explained elsewhere.

**Prediction recorded in advance:** smaller batches keep materially more, and the
gap is larger for candidates with NO prior than for those with one.

---

# RESULT: batch size is NOT the lever. The CONTROL is the finding.

Run on the M5 (`gemma-4-26b` on :9931, the weights production serves) against 136
real EP420 candidates in two topics, temperature 0.7 to match production.

**The control arm - batch 50 run repeatedly with NOTHING changed:**

    draw 1   64.7%
    draw 2   75.0%
    draw 3   61.0%        spread 14.0pp, sd ~7.2

**The treatments, one draw each:**

    batch 25   57.4%      (-13.9pp against the batch-50 mean of 71.3 at the time)
    batch 10   62.5%      ( -8.8pp)

batch 10's 62.5% sits INSIDE the control range of 61.0-75.0. batch 25's 57.4%
sits 3.6pp below it, on one draw, against a control spread of 14pp.

**The pre-registered criterion is not met**, and the direction is the opposite of
the prediction I recorded - smaller batches kept FEWER, not more. So the
"omission is exclusion, and enumerating 50 indices is harder than 10" mechanism
is not supported. `batch_size = 50` is not costing episode content and should not
be changed.

The run aborted partway through the treatment repeats when the M5 was restarted
underneath it (the operator applied the `LLAMA_ARG_HOST` fix). The harness
refused to emit a partial result, which is why the control is what survives - and
the control is sufficient to answer the question.

# The REAL finding: freshness swings 14 points on sampling alone

Three runs of the identical prompt over the identical stories at the temperature
production uses returned **61.0%, 64.7% and 75.0%** keep rates.

Freshness is the largest filter in the pipeline (42-58% of candidates removed)
and it is a pure SELECTION task, yet `llm_complete_json` is called with no
temperature override, so it runs at the 0.7 default. A 14-point swing in how much
of an episode survives, caused by nothing but the sampler, is a far bigger effect
than any batch-size difference measured above - and episode length is the
standing listener complaint.

`CLAUDE.md` already records this shape for the relevance prompt ("if exclusion
swings 8%-42% on one pool by sampling alone, an unlucky draw can empty a topic")
and records that temperature 0 was pre-registered for relevance and **REJECTED**,
because the temp-0 rate landed OUTSIDE the range of six 0.7 draws and was
systematically more exclusive. Freshness has never been tested the same way.

---

# Pre-registration: should freshness run at temperature 0?

Written before any temperature-0 draw was taken.

**Method.** Same 136 real candidates, same production prompt, same batch size 50,
same M5 weights. Six draws at 0.7 to establish the range; three draws at 0.0.

**Pre-registered criterion - identical to the one relevance was judged by.** The
temperature-0 keep rate must fall INSIDE the range of the 0.7 draws. Determinism
is not worth a systematically shorter episode: if temp 0 is more exclusive than
every 0.7 draw, it is refused, exactly as it was for relevance.

Additionally temp 0 must be actually deterministic - two draws must agree
exactly, or the premise fails.

**What it buys if it passes.** The same pool produces the same episode, removing
a 14-point random swing in content from the pipeline's largest filter. That is a
config change (`temperature=0` on one call), cheap to ship and cheap to revert.

**Prediction recorded in advance:** temp 0 will be deterministic, and will land
at or below the LOW end of the 0.7 range - the same asymmetry relevance showed -
and will therefore be REFUSED by this criterion.

## RESULT: temperature 0 PASSES, and my prediction was wrong

    temperature 0.7   77.9  68.4  70.6  67.6  66.9  69.9    range 66.9-77.9, mean 70.2
    temperature 0     72.1  72.1  72.1                      deterministic (98/136 every time)

    deterministic across draws : True
    inside the 0.7 range       : True   ->  PASSES

I predicted temp 0 would land at or below the LOW end and be refused, by analogy
with relevance. It did not: **72.1% is slightly ABOVE the 0.7 mean of 70.2**, so
determinism here does not buy a shorter episode. That is precisely the asymmetry
that disqualified temp 0 for relevance (18.6% against a 13.0-17.9 range), and it
is absent for freshness.

**What it is worth.** The 0.7 draws span 11 points of keep rate on the identical
pool - 91 to 106 of 136 stories - from the sampler alone. That is the pipeline's
largest filter deciding how much of an episode survives by coin flip. Temperature
0 removes it at no cost in length.

### The honest caveat about the replica

The absolute rates here (67-78%) do NOT match production's measured 47.8% on the
same run. The replica sets `days_covered` crudely (1 if a prior exists, else 0)
and builds its coverage block from 40 recent titles rather than production's
per-topic construction, so it is an EASIER task than production's.

That invalidates the LEVEL, not the COMPARISON: both arms ran through the
identical replica, and the only thing varied was temperature. The finding is
"temp 0 is deterministic and not more exclusive than 0.7", which is a
within-replica claim and is what the pre-registered criterion asked.

A production-level confirmation would need the real per-topic coverage blocks and
real `days_covered`; worth doing before crediting any absolute rate change to
this, but not before making a sampling-noise removal that costs nothing.

### Method note that cost a run

The M5 router runs `--jinja --spec-default`, so it applies Gemma's thinking
template. The first attempt returned `finish_reason: "length"` with
**`content: ""` and 6,082 characters of `reasoning_content`** - the whole
1500-token budget spent thinking, no answer. The harness would have scored that
as "no story is fresh", a 0% keep rate that looks like data. `reasoning_effort:
"none"` is required, and it is also the faithful setting: production's server
runs without `--jinja`.
