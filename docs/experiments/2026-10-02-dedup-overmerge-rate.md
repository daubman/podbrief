# 2026-10-02 - Same-day dedup over-merge rate (hand-labeled)

## Question

What fraction of `stories.duplicate_of` marks are false merges (different
events), and does the report-only dedup guard find them?

## Method

All 405 `duplicate_of` marks on episode_date 2026-10-02. Title-token Jaccard
overlap < 0.10 yielded 125 candidates; each was hand-read (title + summary +
topics, and entity glue) and labeled same-event vs different-event. Pairs
above the overlap threshold were spot-checked - same-event merges dominate
there (wire re-reports, identical titles).

## Result

- **78 of 405 marks (19%) were confirmed false merges** - cleared, both
  members `force_separate=1`, dedup_pairs rows deleted.
- The report-only guard (no shared title words AND no shared distinctive
  entity) surfaced only 7 suspects via the M5 screen - and 2 of those 7 were
  correct merges (Cornell-case cluster; UK/EU strategic-reserve talks are
  downstream coverage of the diesel-ban threat). Guard precision ~71% on that
  sample, recall ~9% of the true false set.

## Failure shapes observed

1. **Entity glue**: a shared proper noun merges unrelated events - every
   Healey story grouped (clergy abuse + gas tax + MIT event), every
   California bill grouped (child marriage + robotaxi fines + balcony solar),
   Cornell rape-case coverage absorbing an unrelated music-festival lawsuit.
   Christa Pike stories were absorbed by a *different* botched execution
   (Idaho) - same topic, wrong person.
2. **Theme merges**: Trump-approval-poll stories, "Google launches model"
   absorbing unrelated AI news, India protest clusters covering different
   movements.
3. **Shared vocabulary**: "health checks" (Docker vs Synology), "weekend
   projects" (Excel vs ESP32), two different advice-column letters.

## Direction-of-merge bug (separate, fixed same day)

Canonical was picked by `base_score` alone, so a narrated story could be
marked dup of a newer, unheard twin - suppressing the heard row and
re-serving the same event in the feed. `_prefer_heard_canonical` now flips
same-day pairs where the marked side was consumed (chapter story_ids /
`listened` events) and the canonical was not. `used_story_ids` deliberately
excluded - it charges suppressed dups, and flipping one of those would
suppress its correct canonical.

`llm_dedup_stories` now honors `force_separate` in pair replay, cluster
application, and pair persistence - previously a manual un-merge could be
re-merged by the next tick.

## Implications

- ~19% over-merge at current sensitivity is too high to leave report-only.
  Candidate enforcement: auto-un-merge pairs failing (no shared distinctive
  entity AND title Jaccard < 0.05), which on today's labels would have caught
  the entity-glue class - but that needs its own precision check against
  these hand labels before shipping; several false merges DO share a
  distinctive entity (Healey, Cornell), so entity-sharing alone is not proof
  of same-event.
- Same-day dedup runs inside `score_stories` before `_prefer_heard_canonical`
  sees them; cross-day grouping uses `related_to` not `duplicate_of` and was
  not in scope.

## Gate evaluation (same day, against the 405 hand labels)

First pass of the offline eval mis-read `Story.entities` - the column is a
JSON-encoded string containing a JSON array, so a single `json.loads` yields
a string and iterating it produces characters. All entity features were
recomputed after double decoding; the character-level doc-frequency table
in an earlier draft was discarded.

Rule attribution over the 405 pairs (a pair may hit several rules):

| rule | fires on false | fires on true |
|---|---:|---:|
| title ratio >= 0.80 | 0 | 29 |
| ratio >= 0.65 + 2 meaningful words | 1 | 54 |
| shared bigram + overlap | 2 | 61 |
| single distinctive noun + overlap | 11 | 181 |
| stored-entity path in `_titles_match` | 11 | 232 |
| same-topic word rules | 2 | 127 |
| cross-topic strict words | 1 | 34 |
| **cross-topic entity pass (scorer)** | **55** | **49** |

Pre-registered bar: block >=50% of false merges at <=5% loss of true merges.

