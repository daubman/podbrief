# 2026-09-25 AM episode review - first Edge-TTS mornings

Review of the two 2026-09-25 morning episodes, the first produced with
`TTS_BACKEND=edge` and the new single-AM schedule (User 1 07:00, User 2 09:00).

## Result

| | User 1 (ep 453) | User 2 (ep 454) |
|---|---|---|
| uploaded | 05:11 EDT, 64 min early | ~07:18 EDT |
| length | 38.4 min | 30.2 min |
| chapters | 16, 201 sentence timestamps | 15, synced |
| narrated stories | 43 | 34 |
| overflow (dedup/thin-suppressed) | 32 | 25 |
| TTS stage | 51s, zero `edge failed` fallbacks | same |

## Findings

- **Overflow works as designed.** Several rel-1.0 stories in
  `used_story_ids` were never narrated - `chapter.story_ids` is the true
  narrated set; `used_story_ids` also counts dedup-suppressed and overflow
  entries, so it overcounts. Sub-1.0 narrations inside topics are mostly
  score ordering, not a floor violation: `select_for_budget` iterates the
  score-sorted per-topic list and defers thin/paywalled segments.
- **Unreadable feed alerts were stale.** ~15 `source_empty` notifications
  (Wirecutter feeds, Healthcare IT News) referred to sources already
  disabled. All 21 notifications resolved; the `pipeline_stalled` alert for
  run 377 was transient (run completed 00:27).
- **Scorer invented-label drops fixed.** `better_topic` suggestions like
  "Crime"/"Health" died unmapped because they are not taxonomy labels. Added
  `_BETTER_TOPIC_ALIASES` in `pipeline/scorer.py` for unambiguous landings
  (crime->us_news, health->longevity_health, politics->us_news, etc.).
  Guards still apply downstream (no widening, no local_news).
- **Entity alias queue**: 16 pending reviewed across the day - valid merges
  approved (`akamai technologies`->`akamai`), bad ones rejected
  (org-as-person, generic terms, and `abbas`->`abbas araghchi`, which
  hijacks the more common Mahmoud Abbas referent).
- **User 2's episode (454)**: 15 chapters, health/fertility/surrogacy weighting
  matches User 2's interests. One routing flag: an RFK/CDC COVID-vaccine policy
  story narrated in `technology` (belongs in news or health).
- **local_news under-assignment**: "Andover attacks" stories (83086, 82215;
  MassLive/NBC Boston, entity extractor even produced "Andover,
  Massachusetts") landed in `us_news`. Cause: the topic prompt says
  us/world/local are geographic buckets but never tells the scorer where
  local IS. `local_news` is in `no_reclassify_into`, so the better_topic
  path cannot fix it post-hoc. Candidate fix: add the listeners' home
  region to the dedicated-topic prompt - prompt edits here are fragile
  (see 2026-09-15 scorer-reorder), so measure before shipping.
- **Borderline same-trial clustering**: two Beau Lamarre-Condon trial
  stories (82020, 83464) queued for User 1 cover different testimony
  details; dedup merged 80379->80374 but these two are distinct-enough
  articles. Watch whether back-to-back same-event stories annoy.
- **Script quality**: spot-read homelab chapter - fluent, specific, correct
  attribution. Dashflex item reads as a dense feature list; acceptable for a
  project post.

## Watch

- Residual ~3 transient `database is locked` drops per tick under
  concurrent write load - non-fatal after the owned-session fix (`19cb4a7`).
- Listen feed post-episode: ~30 queued items per user, ~11-12 audio-ready;
  ticks top up. Evening engagement should migrate from PM-episode products
  to feed sessions - telemetry only counts web listens, not Spotify.
