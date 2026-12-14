# Deadline-driven pipeline: fetch/score in rounds until the reserve is spent

Proposed and BUILT 2026-09-14, live for the 2026-09-15 morning runs. This
records the measurements behind it and the things that would make it go wrong.

Off switch: `PIPELINE_ROUNDS=0` in the server .env, then recreate. With no
deadline (manual runs, backfills, recovery) the loop executes exactly once and
is the old behaviour.

## The problem it solves

The pipeline fetches ONCE, at the start. Everything published between that fetch
and delivery is invisible to the episode. Measured over 14 morning runs:

    blind window per episode   1.2 - 4.2 hours
    stories published in it    16 - 155, mean ~78
    total across those runs    33 hours, 1087 stories

For a morning news podcast that window is the worst possible one to be blind in:
it covers overnight international news and the early US morning. User 1's run
starts at 01:30 and delivers at 06:30, so five hours of news reaches User 1
only that afternoon.

It also removes the dependence on predicting duration in advance, which is a
separate documented problem - the current estimator has an MAE of 75 minutes.

## What the pipeline actually costs

Measured over 40 runs, 2026-09-05 to 09-14:

    fetch      0.3% of pipeline time    ~0.5 min, and mostly 304s on a re-fetch
    scoring   49.1%                     0.382 min per NEW story   sd 0.040
    scripting 45.6%                     1.107 min per CANDIDATE   sd 0.219
    TTS        4.0%                     6.3 min, 0.20 min compute per min audio
    upload     1.0%                     ~1.5 min

Two facts decide the design:

- **Scripting is paid per CANDIDATE, not per narrated story.** Correlation with
  the candidate pool is +0.840; with the narrated count only +0.324. So every
  story added in a later round costs ~0.38 min now AND ~1.1 min later.
- **The end-of-run reserve therefore GROWS with each round.** It is not a
  constant, and a loop that treats it as one will miss the deadline.

## The loop

    deadline = desired_by
    while True:
        fetch_all_stories()        # URL-dedups over 7 days; 304s are free
        score_stories()            # scores ONLY unscored stories
        reserve = 1.55 * pool + 6.3 + 1.5 + margin
        if now + reserve + next_round_estimate >= deadline:
            break
        sleep(30-60 min)           # an immediate re-fetch returns 304 and adds nothing
    generate_script(); generate_audio(); upload()

`1.55` is the scripting rate at mean + 2sd (1.107 + 2*0.219), because
under-reserving means no episode.

**Both loop-critical properties already hold, verified in the code:**

- `score_stories` resumes: it logs "Resuming: N already enriched, M new to
  score" and only scores the delta.
- `fetch_all_stories` dedups by URL across all stories over a 7-day window.

So the change is confined to `pipeline/orchestrator.py`, which is today a flat
sequence of five calls.

## Why the marginal round is cheap

Round 1 pays the overnight backlog (~225 new stories, ~86 min). Later rounds pay
only what published since the last one - 22/hour overnight, ~91/hour midday - so
a round at 04:00 costs ~20 min and a round at 05:00 costs ~8 min. The expensive
work is front-loaded, which is exactly the shape a deadline loop wants.

## It composes BETTER than the current design across two listeners

Runs are serialised, and today User 1's conservative estimate is load-bearing:
it starts that run early enough that User 2's queued run still beats its
target. Under a deadline loop User 1 finishes AT 06:30 by construction, and
User 2 then starts with every story already scored - User 2's scoring cost is
near zero, leaving script + TTS, about 60-70 minutes, which clears the 08:15
target.

## What would make it go wrong

1. **Treating the reserve as constant.** It grows with the pool. This is the
   failure that produces no episode.
2. **Publisher load.** Two full fetches a day per listener becomes 6-8. `_pace()`
   spaces 1.5s per host and a 429 triggers a 15-minute cooldown, and most
   re-fetches are conditional requests answered 304 - which is what ETags are
   for - but this is the standing "do not get the IP banned" constraint and it
   should be measured, not assumed.
3. **A hard stop is mandatory.** The loop must never be able to run past its
   deadline; the break condition needs a wall-clock guard independent of the
   reserve arithmetic.

## Not measured yet

How much the CANDIDATE pool grows per round. Round 1 turned 225 new stories into
46 candidates, but that pool also includes backfill from previous days, so the
marginal candidates-per-new-story is unknown. That ratio sets the real cost of
each extra round and should be measured before building.


## As built

`run_daily_pipeline(..., deadline=None)`. `app._deadline_for_run` derives the
deadline from `ScheduledRun.scheduled_for`, which is local to the LISTENER -
read as UTC it would move every deadline four or five hours, so the zone is
explicit. Verified against real rows: `2026-09-14 06:30` -> `10:30 UTC`.

