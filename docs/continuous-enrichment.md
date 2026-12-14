# Decoupling shared enrichment from per-listener runs

Sized 2026-09-16 against real timings. **BUILT 2026-09-21 as `pipeline/enrichment.py`**
(v1: fetch + score on a 30-minute interval, yielding to runs; see the
"Continuous Shared Enrichment" section of `CLAUDE.md` for the mechanics and the
run-364 lateness that triggered it). The rest of this document is the sizing and
the stage-by-stage analysis that decided what moved and what stayed.

**v2, 2026-10-01 - the judgment prepass.** v1 moved the shared *enrichment*;
per-listener *judgment* still ran inside each run, which is why the second
listener's script stage kept costing ~2h over a near-identical pool. The tick
now also runs `_prepass_judgments` per user: the same stage sequence
`_select_topics` uses, on the same pool, with every verdict persisted -
`freshness_verdicts` (story + coverage signature), `relevance_verdicts` and
`geo_verdicts` (user + story + context signature), `dedup_pairs` +
`dedup_batches` (per day). A run replays them and only pays for stories
scored since the last tick. Selection stays per-listener and live: the
filter caps, topic floors, ordering and chapter assembly all still run at
episode time - what moved is the *judging*, not the *choosing*.

Two things this document assumed that building it corrected:

- The idempotency blocker was not `episode_date` but the SCORE POST-PASSES. The
  stock-pick demotion and source-consensus boost mutated `base_score` in place
  on every call, so ~40 ticks a day would have saturated every multi-source
  story at 1.0. `Story.llm_score` now stores the raw score and
  `_recompute_base_scores()` derives `base_score` from it. The rounds loop had
  already been compounding these (measured +0.20..+0.50 over raw on 09-18/19).
- `episode_date` did not need decoupling from episodes: stamping with the date
  of the NEXT scheduled slot reproduces exactly what the run itself would have
  stamped.

## The observation that motivates it

Every run today does: fetch -> score/enrich -> script -> TTS -> upload, and the
runs are SERIALISED because there is one LLM. But only part of that is
per-listener:

    SHARED, user-independent    fetch, enrich/score, entities, concepts,
                                duplicate detection, cluster pick, and SEGMENTS
                                (already written once and reused - see CLAUDE.md)
    PER-LISTENER                relevance, freshness (uses their own coverage
                                history), selection/budget, chapter assembly,
                                TTS, upload

Measured on EP420 (User 1, afternoon, 2026-09-16):

    fetch      0.5 min
    score    284.5 min   <- 66% of the run, and ENTIRELY shared work
    script   135.0 min
    tts        9.7 min
    upload     1.8 min
    total    431.5 min

## Why this is also the answer to "why is User 2 slow"

User 2 is NOT re-scoring User 1's stories - `score_stories` skips anything
already enriched. The selection is `unenriched = [s for s in all_stories if
s.base_score == 0.0]`.

User 2's cost is CREATED BY USER 1'S RUN LENGTH. The second fetch happens only
after the first run finishes, so a 7-hour run means 7 hours of freshly
published stories that only User 2 has to score. Measured: User 1's afternoon
fetch at 17:30Z, User 2's at 00:42Z, and User 2 faced 403 new stories - almost
exactly the publication rate (~50/h in that window) times the gap.

It is a feedback loop: the longer the first listener's run, the larger the
second listener's pool, the longer THAT run.

## The proposal

Run the SHARED stages continuously - every 1-3 hours - against the corpus,
independent of any episode. Then at `T - estimate` for each listener, run only
the per-listener stages over whatever is already enriched.

### What it would cost per day

Publication is ~965 stories/day (measured over 7 days from `published_at`),
~1,300 with backfill. At the measured 0.25 min/story with the topic stage off:

    shared enrichment      1,300 x 0.25   = 325 min/day  = 5.4h   spread over 24h
                                                                   = 23% duty cycle
    per-listener x4        4 x ~150 min   = 600 min/day  = 10h

Today those same 15.4 hours are delivered in four bursts, two of which collide.
Spreading the shared 5.4h flattens the peak, and each listener run drops from
431/300 min to roughly the 150 min of script+TTS+upload.

