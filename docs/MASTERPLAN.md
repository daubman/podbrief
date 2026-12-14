# PodBrief masterplan - open items roadmap

Consolidated list of every open defect, flagged issue and pending decision,
in priority order. Status is kept current here; `HANDOFF.md` carries the
day-to-day detail and `NEEDS_YOU.md` the items only the maintainer can decide.

## Phase 0 - verify what shipped 2026-09-24 AM (watch, no code)

Deployed but not yet exercised on a live run:

- **Carryover** (`62e07ca`): unheard stories from the last 2 days scoring
  >=0.6 (cap 100, subscribed topics) join EVERY run's pool instead of only on
  thin days. Verify `[Carryover] N unheard scored stories` in PM logs and that
  the 0.94 Collins story (81769) enters User 1's PM pool.
- **Segment reuse bonus** (`0259815`): `SEGMENT_REUSE_BONUS=0.10` on the
  within-topic sort for stories with a current-version segment. Verify
  `[Script] N candidates already have segments` and that shared narrated-story
  count between the two PM episodes rises above the 9/32 morning baseline.
- **Final-set freshness floor** (`d9f4de1`): floor now evaluated inside
  `_select_topics` post-cuts. Verify `[Freshness] floor rescue on final set`
  fires when a high-weight topic would otherwise starve.
- **Run-scoped exclusion_reason** (`62e07ca`): cleared per-listener at run
  start. Verify no stale verdicts survive across runs.
- Regression watch: pool grows ~<=100 candidates/run - freshness stage time
  and episode length should not balloon.

## Phase 1 - defects, in priority order (this session)

1. **Sticky alias rejection** - DONE (uncommitted). `DELETE
   /api/entity-aliases/<id>` deleted the row, so `_save_alias`'s existing-row
   check could not stop resubmission (`sonnet`/`opus`/`anthropic claude` all
   returned within hours). Now sets `status='rejected'`; `?hard=1` keeps a
   real delete. POST resurrects a rejected variant by setting status back to
   `active`.

2. **Dedup over-merge - report-only guard** - DONE (uncommitted). After all
   scorer dedup passes, every (dup, canonical) pair with ZERO shared title
   content words AND zero shared distinctive entities is logged
   (`[Dedup guard] suspect merge`). Report-only: auto un-merging wrong causes
   duplicate narration, the documented worse outcome. Accumulate a week of
   flags, measure precision against the 7 judge-confirmed cases, THEN decide
   on a guarded un-merge (default off).

3. **Entity safety net cannot override the LLM** - DONE (uncommitted). When
   the freshness LLM ran and kept a story, the net now logs
   `entity net would remove ... (kept: LLM verdict stands)` instead of
   dropping - the net exists to catch what the model missed, not to overrule
   an informed verdict on entity overlap alone (8 of 39 removals scored
   >=0.80, every one a resolution). When freshness did NOT apply (kept <15 or
   never ran), the net still removes - it is the only defense in that path.
   Watch the logs: if kept stories turn out to be real repeats, restore.

4. **Floor covers entity_repeat drops** - DONE (uncommitted).
   `floor_candidates` is now computed post-net, so User 2's ai_technology
   starvation pattern (2 candidates, one entity-netted, <min_stories) is
   covered too. Rescued stories get their scalar exclusion_reason cleared
   (history keeps the drop verdict).

5. **Time-mangle artifact** - DONE (uncommitted). "2:00 to 4:00 p.m." read
   the range start as a duration ("2 hours and 0 minutes"). `_strip_tts_artifacts`
   now gives the range start its own meridiem before the duration pass.

6. **Dead recent_titles collector** - DONE (uncommitted). Populated a set
   nothing ever read, plus a `session.get(Story)` per story per episode.
   Removed.

## Phase 2 - durability

7. **M5 screen productionized** - DONE (uncommitted). The /tmp scripts
   became `pipeline/m5_screen.py`, driven by the scheduler one minute at a
   time (`maybe_start_screen`). Runs on its own thread in the window
   [start-90min, start] where start = desired_by - estimated duration.
   Enabled only when `M5_BASE_URL` is set (comma-separated failover, same as
   DSPY_TASK_LM_BASE_URL); the M5 is a laptop and NOT infrastructure - every
   call fails open, unreachable means skip, never block. All judges go
   through authenticated llama.cpp (:9931); the pipeline never points at
   unauthenticated :11434. Demotions write story AND user_story_scores rows
   (the carryover outer-join would otherwise bypass them) with
   `exclusion_reason='m5_screen'` for audit, and refuse above 20% of pool as
   a bug-guard. Dedup audit stays report-only forever until phase 1.2 is
   measured.

8. **Rejected-alias telemetry** - optional. If pending-alias volume stays
   high after #1, list recently rejected variants in the suggester prompt.

## Phase 3 - awaiting maintainer decisions (NEEDS_YOU.md)

- NYT subscription cookie vs dropping weak NYT feeds (~180 stories/week of
  bodies).
- Reserve lateness tolerance: current rate 1.20, zero under-predictions;
  ~1.107+25min margin would recover 20-30 min freshness. Acceptable lateness?
- Al Jazeera sports contamination (default: live with it).
- Homelab feed filtering (default: preference learning handles it).
- User 2's cancelled 09-21 episode - whether to tell User 2.
- Camera flapping (watch item).

## Open design questions carried forward

- **M5 repeat policy**: unanimity missed the smartwatch-calorie repeat (2/3
  same). Majority vote would have caught it - but measure false positives
  before loosening; current stance is conservative by design.
- **Per-user exclusions**: the screen demotes globally; "stale for User 2,
  fresh for User 1" stories are judged but kept (report-only). A per-user
  exclusion mechanism would close that hole - worth it only if the report
  shows volume.
- **Resolution detector**: freshness drops on high-scored stories whose
  titles carry verdict/resolution keywords (rules, orders, wins, settles,
  confirms, arrests) are prime M5 second-opinion candidates. Evaluate volume
  from the new `entity net would remove` and floor logs first.
