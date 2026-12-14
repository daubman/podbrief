# The rounds reserve over-predicts by ~150 minutes, and the constants are fine

2026-09-16. Investigated because `reserve_error` read +206.6 min (EP418) and
+196.9 min (EP419) - the first two runs that recorded the field at all.

## What the field means (checked, not inferred from the name)

`_record_reserve_accuracy` defines `reserve_actual = (script + tts + upload)/60`.
EP418: (3731.2 + 398.2 + 86.7)/60 = 70.3 min against a predicted 276.9.

## The constants are NOT the problem

Measured over the 60 most recent episodes carrying timing:

    script min per USED story   median 1.02   p90 1.35   p99 1.62   max 1.62
                                constant in use: SCRIPT_MIN_PER_USED_STORY 1.55
    tts minutes                 median 6.5    max 10.7    reserve 12
    upload minutes              median 1.8    max 10.1    reserve 12

Every constant sits just above its observed maximum, which is what a safety
reserve should do. 1.55 is if anything slightly UNDER the 1.62 worst case.

## It is entirely the STORY COUNT

`_reserve_minutes` is `1.55 * _expected_used_stories + 49`, and
`_expected_used_stories` takes the **max of the listener's last three runs**.
For EP418 that was 147 - from EP416, whose 975-story pool was created by a
3.5-hour hold I imposed on 2026-09-15, not by anything the pipeline does
normally. EP418 actually used 51. So `1.55 * 147 = 228 min` of reserve for
62 min of real scripting work.

## Sequence-awareness was the obvious fix and it is a WASH

Morning and afternoon runs clearly differ in used stories:

    User 1  seq0  51, 86, 46, 48, 65, 66      seq1  147, 95, 49, 53, 92, 93
    User 2  seq0  43, 66, 55, 52, 55, 66      seq1  128, 92, 50, 54, 79, 103

So taking the max across a sequence boundary looked like the defect. Backtested
over **325 episodes** with at least three same-sequence priors:

    estimator                      mean over-reserve   median      max   UNDER
    current   (max of 3, any seq)            151.4m    119.8m   781.0m      0
    candidate (max of 3, same seq)           148.9m    121.6m   807.1m      0

2.5 minutes of mean improvement, a WORSE median and a WORSE maximum. Rejected.
This is the same result `CLAUDE.md` already records for the duration estimator -
"sequence-aware estimation is barely worth it on its own", MAE 75 -> 69 - and
the reason is the same: max-of-3 inflation dominates whichever pool it draws
from.

## NOT CHANGED, deliberately

Neither estimator ever under-predicted, across 325 episodes. The asymmetry is
total: over-reserving costs an extra round that might have lengthened an
episode; under-reserving means there is no episode. The 147 outlier will age out
of the three-run window on its own.

## The real consequence, which IS worth acting on separately

Both runs on 2026-09-16 did `rounds: 1` and finished **124 and 168 minutes
early**. The rounds loop exists to spend exactly that slack on fetching newer
stories, and a reserve 3x too large is why it never fires. User 2's episode was
23.1 minutes - short - on a morning with 168 minutes of unused headroom.

So the question to answer next is not "is the reserve accurate" but "should the
rounds loop key off the reserve at all, or off the measured deadline slack the
run is actually observing". Those are different quantities and only one of them
has to be conservative.

---

# The rounds loop declines for a reason the logs state outright

The orchestrator logs its own arithmetic, and it is unambiguous:

    EP418 User 1  194min to deadline, finishing needs 277min -> slack=-83min  -> declined
    EP419 User 2  219min to deadline, finishing needs 247min -> slack=-29min  -> declined

Against what finishing ACTUALLY took (70.3 and 50.5 min), the real slack was
**+124 and +168 minutes**. Both runs did `rounds: 1`. The deadline-driven rounds
feature has therefore never fired on a normal morning, and the reason is entirely
the reserve's story count, not the deadline and not the per-story constants.

Note EP418 predicted **147 used stories out of a pool of 198** - 74% - when the
observed used/pool ratio is about 25%. The pool is known at the moment the
decision is made and the predictor ignores it.

## The obvious fix is blocked on data, and the shortcut is BIASED

Capping the prediction at `observed_max_ratio * pool` uses information available
at decision time. It needs a calibrated ratio, and `timing["stories_scored"]` has
only existed for **4 runs**.

Reconstructing the pool for older episodes by counting `UserStoryScore` rows
inside the run's start/finish window looked like a way to get 181 episodes. It
is wrong, and validating it against the 4 runs that DO record the pool is what
showed it:

    EP416  recorded 975   reconstructed 659   0.68
    EP417  recorded 1081  reconstructed 716   0.66
    EP418  recorded 198   reconstructed 198   1.00
    EP419  recorded 187   reconstructed 187   1.00

Exact on small pools, ~33% short on large ones - because `BACKFILL_DAYS` reaches
back 5 days and those stories were SCORED on an earlier date, so their rows fall
outside this run's window. The undercount inflates the ratio, which is why the
reconstructed distribution tops out at **1.000** - a ratio that cannot happen,
since freshness alone drops 42-58% of candidates on every run.

**So the reconstructed p99 of 0.948 is an artifact and must not be used to set a
cap.** A cap calibrated on it would be 0.948 * 198 = 188, above the 147 it needs
to beat, i.e. useless as well as unsound.

## What to do, and when

`stories_scored` is recorded on every run now. At 4 runs a day there will be ~28
within a week, which is enough to set a ratio bound the same way
`SCRIPT_MIN_PER_USED_STORY` was set - just above the observed maximum. Re-run
`used/pool` then and cap `_expected_used_stories` at `ratio_max * pool`.

Until then this stays as it is. A predictor that has never under-reserved in 325
episodes is not worth replacing with one calibrated on data I have just shown to
be biased, on the single path where being wrong means there is no episode.
