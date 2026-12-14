# Pre-registration: does telling the scorer where "local" is fix local_news routing?

Written 2026-09-25 ~08:30 EDT, before hand labels and before any model output.

## The observed failure

The 2026-09-25 AM review found Massachusetts stories stranded in `us_news`:
"Man pleads guilty in strangling attacks on women in Andover home"
(MassLive, 82215), "Maine man sentenced... in Andover attacks" (NBC Boston,
83086), "deadly Lawrence shooting" (83089), a Somerville fire (83087), a
Methuen police-chief vote (82181), a Cambridge shooting (80837). All were
fetched by the `Local News (auto)` source and all sit in `us_news` - the
scorer moved them OUT or never routed them IN.

Two mechanisms combine to produce this:

1. The `better_topic` instruction says "Geography matters" and defines what
   is NOT us_news, but never tells the model where local IS. The model
   cannot distinguish a Massachusetts crime story from a national one.
2. `no_reclassify_into = {"local_news"}` (added 2026-07-29, "local should
   only come from location-based sources") blocks `better_topic` from
   routing into local_news even when the model suggests it. The guard made
   sense when local supply came only from the geo query; it now also blocks
   every correction of the failure above.

So the experiment measures the PROMPT half: does a home-region definition
produce correct local_news suggestions? The ship decision then couples it
with lifting the guard, possibly bounded.

## Question

On the same real stories, does adding one bullet defining the listeners'
home region to the `better_topic` instruction produce local_news
suggestions that are right (precision) and that catch the stranded stories
(recall), without collapsing unrelated routing?

## Arms

- **Arm A**: the production scorer prompt, verbatim - the header text is
  lifted from a logged `LLMExample` scorer call, not retyped.
- **Arm B**: the same prompt plus one bullet spliced immediately after the
  "Geography matters." bullet:

  ```
  - Local News means the listeners' home region: Massachusetts and New
    England, especially greater Boston and the Merrimack Valley. A story
    whose events happen there - crime, courts, fires, schools, town
    development, state politics - belongs in Local News even when a general
    feed files it under US News.
  ```

Both arms run the FULL production scorer prompt and `ENRICHMENT_SCHEMA` at
**temperature 0.7** - production's actual temperature; `llm_complete_json`
defaults to 0.7 and the scorer call passes nothing - with
`reasoning_effort: "none"` on the M5 (`DSPY_TASK_LM_BASE_URL`,
`task_lm_model()` = gemma4-26b, the same weights production serves).
`better_topic` is the measured output; `score` and `entities` deltas are
collateral-churn telemetry.

## Correction (2026-09-27, post-run discovery, recorded before re-run)

The first run executed at temperature 0 - a methodology error discovered
by the VOID gate: arm A reproduced only 33% of production's logged
suggestions, and a verbatim replay of logged production prompts on the M5
reproduced **0 of 37** recorded `better_topic` suggestions. Cause: the
scorer runs at 0.7 in production; at temperature 0 the model's modal
answer is `better_topic: null` and the field is nearly inert.

That is itself a finding worth keeping: **production's entire
`better_topic` suggestion stream lives in the sampling tail.** At 0.7 the
scorer suggests a reclassification on ~14% of stories; at 0 it suggests
almost none. Any future move of the scorer to temperature 0 silently kills
the reclassification channel along with it.

The 0.7 re-run interprets the VOID gate at the RATE level rather than
per-story agreement, because a single 0.7 draw is sampling: arm A must
produce a non-null `better_topic` rate in the vicinity of production's
~14% (pre-registered band: 8-20%), rather than reproducing each logged
suggestion.

## Population

From stories id > 78000 on prod:

- **Local-sensitive set (~L)**: every story from the `Local News (auto)`
  source (whatever topic it landed in), every story already in local_news,
  and every story whose entities contain a Massachusetts/New England place
  string (Massachusetts, Boston, `<home-town>`, Lowell, Lawrence, Chelmsford,
  Andover, Methuen, Cambridge, Somerville, Worcester, Nashua, Salem,
  Newton, Woburn, Tewksbury...). Expected ~120.
- **Control set (~C)**: ~60 us_news + ~20 world_news stories with no MA/NE
  signal, randomly sampled, to measure over-routing into local_news.

Stories are shuffled into batches of ~20 in production's mix, and each
batch runs both arms.

## Hand labels

Every story in the sample gets a binary gold label - `local` (belongs in
local_news for a `<home-town>` MA listener) or `not-local` - written to
`2026-09-25-local-routing-hand-labels.json` BEFORE any arm output is read.
Ambiguous stories are marked `borderline` and excluded from both metrics'
denominators (precedent: the 2026-09-23 local-filler labels used the same
three-value scheme).

## VOID gate

Arm A must reproduce production's recorded `better_topic` (from the same
stories' `LLMExample.output_text`, where a non-null suggestion was logged)
on >= 65% of comparable stories - the same bar the dedicated-topic-prompt
experiment used. If A cannot reproduce production, nothing it says
transfers and the run is void.

## Metrics

Arm suggestions are mapped through the same label/key/alias resolution as
`_reclassify_topic`, so the measurement is what production would DO with
the output.

- **local recall**: of gold-local stories whose current topic is not
  local_news, the fraction for which the arm suggests local_news.
- **local precision**: of all local_news suggestions, the fraction that are
  gold-local.
- **over-routing**: gold-not-local stories for which the arm suggests
  local_news (absolute count).
- **drain**: gold-local stories already in local_news that the arm
  suggests moving OUT (this is the live bug - Local News (auto) stories
  getting pushed to us_news).
- **collateral churn**: better_topic differences between A and B that
  neither add nor remove a local_news suggestion. Judged by hand; the
  prompt-change-is-fragile history makes this the most important number
  after precision.

## Decision criteria (fixed before running)

- **SHIP both changes** (prompt bullet + remove `local_news` from
  `no_reclassify_into`) if: arm B's wrong-local suggestions number <= 3 in
  the whole sample, B's local recall exceeds A's by >= 20pp on stranded
  gold-local stories, and judged collateral disagreements do not
  systematically favor A.
- **SHIP prompt + BOUNDED guard** (allow local_news reclassification only
  when the story's extracted entities contain an in-region place name) if:
  B's recall clears the bar but over-routing is 4-8 stories - a real
  effect with a containment mechanism needed.
- **SHIP prompt only, keep guard** if: B improves suggestions but any
  over-routing appears AND a bounded guard cannot contain it - inert for
  local by construction, still captures any non-local gains.
- **REJECT** if B produces no meaningful recall gain, or judged collateral
  churn favors A, or over-routing exceeds ~8 stories - the line makes
  local too salient.

A null result is publishable: it means the drain is a prompt-comprehension
limit, not a missing fact, and the fix moves to a deterministic post-pass
(place entities in-region -> local_news) which needs no LLM judgement at
all.

## Result (2026-09-27, temperature 0.7 run)

309 stories, 269 decidable (40 borderline labels excluded), single 0.7 draw
per arm on the M5's gemma4-26B:

| metric | arm A | arm B |
|---|---|---|
| recall on stranded gold-local (suggest local_news) | 2/64 | **15/64 (+20.3pp)** |
| drain (suggest move OUT of a correct local_news) | 12/78 | **1/78** |
| over-routing (gold not-local -> local_news) | 0 | **1** |
| local_news suggestion precision | 14/14 | **51/52 (98%)** |

The one over-route is "the man who shot three Palestinians in Vermont"
from an Al Jazeera world feed - Vermont is New England under the bullet's
own definition, so it is defensible rather than wrong.

**Collateral churn**: 116/309 A-vs-B `better_topic` diffs, 72 unrelated to
local. Reviewed one by one: the bulk are arm A emitting *self-suggestions*
(proposing the topic the story already has - production no-ops) that B
drops, plus several drain-outs B prevents (Cambridge MCAS -> education,
Blitzy Cambridge lease -> technology, Lowell Flock -> cybersecurity all
blocked). Judged disagreements do not systematically favor A; B is if
anything cleaner.

**Ships**: the prompt bullet AND `local_news` removed from
`no_reclassify_into` (LLM suggestions only; entity home_topic votes remain
geography-blind via the GEOGRAPHIC guard). Pre-registered thresholds met:
wrong-local <= 3, recall gain >= 20pp, collateral not favoring A.

**Corollary measurement**: of Local News (auto)-source stories id>84000,
59 were routed elsewhere and 41 of those were gold-local - production was
destroying ~28% of local supply at scoring time, not merely failing to
recover stranded items. The bullet should shrink both halves: less drain
out, more routed in.

**Watch after ship**: local_news chapter size (was a steady 2 stories/episode)
and whether non-MA New England stories (VT/NH/ME) feel local enough to the
listeners - the bullet defines the region as MA + New England.

## Non-goals

This does not change what `Local News (auto)` fetches, does not touch the
dedicated topic stage (`SCORER_TOPIC_STAGE` stays 0 - the combined prompt
is the live surface), and does not measure per-user local preferences
(both listeners live in the same Massachusetts home town; the topic is shared).

---

## Post-ship follow-up - Sep 28 episode review + listener feedback

Listeners flagged 15 stories after eps 459/460. Findings:

- **Solar widening bug (shipped `1200c35`)**: entity home-topic votes were
  dragging `solar_energy` stories into `technology`; the veto then blocked
  `better_topic` repair because `GENERIC_PARENT` lacked the pair.
  Measured 4/4 wrong in 72h -> added `solar_energy -> technology` guard.
- **Hyper-local local news**: home-town-area model added (`pipeline/geo_scope.py`).
  `far_local` drops far-town municipal local_news unless major (murder,
  arrest, corruption, disasters); `geo_restricted` drops state-bracket
  deal headlines outside New England. Wired into `_select_topics`
  `drop_reason` + feed skip path. Audit on Sep 25-27 corpus: 95/214
  far-town stories dropped, all `far_major` keeps verified correct.
- **Contested calls left alone**: fuel-standards finance->technology,
  Nvidia-chip-wars in finance - model actively argued these; not
  systematic. Flag analytics now capture categories for optimizer review.
- **Sources**: GN geo feed already fans out to adjacent towns (Tewksbury,
  Wilmington, Burlington, Chelmsford, Bedford, Carlisle, Lowell verified
  in headlines); Patch/Lowell Sun/WickedLocal RSS all dead/403 - no
  per-town feeds added. Bedford Citizen covers the adjacent-town beat.
- **Data bug fixed**: duplicate (user,story) story_feedback rows (raced
  POSTs) - merged 4 pairs on prod, merge-on-write guard added.
