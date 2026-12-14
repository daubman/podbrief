# 2026-09-23 — M5 overnight pool screen (pre-run ensemble)

## What ran

Two timed passes over the day's shared pool before each listener's morning run
(script on the M5, `/tmp/screen_runner.sh` + `/tmp/overnight_screen.py`,
ephemeral — not committed):

- **Pass 1, 06:05Z** (before User 1's run, started 07:36Z): pool 296, ledger 624,
  71 dedup pairs. Demoted **12** stories.
- **Pass 2, 09:45Z** (before User 2's run, started 10:26Z): pool 351, ledger 677,
  91 dedup pairs. Demoted **70** stories. Corrected accounting (measured after
  ep 446): **47 were stories only in User 1's ep-445 ledger** — self-matches and
  same-event matches that were still *fresh for User 2*. Demoting them removed
  real candidates from User 2's pool (e.g. 80454, the Kalshi story - User 2 did
  not hear it). The remaining ~22 were genuine repeats whose partners were in
  the shared ledger or User 2's ledger, or filler. User 2's episode still filled
  all chapters, but the union-ledger demotion did measurable damage to User 2's
  pool.

Ensemble: qwen3.8:27b-mlx + gemma4-26b + gpt-oss-120b, unanimous-vote policy.
Demotion = `llm_score=base_score=relevance_score=0.01` (same mechanism as the
scorer junk pre-filter; survives the llm_score->base_score recompute pass).

## Screens

- **Filler** (local_news only): 80590 "Tewksbury Halloween event details" —
  unanimous filler, demoted, excluded. The rest of the local pool was clean.
- **Cross-day repeats**: unanimous "same event" vs the 3-day used ledger.
  Caught: Nolan Wells grand-jury republishes (80383, 80411), GPT-6 prompt
  caching (80459), GitLab Duo republish (80474), and **all five Apple/Whoop
  tracker variants** except 80571 (see miss below).
- **Dedup over-merge audit** (report only): 4 questionable merges, including
  **80379** — Jesse Baird murder-trial detail merged into a Qantas flights
  story (zero shared content words; unrelated) — and **80496** — McKenna West
  Texas-court development merged under the SCOTUS surrogacy story; all three
  judges unanimously called it "new". This is the documented over-merge defect
  caught live; a zero/low title-overlap heuristic flags these better than the
  judge votes did (two judges said "same" on the unrelated Baird/Qantas pair).

## Misses and lessons

1. **80571 (Apple screenless tracker, Notebookcheck) was narrated to User 1 in
   ep 445.** It shared only 3 content words with User 2's ledger story 80003,
   under the 4-word candidate floor. *Net effect was fine* — User 1 had never
   heard the event (80003 was User 2's ep 444), so 80571 was fresh for User 1 -
   but the miss was luck, not policy. **The union-ledger demotion is wrong in
   principle**: a story used only by User 2 is still fresh for User 1. Future
   passes should track per-user ledgers and only demote globally when the
   partner is in every relevant user's ledger.
2. **80497 (NPR smartwatch-calorie study) narrated to User 1 in ep 445 is a
   real cross-day repeat.** User 1's ep 440 (09-21) already used the same
   study (Conversation original, 78629). Judges voted 2/3 "same" — under the
   unanimous-filler policy it survived. Second confirmed repeat leak of the
   week (after Belle's Burgers / mini-horse). Majority-vote would have caught
   it; unanimous is too strict for the repeat screen specifically.
3. Self-matches wasted 48 judge calls in pass 2 *and* caused real damage: skip
   `s.id == uid`, skip pool stories already in the used ledger, and evaluate
   repeats **per user** — a story used only in User 1's ledger is fresh for
   User 2 and must not be globally demoted.

**Fixed same day** in `/tmp/overnight_screen.py` (still ephemeral): the export
now carries `used_by_user` + `topics_by_user`; section B skips self-matches,
skips pool stories already in any ledger (110 in the PM pool — no judge calls
wasted), and demotes only when the partner is in the ledger of every user
whose topics include the story's topic. Partial-user matches are still judged
and recorded in `skipped_partial_user` for the report, but not demoted — a
true per-user exclusion needs a pipeline mechanism that doesn't exist yet
(the ledger is written per-episode at script time). Verified on the PM pool:
80454 correctly skipped as already-used; the Wells republishes correctly
classified as stale only for User 2 and reported rather than demoted; the SCOTUS
surrogacy republish variants (partner 80362 in *both* ledgers) remain eligible.

## Ep 445 review (User 1, AM — 4,472 words, 18 chapters, ~30 min)

- **Narration clean**: zero URLs/markup/digit/citation artifacts.
- **No local_news chapter** — normal for User 1's AM (ep 441 same); local items
  scored 0.4–0.7 and were outcompeted. Yesterday's local-filler problem was a
  PM-episode phenomenon.
- **Freshness excellent**: all 53 used stories published within ~30h; oldest is
  a Show HN tool (80420, ~2.3 days, evergreen).
- **Dedup held**: the 11-story SCOTUS surrogacy cluster collapsed to one
  narration (80362); Apple tracker cluster narrated once.
- **Quality concerns narrated**: 80497 (repeat, above), plus two borderline
  soft items — 80697 (Vuxen WooMe market-launch PR, sex_sexuality) and 80575
  ("iced coffee at job interviews", relationships). Not filler-class defects,
  but the announcement-PR genre the local filter targets — worth watching if
  flagged.
- **Entities**: alias queue cleared (3 approved: c.d.c., airbus industrie,
  a350-1000ulr; 5 rejected as mislabeled product surfaces; chase freedom/flex
  wired as product children of chase).

## Pass 3 (21:15Z, corrected policy) — User 2's evening run

Pool 1,417 / ledger 838 / 277 dedup pairs. Demoted **30**: 4 unanimous-filler
local + 26 unanimous-same repeats where the partner was in *every* relevant
user's ledger. **214** already-ledgered stories skipped without judge calls;
**78** partial-user matches judged and reported, not demoted — of which 36
were unanimous-same (repeats kept only for the user who hadn't heard them;
correct). Zero demoted ids in either evening episode's used ledger. Note:
User 2's run started 20:45Z, 30 min before the pass finished — the demotions
did not influence User 2's curation; timing needs to be ~1h before scheduled start,
not before observed start.

## Dedup over-merge audit (pass 3, 277 pairs judged)

**7 unanimous "new"** — stories suppressed as duplicates that all three judges
call genuinely new developments:

- 80649 US-Iran first talks since June (merged under Trump's UN speech)
- 81069 Wegovy pill as best GLP-1 option (under GLP-1 lawsuits)
- 81070 Pritzker's 80-pound weight loss (under snack-food story)
- 81211 Nursing-home mandate rollback (under Covid-shots story)
- 80349 Opus 5.5/GPT-6 pricing (under Opus 5.5 release)
- 81385 YouTube comments features (under creator-tools story)
- 80990 Danmarks Nationalbank forecast (under GLP-1 lawsuits — unrelated)

~2.5% of merges are over-merges on this sample. This is the known
"dedup over-merge" defect with fresh evidence — the zero/low title-overlap
heuristic plus judge votes both flag them.

## Evening episode review (447 User 1 / 448 User 2)

- **447**: 6,128 words, 22 chapters. Local chapter: Nashua arson arrest
  (substantive) + Carl Barron Plaza reopening (borderline announcement-class,
  but real $25M redevelopment substance). **One TTS artifact:** "an event
  will take place from 2 hours and 0 minutes to 4:00 p.m." — source "2 to 4
  p.m." mangled into a duration expression. Script-prompt edge case; single
  occurrence.
- **448**: 5,204 words, 20 chapters. Local chapter: same arson story + BU
  students displaced after building condemnation — both substantive. The
  local-filler problem did not recur in either episode.
- Same-user AM→PM overlap: **zero** for both listeners. Same-day cross-user:
  40 shared stories (expected on the shared pool).
- All four feedback rows labeled. Alias queue cleared again: 12 approved
  (incl. un general assembly→unga, ra'am→united arab list — Ra'am *is* the
  UAL — samuel altman→sam altman), 10 rejected (resubmissions of product
  surfaces; dangerously ambiguous bare names "opus"/"sonnet"/"abbas"; the
  backwards "openai→sam altman"; Ta'al and Joint List are distinct from UAL).
  Wired aspire card→amex (product), anthropic frontier red team→anthropic
  (division).

## Open questions

- Should the repeat screen use majority (2/3) instead of unanimous? One leak
  (80497) argues yes; needs a false-positive check against a labeled set first.
- Is the union-ledger demotion acceptable in practice, or should the screen go
  per-user? The ledger asymmetry is real (tracker case) but self-corrected here.
- The unrelated-merge heuristic (zero shared content words in a dedup pair) is
  a better detector than judge votes for that failure mode — candidate for a
  cheap production check that *flags for review* rather than un-merging.

## Morning passes 4+5 and ep 449 review (2026-09-24)

- **Pass 4** (06:00Z, pool 422): 4 demotions — 2 unanimous-filler locals
  (Blanchard's closing listicle, college-rankings listicle) + Bilt-Amtrak
  republishes (2 variants of 81007, used by both listeners).
- **Pass 5** (09:40Z, pool 574): 9 demotions — the pass-4 set + Rubik's
  cube record repeat, 2 OpenAI-Medicare republishes of 82078 (narrated to
  User 1 that morning), + 2 more filler locals (Lowell art listings,
  witchcraft tours). Finished 09:53Z, 19 min before User 2's run. Zero
  leaks into ep 449. The per-user policy held: partial-user matches went
  report-only (18 pass 4 / 30 pass 5).
- **Ep 449 (User 1 AM)**: 4,350w, 17 chapters, clean narration, no
  artifacts, freshness all <30h. **us_news chapter absent** — diagnosed:
  9 us_news candidates -> 4 survived freshness (WH press-ban cluster of 5
  all dropped despite today's ruling being a new development — the known
  freshness over-aggression) -> entity net removed 2 (Xi arrival,
  Methuen) -> relevance removed 1 -> 1 survivor < min_stories(2). The
  mid-funnel freshness floor had already passed at 4 stories and never
  re-checked. Fixed by evaluating the floor on the final set
  (scriptwriter _select_topics floor_candidates; d9f4de1). Separately,
  the 0.94-scored Collins pay-to-play story (episode_date 09-23, never
  narrated) is unreachable whenever today's pool >= MIN_STORIES — the
  backfill gate doesn't see day-old unheard stories on full days.
- **Entities**: 22 pending aliases cleared — 8 approved (a.i. agents,
  elon musk->musk, bernard arnault->arnault, arnault family, adolf
  hitler->hitler, ieso expansion, hhs expansion, american bar assn), 14
  rejected incl. two flat-wrong pairs (instagram->google, dr. elizabeth
  steele->elizabeth holmes) and repeat resubmissions (sonnet/opus->claude).
