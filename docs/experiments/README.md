# Experiments index

Each file is a pre-registration plus its result. **Most of these are NEGATIVE
results, and that is their value** - they exist so the next person does not spend
a day re-deriving that an idea does not work here.

Read the verdict column before proposing anything in the same area.

| date | experiment | verdict |
|---|---|---|
| 2026-09-08 | `../segment-prereg-2026-09-08.md` | segment read-back mechanism - null at full power |
| 2026-09-09 | `../relevance-prereg-2026-09-09.md` | relevance edits - **REJECTED**, fragile in both directions |
| 2026-09-09 | `../entity-prereg-2026-09-09.md` | entity work |
| 2026-09-14 | `2026-09-14-freshness-without-a-prior.md` | fixing a wrong prior does NOT recover the story (+2.1pp, CI straddles 0) |
| 2026-09-15 | `2026-09-15-dedicated-topic-prompt.md` | separate topic prompt: +12.7pp routing for +49% scoring |
| 2026-09-15 | `2026-09-15-embedding-prior-gate.md` | cosine beats the entity gate, but **NOT SHIPPED** - costs 93% more than the LLM gate it replaces; threshold is per serving stack (0.58 M5 / 0.56 local) |
| 2026-09-15 | `2026-09-15-embedding-topic-knn.md` | **ABANDONED** - 73% vs production's 87% |
| 2026-09-15 | `2026-09-15-scorer-reorder.md` | **REJECTED** - byte-identical wording still broke the scorer's other outputs |
| 2026-09-16 | `2026-09-16-entity-chip-salience.md` | chips carry every proper noun; the title/summary filter drops 34.8% including central entities - **NOT SHIPPED** |
| 2026-09-16 | `2026-09-16-freshness-batch-size.md` | batch size is **NOT** the lever (14pp control spread swamps it); **temperature 0 PASSES and shipped** |
| 2026-09-25 | `2026-09-25-am-funnel-review.md` | first Edge-TTS AMs healthy; scorer invented-label aliases shipped |
| 2026-09-25 | `2026-09-25-local-routing.md` | **SHIPPED** - naming the home region cuts local drain 12->1, +20pp recall, 98% precision |
| 2026-10-02 | `2026-10-02-dedup-overmerge-rate.md` | hand-labeled all 405 same-day dup marks: **19% false** (entity glue, theme merges); report-only guard recall ~9%; heard-canonical flip + force_separate honored in LLM path shipped |
| 2026-09-16 | `2026-09-16-muscle-building-supply.md` | RP feed URL fixed and shipped; a Google News feed **declined** on composition |
| 2026-09-16 | `2026-09-16-reserve-over-prediction.md` | constants are fine, the story COUNT was wrong; sequence-awareness a wash for the reserve |
| 2026-09-16 | `2026-09-16-segment-length-vs-importance.md` | segments are DENSE not padded; my ratio metric was **worse** than raw length; it is a selection problem |
| 2026-09-17 | `2026-09-17-freshness-audit.md` | **VOID** - two judges from different families both failed validation (75%, 71%) with opposite biases |
| 2026-09-22 | `2026-09-22-segment-incidental-names.md` | incidental researcher/author names in 3-6% of segments, concentrated in research topics - real but below the rule bar, **no prompt change** |
| 2026-09-21 | `2026-09-21-segment-prewrite-predictability.md` | score rank predicts narration poorly (morning K=8 covers 35% at 4x cost) - segment pre-writing **REJECTED**; the lever is freshness |
| 2026-09-22 | `2026-09-22-reserve-refit.md` | reserve refit shipped: 1.20 + 0.15 pool floor (0 under, worst +37, mean 87 vs 113); shrinking the start estimate **REJECTED** (10/61 under) |
| 2026-11-12 | `2026-11-12-local-blotter.md` | 38% of narrated local_news is routine-incident by the listeners' own bar; regex catches 15%; judges peak at 83.3% (drop-bar fail) - **SHIPPED as -0.25 demotion**; foreign/borough geo gaps fixed deterministically |
| 2026-11-28 | `2026-11-28-dedup-prompt-tightening.md` | Dedup prompt tightening REJECTED per pre-registered criterion (+5.4pp separation vs -10pp merge recall on 26b) - the lever moves along the tradeoff curve, doesn't dominate; pass C stays the right repair. 76% of over-merges are low-title-overlap = LLM-origin, so the test was correctly targeted. `reasoning_effort:none` mandatory on M5 gemma |
| 2026-11-12 | `2026-11-12-m5-model-options.md` | M5 research: `gemma-4-31B-it` is a same-family production upgrade candidate (~18GB, leaderboard-topper); Qwen3-Embedding-4B already loaded could close the cross-topic dedup gap. **Results appended: 31B rejected for prod scorer (~4.7x latency, modest dedup edge), retained as M5 judge; embedding spike validated - see spike doc** |
| 2026-11-12 | `2026-11-12-embedding-dedup-spike.md` | 33.7k stories embedded via Qwen3-Embedding-4B (764s); ~1.2% have cross-topic NN >=0.90; 12 same-event groups confirmed via 31B judge, 9 prod merges written; recurring-title false positives mean embeddings generate candidates only |

## Standing rules these produced

- A rules rewrite aimed at a known failure mode has made things **worse** three
  separate times, on three different prompts. Assume it will.
- Adding an output FIELD does it too: one additive field moved `better_topic` on
  18% of stories.
- A threshold belongs to a (model, quantisation, server, pooling) stack, not to a
  model name.
- If a judge disagrees with production in the same direction as your hypothesis,
  suspect the judge.

## Hand-label files

`*-hand-labels.json` are labels written to disk **before** any model output was
read. They are the guard that separates a validated judge from one you talked
yourself into. Do not regenerate them after seeing results.
