# Reserve refit: pool term carries the jump days (2026-09-22)

## Question

The rounds reserve - `SCRIPT_MIN_PER_USED_STORY * max(last 3 same-slot used)
+ TTS 12 + UPLOAD 12 + SAFETY 25` - over-predicts. Can it be tightened without
re-introducing an under-prediction, which is a missed episode?

## Method

Backtest over 69 runs since 2026-09-05, with the decisive table computed on
the 27 runs since 09-16 where `pipeline_timing.stories_scored` exists (the
pool size at reserve time is only known there). Candidates were
`rate * max(hist_max_used, ratio * pool) + 49`; reported as
under-predictions / worst-case headroom / mean over-prediction.

## Results

| rate | pool ratio | under | worst | mean over |
|---|---|---|---|---|
| 1.107 | 0 | 1 | -6.8 | 70.4 |
| 1.107 | 0.15 | 0 | +26.2 | 77.1 |
| 1.2 | 0 | 0 | +2.0 | 79.3 |
| 1.2 | 0.15 | 0 | +37.1 | 86.6 |
| 1.3 | 0.15 | 0 | +48.8 | 96.7 |
| 1.55 | 0 | 0 | +35.2 | 112.9 |

Script/used over all 69 runs: mean 1.079, sd 0.191, max 1.624. used/pool sits
at 0.11-0.17 in the afternoon and 0.17-0.38 in the morning.

Every under-prediction any tighter rate produced was a POOL-JUMP day:
ep389 (used 127 after history 49/39/50), ep416 (147 after 53/49/95),
ep440 (127 after 99/64/52). History cannot see a jump coming; the pool already
shows it at reserve time.

## Decision

**Shipped: rate 1.20, pool ratio 0.15.** Zero under-predictions, more
worst-case headroom than the bare measured rate (+37 vs +26) for 10 min of
mean over-prediction, and 26 min/day tighter than the old constant. The rate
drops from mean + 2sd to ~mean + 0.6sd because the pool term, not the rate, is
what covers the jump days.

## Second negative result: keep the wait phase

"Shrink the START estimate by excluding waited_min" was backtested as
`max(last3 need) * 1.15` against `need = 12 + script + tts + upload` and
under-predicts 10 of 61 runs (worst -50.9 min). The wait phase stays - it is
the lateness protection, not slack to reclaim.