| gate variant | false blocked | true lost |
|---|---:|---:|
| title floors / entity-doc-frequency caps (all tested) | up to 76/80 | >=15% - fail |
| xt entity pass + >=2 meaningful title words | 63/80 | 60/325 (18%) - fail |
| xt entity pass + entity-in-both-titles | 55/80 | 59/325 - fail |
| **xt entity pass + summary-Jaccard >= 0.08** | **53/80 (66%, CI [55,76])** | **12/325 (3.7%, CI [2.1,6.3])** |
| same, fail-open when a summary is missing | 46/80 (57.5%) | 12/325 (3.7%) |

The summary-Jaccard floor is the only variant that clears on point estimate;
its loss CI top (6.3%) sits over the 5% bar, so it shipped REPORT-ONLY -
`[DedupGate] would-block` log lines in scorer.py's xt pass, no behavior
change. Missing-summary pairs (21/405, split 11 false / 10 true) are logged
as would-block under the closed reading.

LLM confirm gate (`NEWDEV_PROMPT` 3-model vote over all 405 pairs): in
flight on M5 at writing time; results appended when the run finishes.

## LLM confirm gate - evaluated, FAILS the bar

All 405 pairs judged by NEWDEV_PROMPT under the production 3-model vote
(gemma4-26b, qwen3.8-27b, gpt-oss-120b; _votes_many, model-major, temp 0).
~50 min total on M5, chunked at 40 pairs with incremental writes - one
launch was killed mid-run by a container restart (docker exec -d dies with
it; resume-from-votes-file added).

Per-model 'new' call rates: gemma 94/405, qwen 24/405 (yes-biased),
gpt-oss 120/405 plus 116 unparseable (29% - reasoning leaks past the
thinking-disabled flag at max_tokens 200).

Gate policies (block the merge when...):

| policy | false blocked | true lost |
|---|---:|---:|
| judge not unanimous 'same' | 79/80 (99%) | 169/325 (52%) - fail |
| no majority 'same' | 16/80 | 79/325 - fail |
| any model says 'new' | 69/80 (86%) | 116/325 (36%) - fail |
| gemma says 'new' | 12/80 | 82/325 - fail |
| gemma+oss both 'new' | 10/80 | 23/325 (7.1%) - fail |
| jac<0.08 AND >=2 new | 11/80 | 21/325 - fail |

The judges systematically over-split: 'new' calls are dominated by correct
merges (gemma precision on 'new' = 13%). NEWDEV_PROMPT was tuned for
suspect-flagging in the report-only audit, where a wrong flag costs a log
line; as a merge gate it destroys correct wire-reword merges. No vote
policy clears the bar; no combination with the summary floor helps either.

### Fourth judge family (2026-10-04): nemotron-3.5-lightning-30b

Added NVIDIA Nemotron-3.5-Lightning-30B-A3B (`:9931` GGUF, a high-acceptance
model identified in the companion infrastructure notes) as a fourth judge over
the same 405 pairs.
Ran on the server HOST (not the container) so deploys could not kill it;
405 judgments in ~15 min - the 90% MTP acceptance is visible in wall time.

Result: extreme same-bias - 400 same / 5 new, and all 5 'new' calls landed
on correct merges (0/80 recall on the false set, 1.5% false-positive rate).
Per-model 'new' precision: gemma 13%, qwen 25%, gpt-oss 56% (best), nemo 0%.
Adding nemotron to any vote policy changed nothing - its votes are always
'same'. gpt-oss alone catches 67/80 false merges (84%) but loses 53/325
true (16%) - still over the bar even before counting its 29% unparseable.

Conclusion (four families tried): NEWDEV_PROMPT cannot produce a merge gate
with these models. The over-split/yes-bias split across families suggests
the task framing is the constraint - 'same event' for wire rewordings is a
learned editorial judgment, not a readable verdict.

Verdict: do NOT ship an LLM confirm gate on this prompt/vote. The
report-only summary-Jaccard gate (53/80 blocked, 12/325 lost) is the only
candidate that clears on point estimate; production [DedupGate]
would-block logs accumulate labels until the loss CI resolves.
