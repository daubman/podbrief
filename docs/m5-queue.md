# M5 work queue

The M5 is free and idle time is waste. This is the standing list, worked top
down. Every item names what it would decide, so a run that cannot change a
decision does not get queued.

Rules that apply to everything here, learned the hard way this week:

- **Pre-register** the arm, population, metric and ship threshold before running.
- **Report power first** (`lib_exp.report_power`) from a measured sd, not a guess.
- **k draws per cell** when the generator is stochastic; one draw is a sample of
  size 1 and it produced three false positives.
- **Decide on the CI**, not on a sign test or a bare p.
- **Never switch to the arm that looked good.** Secondaries are reportable and
  non-decisive.
- **Prefer removing a rule to adding one** - adding has now backfired 3/3.

---

## IN PROGRESS

- [x] **-1. Should the SELECTION stages run at temperature 0? ANSWERED: NO for relevance. PRE-REGISTERED
  2026-09-10, before running.** `llm_complete_json` now takes a temperature and
  the prior gate and geo filter pass 0; relevance, freshness and dedup still
  sample at 0.7. Known: replaying the SAME relevance prompt twice at 0.7 flipped
  18% of 373 stories (22.0% vs 36.7% excluded) and at 0 flipped none, both runs
  26.5%. The open question is not noise, it is LEVEL - temperature 0 is a single
  point and could sit systematically outside the 0.7 distribution, and a more
  exclusive relevance stage means shorter episodes, which is already the
  standing complaint.
  ARMS: `batch_ab.py --self-check` over the same real batches, 6 draws at 0.7
  and 2 draws at 0. METRIC: mean exclusion rate and its spread; flip rate
  between draws. DECISION: switch a stage to temperature 0 only if the temp-0
  rate falls INSIDE the 0.7 draws' range and temp-0 is confirmed deterministic.
  If temp-0 is more exclusive than the 0.7 mean by more than 3pp, do NOT switch
  - determinism is not worth a systematically shorter episode. Report per stage;
  a win on relevance does not authorise freshness.
  RESULT: six 0.7 draws gave 17.3/15.1/17.2/13.0/15.2/17.9 (mean 15.95%, range
  13.0-17.9) and temperature 0 gave 18.6 twice, perfectly deterministic (0 of
  1081 flipped, against 7.5-9.0% churn between 0.7 draws). 18.6% is OUTSIDE the
  0.7 range and above every individual draw, so the pre-registered criterion
  fails and relevance STAYS at 0.7. Temperature is part of the prompt: the
  temperature a prompt is validated at must be the one it runs at. Not retested
  for freshness or dedup - the rule says a win on one does not authorise
  another, and this was not a win.


- [x] **0. Cross-day prior quality - SHIPPED, and the deterministic gate was
  rejected.** `scripts/prior_quality.py`. 179 real linked pairs across all 8
  `(shared_entities, title_overlap)` buckets, judged at temp 0, reweighted to the
  production mix of 6961 links: **58.8% of priors are a SEPARATE story**, so the
  freshness prompt was being asked about the wrong event on the majority of
  linked stories. The judge was validated against 30 pairs hand-labelled and
  written to disk BEFORE any judge output was read - 92.9%. Six deterministic
  gates over the link features were pre-registered against "remove >=50% of
  SEPARATE, lose <15% of CONTINUES"; only `shared+title>=3` met it on the point
  estimate and its bootstrap CI spanned BOTH limits, so the pre-registered answer
  is no gate. The point estimate alone would have shipped it. The batch form
  actually deployed was then validated against the per-pair form on the same 179
  pairs (91.1% agreement, 89.3% vs the blind labels). Shipped as
  `pipeline/prior_gate.py`, fail-open, cached on `Story.related_verified`.
  DECIDED: the input was corrupt, not the prompt - again.


- [x] **1. Geographic relevance rule - VIABLE, with a gate.** Measured on the M5
  at temperature 0: the flagged-irrelevant set is called foreign-domestic 53.9%
  of the time against 12.5% for stories the listeners rated +1 (separation
  +0.414). Restricting it to the GEOGRAPHIC topics (world_news, us_news,
  local_news) improves separation to +0.467 and removes every animal_nature
  error - a foreign wildlife story is geographically foreign but topically
  wanted, which is the same collateral damage the prompt edits caused.
  CONCLUSION: usable as a bounded SCORE PENALTY inside geographic topics, never
  as a hard filter - it still misreads 3 of 13 wanted geographic stories,
  including a Ukraine-war strike that is plainly cross-border.

