# Can score rank predict which stories get narrated? (segment pre-writing)

Date: 2026-09-21 (evening, DB-only, no LLM calls)
Verdict: **REJECTED as a v2 lever for continuous enrichment.** Score rank is
a poor predictor of what gets narrated, especially in the morning, so
pre-writing segments during ticks would cost 1.5-4.6x the segments it saves.

## Question

Continuous shared enrichment (`pipeline/enrichment.py`) moves scoring out of
the listener run. The largest per-listener cost left is the script stage; on run
364 (User 1, 09-21 afternoon) it was 141 min, of which ~84 min was segment and
chapter writing - work that is shared and cached per story. Could ticks
pre-write segments for the stories likely to be narrated?

That only pays if "likely to be narrated" is predictable from what a tick knows:
the per-user personalized score, before freshness and relevance have run.

## Method

For each of 7 recent episodes: rank every non-duplicate scored story in the
day's pool within its topic by that user's `user_story_scores.relevance_score`
(what a tick could compute). Take the top K per topic. Count how many of the
stories that actually received a segment (`story_segments` joined to the
episode's `used_story_ids`) fall inside the top K, against how many segments
top K would have written.

## Result

| episode | slot | pool | narrated | K=8 covers | K=8 cost | K=20 covers | K=20 cost |
|---|---|---|---|---|---|---|---|
| 440 User 1 | afternoon | 544 | 112 | 77 (69%) | 172 | 98 (88%) | 333 |
| 436 User 1 | afternoon | 322 | 50 | 35 (70%) | 133 | 46 (92%) | 223 |
| 432 User 1 | afternoon | 378 | 59 | 27 (46%) | 139 | 52 (88%) | 256 |
| 437 User 2 | afternoon | 284 | 38 | 22 (58%) | 119 | 34 (89%) | 198 |
| 433 User 2 | afternoon | 388 | 59 | 33 (56%) | 139 | 49 (83%) | 229 |
| 438 User 1 | **morning** | 544 | 37 | 13 (35%) | 172 | 19 (51%) | 333 |
| 439 User 2 | **morning** | 576 | 46 | 16 (35%) | 162 | 29 (63%) | 316 |

Afternoon: K=8 recovers roughly two thirds of the narrated stories at ~1.5-3x
the segment count. Morning: K=8 recovers about a third at ~4x. K=20 gets to
~88% in the afternoon at 3-5x cost and only 51-63% in the morning at 7-9x.

## Why

The morning pool is dominated by stories that freshness will drop against the
previous day's coverage, and score rank knows nothing about that. The measured
freshness keep rate is 42-58%, and it is the first filter the pool meets. So the
thing that decides narration is a per-listener judgement that has not happened
yet when a tick runs - which is the same reason freshness could not move into
the shared stage in `docs/continuous-enrichment.md`.

## What this points at instead

The lever is freshness, not segments. Two of its three components are
properties of the story pair, not the listener - (a) is B a continuation of A,
(b) does B add a genuinely new development - and the prior gate already
persists (a) as `related_verified`. Persisting a per-(story, prior) verdict for
(b) during ticks would let the per-listener freshness call shrink to a set
membership test plus the coverage-block cases. That is a prompt and shape
change to the most fragile prompt in the project (see the 2026-09-09 and
2026-09-16 freshness experiments) and needs its own pre-registration; it is
not a tick-scheduling change.
