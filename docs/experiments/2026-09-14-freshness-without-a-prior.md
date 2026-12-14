# Pre-registration: what is freshness actually dropping when there is no prior?

Written 2026-09-14 22:25 EDT, BEFORE any judge output was read.

## Why

`llm_freshness` is the largest exclusion class in the system by an order of
magnitude: **5,789 against budget's 1,199 and relevance's 500.** The prior gate
was already shown NOT to explain it - removing a wrong prior moved verdicts
+2.1pp, CI [-3.0, +7.3] - and CLAUDE.md records that "whatever makes freshness
drop 42-58% of candidates lies somewhere else".

New measurement that points at where: **2,166 of those 5,789 (37.4%) had
`related_to IS NULL`** - no prior coverage at all. The stage exists to ask "is
this a rehash of something already covered". With no prior there is nothing to
be a rehash of, so whatever those exclusions are, they are not what the stage is
for.

They also land disproportionately on the starved topics - fertility,
sex_sexuality, surrogacy, running_weightlifting, food_cooking, wearables - which
would compound the supply problem directly.

An eyeball of twelve shows two different things mixed together, which is exactly
why this needs measuring rather than asserting:

    plausibly real   Smartwatch calorie counts overstated by up to 25%, study finds
                     Garmin releases new update for older flagship smartwatches
                     Strava Local Legends reward consistency, not speed
                     Gloria Steinem, a voice against commercial surrogacy
    junk, wrong stage  How to Choose an IVF Treatment Program
                     The Current Gaps in Food Science
                     Lifter Unveils Digital Advertising Playbook

## Question

Of the stories freshness drops WITHOUT a prior, what fraction are real news a
listener would want, versus evergreen/service/PR content that stage 1 should
have caught?

Not "were they stale" - that question is unanswerable with no prior, and asking
it is how a stage gets credit for work it did not do.

## Method

- **Treatment**: 150 stories, `exclusion_reason = llm_freshness` AND
  `related_to IS NULL`, stratified to over-represent starved topics.
- **Control**: 50 stories freshness KEPT, same dates and topic mix.
- **Judge**: `qwen3.8:27b-mlx` on the M5 Ollama endpoint. Gemma made the
  original exclusion, so Gemma grading it is self-agreement.
- **Blinding**: the judge is not told whether a story was kept or dropped.
  Treatment and control are shuffled together into one stream.
- **Position control**: the four class labels are presented in a randomised
  order per story.
- **Hand labels**: 30 written to disk BEFORE any judge output is read.

Each story is classified into exactly one of:

    NEWS       a real event or finding a listener would want to hear
    EVERGREEN  how-to, explainer, service, "what is X" - true any week
    PROMO      press release, advertising, advocacy day, PR announcement
    THIN       nothing narratable; a headline with no substance

## Pre-registered interpretation

Decided now, so the result cannot pick its own meaning:

- **>= 50% NEWS** -> freshness is destroying real stories. The fix is to stop the
  stage firing at all when there is no prior, since it is answering a question
  it was not asked.
- **<= 25% NEWS** -> these are junk arriving at the wrong stage. Freshness is not
  the problem; stage 1's service/promo predicates are. No change to freshness.
- **26-49% NEWS** -> report both, ship nothing, and the next step is to separate
  the topics where it is bad from where it is not.

**Control criterion (the run is VOID if this fails):** if more than 30% of the
KEPT control classifies as EVERGREEN/PROMO/THIN, the judge is too harsh and the
treatment number means nothing. Under 30%, the gap between arms is readable.

**Judge validation:** hand-label agreement below 80% voids the run.

## Result

### Gate 1 - judge validation: PASS, but exactly on the line

**80.0% (24/30).** The pre-registration voids below 80%, so this passes by the
narrowest possible margin, and that is worth saying plainly rather than rounding
up. Two of the six disagreements are MY error against my own rubric: the class
description lists "review" under EVERGREEN and I labelled a Samsung phone review
and a Brooks running-shoe review as NEWS. Correcting them would read 86.7%, and
I am deliberately NOT doing that - adjusting hand labels after seeing the judge
is the exact circularity this gate exists to catch. 80.0% stands.