- [x] **1b. NOT possible without a second call - measured.** At temperature 0
  over 76 real stories from 6 logged scorer batches, adding ONE output field to
  the existing schema left scores unchanged on only 73.7% and changed
  `better_topic` on 14 of 76 (18%). A purely additive field perturbed routing it
  has no business touching - the fourth instance of the same effect. The flag
  must therefore be its own batch call over geographic-topic stories only.
  Original plan: The scorer already
  makes a batch call per story; the flag belongs in its output schema rather
  than a separate pass. Measure whether adding the field disturbs the SCORES it
  already produces - adding to a prompt has backfired 3/3, so that is not
  assumed. DECIDES: whether the penalty can ship at zero extra inference cost.

## DONE (recent)

- [x] **8. Freshness adjacency candidate - DO NOT SHIP, and I failed to
  pre-register it.** I queued this in a chain without writing the criterion
  first, which is the exact discipline I said I would follow, so the judgement
  below is post-hoc and worth less than it should be.

  2263 stories at temperature 0, churn 249 against a 1.0% floor - a real
  difference. Baseline marks 56.6% fresh, candidate 58.8%. It correctly DROPS
  duplicate clusters (three microneedling stories, two King Harald funeral
  pieces). But of the 150 it RESCUES, several are near-duplicate PAIRS it
  rescues together - two Denisovan papers, two "oldest drug use" write-ups -
  plus four coffee-trade items and a hotel review. Freshness is partly a
  backstop against near-duplicates, and this weakens that without a
  corresponding win. It also rescues a victims' human-interest follow-up I had
  already hand-labelled as correctly stale.

- [x] **Temperature-0 floor CORRECTED.** Earlier reported as 0.1% from a
  373-story run. At 2263 stories it is 1.0% (23 flips), concentrated in the
  largest batches - consistent with batch-size-dependent float reduction
  changing an argmax on near-ties. Still a usable rig; a candidate simply has
  to clear 1%, not 0%.

## QUEUED

- [ ] **7. Topic screen is CLEAN - stop spending M5 time here.** 600 stories
  over the last 3 days: 96.5% agree, 21 suspects. Third independent measurement
  agreeing that topic routing is not a problem (1.3%, then NYT sections at
  70.7% which was taxonomy difference, now 3.5%). No further topic work.

- [x] **2. ai_technology freshness drain - ANSWERED: mostly a WRONG PRIOR.** 12 of 15 candidates killed by
  freshness on 2026-09-09, including two copies of the same OpenAI story and a
  product launch ("Introducing ChatGPT Images 2.5"). Screen those calls against
  the CORRECTED prior. DECIDES: whether the drain is duplicate-driven (dedup's
  job) or a freshness error.
  RESULT (`scripts/freshness_prior_audit.py`, 963 stories since 09-04): of the
  91 ai_technology stories freshness excluded while carrying a prior, **60
  (65.9%) were judged against a SEPARATE story**. Across all topics 678 of 963
  (70.4%) were - against a 58.8% base rate over all links, so the EXCLUDED
  population is enriched for wrong priors, which is the direction the causal
  story predicts. Highest rates: solar_energy 83.8%, animal_nature 80.6%,
  longevity_health 79.2%, travel_points 76.1%. So the drain is not dedup's job;
  it is the input defect the prior gate now fixes.
  CAVEAT, stated because it is easy to overclaim: this BOUNDS the affected
  population. A separate prior means the prompt was asked about the wrong event;
  it does NOT prove the story would have survived, since freshness may have
  called it stale anyway. Counting recovered stories needs a re-run of the
  freshness stage in its real batch shape, which is the follow-up.
- [ ] **3. Freshness batch A/B, now that batches accumulate.** Only 8 qualified
  when the rig was built; every run adds more. Re-run the self-check for the
  floor, then the candidate. DECIDES: whether the freshness prompt can be
  improved at all, which is currently unknown rather than answered.
- [x] **4. Entity extraction - the premise was wrong.** The cap-removal
  candidate was null, and I suspected the metric was measuring NYT's formatting.
  Measured: normalising the ground-truth facets moves recall 71.5% -> 69.3%,
  slightly WORSE, because the matcher's containment check already absorbed
  "Google Inc" and "Washington (DC)". So ~71% recall is real. What the
  investigation DID find is that the enrichment was writing malformed names
  ("Josh (1979- Turek"); fixed and backfilled. Original:  The cap-removal candidate
  was null (mean -0.012, CI [-0.040,+0.016]) and we already extract more than
  the newsroom (4.9 vs 3.8) at 51% recall. Next candidate targets the actual
  miss classes - institutions and second-mention people. DECIDES: whether
  recall is improvable by prompt at all.
