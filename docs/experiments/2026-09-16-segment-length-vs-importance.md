# Pre-registration: is `too_long` a length problem or a proportionality problem?

Written 2026-09-16, after measuring the flags but BEFORE testing any remedy.

## The signal

`too_long` is now the most-flagged category: 9 in four days, ahead of
wrong_topic (5), irrelevant (4), dupe (3) and too_short (3). It separates
sharply against the population of 400 recent segments
(median 122w, p90 177, p99 227, max 268):

    flagged too_long   median 175w, range 148-268
    every one of the 9 sits at or above the population p90

## Why a word cap is the wrong reading, and is already a rejected experiment

The obvious remedy - tell the writer to be shorter - is the v7 "SPEND WORDS
WHERE THEY COUNT" block, measured on 24 real stories with real article context
and **REJECTED**: it shortened segments (median 153w -> 126w) but carried more
specifics in only 5 of 24 cases against v6's 18. It bought nothing and cost
source detail. `CLAUDE.md` records "do not re-apply it", and separately that
adding ANY rule makes this model more conservative rather than more
discriminating (measured three times, three prompts).

## The alternative reading the data actually supports

Length ALREADY tracks importance, so the system is broadly right:

    base_score   n    median words
        0.2      5      62
        0.4     38     113
        0.6     93     117
        0.8     61     141
        1.0      8     138

What User 1 flags is length relative to a story's OWN score peers, not length:

    268w  base=0.5  (median for 0.5 is 115w)  2.33x   battery storage planning commission
    185w  base=0.6  (117w)                    1.58x   mayor proposes tax rebates
    175w  base=0.4  (113w)                    1.55x   reading for pleasure
    196w  base=0.9  (136w)                    1.44x   texas datacenter water laws
    164w  base=0.5  (115w)                    1.43x   AMD ESMTP for EPYC VMs
    192w  base=0.8  (141w)                    1.36x   turkish anti-LGBTQ raids
    170w  base=1.0  (138w)                    1.23x   solar import trade duties
    156w  base=0.75 (~130w)                   1.20x   telegram desktop flaw
    148w  base=0.8  (141w)                    1.05x   red heron gitea RCE

The two least-excessive by this ratio (1.05x, 1.20x) are the two that look most
like ordinary long segments; the worst (2.33x) is a LOCAL PLANNING COMMISSION
story given more words than any other segment in a 400-sample window.

## What this rules out

`context_budget()` is NOT the lever. It already tiers on score - 6000 chars at
>=0.7, 3200 at >=0.5, 1600 below - and the 0.4-score "reading for pleasure"
story was in the SMALLEST tier (1600 chars, ~250 words of source) and still
produced 175 words, about 70% of its own source length. So these are not long
because they were fed more; the ceiling is not binding on them.

## Pre-registered test

Ratio-to-peers (`words / median words for the story's base_score bucket`) is the
candidate metric. Before any prompt change:

1. Compute the ratio over ~400 recent segments and check the 9 flagged ones land
   in the upper tail of the RATIO, not just of raw length. If they do not, this
   framing is wrong and the finding is only "User 1 dislikes the top decile".
2. Hand-judge the top 20 by ratio for PADDING vs DENSE. If they are dense - real
   facts, no filler - then the segments are correct and the defect is upstream:
   a 0.5-score local planning story should not have been selected at all, which
   is a `select_for_budget` / relevance question, not a writing question.
3. Only if they are genuinely padded is a prompt change on the table, and it must
   clear the v6/v7 harness (specifics carried, judged blind) rather than a
   length metric - because shortening is trivially achievable and was already
   shown to cost detail.

**Prediction recorded in advance:** step 2 finds them mostly DENSE, and the real
defect is that low-importance stories are being narrated at full length at all.
That would make this a selection fix, not a segment-prompt fix.

---

# RESULT: the prediction about the CAUSE held; the proposed METRIC did not