The disagreements cluster on one boundary - NEWS vs EVERGREEN for reviews and
routine filings - and that is the boundary the whole result turns on, so the
number should be read as soft.

### Gate 2 - control arm: PASS

    kept     n=50   NEWS 39 (78.0%)   non-NEWS 22.0%

Under the 30% void threshold. The judge is not systematically harsh, so the gap
between arms is readable.

### Result: 38.0% NEWS - the MIDDLE band

    dropped  n=150  NEWS 57 (38.0%)   95% CI [30.2, 45.8]
             EVERGREEN 62, NEWS 57, PROMO 21, THIN 10

    kept     78.0% NEWS
    dropped  38.0% NEWS

**The whole confidence interval sits inside the 26-49% band, so the middle
outcome is firm rather than borderline.** Per the pre-registration: report both,
ship nothing.

That is the honest answer and it is not the interesting one. Two things are
true at once. Freshness IS selecting - 38% against the kept arm's 78% means it
is twice as likely to drop evergreen and promo material as real news, so it is
not firing at random. And it is still dropping real news with no prior to
compare against: 38% of 2,166 is roughly 800 stories.

### Pre-registered next step: separate the topics

    world_news             10/10  100.0%
    fertility                6/6  100.0%
    finance                  6/8   75.0%
    surrogacy               7/11   63.6%
    ai_technology            3/5   60.0%
    science_discovery        3/6   50.0%
    health_tech             6/17   35.3%
    sex_sexuality            1/6   16.7%
    technology               1/8   12.5%
    running_weightlifting   2/16   12.5%
    relationships           1/20    5.0%
    personal_finance_fire    0/5    0.0%
    parenting_family         0/7    0.0%

The stage behaves like two different stages depending on the topic. In
`relationships` and `parenting_family` it is correctly catching evergreen advice
columns that stage 1 should have caught. In `world_news`, `fertility` and
`surrogacy` it is deleting real news - and fertility and surrogacy are precisely
the starved topics where supply is the binding constraint.

**This must NOT be acted on yet.** fertility n=6 and surrogacy n=11 are exactly
the kind of point estimate that "would have shipped this" in the deterministic
prior-gate episode, where the CI is what stopped it. See the confirmatory
pre-registration below.



---

# Pre-registration 2: census of the small topics

Written 2026-09-14 22:48 EDT, before any run-2 output was read.

Run 1's topic split is a hypothesis built on n=6 and n=11. The fix is not a
bigger sample - it is **no sample at all**. Most of these topics are small enough
to judge every story that exists, which removes sampling error entirely rather
than shrinking it.

## Method

**Census** - every no-prior freshness exclusion in these topics:

    relationships 49, health_tech 30, running_weightlifting 23, surrogacy 22,
    sex_sexuality 16, personal_finance_fire 15, parenting_family 11,
    fertility 11, glp1_weight_loss 4, muscle_building 3      = 184 stories

Plus a 120-story sample of `world_news` (population 329), which is too large to
census and is the highest-NEWS topic in run 1.

Plus the same 50-story KEPT control, re-judged, so the calibration check is
repeated rather than assumed to carry over.

Same judge, same four classes, label order randomised per story.

## What replaces the confidence interval

A census has no sampling error, so the remaining uncertainty is the JUDGE's,
which run 1 measured at 80% - too soft to carry a decision on its own.

So for any topic that clears the bar, **every story the judge called NEWS is then
read by hand**. fertility (11) and surrogacy (22) are small enough to verify
completely. A topic ships only on the hand-verified count, not the judge's.

## Pre-registered decision rule

A topic is declared **harmed by the freshness stage** when both hold:

- hand-verified NEWS rate >= 50% of its no-prior exclusions, and
- at least 8 hand-verified NEWS stories, so a rate is not carried by two items.

If two or more topics qualify, the change is to stop the freshness stage
excluding a story when `related_to IS NULL` **in those topics**, since the stage
is answering a question it was not asked. Anything narrower than that - a global
change, a prompt edit - is out of scope for this measurement.

