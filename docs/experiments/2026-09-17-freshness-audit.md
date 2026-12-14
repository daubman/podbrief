# Auditing the freshness stage: the judge FAILED validation, so the run is VOID

2026-09-17. What survives is a small hand-labelled signal, recorded with its limits.

## Why audit this stage

`llm_freshness` removes 42-58% of everything that reaches it - by far the largest
filter in the pipeline - and episode length is the standing listener complaint.
`CLAUDE.md` records one prior measurement (2026-09-06, 40 cases) putting
production's own error rate at 27%, but nothing since, and nothing at scale.

The `freshness_batch` example pool made this newly possible: **1,153 real logged
batches** storing the candidates the model actually saw and the `fresh_indices`
it actually returned - 20,127 candidate judgements.

## First, a claim of mine that this pool CORRECTED

I had recorded that stories with NO prior are dropped at a HIGHER rate than those
with one (56.2% vs 50.9%) and flagged it as an anomaly. That came from a proxy -
inferring "reached freshness" from `exclusion_reason`, which sweeps in everything
excluded later for budget, entity_repeat, relevance and dedup.

Measured directly on the logged batches:

    WITH a prior   kept 1,870/5,376  = 34.8%   dropped 65.2%
    NO prior       kept 7,565/14,751 = 51.3%   dropped 48.7%

With-prior stories are dropped about twice as often, which is the sensible
direction. Overall keep 46.9%, matching the documented 42-58%. No anomaly.

## The audit, and why it is VOID

200 candidate judgements sampled at random from the pool. 24 hand-labelled by me
and **written to disk before any judge output was read**, then an independent
judge (`qwen3.8:27b-mlx` on :11434 - a different model family from the Gemma that
made the production decisions) over all 200.

**The judge failed its validation, twice.**

    judge vs my blind hand labels, paraphrased criteria   18/24 = 75%
    judge vs my blind hand labels, PRODUCTION criteria
      pasted in verbatim                                  18/24 = 75%

`CLAUDE.md`'s bar, set when the prior gate was validated, is 92.9%. More
damning than the rate is the DIRECTION: 5 of the judge's 6 errors call something
FRESH that the production prompt's own text lists as STALE -

    "Rescue workers search for survivors after Gaza building collapse"
        prompt: "rescuers continue searching" is STALE. Judge: FRESH.
    "Trump's $5,000 checks require Congress to approve, Johnson says"
        prompt: "the procedural next step everyone expected" is STALE. Judge: FRESH.
    "How Warsh can avoid a repeat of July's communications mess"
        prompt: "any opinion/analysis piece on it" is STALE. Judge: FRESH.

Pasting the production criteria in verbatim changed nothing, so this is the model
not applying the rules rather than the rules being absent.

**The judge's bias runs in the same direction as the finding it would produce.**
Over the 200 it disagreed with production 57% of the time, 110 of 114 in the
over-exclusion direction - which is exactly what a permissive judge manufactures.
That number is NOT reported as a result. This is the failure mode the screening
tool hit when it manufactured 79.3% of its findings, and the reason hand labels
go to disk first.

## What DOES survive: 24 hand labels

    hand vs production   16/24 agree = 67%
    disagreements        8, and ALL EIGHT are production=STALE / hand=FRESH
                         zero in the other direction

The clearest single case is "The Supreme Court Just Blocked Trump's Efforts to
Control Mail-In Voting for the Midterms" (days_covered=1), marked STALE. A RULING
LANDING is the first item on the prompt's own FRESH list.

Three others were judged against a prior that is plainly a different story - a
victim statement paired with a GLP-1 counterfeits piece, a Live Nation antitrust
filing paired with an unrelated DoJ firing, a Texas real-estate acquisition
paired with a surrogacy custody case sharing only "Texas".

**n=24 and they are my judgements, so this is a signal and not a rate.** It is
consistent in direction with the standing complaint that episodes are short, and
with the 2026-09-06 finding that production was wrong 27% of the time.

## What to do next, in order

1. **Find an instrument that passes validation.** qwen3.8 does not. Do not reuse
   it for this task without re-validating. Gemma on :9931 is excluded for the
   opposite reason: it made these decisions, so agreement proves nothing.
2. Failing that, hand-label ~100 from the pool. That is the honest fallback and
   it is what made freshness preflight-ready before.
3. Only then is an error RATE quotable, and only then is it worth asking whether
   the fix is the prompt, the batch, or the prior.

---

## A SECOND judge also fails, with the OPPOSITE bias - and that reframes the task

`--models-max` on the M5 turned out to be **3**, not the 1 recorded in CLAUDE.md,
so nemotron-30b is resident and authenticated on :9931 with no reload cost. It is
a genuinely different family again (NVIDIA Nemotron vs Qwen vs the Gemma that
made the decisions), so it was worth retrying the audit with it.

    qwen3.8:27b-mlx   18/24 = 75%   5 of 6 errors toward FRESH   (too permissive)
    nemotron-30b      17/24 = 71%   6 of 7 errors toward STALE   (too conservative)

Both fail the 92.9% bar, and **they fail in opposite directions**. That is not
one bad model. It says the underlying judgement is a THRESHOLD on a continuum -
"has enough changed that the listener must update?" - and each instrument places
that threshold somewhere different:

    nemotron        strictest
    production      strict
    my hand labels  looser
    qwen3.8         loosest

### What this does to my own finding

It weakens it, and that is worth stating plainly. I recorded that all 8 of my
disagreements with production ran one way (production STALE / hand FRESH) and
treated the one-directionality as meaningful. But each judge's disagreements with
me were ALSO one-directional - just pointing different ways. One-directionality
is what a threshold difference looks like; it is not by itself evidence of error.

So the honest statement is **not** "production over-excludes by 33%". It is
"production's threshold is stricter than mine, and two other instruments bracket
us on both sides."

### The consequence: stop asking a model, ask the listeners

"Is the threshold right?" is not a question an LLM can answer, because there is
no ground truth independent of what these two listeners want. The authority is
their own signal, and it already exists and is already collected:

    - `too_short` / `dupe` flags  -> the threshold is too LOOSE (repeats got through)
    - episode length complaints   -> the threshold is too STRICT
    - skips (`button`/`bailout`)  -> full-weight negative evidence, ~1/25th of a
                                     thumbs-down, already recorded per story
    - `llm_freshness` is already stored per story in `exclusion_reason`

The tractable experiment is therefore NOT an offline judge run. It is: for
stories the freshness stage EXCLUDED, did the listener later rate or flag a
near-duplicate as a repeat (threshold too loose), or complain the episode was
short (too strict)? That uses the only ground truth available and needs no judge.

**Not built.** Recorded so the next attempt does not start by looking for a
better model, which is what I did twice today and what cost the run.