### The second benefit, which is not about speed

Both listeners would select from the SAME enriched corpus at their own times,
rather than the later listener drawing from a pool hours newer. Today EP418 and
EP419 share only **15 stories of 51 and 43**. A common corpus raises that
overlap, which matters socially - two people who can discuss the same stories.

### What makes it non-trivial

- **Contention.** One LLM. The enrichment loop must yield to an active
  per-listener run, or the run slows down by exactly what the loop consumes.
  `_generation_running()` already exists as the interlock.
- **Freshness is per-listener AND expensive.** It judges 755 candidates against
  that listener's own coverage history, so it cannot move into the shared stage.
  It stays in the 150 min.
- **`episode_date` is load-bearing.** `score_stories` selects on it, and a
  continuous loop has no episode. The corpus would need enriching by arrival,
  not by episode date.
- **Failure mode changes.** Today a broken run fails loudly on one listener.
  A background loop that silently stops would leave both listeners selecting
  from a stale corpus, and nothing would say so. It needs its own health check -
  the same lesson as `consecutive_empty` and the embed healthcheck.

### Verdict

Worth building; too large to try on a live morning run without staging. The
cheaper win available today - making the rounds reserve per-slot so the existing
chunked loop actually fires - was taken first, and the topic stage was turned off
for +34% scoring it was not earning.

Revisit once `stories_scored` has a fortnight of history, which also unblocks the
pool-ratio cap on the reserve.


---

# PREPARATION (2026-09-16): what is needed before mode 2 can be compared

## Step 1, SHIPPED: attribute the LLM time

You cannot evaluate moving work you cannot see. Measured on 2026-09-16 the
pipeline spent **18.2 hours of LLM wall clock**:

    scoring        160 calls   11.25h   61.9%
    unattributed   460 calls    6.06h   33.4%   <- freshness + segments + chapter
    prior_gate      24 calls    0.48h
    relevance        4 calls    0.30h
    geo_filter       4 calls    0.08h

A third of the day was one undifferentiated bucket containing exactly the stages
in question. `purpose()` now tags freshness, the chapter fallback, and
`get_segment`. After one full day the `llm_spend` table answers "how much of an
episode is shared work" directly, and the comparison below becomes arithmetic
instead of argument.

## Step 2: the comparison to run

Both arms are already instrumented by step 1; no new harness is needed.

    ARM A (shipped 2026-09-16)  per-slot rounds reserve. The existing chunked
                                loop finally fires - User 2's morning run takes a
                                second fetch+score pass using slack that was
                                previously computed as negative.
    ARM B (to build)            continuous shared enrichment, per-listener runs
                                reduced to the per-listener stages.

Compare on: wall clock per listener run, lateness against desired-by, story
overlap between the two listeners, and episode length. Arm A's effect is
observable from tomorrow; arm B needs building.

## Step 3: what ELSE can move centrally, stage by stage

Ranked by (LLM cost) x (how cleanly it separates from the listener).

### Enrichment/scoring - MOVES CLEANLY. 11.25h/day, 62% of all LLM time.
Already user-independent; `score_stories` skips anything already enriched. The
only thing binding it to a run is `Story.episode_date`. This is the whole of
mode 2 and the single biggest lever.

### Segments - ALREADY SHARED.
Written once per story and reused. Now tagged so its true cost is visible for the
first time. No further move available.

### Freshness - PARTIALLY MOVABLE, and this is the interesting one.
The question it answers decomposes into three parts and only one is per-listener:

    (a) is story B a continuation of story A?      PROPERTY OF THE STORIES
    (b) does B add a genuinely new development?    PROPERTY OF THE STORIES
    (c) did THIS listener already hear A?          per-listener, and it is a
                                                   SET MEMBERSHIP TEST, not an
                                                   LLM call - `used_story_ids`
                                                   already records it

(a) is already central and cached: the prior gate persists `related_verified` on
the story. (b) is the LLM-expensive part and it is **not** a property of the
listener - "Death toll rises to 93" is stale against "Earthquake kills 50"
regardless of who is listening.