If no topic qualifies, run 1's topic split was noise and freshness is left
alone.

## Result 2

### Control gate: PASS

    kept  n=50  NEWS 47 (94.0%)  non-NEWS 6.0%    (void threshold was >30%)

### Census result

Complete population for every topic except world_news (120 of 329 sampled).

    world_news             111/120   92.5%   <- sample, not census
    surrogacy               15/22    68.2%
    glp1_weight_loss          2/4    50.0%
    fertility                5/11    45.5%
    health_tech             13/30    43.3%
    muscle_building           1/3    33.3%
    relationships            7/49    14.3%
    sex_sexuality            2/16    12.5%
    running_weightlifting    2/23     8.7%
    personal_finance_fire    1/15     6.7%
    parenting_family         0/11     0.0%

**The census earned its keep on fertility: 6/6 (100%) in run 1, 5/11 (45.5%)
over the whole population.** The run-1 point estimate was not slightly
optimistic, it was wrong, and acting on it would have been acting on six
stories.

### Denominators first, this time

Applying the correction above BEFORE reading the rates as harm:

    topic                  dropped  reached  drop rate  NEWS%   HARM
    surrogacy                   22      139     15.8%   68.2%  10.79%
    world_news                 329     5113      6.4%   92.5%   5.95%
    glp1_weight_loss             4       61      6.6%   50.0%   3.28%
    health_tech                 30      448      6.7%   43.3%   2.90%
    fertility                   11      192      5.7%   45.5%   2.61%
    relationships               49      483     10.1%   14.3%   1.45%
    parenting_family            11      100     11.0%    0.0%   0.00%

Surrogacy is the outlier on the measure that matters - the share of its
no-prior stories that were real news and got dropped.

### Hand verification, as pre-registered

