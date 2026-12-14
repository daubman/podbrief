# Pre-registration: does reordering the scorer prompt change its other outputs?

Written 2026-09-15 12:00 EDT, before any output was read.

## Why

To make the dedicated topic call affordable it must share a cacheable prefix
with the scorer call, which means the scorer prompt has to be
`[stories][instructions]` rather than `[instructions][stories]`. The wording is
verified byte-identical (4,683 chars both sides); only the order moved.

**A reorder is not assumed inert.** This project has a measured case of an
additive change - one extra output FIELD, touching nothing else by construction
- moving `better_topic` on 18% of 76 stories. Word order is at least as likely
to matter, and the four other outputs of this prompt have never been checked
under it.

## Method

- The SAME real story batches through both prompt shapes, at **temperature 0**,
  on the production server (`gemma-4-26b-a4b`, the shipping weights).
- 6 batches x 20 stories = 120 stories, drawn from the last 3 days.
- Compare field by field. `better_topic` is EXCLUDED from the pass/fail
  criteria: it is the field being replaced, and the topic stage will own it.

## Pre-registered criteria - all four must hold

| field | unchanged means |
|---|---|
| `score` | mean absolute delta <= 0.05 AND no story moving more than 0.20 |
| `entities` | mean Jaccard >= 0.80 against the old set, per story |
| `clean_summary` | mean word-count ratio within 0.85-1.15, and >= 0.70 token overlap |
| `duplicate_of` | at most 5% of stories change their duplicate verdict |

If ANY of the four fails, the reorder is REVERTED and the topic stage ships in
its expensive un-cached form or not at all. The point of the gate is that the
caching is a means, not an end - it is not worth degrading scoring to get it.

**VOID** if the two arms disagree on more than 10% of story IDs returned, which
would mean one arm is dropping stories and the comparison is not like for like.

## Result

### VOID gate passed, and three of four criteria FAILED

20 stories, both arms returned all 20, so the comparison is like for like.

| field | reordered | noise floor | bar | |
|---|---|---|---|---|
| `score` mean abs delta | 0.095 | **0.015** | <= 0.05 | FAIL |
| `entities` Jaccard | 0.471 | **0.906** | >= 0.80 | FAIL |
| `clean_summary` overlap | 0.526 | **0.823** | >= 0.70 | FAIL |
| `duplicate_of` changed | 5.0% | **0.0%** | <= 5% | pass |

The noise floor is the SAME prompt run twice at temperature 0, and it clears
every bar comfortably. So the failures are the reorder, not sampling - the score
delta is 6x the noise and entity agreement drops from 0.91 to 0.47.

**Entity extraction is the striking one.** Fewer than half the entities survive
a change that moved no words at all. Whatever the model is doing, reading the
instructions before the data and after it are different tasks to it.

### REVERTED, per the gate

The scorer prompt is restored byte-for-byte to the original. Verified by
normalised diff against the pre-experiment commit.

### What this costs the topic stage

The cached shape is unavailable. The topic call therefore pays a full
re-prefill - ~96 s on a 20-story batch, **+49% on scoring** - for the measured
+12.7pp routing gain. It ships behind `SCORER_TOPIC_STAGE`, **default OFF**,
because that trade is the operator's to make.

### The general lesson

"Only the order moved, the wording is identical" is exactly the kind of change
that feels inert and is not. This is now the second measured instance in this
codebase, after one added output FIELD moved `better_topic` on 18% of stories.
**Assume nothing about a prompt is free, including whitespace and order, and
always take the noise floor first** - without it, 0.095 looks like a small
number rather than 6x the floor.