Simulated against real numbers before deploying:

    User 1 typical  225 new, pool 46   3 rounds, last fetch 70 min later,
                                      finishes 64 min before the deadline
    User 1 heavy    385 new, pool 66   1 round - degrades to today's behaviour
    User 2          pre-scored         1 round, finishes 79 min early
    Tight deadline only 90 min left   1 round, does not make a late run later

**The safety property is that the worst case of the new path is the old path.**
The loop only ever ADDS passes when there is measured spare time; every exit -
the cap, no spare, a failed reserve calculation, a missing candidate count -
falls through to scripting.

The first night is deliberately conservative: the reserve uses mean + 2sd for
scripting, the worst-ever TTS, and a flat 20-minute cushion, so runs finish
about an hour early. That hour is freshness left on the table and can be tuned
once there are real round logs to look at. Do not tune it before then.

User 2 gets no extra rounds under these constants, because User 2's reserve
(1.55 x 55 candidates = 85 min) over-reserves against the actual ~56 min of
scripting. That is the conservative choice working as intended, not a bug, and
it is the first thing to revisit.


---

# CORRECTED 2026-09-15 after the first live run

The feature ran and did NOTHING, for a units bug of mine.

    Round 1 done: 173min to deadline, pool=316 needs 526min to finish,
    spare=-353min, another round would cost 58min

`_candidate_count` returned `len(get_curated_stories())` = 316 - the PRE-filter
pool - and the rate it was multiplied by, 1.55, was measured against
`used_story_ids` = 86, the stories that reach the SCRIPT. A ~3.7x unit
mismatch, so an extra round was arithmetically impossible from the first
evaluation. Both listeners' runs did one round. Nothing was lost; nothing was
gained.

**Recalibrating against the curated count is not the fix.** It correlates +0.533
with script time against `used_story_ids`' +0.840, and 2026-09-15 landed 3.7 sd
off that weaker line. The reserve now predicts the USED count from the
listener's own recent runs - stable at 39-95 - and applies the rate actually
measured against it.

Backtested over 52 real runs:

    1.3  x max(last 3 used) + 12 + 12 + 15   UNDER 2x, worst -12.3 min
    1.55 x max(last 3 used) + 12 + 12 + 15   UNDER 1x, worst  -0.1 min
    1.55 x max(last 3 used) + 12 + 12 + 25   UNDER 0x, worst  +9.9 min   <- shipped

## Fixed gaps replaced by waiting as late as possible

A fixed 35-minute gap needed ~58 minutes of slack before it could fire. Waiting
as long as the reserve allows and then doing ONE more round converts whatever
slack exists into freshness, and puts the last fetch as close to delivery as
safety permits.

## And a coupling that would have made things worse

Runs are SERIALISED, so spending one listener's slack delays the next. That is
not hypothetical: **3 of 18 runs to 2026-09-15 were already late, all afternoon,
EP413 by 164 minutes.** A freshness feature that pushes an already-late episode
later is a regression. The effective deadline is now the earlier of the
listener's own desired-by and the latest moment that still leaves the next
listener room. Verified live: run 337's deadline pulls in from 10:30Z to 08:21Z.

## What it will actually do

Simulated against real shapes with the shipped constants:

    User 1 09-15 morning (316 stories)   slack -23min   1 round - no change
    User 2 09-15 morning                 slack -49min   1 round - no change
    User 1 afternoon (yesterday's shape) slack -50min   1 round - no change
    a lighter morning (09-13 shape)     slack +96min   WAIT 82min, then a round
    a very light day   (09-12 shape)    slack +141min  WAIT 122min, then a round

**On a heavy day it correctly does nothing.** The binding constraint is not the
loop, it is that the schedule is saturated: the two desired-by times are 1h45m
apart while single runs take 2-4 hours. Until run duration falls or the times
move apart, extra rounds are only available on light days.

Adding supply and adding rounds compete for the same budget - last night's new
sources added ~91 stories and ~40 minutes of scoring, which is most of the slack
a round would have needed.

## Trending

`GET /api/system/pipeline-timing` returns per-run stage times, the INPUTS that
explain them (`stories_scored`, `new_per_round`, `used_stories`, `rounds`,
`waited_min`) and the reserve's accuracy (`reserve_predicted`, `reserve_actual`,
`reserve_error`), plus a summary counting under-predictions. A reserve nobody
scores drifts - the units bug survived a whole run precisely because nothing
compared the prediction to the outcome. An under-prediction now also logs loudly.