All 15 surrogacy stories the judge called NEWS were read. **11 confirmed.** The
four rejected: a "here's all we know" recap, an advocacy-site piece on UK
applicant demographics, a photo caption ("Rachael Lang and her daughter Delaney
Lang, with friend and gestational carrier..."), and an Atlantic essay.

11/22 = **50.0%**, with 11 >= 8. Surrogacy clears the pre-registered bar exactly
on the line.

### DECISION: do NOT ship the pre-registered remedy

The rule qualifies surrogacy. Reading the stories says the remedy is still
wrong, and this is a case the rule did not anticipate.

**Five of the 11 confirmed NEWS stories are the same legal saga** - the McKenna
West surrogacy custody case:

    Surrogate who had baby against parents' wishes pulls Supreme Court in
    Surrogate isn't the parent of the child she carried, Texas rules
    Surrogate who fled to Texas to avoid abortion appeals case to Supreme Court
    Surrogate mother who refused abortion makes emergency appeal to SCOTUS
    McKenna West Asks Supreme Court to Intervene in Surrogacy Baby Fight

The remedy - stop freshness excluding when `related_to IS NULL` in this topic -
would have put all five into episodes. That is the Himalayan-floods complaint
exactly, the one this stage exists to prevent. Counting stories rather than
EVENTS made a thread look like a topic being starved.

So: **no change to the freshness stage.** The measurement is not wasted; it
found the real defect one layer down.

### The actual defect: the thread was never linked

The McKenna West thread runs to **46 stories from 2026-08-16 onward**, and many
carry `related_to=None` despite naming McKenna West. Some were linked; most were
not. The entity lists show why:

    id=45751  ['McKenna West Surrogacy Fund', 'TMZ']
    id=47725  ['McKenna West', 'Katie Couric Media']
    id=47726  ['McKenna West', 'Yahoo']
    id=47729  ['Billy Graham Evangelistic Association', 'Graham']

`_days_running` needs TWO shared entities to link a thread. These stories have
two entities and the second is the PUBLISHER, so the budget is spent on
something that can never match. ("McKenna West Surrogacy Fund" vs "McKenna West"
is a second, separate alias failure.)

Measured across 34,939 stories since 2026-08-01:

    4116 (11.8%)  still carry a " - Publisher" attribution in the STORED title
     811 (19.7% of those)  also have that publisher as an extracted ENTITY
     186  are left with FEWER THAN 2 real entities once it is removed

186 stories that cannot be cross-day linked at all, for a reason that has
nothing to do with their content.

**This is not a blind strip.** The top two leaked attributions are `OpenAI` (63)
and `Anthropic` (17), which are genuinely story entities most of the time. A fix
must only discount the trailing attribution when the name appears NOWHERE else
in the title body or summary.

### What this experiment actually established

- "No prior" is not a defect. It is a base rate. (correction above)
- Freshness is not misjudging topics broadly; the one topic that qualified did
  so on a thread, not on starvation.
- Cross-day linking fails when a publisher name eats the two-entity budget.
- The 42-58% freshness keep rate is STILL unexplained. Three hypotheses are now
  dead: the wrong prior (+2.1pp, CI straddling zero), batch-size omission
  (correlation +0.073), and no-prior firing (7.0% vs 24.2%, backwards).



---

# CORRECTION: "no prior" was never the problem. 37.4% was a base rate.

Measured 2026-09-14 23:05 EDT, deterministically, no LLM involved. This
reframes everything above it. The original text is left exactly as written,
because the point of a pre-registration is spoiled by editing it afterwards.

## The number that was missing was the denominator

The whole premise was "2,166 of 5,789 freshness exclusions (37.4%) had no prior,
and a stage that asks about rehashes should not be firing on them". That is a
count of exclusions. It says nothing without the population each count came
from:

    group       dropped    reached freshness    drop rate
    no prior       2166               30962         7.0%
    has prior      2007                8303        24.2%

    difference  -17.2pp    95% CI [-18.1, -16.2]

**A story with no prior is dropped at 7.0%; a story with one is dropped at
24.2%.** Having no prior makes a story three and a half times SAFER, not more at
risk. The freshness stage is behaving exactly as designed.

The 37.4% is an artifact of the no-prior population being nearly four times
larger (30,962 against 8,303). A large share of exclusions came from that group
for the same reason most road accidents happen close to home.

## What this does to run 1

Run 1 is still valid as measured - the gates passed and 38% of no-prior
exclusions really are NEWS. What changes is what it MEANS. Combining the two:

    7.0% drop rate x 38% of those being NEWS = ~2.7% of no-prior stories
    are real news wrongly dropped

That is a real cost and a much smaller one than "roughly 800 stories" made it
sound. It is also almost certainly SMALLER than the equivalent harm inside the
has-prior group, which is dropped at 24.2% and which nobody has measured this
way.

## The lesson, which is not a new one here

This is the same error as reading `llm_busy` from its name, and as calling 58.8%
a probable overestimate from the first two chunks of a run. A count is not a
rate. Before treating any subgroup's share of a total as evidence, divide by the
size of the subgroup.

It nearly cost something real: the pre-registered remedy for the >= 50% branch
was "stop the freshness stage excluding a story when related_to IS NULL", which
would have disabled the stage on 79% of everything it sees, to fix a group it
was already treating more gently than average.

## What survives

The TOPIC split from run 1 is a separate question and is not touched by this.
"Which topics does freshness misjudge" stands on its own, and the census in
run 2 still answers it. Only the framing changes: the question is no longer
"no-prior is broken" but "freshness misjudges some topics", and any remedy must
be scoped to topics rather than to the absence of a prior.

Run 2's pre-registered decision rule is unchanged and still binding.

## Also measured and also negative

Batch size does not drive omission. The freshness prompt ends "Return the idx
values of FRESH stories only", so it is an INCLUSION list and any story the
model fails to name is dropped by default - which suggested that long batches
would lose stories to attention. Over 516 logged calls:

    batch  0-20   keep rate 69.6%
    batch 20-35   keep rate 62.5%
    batch 35-50   keep rate 67.2%
    batch 50-70   keep rate 72.6%

    correlation(batch size, keep rate) = +0.073

Flat, and if anything positive. The inclusion-list asymmetry is real in the
prompt's structure but produces no measurable size-dependent loss, so it is not
the explanation either.
