# 2026-11-12: Qwen3-Embedding-4B cross-topic dedup spike

## Question

Dedup only compares stories that share a batch (same-topic remainders or
entity-affinity groups >= 2 shared entities). Same-event pairs that land in
different topics - or share few entities - never get compared. Known misses:
the Binance hack pair (listener-flagged), the Florida jet crash pair
(listener-flagged), the NK loudspeaker pair, a GLP-1 recall pair.

Can the already-loaded `Qwen/Qwen3-Embedding-4B-GGUF:Q4_K_M` on the M5
(`:9931`) find these pairs cheaply enough to feed the existing dedup LLM?

## Method

- Pulled all 33,722 stories published in the last ~3 weeks from production.
- Embedded `title + summary` through the M5 embedding endpoint, batches of 64.
- Cosine NN scan: for each story, best similarity to a story in a DIFFERENT
  topic, excluding pairs already `duplicate_of`-linked.
- Checked sim on the 4 known missed pairs.
- Adjudicated the top ~15 candidate pairs (sim >= ~0.80) through a
  same-event-grouping prompt on `gemma-4-31B-it`, then hand-checked.

## Results

**Cost**: 33,722 embeddings in 764s (~1.5s per 64-batch), one pass. Negligible.

**Distribution** (stories with a cross-topic NN at cosine >= threshold):

| real sim | stories | % of pool |
|---|---|---|
| >= 0.90 | 414 | 1.2% |
| >= 0.85 | 1,168 | 3.5% |
| >= 0.80 | 2,527 | 7.5% |

**Known-pair recall**:
- Binance hack 130410x130683: sim 0.824 - caught at a 0.80 gate.
- Florida jet 133842x135202: sim 0.637 - missed (but same topic, so a
  batch-local miss, not the class this targets).
- GLP-1 and NK pairs: outside the pool window.

**False positives are real and clustered at the top**: recurring series embed
near-identically - eBay Coupons Oct vs Nov (0.951), KFF Health News Minute
weekly eps (1.0), Tech/Media/Telecom Roundup (0.926). **Embeddings cannot
auto-merge at ANY threshold.** The 31B judge, given the top candidates,
correctly rejected eBay coupons, the Lula/Meta distinct-angle pair, and the
France-fridge pair - and still over-merged the KFF weekly series on identical
titles. Two stages, not one: embedding generates, an LLM adjudicates, and
recurring-title pairs need a publish-date check on top.

**Adjudication outcome**: 12 confirmed same-event groups, of which 9 were
unmerged in production and were written as `duplicate_of` (Saudi Davos
cancel, flamingo conviction, Plex crypto miners, Vinted stolen goods,
DeepSeek ban, OpenBSD 8.0, MA ballot drop boxes verbatim re-feed, Pope
commercial verbatim re-feed, Binance 3-way). Two more groups were already
merged in prod (Spotify AI slop, China AI exports).

**Measured harm caveat**: of the unmerged top pairs checked against
`story_segments`, NONE had both members narrated - the second copy was
suppressed by selection even without a merge. The listener-visible harm is
feed clutter and duplicate candidates competing for chapter slots, not
double narration. That lowers the urgency of a live pipeline step.

## Verdict

Embeddings work as a **candidate generator** at ~0.80-0.85: cheap, finds the
miss class, but has a hard false-positive floor from recurring titles. The
right architecture is an OFFLINE periodic job - embed new stories, take
cross-topic pairs >= 0.85, adjudicate through the dedup-shaped prompt (the
31B did well at ~10s/call on M5), write confirmed merges to `duplicate_of`
and adjudications to dedup gold. Not a live hot-path stage: the measured
harm doesn't justify pipeline latency, and a daily catch-up pass captures
nearly all of it.

## SHIPPED 2026-11-12 (same day)

Implemented as pass E inside `pipeline/m5_screen.py` (runs inside the
existing pre-run screen, inherits its schedule and fail-open rules):

- `_embed_under_merge_candidates`: embeds title+summary for the pool +
  prior 3 days via Qwen3-Embedding-4B, takes cross-topic pairs at cosine
  >= `M5_EMBED_SIM` (0.85) with title-word overlap < 50% - the
  different-title class pass D cannot see. Identical-title pairs stay
  pass D's ground, which is also where the recurring-series false
  positives live.
- Same `SAME_EVENT` 3-model ensemble; unanimous "same" writes
  `duplicate_of` = older story via `_apply_merges` (cap 30/pass).
- Env: `M5_EMBED_MODEL`, `M5_EMBED_SIM`, `M5_EMBED_MAX_PAIRS`,
  `M5_EMBED_DAYS`. All fail-open: M5 unreachable or a bad batch means
  "no candidates this pass".
- 5 new tests in `tests/test_m5_screen.py`.

Also surfaced by the spike: story 149488 (NYT, Jensen Huang philanthropy)
routed to topic `fertility` - flag_wrong_topic slice label written.

Artifacts: `/tmp/embed_spike.py`, `/tmp/story_embs.npy`,
`/tmp/embed_spike.log` on the M5 host.