- [x] **5. better_topic against NYT section - DONE, and inconclusive BY DESIGN.**
  181 stories scored against the newsroom's own section: 70.7% agree. But the
  disagreements are mostly taxonomy DIFFERENCE, not error - NYT's sections are
  publication desks, ours are listener interests, so an FDA drug approval is
  "science" to them and longevity_health to us, and Cape Cod shark tourism is
  "realestate" to them and animal_nature to us. Ours is the better call in most
  of the sample. The measurement therefore cannot separate error from
  difference, and 70.7% is a FLOOR on agreement rather than a 29% error rate.
  Genuine errors do exist and are rare - "Tips for Traveling While Pregnant"
  filed under world_news is unambiguous. CONCLUSION: no change; this is not a
  usable ground truth for topic routing, unlike the entity facets.
  Original:  NYT tells us its own section
  for ~66 stories/day. Measure the scorer's topic assignment against it.
  DECIDES: whether topic routing has a real error rate (the M5 screen said 1.3%,
  but that was self-judged).
- [x] **6. Re-screened with the FIXED prior - and hand-validated the screen.**
  4515 rows, 36.4% agreement, 2871 suspects. A 63.6% suspect rate is not
  believable on its own, so 14 were sampled at random and judged by hand:
  10 of 14 are genuine production errors, so the screen runs at roughly 71%
  precision and the queue is worth working. The error pattern is consistent and
  is the DOCUMENTED one - production calls a story stale against a different
  event in the SAME SUBJECT AREA: Gemini 3.8 Flash against Gemini 3.5
  Transcribe, ChatGPT Health/Epic against the ChatGPT Work Admin plugin, Belkin
  trackers against Android motion-sickness dots. Fixing the prior did NOT fix
  this; topical adjacency is a separate failure from a wrong prior.
  Original:  The 3180-row screen ran
  against the OLD first-match prior for its early rows. DECIDES: how much of the
  remaining flagged set survives a correct input.

## DONE

- [x] Segment prompt (3 candidates + 2 ablations). All null at full power.
  Killed: `v7-spend`, mechanism-only, examples-only.
- [x] Judge stability - 96.7% identical, so the metric is sound and the
  variance is generation. This is why `--draws` exists.
- [x] Relevance noise floor - 16.4% at temp 0.7, 0.1% at temp 0, on 1026
  stories. Every selection A/B now runs at temp 0.
- [x] Relevance foreign-disaster, both directions. Both disqualified.
- [x] Entity extraction baseline + self-check. Baseline 0.507 recall, floor
  +/-0.015.
- [x] Dedup - measured healthy, 0 near-duplicates ever shipped together. No
  further work justified.
- [x] Topic screen, 700 stories - 1.3% flagged, ~6 real. Not systemic.

## ANSWERED

- [x] **Freshness recovery: fixing a wrong prior does NOT recover the story.**
  36 of 260 treatment stories moved STALE -> FRESH (13.8%) against a control of
  53 of 453 (11.7%) - difference +2.1pp, 95% CI [-3.0, +7.3], 0.82 SE. The
  control exists because arm B changes the batch text and perturbs every story in
  it. Six runs, five VOIDs, each finding a real defect; the last exposed that the
  prior gate's verdicts were never persisted at all (wrong Session). The 70% gate
  was above the measured ceiling of 69.4% and is now ceiling-derived.
  CONSEQUENCE: keep the gate for input correctness and the UI claim, do NOT
  credit it with recovered stories, and look elsewhere for the 42-58% freshness
  cut.

## OPEN ANOMALY

- **Docker Blog ingests almost nothing and I could not explain it.** The feed is
  healthy (HTTP 200, 10 entries, 10,408-char full-text bodies) and `fetch_rss`
  returns its 2026-09-08 post today with `stats {'entries': 10,
  'not_modified': False}`, yet the Story table holds ONE Docker Blog story ever,
  from 08-21, and nothing from 08-24 onward exists by URL or by title. The
  insert path rejects only on URL dedup within the recent window, and these URLs
  have never been stored. The 72h age filter explains today's other 9 drops but
  not the historical gap, since each post was inside the window on the days it
  was fetched. Unresolved; logged rather than guessed at. Low urgency - it is one
  low-frequency marketing blog - but the same mechanism could be silently
  costing other low-frequency quality sources.

## REJECTED, with the reason

- **A sports filter.** Two recent -1s across User 1 and User 2 were sports
  stories routed into non-sports topics ("NFL teams still undervalued" in
  finance, a Premier League fertility-benefits story in fertility). Sized before
  building:
  **3 of 1165 narrated stories since 2026-09-04 (0.26%)** match any sports
  marker, and one of the three - "Taxpayers don't want to pay for new NFL
  stadiums" - is a legitimate public-finance story a filter would wrongly take.
  Two bad stories in a week does not justify a rule with that false-positive
  shape.

- **Widening the segment screen window.** The all-time starved population is 107
  against the 115 already screened; a wider window buys nothing.
- **Dedup label growth.** Preflight blocks it at 7 verified errors, but the
  quality is fine, so the labels would serve no decision.
- **Segment context budget.** Suspect rate was flat across the 1600/3200/6000
  tiers (75%/84%/71%), so raising budgets was not the fix.
