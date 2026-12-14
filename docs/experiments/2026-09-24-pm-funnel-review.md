# 2026-09-24 PM funnel review - hand labels and findings

Review of User 1's ep 451 (uploaded) and User 2's PM funnel (run in progress at
review time). Every drop reason inspected; narrated set checked against
User 1's 3-day ledger; M5 audit and dedup guard output checked.

## Verified working

- **Carryover**: 95 unheard scored stories joined User 1's pool; ~12 narrated
  (Circle-Binance, Rivian recall, Brightline Ch.11, NYSERDA, Iran-airlines).
- **Segment reuse bonus**: 32 candidates had segments for User 1, 53 for User 2.
- **Entity net measurement-only**: 102 would-be removals kept for User 1, 28 for
  User 2. Zero narrated story was in User 1's 3-day used ledger - the change
  caused no audible repeats. User 2's PM run recorded ZERO entity_repeat drops.
- **Floor rescues** (User 1): 5 topics saved - surrogacy got a 0.92 story,
  relationships two ~0.5, parenting one ~0.5. See defect below.
- **M5 screen**: pass for User 1's run at 15:27Z (0 demoted, pool already
  clean). User 2's pass skipped correctly - M5 unreachable (laptop asleep),
  retried through the window, run unaffected. Fail-open confirmed live.
- **Run-scoped exclusion_reason**: rescued stories show scalar NULL with the
  drop preserved in exclusion_history.

## Labels applied (story_feedback.reviewed_note)

| id | story | rating/flag | verdict |
|---|---|---|---|
| 742 | OpenAI-Medicare breach (world) | +1 | interest confirmed |
| 743 | Lidl/Birkenstock copycat ruling | -1 irrelevant | thin world_news pick |
| 744 | France budget-collapse | -1 wrong_topic | justified - world politics in finance |
| 745 | Amway FTC settlement | -1 irrelevant | confirms the repeated llm_relevance drops for User 2 were CORRECT |
| 746 | Switzerland 0% rates | wrong_topic | disputed - finance-topical; thin brief |
| 747 | Arnault/LVMH restructuring | -1 | disinterest; already budget-dropped |

## Judgment calls on exclusions

CORRECT drops:
- OpenAI-Medicare variant cluster (10+ same-event republishes at rel 1.0) -
  User 1 heard it via 82678/82679; freshness + scorer dedup suppressed the rest.
- GLP-1 children-nutritional-deficiency cluster (3 variants at 1.0 for User 2).
- Amway FTC settlement for User 2 (0.79 relevance drop) - validated by User 1's
  own -1/irrelevant flag on the same story.
- RFK-vaccine entity_repeat for User 2 - User 2's last 3 episodes all carried
  RFK/vaccine content; correct thread-repeat.

QUESTIONABLE drops:
- 82450 "Federal judge rules EPA unlawfully clawed back $250M solar" rel 1.00
  freshness-dropped for User 1 - resolution-story class; the same defect family
  as the WH press-ban ruling. Watch the entity-net/floor logs for recurrence.
- 82224 Treasury yields 19-year high (0.84, finance) relevance-dropped for
  User 1 - a record-high rates story; borderline-wrong for a finance subscriber.
- 82184 Ozempic-anesthesia-vomiting merged under 82114 GLP-1-children-
  deficiencies - DIFFERENT studies, different populations. Over-merge the
  deterministic guard does NOT catch (shares 'drugs/linked' words). Semantic
  class - the M5 audit is the right instrument; judges split on it today.
- 82689 Senate-FDA-nominee-hearing merged under 82067 RFK-assurances -
  same-thread different event, borderline over-merge.

QUESTIONABLE inclusion:
- 82333 full-moon astrology (rel 0.25) narrated under sex_sexuality via floor
  rescue -> FIXED: FLOOR_MIN_SCORE=0.4 (5f1deb2, deploys after User 2's run).

## Findings -> improvements

1. Floor min-score bar - shipped (5f1deb2).
2. Semantic over-merge class identified: related-thread different-study merges
   share enough words to evade the deterministic guard. Needs the M5 audit or
   a topic-internal "same study/event?" check. Added to suspect set.
3. wrong_topic signal: France-budget-in-finance suggests the classifier treats
   debt/deficit keywords as finance even when the story is political. Not
   actioned - single sample.
4. Relevance-at-0.7 stochasticity confirmed acceptable: the Amway story
   bounced in/out across runs and the listener independently flagged it
   irrelevant. The carryover retry-on-llm_relevance is therefore low-risk.