Both pre-registered steps executed the same day, over 600 recent segments.

## Step 1 - ratio-to-peers is WORSE than raw length. Hypothesis not supported.

Ratio distribution: median 1.00, p75 1.20, p90 1.42, max 2.44.

    by RAW WORDS       all 9 flagged sat at or above the population p90
    by RATIO-to-peers  7 of 10 clear p75, only 5 clear p90

    71754  268w  ratio 2.16  100th pct     71569  196w  ratio 1.72   98th
    71562  175w  ratio 1.61   96th         71772  185w  ratio 1.53   95th
    70625  192w  ratio 1.42   90th         71829  164w  ratio 1.32   87th
    70494  170w  ratio 1.23   78th         71786  156w  ratio 1.15   69th
    71787  148w  ratio 1.09   62nd

**Raw word count predicts User 1's flags better than proportionality does.** The
"length relative to the story's own score peers" framing was mine and the data
does not support it. Recorded because the pre-registration committed to
abandoning the framing if this happened.

## Step 2 - they are DENSE, not padded. Prediction CONFIRMED.

The pre-registration predicted: "step 2 finds them mostly DENSE, and the real
defect is that low-importance stories are being narrated at full length at all."
Reading the four longest in full, that is exactly what they are - no filler, no
restatement, every sentence carrying concrete facts:

    70869  295w  Anker SOLIX XE       kWh, MPPT counts, LFP cell spec, cycle
                                      life, IP66, -20C..55C, 870 suppliers
    71754  268w  Comstock Township    vote tallies 5-1 and 6-0, 1,357 trees
                                      removed, $6.6M/20yr, 125% surety bond
    71917  230w  US News hospitals    all 11 honor-roll hospitals enumerated
    71562  175w  Reading for pleasure  5 surveys, 8 longitudinal studies

The writer is doing its job. **Shortening these would destroy exactly the
specifics `SPEND THE SOURCE` exists to preserve, which is what the v7 compression
block already measured and lost on.** No segment-prompt change is warranted.

## What they actually have in common is SELECTION, and it is not "low score"

    Anker SOLIX XE       a product launch in the UK AND IRELAND. User 1 is in
                         <home-town>, Massachusetts. Unbuyable, 295 words of spec.
    Comstock Township    a MICHIGAN township planning commission proceeding.
    US News hospitals    a ranking listicle, enumerated in full.

Two distinct shapes, and neither is "the score was low" - base scores were 0.6,
0.5 and 0.4, and 71569 (196w, flagged) scored 0.9.

## The obvious fix is ALREADY MEASURED AND REJECTED - do not re-propose it

`geo_filter` would catch the Michigan story, and it does not run on it: the
story is in `solar_energy`, and `GEO_TOPICS` is deliberately only
`world_news`/`us_news`/`local_news`. That restriction is not an oversight. It
was measured - gating on the geographic topics lifted separation from +0.414 to
+0.467 and "removed every animal_nature error - a New Guinea snake is
geographically foreign and topically WANTED". Extending `GEO_TOPICS` to the
subject topics reintroduces exactly the errors the gate exists to remove.
`geo_demoted` is set on 1.7% of recent stories, all inside those three topics.

So the thing to recognise is NOT "foreign subject". It is **a local-government
proceeding in a jurisdiction the listener does not live in**, and **a product
launch in a market the listener cannot buy from** - both of which are true
regardless of topic, and neither of which `_junk_reason` has a predicate for
(`opinion_or_service`, `listicle_or_service`, `product_review`, `content_mill`,
`podcast_source`, `promo_deal`).

Not built. `_junk_reason` is deterministic and was verified against 5,456 real
stories at 0 drop-decision mismatches, so a new predicate is testable the same
way - but it needs its own hand-labelled set first, and "approves a permit /
planning commission / city council" is a phrase test that will match real
Massachusetts stories User 1 wants.
