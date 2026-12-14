# 2026-11-12 - local_news blotter demotion

## The complaint

Both listeners, consistently: local news is almost always bad. Not because the
stories are misrouted - the `local_news` label is usually technically right -
but because the chapter is dominated by interchangeable police and accident
items. Their stated bar: "major news out of a nearby town might be
interesting, but crime-blotter from a nearby town never is, and that
dominates - and we get a lot of minor to midlevel news from NOT nearby towns
in Massachusetts but totally irrelevant."

## The measurement

All 72 stories narrated in `local_news` chapters across episodes 509-549
(11 days) were pulled and hand-labeled keep/drop against the stated bar
(`2026-11-12-local-blotter-hand-labels.json`):

| class | n | share |
|---|---|---|
| keep - civic/policy/major/feature/useful | 44 | 61% |
| drop - routine incident / blotter | 23 | 32% |
| drop - not actually local | 5 | 7% |

Listener flags corroborate: `not_local` and `irrelevant` flags cluster on
exactly these stories (a Brooklyn fire, a US-Senate story, a N. Attleborough
pedestrian death).

Three distinct failure classes, three different fixes:

1. **Foreign/US wire stories staying local** - a Kenya bus crash, a Brooklyn
   fire. `local_scope` could not see them: its place lists are US states and
   cities only, and NYC boroughs were missing. Fixed in `geo_scope.py` -
   `_NON_NE_FOREIGN` added (~200 countries/capitals), NYC boroughs added to
   `_NON_NE_CITIES`. Re-measured on the 72-story pool: both confirmed
   misroutes now drop as `not_local`, zero collateral.
2. **National stories with no place name** - "Midterm elections send
   historic firsts to the U.S. Senate" (WBUR), Paul Pelosi (WCVB). No town,
   no non-NE place: `local_scope` reads 'regional' by design. Fixed by
   `flag_wrong_topic` slice labels on their logged scorer examples - the
   scorer should have rerouted them out.
3. **Routine incident news dominating the chapter** - 38% of narrated local
   stories. The deterministic layer cannot see it: `_ROUTINE_CRIME` catches
   15% of the narrated pool (local feeds write crime as "accused of",
   "dies after", "indicted for"), and every broader pattern eats keeps -
   "dies" hits the WWII-hero obituary, "guilty" hits Farwell, "charged"
   hits the troopers-suspension story.

## Judge validation for class 3

Pre-registered: ship a hard drop only if a judge clears >= 85% agreement
with hand labels AND >= 85% keep-recall. Hand labels were written to disk
before any model output. Exact candidate prompt, temperature 0, 72 stories
in 4 batches of ~20, on the M5 (:9931).

| model | agreement | keep-recall | false drops | missed drops |
|---|---|---|---|---|
| gemma-4-26b (production weights) | 83.3% | 91.1% | 4 | 8 |
| qwen3.8-27b (independent referee) | 77.8% | 84.4% | 7 | 9 |

Neither clears the bar for a hard drop. The errors are concentrated exactly
where expected: the exceptional-scale boundary. Gemma's four false-drops
were a SWAT raid that freed hostages, the Tewksbury Motel-6 kidnapping, the
Copley Station stabbing, and the Wellesley murder plea - all arguable calls
against the stated bar. Qwen additionally dropped clearly-wanted stories (a
major Boylston structure fire, the firefighter-death update), which is why
its keep-recall sits at the floor.

## Decision: demote, not drop, and not "turn local off"

A hard drop loses the borderline stories outright. A score demotion
(-0.25, same magnitude as `GEO_PENALTY`) orders civic content above blotter
inside the chapter while letting blotter fill on slow days - matching the
geo_filter precedent ("a demotion survives that; a filter would not").

"Turn local off" was priced and rejected: 61% of the chapter is content the
national feeds cannot supply (ballot questions, MBTA, planning boards,
strikes, weather), including genuinely-near items (Bedford planning board,
a home-town teen elected to the legislature). The bad half is fixable.

## What shipped

- `pipeline/local_blotter.py` - batch judge + `BlotterVerdict` story-keyed
  cache + `apply_penalty` (-0.25), mirroring `geo_filter` end to end
  (fail-open, 60% miscalibration guard, 4-day verdict TTL).
- `scriptwriter.py` - blotter pass runs after the geo pass, before the
  per-topic sort that orders chapter contents.
- `feed.py` - same penalty applied to `feed_score` so the Listen queue
  orders the same way the episode does.
- `geo_scope.py` - `_NON_NE_FOREIGN`, NYC boroughs (measured above).
- `models/db.py` - `BlotterVerdict` table, `stories.blotter_demoted` mark
  (the firing rate becomes a query, as with `geo_demoted`).
- 5 `flag_wrong_topic` slice labels (139440, 139522, 123280, 137712 x2).
- `tests/test_local_blotter.py` (8 tests); a pre-existing verdict-cache
  isolation leak in `test_geo_filter.py` was found and fixed along the way
  (a verdict row from an earlier test suppresses the LLM call the
  temperature-zero test asserts on).

## Watch items

- `blotter_demoted` rate in `stories` - expect ~35-45% of local_news.
- False drops are now only demotions; a story like the SWAT rescue still
  surfaces when the chapter is thin. If listeners still hear too much
  blotter, the next lever is raising `BLOTTER_PENALTY` or gating blotter
  out entirely when >= 2 civic stories exist.
- The two models disagreed on borderline scale. If a stronger judge lands
  on the M5, re-running this validation is the cheapest judge-comparison
  task on file - 72 labels, 4 calls, ~10 minutes.