**The blocker is that the freshness verdict is never persisted.** Unlike
`related_verified`, the FRESH/STALE decision survives only as
`exclusion_reason='llm_freshness'` on a per-user row, so it cannot be reused by
the other listener or by a later run. Centralising freshness means first storing
the verdict per (story, prior), exactly as the prior gate already does.

Cross-listener duplication measured today is only **10%** (162 of 1,592
candidates reached freshness for both), but that is an artefact of the current
architecture: the two pools are hours apart. Under a shared corpus the overlap
rises, which is the same mechanism that would raise their story overlap from
today's 15-of-51.

**CORRECTED 2026-09-17.** This section previously claimed stories with NO prior
are dropped at a HIGHER rate than those with one (56.2% vs 50.9%) and called it
an unexplained anomaly. That was an artefact of the proxy I measured it with -
inferring "reached freshness" from `exclusion_reason` not being a stage-1
predicate, which sweeps in everything excluded LATER for budget, entity_repeat,
relevance and dedup.

Measured directly instead, over the **1,153 real logged freshness batches**
(`prompt_key='freshness_batch'`, which store the candidates the model actually
saw and the `fresh_indices` it actually returned) - 20,127 candidate judgements:

    WITH a prior   kept 1,870/5,376  = 34.8%   dropped 65.2%
    NO prior       kept 7,565/14,751 = 51.3%   dropped 48.7%

Stories WITH a prior are dropped roughly twice as often, which is the sensible
direction and needs no explanation. The overall 46.9% keep rate matches the
documented 42-58%.

A no-prior story can still legitimately be stale: `previously_covered_as` is one
signal, but the prompt also shows the listener's recent episode titles as a
coverage block, so the model can recognise an event it has already carried even
where the cross-day linker found no prior. Nothing here blocks the
decomposition.

### Relevance - STAYS. It is genuinely per-listener (it uses their subscribed
topics) and it is cheap: 4 calls, 0.30h, and it excluded 5 of 610 stories on
EP420. Not a lever.

### TTS - MOVABLE, documented separately, smaller.
`docs/` already records the "synthesise each story once and concatenate"
inversion, which halves TTS where listeners share a story. TTS is ~10 min/run,
so ~40 min/day - real but an order of magnitude below scoring. Connectives must
move out of segment text first.

### Chapter assembly, selection, budget - STAY. Cheap and inherently per-listener.

## Expected shape after both moves

    shared, continuous     enrichment 11.25h -> spread across the day
                           (7.5h once the topic stage is off)
    per listener x4        freshness + relevance + chapters + TTS + upload

Per-listener runs drop from 431/300 min to roughly the 150 min that is genuinely
theirs, and the feedback loop that makes the SECOND listener pay for the FIRST
listener's run length disappears - which is the actual cause of User 2 taking
hours despite sharing most of User 1's corpus.


---

# MEASURED 2026-09-17: 86% of LLM work is shared. Higher than this doc assumed.

The attribution shipped yesterday now covers every stage, so the shared vs
per-listener split is a measurement rather than an estimate. Excluding 3.50h
logged before the tags went out:

    SHARED / user-independent    8.37h   85.8%
       scoring            7.24h
       entity_classify    0.39h
       segment            0.38h
       prior_gate         0.24h
       dedup              0.12h
       entity_alias       0.00h

    PER-LISTENER                 1.39h   14.2%
       freshness          1.06h
       relevance          0.27h
       geo_filter         0.06h

This doc previously assumed scoring alone, ~62%. The real figure is higher
because **dedup, the entity stages and segments are shared too, and all three
were inside the unattributed bucket** - which is exactly why the bucket had to be
named before the architecture could be argued about.

So a per-listener run, once the shared work is continuous, is roughly the 14%
that is genuinely theirs: freshness, relevance, the geographic penalty, chapter
assembly, TTS and upload. The 431-minute afternoon run becomes a fraction of
itself, and the feedback loop where the SECOND listener pays for the FIRST
listener's run length disappears with it.

## The same day, a cheaper change moved the same needle

Disabling the topic stage and correcting the start estimate took User 1's
afternoon scoring from **284.5 min for 808 stories to 82.5 min for 696** - the
cheap arm of the comparison, working. That does not remove the case for mode 2;
it lowers its urgency and gives it a clean baseline to beat.
