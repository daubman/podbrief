# PodBrief - Claude Code Instructions

> **Resuming a task, or handing off to another agent?** Read `AGENTS.md` (how to
> work here, tool-neutral) and `HANDOFF.md` (what was in flight, and what is
> unknown) first. `HANDOFF.md` is per-install operational state and is gitignored -
> a fresh clone will not have it; create your own as you work. This file is the
> long-form engineering record; the section immediately below is what is true
> right now.

## CURRENT STATE (2026-09-22) - read this first

This file is ~1,800 lines of engineering record: what was measured, what was
tried, what was REJECTED and why. Most of it is history. This section is what is
true **right now**, so a new reader does not have to infer live config from
archaeology. If you change one of these, change it here too.

### Feature flags and their settings

| thing | state | why |
|---|---|---|
| `SCORER_TOPIC_STAGE` | **0 (off)** | +34% scoring time; its benefit was never established (see below) |
| `EMBED_BASE_URL` | **empty (off)** | the cosine pre-filter costs 93% MORE than the LLM gate it was meant to replace |
| freshness temperature | **0** | measured: 11pp of keep-rate swing came from sampling alone |
| relevance temperature | **0.7** | measured at 0 and REFUSED - systematically shorter episodes |
| `COSINE_SEPARATE_BELOW` | 0.56 | only used if the pre-filter is ever enabled; holds on both serving stacks |
| duration estimate | per-slot, cap 600 min | morning and afternoon differ ~3x; the old 300 cap made a run 2h11m late |
| rounds reserve | per-slot | across slots it charged a morning run with an afternoon outlier and NEVER fired |
| every prompt in `prompt_configs` | `enabled=False` | production serves the BASE prompts |
| `SHARED_ENRICHMENT` / `ENRICH_INTERVAL_MIN` | **1 / 30** (deployed 2026-09-21 22:26 EDT) | continuous shared fetch+score; first morning: user 1 scored 5.3 min (was 64), user 2 8.7 (was 54), both 65+ min early |
| rounds reserve | rate **1.20** x max(history, **0.15** x pool) + 49 | refit 2026-09-22 on 69 runs: 0 under-predictions, mean over 87 min (was 113). Pool term covers jump days |
| phys.org fetch | identified bot UA, no Chrome impersonation | their challenge page 403s Chrome and admits identified bots; 251/351 stories had no body |
| npr.org fetch | rewritten to `text.npr.org/<id>` | article pages extracted as player/nav furniture; 90/115 had no body |
| geo filter | flagged story from a world_news SOURCE sitting in us_news goes BACK to world_news | 3 of 3 such narrated stories were Australian domestic news in US News |
| source empty-streak alert | count >= 10 AND streak >= 48h | ticks made the count fire in 5 hours; 19 alerts overnight |
| `M5_BASE_URL` / `M5_SCREEN` | comma-list in server .env / **1** | pre-run M5 pool screen (`pipeline/m5_screen.py`); best-effort by design - the M5 is not infrastructure, unreachable means skip never block |
| entity safety net | cannot override the freshness LLM | when the LLM ran and kept a story, the net logs the would-be removal instead of dropping; still removes when freshness never applied |
| alias rejection | sticky | DELETE sets status=rejected (row stays, blocks resubmission); ?hard=1 deletes; POST resurrects |
| `TTS_BACKEND` | **edge** (kokoro | edge | gemini) | edge-tts is free and sounds better; ANY remote failure falls back to Kokoro per segment. gemini needs `GEMINI_API_KEY` and costs ~$0.90/audio-hour |
| `EDGE_VOICE` / `GEMINI_TTS_VOICE` | en-US-AvaNeural / Kore | env defaults; per-user overrides are `users.edge_voice` / `users.gemini_voice` |

### What is known-good vs known-broken

- **Working:** the deadline-driven rounds loop finally fires: user 2's morning run
  (waited 31 min, gained 71 fresher stories) and user 2's afternoon run (waited
  11.5 min, gained 111 fresher stories in round 2, finished 1h35m early).
- **Working:** afternoon lateness resolved for both listeners on 2026-09-17
  (user 1 finished 3h21m early; user 2 finished 1h35m early).
- **Working:** listener feedback instrumentation for freshness filter calibration.
  `scripts/freshness_feedback_report.py`, `GET /api/insights/freshness-health`,
  and web UI panel track novel vs follow-up skip rates (3.37% follow-up vs
  2.86% novel, +0.51pp, healthy baseline), stale leak inspections, and topic starvation.
- **Working:** all LLM time is attributed by `purpose()`. 86% of it is SHARED,
  user-independent work - see `docs/continuous-enrichment.md`.
- **Open, unfixed:** dedup over-merges a genuinely new development into an earlier
  story. Concrete case 2026-09-17: "Top House Democrat launches investigation into
  Trump Jr.'s wedding" merged as a duplicate of "Trump Jr says Putin ally paid...
  as a gift". Do NOT fix by adding a dedup rule - that rewrite was measured at
  41/50 against baseline 45/50. A report-only guard (scorer, post-merge: zero
  shared title words AND zero shared distinctive entities -> `[Dedup guard]
  suspect merge`) went in 2026-09-24 to accumulate precision data.
- **Open, unfixed:** entity chips carry every proper noun in the body, not what
  the story is about, and they feed preference learning. The obvious filter was
  measured and rejected (`docs/experiments/2026-09-16-entity-chip-salience.md`).
- **Open, blocked on data:** the rounds reserve over-predicts ~150 min. The fix
  needs `timing["stories_scored"]`, which has only existed since 2026-09-16.
  Re-measure once there is a fortnight of it.
- **Working, first production day 2026-09-22:** continuous shared enrichment
  (`pipeline/enrichment.py`, see "Continuous Shared Enrichment" below). 8
  overnight ticks; user 1's morning run scored 9 new stories in 5.3 min and had
  enough slack for THREE rounds (the first run ever to do so), user 2's scored
  17 in 8.7 min; both finished 65+ min early. The two morning scripts shared
  ~12 stories (was 15 of 51 across a whole day).
- **Fixed today, measured first:** phys.org and NPR bodies (together 40% of
  narrated body-less segments), the reclassified-foreign-story leak into US
  News, the reserve over-prediction, and the tick-induced empty-source alert
  flood. NYT bodies remain impossible without a subscriber cookie (`NEEDS_YOU.md`).
- **Measured and NOT changed:** segment pre-writing (score rank predicts
  narration at 35% in the morning), shrinking the start estimate (10/61 late),
  the incidental-names segment defect (3-6%, below the rule bar), a sports
  filter (0.7%). All in `docs/experiments/`.
- **Fixed in the same change, previously unnoticed:** the stock-pick demotion
  (x0.4) and the source-consensus boost (+0.05/0.10/0.15) were re-applied on
  EVERY `score_stories` call over the whole day's pool. Measured against the raw
  scores in `data/scoring_logs/`: the largest single boost is +0.15, yet 09-18
  had stories at +0.20 and +0.30 over raw, and 09-19 (three scoring passes) at
  +0.25, +0.30 and one at **+0.50**. `Story.llm_score` now holds the raw score
  and `_recompute_base_scores()` derives `base_score` from it idempotently.

### Things I believed and had to correct - do not re-derive them

- The topic stage's benefit is **NOT established**. I recorded "reclassification
  fell from ~30% to 22.2%" - that compared a PARTIAL day to full days. Completed
  rates run 25.6-32.4% with the stage off, so variation swamps any effect.
- Stories with NO prior are dropped by freshness **less** (48.7%) than those with
  one (65.2%), not more. My earlier inverted claim used a proxy that counted
  downstream budget/dedup exclusions in the denominator.
- The M5 was never "asleep during the morning runs". Its llama.cpp was bound to
  **loopback** after an app update dropped a preference; nothing on the LAN could
  reach it. Fixed via `LLAMA_ARG_HOST` in a LaunchAgent.
- `used_story_ids` is NOT "stories that were narrated". It is the do-not-serve-
  again ledger and includes dedup-dropped and overflow stories (51 ids vs 37
  narrated on EP418). The reserve is still self-consistent because its constant
  was fitted against the same quantity - "correcting" one side is how the last
  units bug happened.

## Continuous Shared Enrichment (built 2026-09-21)

**Why.** Run 364 (user 1, 2026-09-21 afternoon) shipped 1h44m late and it was
NOT a weekend backlog: of 1,127 stories dated 09-21 only 94 were published on
09-20. The mechanism was the feedback loop `docs/continuous-enrichment.md`
predicted: three light afternoon runs (Thu/Fri/Sat) shrank the seq-1 duration
estimate to 239 min, which moved Monday's start to 18:31Z (Thursday's was
14:14Z), which let a normal Monday's publication pile up to **504 unscored
stories** scored in one burst (190 min, 26 batches at ~438 s). The deadline
coupling then handed user 1 21:29Z and he was 12 min past it when scoring ended.
The estimate is fitted to run DURATION, not to the pool waiting to be scored.

**What it is.** `pipeline/enrichment.py`, an APScheduler interval job every
`ENRICH_INTERVAL_MIN` (30). Each tick: for each user in id order,
`fetch_all_stories(uid, date)` then `score_stories(uid, date, stop_event)`.
The shared phase is user-independent, so the second user's pass is cheap and
only adds their personalization. Listener runs keep their code path unchanged:
they fetch+score a small delta, the existing rounds loop spends the slack
waiting and does a last-minute round, then script/TTS/upload.

- **Date stamping is byte-identical to today.** Stories get the `episode_date`
  of the NEXT scheduled slot across all users (`next_episode_date()`), so what
  arrives between user 2's evening finish and 02:00 belongs to tomorrow's
  morning episode - exactly what the 02:00 run would have stamped.
- **One LLM, so ticks yield.** A tick never starts while a `ScheduledRun` is
  pending/running or any pipeline thread is alive (`pipeline_active()` fails
  CLOSED on an unreadable probe). When `_check_schedules` finds a pending run
  and a tick is mid-scoring it sets the stop event and returns; `score_stories`
  checks it between batches and yields within one batch (<= ~8 min), skipping
  the two LLM entity steps; the run starts on the next minute. Manual
  score/run routes do `stop_and_join()` inside their thread.
- **Progress goes under user key 0** via `progress.redirect`, so the deploy
  gate (which reads users 1 and 2) ignores ticks. A restart costs at most one
  batch; scoring resumes from the DB.
- **Observability:** `GET /api/enrichment/status`; one `[Enrichment] Tick N`
  summary line per tick; `enrichment_stale` notification if no attempt in 3x
  the interval or 3 consecutive tick errors, auto-resolved when healthy.
- **Fails open.** If the loop dies, runs degrade to exactly today's behaviour.

**Deliberately not in v1:** enriching during a run's WAIT phase (needs a second
handshake from the orchestrator), and pre-writing segments (84 of user 1's 141
script minutes are shared segment/chapter work, but ~780 stories are scored
for ~100 used, so a top-N heuristic has to be measured first).

**What to check after the first day:** `stories_scored`/`new_per_round` in
`pipeline_timing` should be small (the delta since the last tick), `score`
should fall from 60-190 min to under 20, and the seq-0/seq-1 estimates will
take three runs to follow (max of last three x1.15). Starting early is free;
the reserve over-prediction (~150 min) will make runs finish early, which is
the known open item, not a regression.

## Deployment

**ALWAYS scp + restart together.** Python caches imported modules - deploying files without restarting leaves the process running old code. Scoring resumes from DB, so restarts are cheap.

**Deploy with `./scripts/safe-deploy.sh --all`.** Naming files by hand is how
code silently stops shipping: on 2026-09-03 production was found running
`sources/seed.py` from 08-18 and `pipeline/feed_generator.py` from 07-27, weeks
behind the working tree, because no deploy ever named them. A forgotten file
produces no error. `--all` sends everything that differs; `scripts/check-drift.sh`
reports it, and safe-deploy runs that check after every deploy so residual drift
cannot accumulate unseen. All three drifted files turned out inert - the next
one will not be.

**Commit.** 100 files were untracked, including `pipeline/segments.py`, the
prompt that writes every word of audio. That cost a real revert: when the
unmeasured v7 segment prompt shipped by accident, there was no v6 in git and it
had to be reconstructed by hand.

**Use `./scripts/safe-deploy.sh <files...>` instead of scp + restart by hand.** It GATES on
pipeline and DSPy status rather than printing it, and exits non-zero when anything is in flight.
Checking by eye failed repeatedly - printing the status inside an `&&` chain does not stop the
chain, and one such deploy interrupted a scoring run for the third time. `FORCE=1` overrides.

**The gate FAILS CLOSED, and that is the point.** Every probe used to end in
`|| running=""`, `|| echo idle` or `|| echo False`, so an SSH hiccup, a 403, a
renamed field or a container still booting all read as "nothing is running" and
the deploy went ahead. That is a gate-shaped thing rather than a gate: it waves
you through exactly when the system is least healthy. An unreadable probe is now
itself a reason to refuse.

The `running` flag in particular must be a REAL BOOLEAN. `/api/prompts/status`
returns `{"error": "Admin access required"}` without the admin header - valid
JSON that simply lacks the key - so `.get("running")` is None and a truthiness
test reads it as not-running. A DSPy run is a background thread, so a restart
kills it mid-trial and nothing else notices: `OptimizationRun` 48 (scorer) lost
2h15m on 2026-09-14 to "Interrupted by a restart", and user 2's 2026-09-08 run is
recorded as "Interrupted 3x by container restart".

Verified with negative controls: a garbage response and a 403-shaped body both
produce `REFUSING TO DEPLOY - in flight: dspy:UNREADABLE`, and an all-idle
system still deploys.

**ALWAYS check for an active DSPy run before restarting too.** `GET /api/prompts/status`
(`running`). An optimization is a background thread; a restart kills it silently mid-trial and the
run row is left behind. Learned the hard way on 2026-08-31.

**ALWAYS check pipeline status before restarting.** Restarting during an active pipeline wastes LLM time and delays episodes. Check: `ssh <server-ip> "curl -s http://localhost:5124/api/pipeline/progress/1/$(date +%Y-%m-%d)"` (and `/2/` for user 2).

**ALWAYS validate JSX before deploying index.html.** Run `node scripts/validate-jsx.js` - bare `->` in JSX text crashes the entire page.
The validator also fails on any `<Component>` referenced but never defined: Babel parses `<Nope />` happily and the page then
white-screens at render with "Nope is not defined", which no syntax check catches. Verified with a negative control - injecting a
typo makes it exit 1 and report the exact file line.

```bash
# Pre-deploy checks
node scripts/validate-jsx.js
ruff check .
python -m pytest tests/ -x --ignore=tests/test_story_selection.py --ignore=tests/test_llm_integration.py --ignore=tests/test_weather.py

# Deploy changed files (use full paths)
scp pipeline/scorer.py <server-ip>:/opt/stacks/podbrief/pipeline/scorer.py

# IMMEDIATELY restart
ssh <server-ip> "cd /opt/stacks/podbrief && docker compose -p podbrief restart podbrief"
```

Never run `docker exec python3` commands that use the LLM while a pipeline is active - they compete for LLM slots and cause pipeline thread timeouts.

## Testing

Local dev uses a venv at `.venv/` (gitignored). Python 3.14 needs `audioop-lts` since
`audioop` was removed in 3.13 and pydub still imports it.

```bash
# One-time setup on a new machine
python3 -m venv .venv
.venv/bin/pip install pytest ruff sqlalchemy httpx flask flask-cors python-dotenv \
  rapidfuzz unidecode feedparser beautifulsoup4 markdownify pydub numpy soundfile audioop-lts

# Every run
.venv/bin/ruff check .
.venv/bin/python -m pytest tests/ -x --ignore=tests/test_story_selection.py --ignore=tests/test_llm_integration.py --ignore=tests/test_weather.py
node scripts/validate-jsx.js
```

193 tests. Key test files: test_dedup.py (17), test_reclassify.py (9), test_preference_boost.py (12), test_cross_chapter_dedup.py (7), test_entity_hierarchy.py (16), test_entity_quality.py (16), test_entity_bootstrap.py (13), test_implicit_listen.py (6), test_entities.py (9), test_cluster_pick.py (6), test_jsx_syntax.py (1).

## Architecture

Pipeline: aggregator (fetch RSS) -> scorer (LLM enrichment, entities, concepts, dedup) -> scriptwriter (freshness, relevance, dedup, LLM chapters) -> TTS (Kokoro) -> uploader (Spotify)

Key extracted functions with test coverage:
- `_reclassify_topic()` in scorer.py - topic reclassification logic
- `_compute_preference_boost()` in scorer.py - preference score calculation
- `_is_story_covered()` in scriptwriter.py - cross-chapter dedup
- `_titles_match()` in dedup.py - title similarity matching

## Categories & Topics

8 categories control chapter ordering and spoken "Now, in..." headers:
- **News**: world_news, us_news, local_news
- **Business**: finance, real_estate, travel_points, personal_finance_fire
- **Technology**: technology, ai_technology, homelab, cybersecurity, wearables, gaming, education_edtech
- **Industry & Media**: music_tech, health_tech, creator_economy
- **Energy & Sustainability**: solar_energy, electric_vehicles, climate_environment
- **Health & Body**: longevity_health, glp1_weight_loss, muscle_building, running_weightlifting, beauty_aesthetics
- **Family & Life**: relationships, fertility, surrogacy, parenting_family
- **Nature & Outdoors**: animal_nature, outdoor_activities, food_cooking, space_astronomy, science_discovery

Categories only affect episode chapter grouping/ordering. Topic preferences, entity preferences, and all learned signals are keyed by topic/entity name, completely independent of categories.

## Entity System

**Bootstrap** (`sources/entity_bootstrap.json`): Single source of truth for new installs. Contains 194 aliases, 117 relationships, 111 concept home_topics, and 94 blocked entities. On startup, `_seed_bootstrap_entities()` creates Entity records with `mention_count=3`.

**Blocklist**: Entities in `blocked_entities` (bootstrap JSON) are never created. Topic labels are auto-blocked from TOPIC_LABELS. Viewable/editable in the Entities tab UI.

**Relationships**: Parent-child links (executive, product, subsidiary, division, family). Drive preference propagation (rating a child boosts parent at 0.05x decay). Managed in entity detail panel.

**Aliases**: LLM-discovered aliases go to pending review. Auto-rejected if entities already have a relationship (prevents AWS->Amazon, ChatGPT->OpenAI from repeatedly appearing as alias suggestions).

**Home Topics**: Only set for entities that ALWAYS belong to one topic. Multi-topic companies (Microsoft, Meta, Samsung, Apple, Google, Amazon) should NOT have home_topic - it forces wrong reclassification. Ambiguous acronyms (MLS = Major League Soccer AND Multiple Listing Service) should NOT have home_topic.

**Enrichment**: `_enrich_missed_entities()` scans both title AND summary for known entities. Person last names added to word lookup with double-letter tolerance (Zelensky matches Zelenskyy). Google News title attributions stripped before LLM scoring.

## Topic Creation

Creating a topic auto-suggests a Google News source with an editable search query. All new topics must be added to 4 config locations: `TOPIC_CATEGORY_DEFAULTS`, `TOPIC_TIER_DEFAULTS` (models/db.py), `TOPIC_LABELS` (config.py), `DEFAULT_TOPIC_WEIGHTS` (sources/seed.py).

## LLM Server

Gemma 4 26B-A4B QAT model via llama.cpp **b10920-eafe15a5e** (updated
2026-09-12 from b10644; pinned digest below). Server at port 8080 with --parallel 2. JSON Schema grammar enforcement for structured output. ~15 tok/s, ~280s per 20-story scoring batch.

compose.yaml has `cpuset: "0-11"` for Intel hybrid CPUs (P-cores only). Remove or adjust for other hardware. The `-t 10 -tb 12` thread settings may also need tuning for different core counts.

**The `:server` tag is MUTABLE, so record the digest before pulling.** The
current image is:

    ghcr.io/ggml-org/llama.cpp@sha256:cbcdcb52d484e08e23bfc0135afa5beadd2d540513bbb7c65b233231fa033ff4

Update through `./scripts/safe-deploy.sh --update-llm`, which goes through the
same in-flight gate as a file deploy - a bare `docker compose up -d
--force-recreate` is what killed user 2's run three times on 2026-09-08 - and then
polls /health for ten minutes.

VERIFY AFTER AN UPDATE, because a new build can change grammar handling or drop a
CLI flag, and a flag change fails the container at startup rather than degrading
quietly. Checked on the b10920 update: every flag in compose.yaml still accepted
(`-t 10 -tb 12 --flash-attn on --cache-type-k q8_0 --load-mode mmap+mlock
--parallel 2`), JSON-schema grammar enforcement returns a valid object AND the
right answer on a known prior-gate pair, and generation measured 15.2 tok/s
against the documented ~15 baseline - no regression.

MTP speculative decoding was tested and does NOT help on CPU (overhead exceeds savings). Draft model kept at `llm-models/mtp-gemma-4-26B-A4B-it.gguf`.

## The M5 Has TWO Endpoints, and They Are For Different Jobs (2026-09-14)

    :9931   llama.cpp, GGUF, BEARER AUTH REQUIRED, 3 models, reachable anywhere
    :11434  Ollama,    MLX,   NO AUTH AT ALL,      17 models, HOME LAN ONLY

**Never hardcode :11434 as a fallback for :9931.** It has no authentication of
any kind - anything that can route to that port can list, run and DELETE models.
Its exposure is deliberate and gated on the home gateway's MAC, with a
LaunchAgent that reverts the bind to loopback on any network change. So it is
fine for a measurement script that will only ever run here, and wrong for
anything that might run elsewhere. The pipeline must never point at it.

**Which endpoint depends on whether the job needs FIDELITY or INDEPENDENCE.**

- **Fidelity - use `gemma4-26b` on :9931.** Any A/B whose winner will ship must
  run the same weights production serves, or the result does not transfer.
  `task_lm_model()` RAISES rather than substituting.

  **The "must not touch the other models" rule is RETIRED (2026-09-17).** It
  existed because the router held one model at a time and each alternation cost
  ~19-20s. The menubar app that hardcoded `--models-max 1` has been replaced by a
  LaunchAgent running `--models-max 3`, so gemma4-26b, nemotron-30b and
  qwen3.8-27b are all resident and alternation is free. Confirmed from the
  resolved argv, and the cost simply moved to memory: 15.2 + 18.5 + 28.2 =
  **61.9 GB**, with the machine at 14% free - enough pressure that background
  jobs were killed.
- **Independence - use `qwen3.8:27b-mlx` on :11434.** Judging Gemma's output
  with Gemma is the self-agreement circularity that made relevance score +0.0pp
  for months and that `_binary_target()` exists to break. A judge from a
  different model family is a genuinely different instrument. This is the one
  thing Ollama is here for, and it is worth the extra endpoint.

**One GPU: expect queueing, not parallelism, across callers.** With both servers
loaded each measured ~31 t/s where each alone was faster. An M5 job competes with
whatever else is on the machine, so a slow run is not necessarily a fault.

Decode speeds, short-form: gemma4-26b 160 t/s, nemotron-30b 149, qwen3.8-27b 40.
On a ~16.9K-token document the ordering inverts - nemotron does 2518 t/s prefill
and 80.9 decode against gemma's 1784/54.2 - so nemotron is the right choice for
long documents, by whoever owns that workload. Not us.

## The M5 Task Model: One Model, Reached by IP (2026-09-14)

The M5 moved to `:9931`, OpenAI-compatible under `/v1`, with **auth required on
every route except `/health`**. The key lives in `secrets/m5-api-key.txt`
(gitignored, chmod 600).

**CORRECTED 2026-09-17: `--models-max` is now 3, and the thrash argument is
gone.** The resolved router argv reads `--models-max 3`, and three models sit
resident - gemma-4-26B (MTP), Nemotron-3.5-Lightning-30B (Q8_0) and Qwen3.8-27B
(Q8_0), measured at 15.2 + 18.5 + 28.2 = **61.9 GB** plus Ollama's 5.3 GB. So
alternation no longer costs a reload and PodBrief no longer has to avoid the
other two models there. The cost moved to memory: the machine sat at 14% free,
which is enough pressure to get background jobs killed.

The config also moved: `--models-preset ~/.config/llama/models.ini`,
`--models-dir ~/llm-models`.

The paragraph below is the OLD state, kept because the FIDELITY argument in it
still stands - an A/B whose winner will ship must run the weights production
serves, and `task_lm_model()` still raises rather than substituting. It now also serves
`nemotron-30b` (better at long documents) and `qwen3.8-27b`. Two reasons we stay
on Gemma regardless:

- **Fidelity.** The whole reason an M5 measurement transfers is that it runs the
  same weights production serves. `task_lm_model()` therefore RAISES rather than
  substituting when Gemma is absent - a silent switch to nemotron would produce
  numbers that look fine and mean nothing.
- **Thrash.** If another workload adopts nemotron on the same endpoint, every
  alternation pays the reload.

**Reached by IP, not hostname.** The experiment machine is reached by IP because
it is on DHCP, but that is mDNS and **does not resolve from the Linux server
or from inside the container** - verified, both fail. `DSPY_TASK_LM_BASE_URL` is
a comma-separated failover list of the wired, WiFi and VPN addresses, probed in
order; wired leads at ~32ms against WiFi's ~47ms. A DHCP reservation for the M5
is the durable fix and is a network change, not a code one.

Three things that cost time when this was wired up, all now handled:

- **Exact model ids.** A single-model llama-server ignores the `model` field, so
  `config.LLM_MODEL` ("gemma-4-26b-a4b") works against production and returns
  HTTP 400 against the M5 router. Ask `/v1/models`.
- **Health is at the ROOT.** A base built as `{origin}/v1` plus `/health` probes
  `/v1/health`, 404s, and reads as host-down.
- **Empty content while thinking.** `{"content": "", "reasoning_content": "..."}`
  - read `reasoning_content` as a fallback.

Throughput measured warm: 118 tok/s at 100 output tokens, **140 at 400**, 133 at
800, against the production server's ~15. A first call after a load reads ~10
tok/s; that is the load, not the steady state. MTP speculative decoding is
active (confirmed in the resolved argv, not the ini). There is no MLX advantage
for Gemma - MLX 128.3, Ollama GGUF+MTP 123.4, llama.cpp 118-140 are all within
noise; the 1.8x MLX win is specific to Qwen.

`ctx-size=131072` is a CEILING, not a reservation - KV is allocated lazily
(+0.3 GB for a 16,918-token prompt), so lowering it frees nothing.

## A Calibrated Threshold Belongs to a SERVING STACK, Not a Model Name (2026-09-16)

The cosine prior-gate pre-filter was calibrated at **t = 0.58** against
`qwen3-embedding:4b` on the M5's Ollama endpoint. Production cannot use that
endpoint - the M5 is a LAPTOP, measured unreachable from host, server AND
container at 07:15, while the morning pipeline runs 00:15-06:15. So a local
`embed` service was stood up with the **same model and size**
(`Qwen3-Embedding-4B-Q4_K_M.gguf`, 2560 dims) under llama.cpp with
`--pooling last`, and the SAME 1,200 pairs were re-embedded:

    M5 / Ollama         AUC 0.907    t = 0.58    74.1% removed / 8.4% lost
    local / llama.cpp   AUC 0.891    t = 0.56    67.5% removed / 9.8% lost

**At 0.58 the local service loses 13.9% of CONTINUES**, brushing the
pre-registered 15% limit. Same weights class, same dimensionality, same input
text - and the operating point moved with the quantisation and the server. This
is the embedding analogue of "temperature is part of the prompt, not a setting".
The constant is now 0.56, the value whose bootstrap holds on BOTH stacks, because
`_embed` prefers local and falls back to the M5, so which endpoint answers is not
fixed.

**The pre-filter is BUILT and deliberately OFF.** Both reasons for it were false
on this hardware:

- *"The win is the CAP."* Verdicts cache on `related_verified`, and **89.6% of
  9,893 cross-day links already carry one**. Runs ask about 36-230 pairs, so
  `MAX_VERIFY = 200` barely binds.
- *"Affordable at a quarter of the volume."* Measured on both sides, it is 93%
  MORE expensive. The gate's own ledger row (`llm_spend`, source `prior_gate`)
  is 53 calls / 3,631s / 20 pairs per call = **3.40 s/pair**. The local embedder
  over a full 1,200-pair run is **5.70 s/pair**.

      LLM gate alone                        3.40 s/pair
      pre-filter 5.70 + 0.26 x 3.40         6.58 s/pair   +93%

`EMBED_BASE_URL` defaults to EMPTY. It used to default to `http://embed:8090`
while the running container had it unset - so the next recreate of the app
container would have switched the pre-filter on, at the wrong threshold, with
nobody choosing it. `tests/test_prior_cosine_prefilter.py` asserts the default.
On a GPU the arithmetic inverts; the place for this is the AFTERNOON runs, when
the M5 is awake, and then 0.58 is the right number because it is that stack's.

## The Embed Server Defaults to FOUR Slots, and That Is What OOM-Killed It

`podbrief-embed-1` was OOM-killed 2026-09-16 11:27:22 UTC:
`CONSTRAINT_MEMCG`, anon-rss 8.0 GiB + file-rss 2.3 GiB against an 8 GiB
container limit, with ~70 GB free on the host. A container-limit problem, not a
machine-sizing one.

**Raising the limit is the wrong half of the fix.** At 16 GiB it still sat at
**7.49 GiB** under an ordinary batch - back at the old cliff. The startup line
says where it goes:

    n_slots = 4, n_ctx_slot = 4096, kv_unified = 'true'

llama.cpp defaults to FOUR slots and, under a unified KV cache, each gets the
**full** `-c`, not a quarter of it. Nothing here wants that concurrency - the
prior gate embeds one request at a time, so extra slots only queue. Same shape as
`--parallel` on the main model (two workers measured 0.94x): parallelism helps
when the bottleneck is latency, not when the cores are saturated.

    --parallel 1  ->  n_slots = 1, kv_unified = 'false',  2.27 GiB / 16 GiB

Two more things that cost time here:

- **`-b`/`-ub` are overridden when `--embeddings` is set.** The server logs
  "setting n_batch = n_ubatch = 512 to avoid assertion failure" and silently
  ignores what it was given. Pinning them documents the profile; it does not
  change it.
- **The image healthcheck probes port 8080, hardcoded.** We serve 8090, so it
  could NEVER pass and the container sat permanently "unhealthy" from ~90s after
  start. It was read as a 21-minute early warning of the OOM; it was not a signal
  at all. compose.yaml now overrides it to 8090 with a 120s `start_period`, so
  "unhealthy" finally means something.
- **`cpuset: "12-15"`.** The i5-14400 has 6 P-cores (threads 0-11, where the LLM
  is pinned) and 4 E-cores. The prior gate runs DURING the pipeline, so an
  unpinned embedder competes with Gemma for exactly the cores it is bottlenecked
  on. All embedding throughput figures above are E-core pinned, which is the
  honest production number.

## Where Inference Runs: Two Machines, No Contention

The pipeline and DSPy use **different** endpoints and are meant to run at the
same time:

| workload | env var | endpoint |
|---|---|---|
| pipeline (scoring, freshness, relevance, segments) | `LLAMACPP_BASE_URL` | `http://llm:8080` - the server's own llama.cpp container |
| DSPy task model | `DSPY_TASK_LM_BASE_URL` | `http://<m5-ip>:8081` - the M5 |

A busy pipeline is **not** a reason to hold off an optimisation run.
`run_optimization()` refuses on contention only when `DSPY_TASK_LM_BASE_URL` is
unset - i.e. when DSPy would fall back onto the server's LLM. With
`DSPY_PROPOSER=local` the proposer is Gemma on the M5 as well, so a run costs
**$0** in API spend.

**`llm_busy` in `GET /api/prompts/status` does not mean an LLM is busy.** It is:

```python
def is_llm_busy():
    return any(t.is_alive() for t in _pipeline_threads.values())
```

- a pipeline-activity flag. On 2026-09-01 it was read as "the M5 is serving the
pipeline" and reported that way in three consecutive status updates; the M5 sat
idle ~50 minutes for a reason that did not exist. Do not explain a mechanism
from a field name - open the definition first. The same failure produced the
"network latency" explanation for the 30s thumbs delay that measured 3ms
server-side.

## Every DSPy Signature Judges ONE Story; Production Judges a BATCH

This is the root cause behind "a metric win is not a production win", and it
applies to **all five** optimisable prompts, not the three first identified.

| slot | production call | DSPy signature |
|---|---|---|
| `relevance` | batch -> `exclude_indices` over ~60 candidates | one story -> exclude? |
| `freshness` | batch -> "the idx values of FRESH stories only" over ~50 candidates and up to 40 coverage lines | one story vs one prior |
| `scorer` | batch of ~20, also returns clean_summary and duplicate_of | one story, three fields |
| `dedup` | clusters a LIST into groups | one PAIRWISE question |
| `segment` | WRITES the paragraph | JUDGES a written paragraph |

**Deciding which of sixty stories to drop is not the same task as rating one.**
The relevance candidate won by +11.2pp on val and +12.5pp on holdout judging
stories one at a time, then excluded 18% of a real batch against the baseline's
10% and removed `real_estate` entirely from EP374 while EP376 - same listener,
same day, baseline arm - carried two.

Measured the same way for freshness on 2026-09-06: the SAME production prompt,
asked one story at a time over 40 hand-verified cases, scores **90%** - on a pool
where production itself was wrong **27%** of the time. The prompt is not the
problem; the batch is. A proposed "verify the prior describes the same event"
instruction scored **+0.0pp (36/40 both arms)** in that one-at-a-time harness,
which is unsurprising once the harness is understood to be an easier task than
the one production runs.

Consequences:
- Every prompt is `optimisable: False` today. The promotion gate logs "measured,
  not promoted", and nothing can ship until a signature matches production.
- An offline win on these signatures is not evidence about production, however
  clean the holdout. The relevance episode is the proof.
- The fix is to make the signatures BATCH-shaped - a list of candidates in, the
  chosen indices out - so the optimiser and production answer one question.
  Until then, run head-to-head on real batches (`/tmp/relab.py` pattern), which
  is what caught the relevance regression.

## Adding a Rule Makes the Model More Conservative, Not More Discriminating

Measured three separate times now, on three different prompts. This is the most
reliable negative result in the project and it should be assumed by default.

- **dedup (2026-09-02).** Two rules aimed at the two known failure modes scored
  41/50 against the baseline's 45/50: three MORE missed duplicates and a new
  over-merge.
- **segment (2026-09-08).** The read-back mechanism ALONE beat baseline 28-10 on
  one run; the same mechanism PLUS three worked examples scored 11-13, and
  examples alone 20-20. Adding the examples cancelled the mechanism. (At full
  power the mechanism was null too - see the pre-registration - but the
  ordering held.)
- **relevance (2026-09-09).** A paragraph resolving the foreign-disaster
  contradiction was tested at temperature 0 on 897 real stories. Overall rate
  barely moved (18.3% -> 18.1%) but the composition inverted: it KEPT the exact
  stories the listener flagged - "Six children among 11 killed in Indonesian
  market fire", a Delhi building collapse, two cosmetics appointment stories -
  while newly excluding 8 technology, 2 wearables and 2 homelab items, all
  SUBSCRIBED topics. Precisely backwards, and disqualified by the
  pre-registered criterion.

**The relevance prompt is fragile in BOTH directions, which is the stronger
result.** Two opposite edits were tested at temperature 0 on ~880 real stories
each (noise floor 0.1%, so the churn is real):

  ADDING a paragraph resolving the foreign-disaster contradiction
    18.3% -> 18.1%. Kept the flagged foreign disasters; newly excluded 8
    technology, 2 wearables, 2 homelab, 2 travel_points.
  NARROWING the conflicting KEEP clause itself (anchor swap)
    17.1% -> 17.9%. Cut some of the right things - a Florida light-plane crash,
    a local rape sentencing - but also 3 beauty_aesthetics, 2 wearables
    (including Motorola's first AI smartwatch), 3 longevity_health, surrogacy
    and outdoor_activities.

Both were disqualified by the same pre-registered criterion: excluding more of a
SUBSCRIBED topic. Perturbing this prompt ANYWHERE shifts attention off the "the
listener chose these topics" instruction, so the foreign-disaster problem should
not be solved in the relevance prompt at all - try scoring, topic routing, or a
deterministic geographic rule instead.

**It is not only RULES. Adding an output FIELD does it too.** The geographic
penalty needs a `foreign_domestic` flag, and the scorer already makes a batch
call, so putting the flag in its existing schema would be free. Measured at
temperature 0 on 76 real stories from 6 logged scorer batches, arm B being the
identical prompt plus that one field:

    score unchanged on only 73.7% (20 of 76 moved, max |delta| 0.10)
    better_topic CHANGED on 14 of 76 stories (18%)

The field is additive and touches nothing else by construction, yet it moved
topic routing on nearly a fifth of stories. So the flag has to be a separate
batch call over the geographic-topic stories only - a real cost, but a known one
rather than a surprise in an episode.

The mechanism seems to be attention: a long added rule spends the model's
judgement on itself and everything else defaults to a coarser prior. Prefer
REMOVING a conflicting rule over adding a clarifying one, and never judge such a
candidate on the aggregate rate - the relevance rate moved 0.2pp while the
content changed completely.

## A Metric Win Is Not a Production Win (relevance, 2026-09-05)

The relevance candidate was the best-evidenced artifact this project has
produced: **+11.2pp on val and +12.5pp on a 160-example holdout**, measured on
the trimmed text that would actually ship. It was enabled at 50%.

Run head to head against the baseline on the SAME 60 real stories, through the
actual production filter, it **excluded 11 of 60 (18%) against the baseline's 6
(10%)** - nearly double. Judging the six disagreements by hand, four look wrong:

| candidate-only exclusion | score |
|---|---|
| Trump threatens trade halt if Fed does not cut rates | 0.8 |
| Pulte says FHFA weighing bi-merge, single credit report | 0.7 |
| ICE raids strain homebuilder labor, cycle times, bank lines | 0.6 |
| Why mortgage rates barely budged after jobs report | 0.4 |

**Four of the six are `real_estate`, a topic user 1 subscribes to.** That is the
documented pathology exactly: niche-but-subscribed content read as evidence of
irrelevance. It also dropped a 0.8-scored macro story.

Disabled. The lesson is the one already written here and now demonstrated end to
end: **the label metric cannot see over-exclusion, because a short episode is
not a labelled error.** A candidate can win on balanced accuracy and still be
worse in production, so a holdout gain is necessary and NOT sufficient - run the
head-to-head on real stories before trusting it.

**The single-run evidence above is NOT sound, and this is the correction.**
Production hardcodes `temperature: 0.7` in `llm_complete_json`, including for
pure SELECTION prompts. Replaying the SAME baseline prompt twice over the same
373 real stories on the M5 (`scripts/batch_ab.py --self-check`):

    run 1 excluded 22.0%   run 2 excluded 36.7%
    67 of 373 stories (18.0%) flipped between two runs of an IDENTICAL prompt
    one batch alone went 8% -> 26%; another 17% -> 39%

**The 18%-vs-10% gap cited above is inside that noise band.** Disabling the
candidate may still have been the right call - the four hand-judged
`real_estate` exclusions are a real observation and do not depend on the rate -
but "nearly double" was not evidence, because a single run per arm at
temperature 0.7 measures sampling, not the prompt.

At `--temp 0` the same replay is **perfectly deterministic: 0 of 373 flipped**,
both runs 26.5%. So:

- Any A/B on a selection prompt MUST run at temperature 0, or use enough
  repeats to clear an 18% churn floor. `scripts/batch_ab.py` defaults to 0.7 to
  match production and has `--self-check` to measure the floor before trusting
  any gap.
- This is also a plausible contributor to "a whole section vanished this
  morning": if exclusion swings 8%-42% on one pool by sampling alone, an
  unlucky draw can empty a topic. NOT yet established as the cause - the
  freshness stage cut more - but it is measured variance with no upside for a
  classification task.

**A per-day A/B bucket is too coarse.** 2026-09-03 through 09-06 all hashed to
the candidate, so the first four days of the experiment had no contemporaneous
baseline at all. The bucket is now `f"{user_id}:{date}"`, which puts the two
listeners on opposite arms most mornings and compares the same news pool judged
both ways.

## Temperature 0 Is Not a Free Upgrade for a Selection Prompt (2026-09-10)

`llm_complete_json` hardcoded `temperature: 0.7` for every JSON call. It is now
a parameter that still DEFAULTS to 0.7, so no existing caller changed.

The obvious next step - move relevance, freshness and dedup to 0, since sampling
buys nothing on a classification task - was pre-registered and then **refused by
its own criterion**. Six draws of the IDENTICAL relevance prompt over the same
1081 real stories on the M5:

    temperature 0.7   17.3  15.1  17.2  13.0  15.2  17.9   mean 15.95%
    temperature 0     18.6  18.6                           deterministic

Temperature 0 is perfectly reproducible - 0 of 1081 flipped, twice, against
7.5-9.0% churn between 0.7 draws - and it is **more exclusive than every one of
the six 0.7 draws**, landing outside their whole range. The pre-registered rule
required the temp-0 rate to fall INSIDE the 0.7 range; 18.6% is not. So
relevance stays at 0.7. Determinism is not worth a systematically shorter
episode, and episode length is already the standing complaint.

**The lesson is that temperature is part of the prompt, not a setting.** A
prompt calibrated at 0.7 has its exclusion rate calibrated at 0.7. The right
rule is that the temperature a prompt is VALIDATED at must be the temperature it
RUNS at - which is why `prior_gate` and `geo_filter` pass 0 (both were measured
at 0) and why relevance does not (its behaviour is calibrated at 0.7). Changing
temperature under a prompt that was tuned at another one is the same class of
error as swapping a per-item signature for a batch.

Corollary for A/B work, unchanged: any A/B on a selection prompt must still run
at temperature 0 or clear the churn floor, because a single draw per arm at 0.7
measures sampling.

## Prompt Architecture: One Registry, Two Contracts (2026-09-03)

`pipeline/prompt_registry.py` is the single source of truth for every prompt
production serves. Each slot declares how it is consumed and whether an
optimised candidate can ship. **Two contracts must BOTH hold before a candidate
is promotable**, and until 2026-09-03 neither was checked.

**Contract 1 - shape.** `mode` says how production consumes the text:
`"system"` (passed verbatim, e.g. segment) or `"instruction"` (spliced BEFORE
the data section, which production owns along with the output schema). DSPy
optimises a complete standalone prompt, so candidates arrive carrying
`{story_title}` placeholders - which reach the model LITERALLY, because the text
is interpolated into an f-string - and their own output spec, which contradicts
the one production appends. All four stored candidates failed this.

**Contract 2 - task.** The DSPy signature must model the SAME task production
runs. Three do not:

| slot | production runs | signature models |
|---|---|---|
| `segment` | WRITES the paragraph | JUDGES whether a paragraph used its source |
| `dedup` | clusters a LIST into groups | one PAIRWISE "same event?" question |
| `scorer` | batch: score, entities, clean_summary, duplicate_of, better_topic | one story: score, entities, better_topic |

Optimising those measures something real; it just is not the artifact production
would serve. They are marked `optimisable: False` and the promotion gate logs
"measured, not promoted". Only `relevance` and `freshness` are shippable today.

**Everything is wired now.** `segment` (296 labelled examples, and it writes
every word of audio) and `dedup` (209) were not connected to `prompt_manager` at
all, so their optimised prompts could never be served. The three `entities.py`
prompts - alias grouping, entity typing, concept extraction - had no management
AND no `log_llm_call`, so they could not be optimised or even audited; alias
resolution is load-bearing, since `_days_running` and cross-day linking both
compare RESOLVED entities. All eight now resolve through `get_prompt` and the
entity calls log examples. Verified byte-identical rendering against the
pre-change file before deploying - the first extraction dropped a blank line
before two data sections and was caught by that diff.

`tests/test_prompt_architecture.py` asserts every optimisable prompt is actually
wired to its call site, which is what would have caught the two stranded ones.

## Auto-Enable Was One Bug Away from Serving a Broken Prompt

`run_auto_optimization_check` runs **every 6 hours**, and on approval set
`enabled = True` AND `ab_test_pct = 100` - all traffic, no human step.
`should_auto_approve` checked improvement, accuracy and example count; it never
checked whether the prompt could be SERVED. The only thing preventing a broken
prompt from going live was that `metric_before`/`metric_after` were NULL on past
runs, so it returned "Missing metrics". That is an accident, not a safeguard.

Now: servability and task-match are both required, and an approved prompt starts
at `AUTO_ENABLE_START_PCT` (50) rather than 100, so `check_quality_regression`
has a live control group to compare against for a week.

**A/B assignment is deterministic per bucket, not per call.** `random.randint`
on every call put a single episode on both variants at once - some chapters
under the candidate, some under the baseline - which makes the regression check
meaningless. `_in_test_bucket` hashes a stable bucket (defaulting to the UTC
date) so a whole day sits on one side. For `segment` the cache key includes the
variant (`v6+opt`), because segments are shared by every listener and cached by
version alone; without that both arms would read and write the same rows and
each would inherit the other's text.

## DSPy Prompt Optimization

See `docs/dspy-in-podbrief.md` for the method (splits, metrics, the production-prior tension, and the four bugs fixed 2026-08-31) and `docs/prompt-optimization.md` for the UI, spend and scheduling. Key points:

- **Optimizer**: DSPy MIPROv2 with Claude Sonnet 5 (via Anthropic API key in .env)
- **Optuna**: Used internally by MIPROv2 for Bayesian hyperparameter search
- **LLM-as-judge**: Claude Haiku 4.5 scores chapters on a 4-dimension rubric; Sonnet 5 spot-checks agreement via `POST /api/prompts/judge-spot-check`. Haiku is the recurring cost (runs on every chapter); Sonnet is episodic.
- **Auto-optimizer**: Runs Sunday 22:00 UTC + every 6h event check. Auto-enables if improvement >= 3pp and accuracy >= 65%
- **Readiness depends on the METRIC, not the pool shape.** A prompt in
  `PRODUCTION_PRIORS` is scored with balanced accuracy, whose trivial baseline is
  0.5 at any skew - that is what `make_class_weights` is for. Both the preflight
  and the run's own guard used to compare against the always-majority baseline
  instead, so relevance was refused at "79% baseline, label 40 more bad" while
  holding 497 labelled bad examples, 144 of which `_load_examples` had sampled
  deliberately to match production's 18% exclusion rate. Weighted prompts now
  need `MIN_MINORITY_VAL` (25) minority examples in the val set instead. The
  strict majority-baseline guard still applies to unweighted prompts.
- **ALWAYS check `GET /api/prompts/preflight` before triggering an optimization.** Runs abort for free when the validation set is more lopsided than 75/25 - a skewed run costs ~$1.50 and cannot produce a promotable prompt.
- **Stratified split**: train/val is stratified by label with seed 42. Pre-fix runs used time-ordered splits and produced single-class val sets where "always guess the majority" scored 100%, so all historical accuracy numbers are meaningless.
- **Promotion guard**: a candidate that does not beat the trivial baseline never overwrites `PromptConfig.optimized_prompt`. Do not remove this - without it a gated/rejected prompt still serves production traffic.
- **Framing beats optimizing.** A signature that asks for a quality verdict
  ("is this good?") scored 0.26 untuned and 0.47 after MIPROv2 - both below the
  0.50 trivial baseline - because the model read brevity as quality and inverted.
  Rewritten as a checkable comparison ("were the source's specifics USED or
  OMITTED") it scored 0.64 with no optimization. Always establish a hand-written
  score first: a baseline below the trivial line means the task is mis-specified,
  not hard.
- **A logged answer is not a label.** `_freshness_metric`/`_relevance_metric`/
  `_dedup_metric` used to grade a candidate against `output_text` - what
  production ANSWERED - so the objective was "reproduce the previous prompt" and
  its ceiling was the previous prompt. relevance returned **+0.0pp against a
  79.9% baseline, run after run**, which is what perfect self-agreement looks
  like. The `label` column was circular too: `good` corresponded to the model's
  own output 1048/1048 times for relevance, 84/84 for dedup. Nobody had ever
  recorded a disagreement. `_binary_target()` now negates the target when a
  REVIEWED label says the answer was wrong; only `opus_review_v2`/`admin_verdict`
  may flip, because legacy labels restate the output and flipping them would
  invent disagreements. Same circularity, same fix as the scorer's `better_topic`.
- **Preflight gates on verified errors, not pool size.** A binary prompt needs 25
  hand-verified errors in the val set. relevance looked abundant at 1048 examples
  and was worth nothing; it became runnable only after 490 hand reviews produced
  40 errors. True accuracy is ~92% for both freshness and relevance - far better
  than the "78-80% baseline" those runs reported. **freshness is now correctly
  refused**: 7 known errors in val is nothing to learn from.
- **No prompt is enabled.** Verified 2026-09-03 in `prompt_configs`: every row has `enabled=False`, so production serves the BASE prompts and an optimised candidate does not reach traffic until someone flips the flag. scorer, freshness, relevance and chapter carry an `optimized_prompt` from earlier runs, all produced on pre-fix numbers, so none has validated evidence of beating baseline. This doc previously claimed three were enabled - check the table, not the doc.
- **Prompt caching**: Enabled via `cache=True` (DSPy local disk cache) AND `cache_control_injection_points` (Anthropic server-side prompt caching for system messages and last user message)
- **API key**: In server .env, backed up at `secrets/anthropic-api-key.txt` (gitignored)
- **Spend tracking**: every paid call lands in the `llm_spend` table; Prompts tab charts daily cost by source, plus cost-per-optimization-run. Anthropic's org-wide usage/cost API needs a separate Admin key (`ANTHROPIC_ADMIN_KEY`); a normal API key returns 401.

## Dedup: Measured, Not Guessed (2026-09-02)

Dedup scores **90% on hand-verified pairs** (45/50) with the CURRENT three-rule
prompt, and its only failure mode there is MISSED duplicates (5), never
over-merging. Fifty pairs were hand-labelled under the correctness convention;
production's own batch answers were wrong on 14% of them, split between missed
duplicates and over-merges of a market reaction with its cause.

**A rules rewrite aimed at those two failure modes made it WORSE.** Adding
"the same event may be worded completely differently, and a commentary piece
about an incident is the same event" plus "do NOT merge a market/reaction story
with the event that caused it" scored **41/50 (82%)** - three MORE missed
duplicates and a new over-merge. Extra rules made the model more conservative
overall rather than more discriminating.

Do not re-apply those rules. If dedup is revisited, measure against the 50
hand-verified pairs first: the harness is a pair-form A/B on the M5 via
`_task_lm()`, and it takes about eight minutes.

Two mechanical notes that cost time when writing that harness:
- `_task_lm()` returns `[{'text': ..., 'reasoning_content': ...}]`, NOT a list
  of strings. Parse `text` only - the reasoning names both candidate answers
  while deliberating, so scanning the whole blob picks the wrong one.
- Hand-rolled HTTP to the M5 returns `RemoteProtocolError`; use `_task_lm()`.

## Story Segments (shared per-story narration)

Chapters are assembled from per-story segments written ONCE and reused by every
listener (`pipeline/segments.py`, `story_segments` table). About half of all
stories go to both listeners daily, and the two renderings were the same prose
with different synonyms - the second write bought nothing and doubled the chance
of a hallucination.

**Segments have no word target.** Length follows the source: a detailed source
earns five or six sentences, a thin one earns two. Every padding pathology found
in shipped episodes came from a length quota. Personalisation is pure selection -
`select_for_budget()` takes stories in relevance order until the listener's
chapter budget is spent.

- Bump `SEGMENT_PROMPT_VERSION` whenever the prompt changes; cached segments are
  keyed on it.
- `fetch_article_text` can return a paywall page or a neighbouring article, and
  the model will then narrate the wrong story. `_article_matches()` drops context
  that does not share vocabulary with the title.
- Source names are repaired deterministically (`Phys.org`, not `Phys`) -
  instructing the model not to truncate them did not work.
- `SEGMENT_CACHE=0` falls back to whole-chapter generation for A/B comparison.

**Never narrate from `clean_summary`.** It is the SCORER's one-line condensation,
written for scoring and dedup. Preferring it ran every story through two lossy
passes (RSS text -> scorer one-liner -> segment). Measured over 300 shipped
stories, `clean_summary` had lost more than half the words of the raw summary in
87 of them. Segments now take whichever field carries more source material.

**"Length follows the source" is a ban on padding, not a licence to be terse.**
Of 600 shipped segments, 212 (35%) came in under 50 words and merely restated
the headline; 51 of those had a 45+ word summary the model simply discarded. A
170-word source describing a read-only container with no database became "a
stateless webmail application". v4 adds SPEND THE SOURCE (every concrete fact
must survive; being shorter than the source is as wrong as padding) and NEVER
TEASE (do not refer to information you are not about to give). Measured on the
M5 with article context fetched for both arms: median 70w -> 93w overall,
96w -> 116w on already-good segments with zero regressions.

**A compression block was measured and REJECTED (v7, 2026-09-03).** "SPEND
WORDS WHERE THEY COUNT" told the writer to compress enumerations, drop
procedural furniture and never restate a fact. Measured on 24 real stories with
the ACTUAL stored article context, judged blind by Gemma on the M5 as a
checkable comparison: it shortened segments (median 153w -> 126w) but carried
**more specifics in only 5 of 24 cases against v6's 18**, while filler came out a
wash (v6 10, v7 9, tie 5). It bought nothing and cost source detail, which is
the exact pathology SPEND THE SOURCE exists to prevent. Do not re-apply it.

The block shipped by accident - it rode along on a deploy made for the article
cache - and was reverted the same morning before any run used it. Bump the
version only when the prompt is measured; a version bump also invalidates every
cached segment.

**Segment length is capped by source availability, not by the prompt.** Of 40
URLs behind short segments, only 12 yielded usable text. Rewriting the extractor
to score containers by prose density (`_best_container`) took that to 20;
the rest are hard paywalls and bot blocks - NYT, WSJ, MarketWatch, Axios, PBS,
FiercePharma, phys.org and Reddit all return 403 or a Cloudflare interstitial to
every non-browser client, including `old.reddit.com` and the `.json` view.
`soup.find("article")` was returning the FIRST `<article>`, which on phys.org,
canarymedia and thehackernews is a related-story card.

## Source Text Is Stored, Never Re-Fetched (2026-09-03)

`Story.article_text` holds the article body, zlib+base64 (~3:1 on prose).
`pipeline/article_cache.py` is the only accessor: `get_article()` for the normal
path, `fetch_only()` + `store_many()` where the fetch runs in a worker thread
(a Session is not thread-safe, and the scorer fetches through a pool).

Three call sites used to fetch the SAME url independently - scorer at 2500
chars, segments at up to 7000, scriptwriter at 800-1200 - and all three threw
the text away. Now: fetched once at `ARTICLE_FETCH_CHARS` (9000), stored, sliced
per caller. `MAX_ATTEMPTS = 2` bounds retries so a hard paywall is not re-fetched
on every run forever.

**Feeds hand us the full article and we were discarding it.** `content:encoded`
was never read. Measured across 225 reachable sources and 1783 entries, **38%
carry a content block materially richer than the summary**: Ars Technica ships
12-word summaries against 163 words of content, DC Rainmaker 45 against 6047,
Barbell Medicine 71 against 4879. `sources/rss.py` now stores the longer of
content and summary as the article body. This is strictly better than an HTTP
re-fetch - free, deterministic, and impossible to block. A body under 400 chars
is NOT stored: a feed blurb is not an article, and storing one would convince
the cache that story was already satisfied and suppress the real fetch.
`summary` is still capped at 1000 chars for prompts, but the untruncated copy is
taken BEFORE the cap (9% of summaries overflowed it and the overflow was lost).

**Re-fetching is reliable; it is availability that is not.** On a random sample
of 60 recent story URLs: 73% usable, 25% empty, 2% match-gate rejection, median
4949 chars. The failures are hard blocks - NYT, WSJ, MarketWatch, Nature, PBS,
Axios, Reuters, CBS, TheHill - not transport, headers or the user-agent (a real
Chrome UA is already sent, and all 10 of a longest-segment sample returned 200
with `_article_matches` accepting 10/10). The documented "only 12 of 40 URLs
yield usable text" was measured on URLs selected FOR having produced short
segments, so it is a biased sample, not the general rate.

**Google News stubs do not need resolving.** `fetch_article_text` already
resolves them internally: on 25 real google-news URLs, fetching the stub and
fetching the resolved publisher URL returned BYTE-IDENTICAL text, 20/25 usable
either way. `Story.resolved_url` (1 row populated, ever) is written only by the
UI click handler and is not part of the fetch path.

## The Cluster Representative Decides What the Listener Hears

When several outlets cover one event, `_cluster_pick_score` chooses which copy is
narrated. It weighed base score and summary length but not whether the article
can be READ, so a hard paywall routinely beat a sibling that ships its full text.
Measured over 134 real duplicate clusters, **25 (19%) picked a story with ZERO
readable source while a sibling had 2500 chars** - NYT over BBC for the Army
Secretary's resignation, NYT over NPR for the government shutdown vote and the
Wendell Berry obituary, Axios over CNBC, PBS over TechCrunch. That is a
two-sentence segment about an event we had six sentences of material for.

A bounded body-length bonus (max 0.25, same magnitude as the summary bonus) fixes
it. Applied to 350 real clusters it moved **13 representatives, all 13 to a story
with MORE source and none to less**, adding 40,380 chars of narratable material.
Only 13 of the 25 flip, which is the point: source availability is a tie-breaker,
not an override, and the other 12 had a genuinely better base score.

The body is already known when dedup runs - feeds supply it at insert and the
scorer's thin-summary pass fetches before the scriptwriter - so this costs
nothing extra.

**This, not the prompt, is why some segments are short.** Of 19 sub-50-word
segments in the 2026-09-03 episodes, **17 had zero article chars and a thin
summary, and ZERO had substantial source the writer failed to use**. Re-fetching
those 17 recovers nothing (0/17): they are NYT x5, WSJ, MarketWatch, PBS,
phys.org x3, highereddive x2, healthcaredive - hard blocks. For a blocked source
with no readable sibling, a short segment is the CORRECT outcome; the fix is to
narrate the sibling when there is one.

`cluster_id`/`cluster_best` are dead columns in production: 0 stories carry one,
because only `_text_dedup_stories` sets them and the scriptwriter calls
`llm_dedup_stories(skip_text_dedup=True)`. `duplicate_of` is the live field.

## Fetching: Impersonate Chrome, and Be Polite About It (2026-09-03)

**A headless browser is NOT needed. Chrome's TLS fingerprint is.** Sending
Chrome's HEADERS over Python's TLS stack is a contradiction bot detection reads
easily. Measured on 18 real URLs that stored no body, httpx-with-browser-headers
vs `curl_cffi` impersonating Chrome:

    curl_cffi recovered 8 domains httpx could not, and lost on none
      nature.com        0 -> 10117      healthcaredive.com  0 -> 8248
      highereddive.com  0 ->  7661      biopharmadive.com   0 -> 4409
      kxan.com          0 ->  4903      nerdwallet.com      0 -> 3667
      yahoo.com         0 ->  2207      wsj.com             0 -> 1278

HTTP/2 alone changed nothing, and neither did a cookie-bearing session that
visited the homepage first - so it is the fingerprint, not the protocol or the
cookies. Selenium/Playwright were considered and rejected on evidence: the
article text is present in the HTML on every one of these, so a browser would
add startup cost and memory for no additional content. `curl_cffi` needs an
IMAGE REBUILD, not just a restart; `_http_get` falls back to httpx on ImportError
so the code is safe to ship before the rebuild.

Only **nytimes.com** stays 403 under every method tried. That is the real block
list, and it has one entry.

**Do not get the IP banned.** Politeness is part of the fetcher, not an
afterthought:
- `_pace()` spaces requests 1.5s per HOST (not globally - unrelated domains must
  still fetch in parallel, which is the point of the pool).
- A 429 puts that host on a **15-minute cooldown** (`note_rate_limited`), and
  `_pace` then raises `HostCoolingDown` without making a request. Repeatedly
  ignoring a publisher's 429 is how a temporary limit becomes a permanent ban.
- `HostCoolingDown` subclasses `TransientFetchError`, so skipping a cooling host
  does NOT spend one of the story's two permanent attempts.

phys.org and pbs.org answer 202/429 under load *we create*: the scorer fetches
through a ThreadPoolExecutor, so eight workers hit one host at once.

## Most "Hard Blocks" Were a Request That Did Not Look Like a Browser

`fetch_article_text` sent **only** a User-Agent. That is itself the bot signal:
a real browser always sends `Accept` and `Accept-Language`. Measured 2026-09-03
against the nine sources behind short segments, minimal headers vs
`browser_headers()`:

| domain | User-Agent only | full browser headers |
|---|---|---|
| wsj.com | 401 | **200, 577 KB** |
| marketwatch.com | 401 | **200, 567 KB** |
| nature.com | 200, 3 KB | **200, 240 KB** |
| healthcaredive.com | 403 | **200, 324 KB** |
| highereddive.com | 403 | **200, 292 KB** |
| axios.com | 403 | **200, 29 KB** |
| nytimes.com | 403 | 403 - a genuine block |

End to end on the nine starved stories: **0/9 usable before, 4/9 after** (WSJ,
MarketWatch x2, Nature at 7543 chars), with **zero regressions** across 16
domains that already worked and one extra recovery (globalcosmeticsnews 0 ->
4861). The documented list of "hard paywalls and bot blocks" was mostly wrong -
only NYT belongs on it.

**202/429/503 are not blocks, and must not spend an attempt.** phys.org and
pbs.org answer that way *under load we create ourselves*: the scorer fetches
thin summaries through a ThreadPoolExecutor, so eight workers hit one host at
once. `TransientFetchError` is raised instead of returning "", and
`article_cache` leaves `article_attempts` untouched so the story is retried on a
later run rather than being permanently stranded over a momentary rate limit.
`_pace()` spaces requests per HOST (1.5s) and not globally, because unrelated
domains must still fetch in parallel - hiding network latency is the whole point
of the pool.

**Structured data is the last resort and often the best one.** When container
scoring and the raw-paragraph fallback both come up under 400 chars,
`_jsonld_article_body()` reads schema.org `articleBody`, which survives on pages
whose visible body is gated or whose markup defeats scoring. PBS ships 7032
characters of it on a story the extractor returned nothing for.

## Storing Page Furniture Is Worse Than Storing Nothing

Once a body is cached it is permanent: it would be narrated as if it were the
article, it satisfies the cache so the real text is never fetched, and it earns
the cluster-pick body bonus - making the junk copy the one the listener hears.
`looks_like_prose()` gates every fetch before it is stored. Measured over 512
real stored bodies it rejects 59 (11.5%) and keeps 100% of every domain that
produces real articles.

Three distinct failure shapes, and they need three different treatments:

- **Nav/consent preamble** ("Skip to main content", cookie banners) sits IN
  FRONT of the article. STRIP it and keep what follows - `strip_furniture()`.
  Rejecting the whole body for it threw away real text: psychologytoday, wwd and
  healthcaredive all open this way and then carry the full piece at 0.98 prose
  density. Only the OPENING window is considered (first third, capped), because
  a fixed window swallows the whole of a short article and its own footer would
  then condemn it.
- **Wrong block entirely** (an advertiser disclosure, a subscribe wall). REJECT;
  the article is not behind it. upgradedpoints.com returns its disclosure for
  every story - 11 identical bodies, all in complete sentences, so neither the
  density nor the words-per-line test sees them. Checked in the opening HALF, or
  an article that merely ends with a disclosure line would be discarded.
- **Stub or nav list** (phys.org's ~158-char block, 29 of them). Caught by a
  400-char floor and a words-per-line floor of 5. Median across stored bodies is
  16.7; every phys.org stub is 3.8 and the lowest value from any domain
  producing real articles is 7.2, so 5 has clear air on both sides.

theverge.com's nav (7.2-12.3 words per line) is deliberately NOT chased: it
overlaps real NPR and Psychology Today articles (9.6, 10.4), and The Verge ships
`content:encoded` so the feed body is stored at insert and the fetch never runs.
Tightening the floor to 10 would reject real articles to fix a case that no
longer arises.

## The Segment Label Pool Was Labelled Against the Wrong Input

`_segment_metric` grades one question: **did the narration carry the specifics
its source offered?** (USED vs OMITTED). Every label predating 2026-09-03 was
assigned when the example contained the SUMMARY ONLY - the article was recorded
as `had_article_context: bool` - so a segment that covers the summary while
dropping the article's specifics was labelled `good`, which is the opposite of
what the metric means.

Re-judged by hand with the article visible, the error is **confined to the
shortest segments**: 5 of 13 decidable cases flipped to `bad` below ~48 words
(38%), and **0 of 16 flipped between 49 and 68 words**. Examples of the flips: a
23-word segment for a strength-training piece that dropped the named coach and
the half-marathon context; a segment on the FBI takedown that never named QTFY,
the identifier in the article's own headline; a TechBBQ segment that replaced
the article's subject (European AI sovereignty) with a generic "human control
over technology"; and a bank-bonus segment that stated the qualifying
requirement and never said what the offer was.

**Rank candidates by short segment DESPITE a long stored article.** A "dropped
specifics" ratio built from missing numbers and proper nouns was tried and is
too noisy - it flags faithful segments whose sources merely contain many
capitalised boilerplate words. Travel-points offers are excluded: they are
deliberately terse under a separate `_is_offer` prompt.

The slice is now exhausted - **1** unlabelled example remains under 48 words -
so the ~14% bad rate is REAL, not sampling bias. New examples accrue daily now
that context is stored, which is what will grow the pool. New judgements carry
`label_source = "opus_segment_ctx"`.

Result: 249 good / 47 bad, `val_minority` 29, **preflight ready**. Segment was
blocked before this pass and is not blocked now.

## Freshness Was Refused for Skew, Not for a Missing Signal

Preflight gates freshness on HAND-VERIFIED errors, because a label derived from
the model's own output measures self-agreement. Reviewing 60 real calls with an
explicit prior moved it from 21 verified errors to 49 and from `ready: false` to
`ready: true`.

**The dominant error is a STALE call against a merely adjacent prior** - the
same false-prior defect as the cross-day `related_to` linking that fired on
generic shared entities. Examples: a food-science appointment ruled stale
against spekboom restoration (shares only "South Africa"); a smartwatch
calorie-accuracy study against a Garmin price deal; Punjab terrorism trials
against Islamabad monsoon flooding; Sydney gang shootings against a newborn
found in a bin; a Postal Service whistleblower against a broad Trump-power
essay. The FRESH direction errs too, but less often: an ICAC hearing on
consecutive days, a Nepal-flood retrospective, a "what happens now" explainer
about an already-reported jury deadlock.

**Nearly half of freshness's apparent errors were the WRONG PRIOR, not the
prompt.** `related_to` becomes `previously_covered_as`, the single field the
decision turns on, and `_cross_day_grouping` took the FIRST passing candidate in
arbitrary DB order on a gate as loose as one distinct shared entity plus one
COMMON one. "Seattle Times and Newsday sue OpenAI" was handed "Tumbler Ridge
mass shooting victims file 30 new lawsuits" as its prior coverage; "Trump drinks
Venezuela's milkshake" was linked on {venezuela}+trump to an Energy Secretary
CNBC interview. Asked whether that is the same event, any judge says no, and the
flag says nothing about freshness.

Now every candidate is scored and the strongest kept, with a shared TITLE WORD
replacing the shared common entity as the weak-branch evidence. Measured on 339
real stories against 2610 days of prior coverage: **51 of 109 links (47%) move
to a better prior and 4 are dropped.** Re-judging the flagged calls against the
corrected prior, **106 of 248 (42.7%) then AGREE with production** - so half the
"freshness is over-firing" signal was input corruption, and optimising the
prompt would have chased a defect that was never in it. Check the INPUT before
blaming the prompt.

Freshness keeps only 42-58% of candidates on every run (104/249, 122/250,
132/308, 132/314 on 2026-09-06). Part of that is junk arriving at the wrong
stage: of 80 exclusions screened, 39 were service/opinion that stage 1 should
have caught (`_is_service_format` now does). The stage a story dies at is the
only signal we have about which rule to fix.

`run_optimization` applies a STRICTER skew guard than `preflight_check` - they
compute slightly different splits, so preflight can say 75.0% while the run
computes 75.2% and refuses. That refusal is free and correct; label a few more
minority examples rather than passing `force=True`.

## Fixing the Wrong Prior Does Not Recover the Story (2026-09-12)

61.8% of cross-day priors describe a SEPARATE story, and 70.4% of the stories
freshness excluded were judged against one. It is tempting to read those as
recoverable episodes. **They are not, and this is the measurement that says so.**

Real candidate batches for 2026-09-10 were run twice through the REAL production
prompt at temperature 0 - arm A with every prior as production had it, arm B
identical except `previously_covered_as` removed wherever the gate judged the
prior SEPARATE:

    treatment (prior removed)   36 of 260 moved STALE -> FRESH   13.8%
    control   (prior kept)      53 of 453 changed verdict         11.7%
    difference                  +2.1pp   95% CI [-3.0, +7.3]

**The control is the finding.** Arm B changes the batch TEXT, so every story in
that batch is perturbed even when its own entry is untouched - 11.7% of them flip
for no reason but that. Against that floor the treatment moves 2.1pp, 0.82 of a
standard error, CI straddling zero. Removing a wrong prior does not measurably
change what freshness decides.

So the prior gate is still worth having - it stops the UI asserting "continuing
coverage" falsely, and it stops the prompt being asked about the wrong event -
but it must NOT be credited with recovering stories. Whatever makes freshness
drop 42-58% of candidates lies somewhere else.

**A control group is what made this readable.** Measured alone, "13.8% of stories
with a corrected prior became FRESH" looks like a result worth shipping. It is
indistinguishable from batch noise.

**Six runs, five VOIDs, and every VOID found a real defect.** The gate was
pre-registered at 70% agreement with production's own recorded decisions:
59.8% (candidate set contained stories production never asked about), 67.2%
(missing `days_covered` and a fabricated coverage block), 67.2% again (which
proved the inputs were not the problem), 68.8% (with the prompt properly
extracted), then a treatment group of ZERO - which exposed that the gate's
verdicts were never persisting, because `_verify_priors` wrote to objects owned
by a different Session.

**The 70% bar was above the physical ceiling, and that was measured rather than
argued.** A fresh temperature-0.7 draw of the production prompt reproduces
production's OWN records only 69.4% of the time, because production samples at
0.7. The replica scored 68.8% on the same population - 0.6pp apart, i.e. at the
ceiling. The threshold is now `measured ceiling - 2pp`. Discovering a bar sits
above what is achievable is not the same as moving it to fit a result; the
interpretation was written down before the ceiling run.

## Most Cross-Day "Previous Coverage" Was a Different Story (2026-09-10)

`related_to` becomes `previously_covered_as`, the single field the freshness
decision turns on. A prior describing a DIFFERENT event does not weaken that
judgement - it asks a different question, and a good story is dropped as stale.

**58.8% of production's priors were a SEPARATE story.** 179 real linked pairs
were sampled across all eight `(shared_entities, title_overlap)` buckets, judged
at temperature 0, and reweighted to the production mix of 6961 links. The
question asked was thread membership - "would a listener who heard the earlier
story recognise this as a continuation?" - and NOT "same event", because a
developing story SHOULD link ("Death toll rises to 93" is not the same event as
the quake but is the same thread) and asking for same-event would condemn exactly
the links the freshness stage exists to catch.

**The direct count over every link is 61.8%, and the stratified estimate held.**
`scripts/verify_all_priors.py` judged all 7395 cross-day links in the database:
**4569 are SEPARATE (61.8%)**, against the 58.8% the 179-pair stratified sample
predicted. So the reweighting was sound and the sample was, if anything, slightly
conservative. By topic the worst are travel_points 75.9%, space_astronomy 74.6%,
technology 72.3%, solar_energy 72.3% and ai_technology 71.9%; world_news is the
lowest of the large topics at 59.3%.

A methodological note worth more than the number. Partway through that pass the
running total read 43.5% and then 50%, and this file was edited to call 58.8% a
probable overestimate caused by bucket clamping. That was wrong: the first two
chunks of ten are not the population, and the rate climbed to 65% over the rest.
It is the SAME error as trusting one draw of a sampled prompt - a partial result
extrapolated as if it were converged - and it was committed to the docs before
the run finished. Wait for the run.

**The judge was validated before it was believed.** 30 pairs were hand-labelled
and written to disk BEFORE any judge output was read: 92.9% agreement. This is
the guard the screening tool lacked when it manufactured 79.3% of its findings,
and the one whose absence made relevance score +0.0pp for months by grading the
model against its own previous answers.

**A deterministic gate was pre-registered, and REJECTED.** Six thresholds over
the two link features were tested against "remove >=50% of SEPARATE while losing
<15% of CONTINUES". Only `shared+title >= 3` met it on the point estimate
(53.1% / 12.8%) - and its bootstrap CI spans both limits, [47.3, 59.9] and
[6.1, 19.7], so the pre-registered answer is that the features do not separate.
They genuinely do not: the (3,0) bucket - most entity overlap, no shared title
word - is 42% SEPARATE and contains "Trump's threat to push ahead on settlement
fund" linked to "Vote on Blanche in Doubt". **More shared entities does not mean
more related.** Note the point estimate alone would have shipped this; the CI is
what stopped it, after six gates were tried.

**The batch form was validated separately, because production batches.** The
92.9% was earned one pair at a time. `pipeline/prior_gate.py` judges 20 at once
to bound cost, so it was measured over the SAME 179 pairs: 91.1% agreement with
the per-pair form and 89.3% against the blind hand labels against per-pair's
92.9%. Substituting a batch for a per-item signature without measuring it is the
documented root cause of every offline win here that failed to reproduce.

The gate **fails OPEN**: no key, a failed call, or anything past `MAX_VERIFY`
leaves the link exactly as it is. Silently unlinking everything would turn every
developing story into a daily repeat, which is the opposite defect and the one
user 1 actually complained about (Himalayan floods, five consecutive days).
Verdicts persist on `Story.related_verified`, so a pair is judged once ever
rather than once per run per listener, and only stories that reach the freshness
stage are ever asked about.

The UI made the same unverified claim - a "continuing coverage" badge on any
`related_to`. It now says that only when verified, and "possible earlier
coverage" when the link has not been judged.

## An Example Must Record What the Model Actually Saw

920 of the first 921 `segment` examples stored `had_article_context: bool` - a
boolean, for the input that most determines what a segment can say. The model
wrote from summary PLUS article; the example recorded summary only. Every DSPy
run on `segment` was therefore tuning a different task than production runs, and
the candidate that wins such a run is the one best at padding a thin summary -
the exact pathology the prompt is meant to remove.

The body is NOT duplicated into the example (that would be ~6KB per row). It
lives once on the story and `_load_examples` rehydrates it in one query, sliced
to the `ctx_chars` production used. Older rows predate that field, so the budget
is recomputed with `segments.context_budget()` - the SAME function production
calls. A hardcoded fallback under-fed exactly the high-value stories the top
tier exists for.

Backfilled: 700/913 (77%) of segment-example stories now have a body, so the
pool is replayable. This is the same defect class as the freshness capture that
stored the prior but not the coverage block, and as grading a candidate against
`output_text` (what production ANSWERED) instead of a label.

## Story -> Audio Mapping Is Exact, Not Inferred

`assemble_chapter` joins segments in story order, so paragraph *i* is story *i*.
The scriptwriter emits `story_para_counts` per chapter and TTS stamps each
sentence with its `para` index, which together give the UI an exact map.

The UI previously rebuilt this by matching sentence vocabulary against story
titles and entities. That mis-assigned whole stories: one stayed highlighted
while the next played, and the play button seeked to a story two rows above.
Both consumers slice `script` differently - TTS splits on any newline and keeps
paragraphs over 30 characters (so a long header like "Now, in Personal Finance
and FIRE." survives and shifts every index by one), while the transcript view
splits on blank lines, keeps anything over 20, and drops the header. Counts are
frame-independent; each consumer applies its own offset. The heuristic remains
as a fallback for episodes generated before these fields existed.
`tests/test_segment_para_mapping.py` guards the one-paragraph-per-segment
invariant the whole scheme rests on.

**Never rebuild TTS's paragraph list from `script`.** `_generate_segment_kokoro`
preprocesses the whole chapter and only then splits and applies its
">30 characters" filter, so the filter sees the EXPANDED text: "Now, in GLP-1 &
Weight Loss." is 28 characters raw but survives as "Now, in G.L.P.-1 & Weight
Loss." at 31. A rebuild from the raw script drops it and shifts every story in
the chapter by one. Derive the paragraph count from `max(sentence.para) + 1`
instead, and accept an offset of only 0 or 1.

Episodes generated before these fields existed were backfilled from
`story_segments` (chapters are the concatenation of segments in story order, so
the map is recoverable exactly) with sentences aligned by cumulative length
under the same preprocessing. Verified: 101/101 stories in the 2026-08-31
episodes had a span whose spoken sentences matched their own narration.

## Per-Story Audio and Share Links

`pipeline/story_audio.py` makes a story's narration a first-class artifact:
`story_span()` locates it inside an episode using the exact map, and
`story_audio_path()` slices a standalone MP3 (cached in `data/story_audio/`).
Nothing is re-synthesised, so a slice always matches what shipped.

- `GET /api/stories/<id>/card` - title, source, segment text, duration. Carries
  no user context by design.
- `GET /api/audio/story/<id>` - the story on its own. ~1.3s to slice, ~2ms cached.

Share links are `#story=<id>` and deliberately omit `user=`. The recipient sees
an OVERLAY on top of their own app, so their active user, theme and text size
are untouched; a rating made from the overlay counts for the viewer. Opening a
link never loads or requires access to the sharing listener's episode, because
the audio is the story's own clip.

**Stage 2 (not built): invert the dependency.** Synthesise each story once and
build episodes by concatenating story audio with cached headers and the four
connectives. That halves TTS when both listeners get the same story - the same
win segment sharing already got for the text - and makes offsets exact by
construction, retiring the paragraph map entirely. Connectives must move OUT of
segment text for this, or a story's audio cannot be reused at a different
position. `story_span`/`story_audio_path` are the seam: only that file changes.

## Episode Length Depends on Feed Yield

URL dedup runs over a 7-day window, so feed yield falls as the corpus fills:
1314 -> 978 -> 532 -> 190 stories across four days, producing a 13.8-minute
episode instead of ~25. Backfill now reaches back **5 days** (`BACKFILL_DAYS`),
newest-first then by score, excluding anything that listener already heard.

The relevance filter compounds a thin day. It once wanted to exclude **69%** of
what reached it; a flat cap was the only guard. Fixed by giving the prompt a
calibration anchor ("10-20% is normal, above a quarter means too strict") and by
telling it which topics the listener subscribed to - niche topics were being read
as evidence of irrelevance. Measured: 69% -> 35% -> **15%** wanted exclusion. The
cap now scales with pool size and logs `MISCALIBRATED` above 50%.

## Developing Stories: Recur Only When the Listener Must Update

Himalayan flood coverage ran **five consecutive days** across both listeners,
including "Desperate rescue attempts CONTINUE in Nepal" and "Death toll
SURPASSES 1,000". The freshness prompt was partly the cause: it listed
**"death toll change"** as an ESCALATION worth marking FRESH.

The test is not "is this new information" but **"would a listener who heard the
earlier coverage have to UPDATE what they understand?"**

- FRESH: something became KNOWN or SETTLED - a suspect identified or arrested, a
  cause determined, a missing person found, a verdict, a resignation, a
  reversal, a new party entering, findings that contradict the earlier account.
  An attack on a public figure is fresh; "suspect identified" the next day is
  fresh too.
- STALE: the story progressed AS EXPECTED - a bigger casualty or case figure,
  rescue/recovery/relief operations under way, "the scale becomes clear",
  "what we know so far", photo essays, live updates, one survivor's story, the
  procedural next step everyone expected.

`days_covered` (from `_days_running()`, entity overlap within a topic across
recent episode dates) is passed to the prompt so the bar rises as a thread ages.
A thread must not appear on consecutive days merely because it is still going.

`_is_continuation()` is the deterministic backstop for what the prompt is asked
to do and does not always do. It only fires once `days_covered >= 1`, so
"Death toll rises to 93" is still a perfectly good FIRST story about a disaster
and becomes a rehash only on the days after.
`tests/test_developing_story_fatigue.py` uses the real shipped headlines.

## An `-ies` Plural Is Not a Bare `s` (2026-09-15)

`normalize_entity` stripped a single trailing 's', so every `-ies` plural landed
one letter short of a real word: **275 entities in the live table** carried a
broken tail - `batterie`, `companie`, `casualtie`, `universitie`,
`vulnerabilitie`, `agencie`, `ovarie`, `galaxie`. None of those ever matches the
real entity, so mentions stop accumulating and preferences key off a name that
does not exist. Capitalised inputs were already safe, which is why surnames like
Mackenzie and Massie survived.

**The rule is NOT an unconditional `-ies` -> `-y`.** "movies" and "calories" are
an `-ie` noun plus s, and the naive rule gives "movy" and "calory"; "series" and
"species" are identical in both numbers and singularising them invents a word.
English gives no morphological signal separating those from "batteries", so they
are LISTED (`_IE_PLURAL_WORDS`, `_NEVER_SINGULAR`) exactly as `_NOT_PLURAL`
lists the `-s` exceptions. My own test caught the ordering bug that turned
"series" into "sery" before it shipped.

**The existing orphan check could not find these.** `merge_unreachable_entities`
asks whether any plausible casing normalises BACK to the canonical, and
"batterie" does - it is reachable, just wrong. It reported 3 merges.
`scripts/fix_ies_plurals.py` carries a hand-reviewed tail map instead, because a
heuristic ("does the `-y` twin exist?") flagged `anthropologie`, which is a
retailer, and spared `ovarie` and `commoditie`. 151 entities corrected.

## Entity Variants: Four Systematic Shapes, and Two Traps (2026-09-15)

A sweep for near-duplicates found 259 mentions split across variants of the same
thing. Four shapes account for nearly all of it, and each is a RULE rather than a
one-off (`scripts/merge_entity_variants.py`):

| shape | example | split |
|---|---|---|
| leading "the" | `the new york times` / `new york times` | 307 mentions, 34 pairs |
| `X of Y` vs `Y X` | `hormuz strait` / `strait of hormuz` | 279 mentions, 16 pairs |
| country variants | `uk` / `united kingdom` / `britain` / `u.k.` | 380 mentions, 4 rows |
| ampersand | `turks & caicos` / `turks and caicos` | 7 mentions |

The existing leading-article strip only fires when the remainder is a known
ALIAS, which is why 34 pairs where the remainder is a known ENTITY survived it.

**Two traps, both caught in the dry run, both would have been wrong:**

- **`X University` is not `University of X`.** Washington University is in St
  Louis and the University of Washington is in Seattle; Miami University is in
  Ohio and the University of Miami is in Florida; York University is in Toronto
  and the University of York is in England. The word-order rule is exactly
  backwards for this class and universities are excluded from it. "The
  University of Manchester" -> "University of Manchester" is fine: that is the
  article rule, not the word-order one.
- **The article changes the meaning of some words.** "the Office" is a sitcom,
  an office is a room; "the West" is a geopolitical bloc. Those are listed.

## Topics Do NOT Need Merging; They Need Subscribers (2026-09-15)

Measured entity-vocabulary overlap between every pair of topics with 20+ recent
stories. **The highest Jaccard is 0.106** (technology / ai_technology), then
us_news / world_news at 0.104. Nothing is close to a merge, and the pairs that
do overlap are ones `GENERIC_PARENT` already handles as narrowings. Do not
propose collapsing topics again without re-running
`scripts/topic_overlap_audit.py`.

**The real loss is in the other direction: 1,097 stories since 09-01 (8.4% of
everything fetched from a subscribed source) were reclassified INTO a topic
nobody subscribes to and therefore never narrated** - after being scored, which
at 0.382 min/story is about 7 hours of LLM time over two weeks.

    entertainment 392   sports 222   gaming 36        <- correctly dropped
    climate_environment 271   space_astronomy 149   electric_vehicles 23

The first group is the system working. The second is 443 stories a listener
plausibly wants: climate_environment is fed largely FROM science_discovery and
solar_energy, which user 1 weights 0.9 and 1.3, and the top-scored recent items
are EPA carbon rules at 1.00 and coal plant extensions at 0.95. Subscribing to
those three topics costs nothing extra to fetch or score - that work is already
being done and thrown away.

## Collapse Synonyms That Split One Subject (2026-09-15)

`battery storage` (128 mentions) and `battery energy storage` (14) are the same
thing, and the split was not cosmetic. On 2026-09-15 the SAME event sat in the
pool twice - "India brings live 8.2 GWh of new battery storage capacity in H1"
and "India adds 8.2 GWh of new BESS capacity in H1" - because dedup and
`_days_running` compare RESOLVED entities and these two never matched.

Merged, with `bess` and the `... system(s)` variants, to 157 mentions.
`energy storage` is deliberately NOT merged: it covers pumped hydro and thermal
too, so it is genuinely the broader concept. The same test applies to any
near-duplicate pair - ask whether one is a SYNONYM or a BROADER term, and only
collapse the synonym.

## A Spelling Choice Is Not a Different Subject (2026-09-03)

The ICE electric-shock-gloves story ran on **08-13 (Wired), 08-24 (Guardian) and
09-03 (PBS)**. `_days_running` compared entity names with `str(e).lower()`, so
"electric-shock gloves" and "electric shock gloves" were different entities, as
were "Immigration and Customs Enforcement" and its "U.S." prefixed spelling.
Overlap collapsed to `{ICE}` - one entity, below the two the function needs - it
returned 0, and `_is_continuation` (which fires only at `days_covered >= 1`)
could not fire either.

Three fixes, all in the resolution layer rather than the caller:
- `normalize_entity` collapses hyphens to spaces, AFTER the alias lookup so a
  hyphenated alias still resolves by its stored spelling. 27 entity groups in
  the live table differed only by hyphenation ("weight-loss drug",
  "open-source ai", "supply-chain attack", "denial-of-service", "gpt-5.6").
- A leading "U.S."/"US"/"the" is stripped as a FALLBACK when the remainder is
  itself a known alias. An exact alias always wins, so "US Treasury" still
  resolves to `us treasury` and "US Open" is left alone.
- `_days_running` resolves entities instead of lowercasing them, and IGNORES
  blocked entities. Blocked names are topic labels and bare subject words - AI,
  cybersecurity, finance, real estate - and 15% of stories carry at least one.
  Counting them let two unrelated cybersecurity stories clear the two-entity bar.

`resolve_entity` is now `lru_cache`d; `_days_running` resolves every candidate
entity against every coverage row, and a miss walks the whole alias table doing
fuzzy comparisons. Staleness is not a new risk - `_load_db_aliases()` already
loads once per process and is never invalidated.

Measured on 422 real candidates against 2740 real coverage rows: the flagged
rate is UNCHANGED (24.6%), but composition improved on both sides. Newly caught:
the Nepal flood thread (symbolic cremations, funerals for the missing). No
longer falsely flagged: nine distinct Trump/policy stories that shared only
generic entities - "Trump Puts Tariffs on Foreign-Made Drones" had been scored a
5-day-running thread because it shared `drones` with an unrelated drone story.

## Dedup: Function Words Are Not Evidence (Cross-Topic Only)

The CROSS-TOPIC branch of `_titles_match` treats three shared "meaningful" words
as a match. Two stories in different topics agreeing on three words is ordinary,
so those words must carry subject matter - and the stop list held articles and
prepositions but no demonstratives, interrogatives or modals. On 2026-09-03 it
merged a caterpillar-hearing study with "These Russian Mathematicians Taught AI
Models How to Talk to Each Other Without Using Words" on exactly
`{how, without, these}`.

**Strip them in that branch ONLY** (`_normalize_title_strict`). Doing it inside
`_normalize_title` was tried first and measurably REGRESSED same-topic dedup:
over 49,180 real same-topic pairs it lost 18 matches and gained 11, and the
losses were genuine duplicates - "Iran fires on Gulf neighbors after US military
strikes" and "U.S. and Iran Exchange Strikes Overnight" share only
`{iran, strike}` once "after" is removed, which fails that branch's ABSOLUTE
`overlap >= 3`. Lowering that threshold to 2 recovered 6 of the 18 while adding
84 new matches; gating the two-word case on title similarity (ratio >= 0.5 or
0.4) was no better. The same-topic threshold was tuned against the looser word
set, and function words were accidentally compensating for it.

Final measurement: **same-topic 0 lost and 0 gained** (byte-identical
behaviour), **cross-topic 8 false positives removed and 0 gained** - dermatology
paired with a wedding bombing, football transfers with a Garmin watch update,
smartwatch calories with an article about talking to children about consent.

## A Feed Can Be Healthy and Still Produce Nothing to Say

`consecutive_empty` catches a feed that returns no ITEMS. It cannot see a feed
that returns items every run where every item is a headline and one line of
summary - which is what the listener actually notices. user 1 flagged three such
segments in EP368 ("Too short, what effects?", "Too short, what's the title
mention of Haitians about, story doesn't mention").

Sources fall into three measurable classes, and the class is visible per story
from `article_text` plus `article_attempts`:

| class | body arrives via | example |
|---|---|---|
| feed-complete | `content:encoded`, no fetch | Hugging Face 100% |
| feed-TEASER | a content block that is NOT the article | Ars Technica, The Verge |
| fetch-ok | fetched successfully | ScienceDaily 86% body from 0% feed |
| fetch-blocked | neither | the nine NYT feeds: 364 stories, 0% body, ~100% thin summary |

**"Ars Technica 98%" was WRONG and is corrected here.** 98% is the rate at
which a content block EXISTS, not the rate at which it is the article. Measured
2026-09-06 against the live pages, median over 5 recent entries: **Ars Technica
0.15 of the page, The Verge 0.10**. Both ship a teaser in `content:encoded`.

That mattered because any non-empty cached body short-circuited `get_article`,
so an 800-char teaser blocked the 6700-char article PERMANENTLY - the fetch
never ran and `article_attempts` stayed 0, so nothing reconsidered it. 288 of
2022 stored bodies (14%) were in that state: Guardian RSS 92, The Verge 56, Ars
24, Phys.org 21. Same defect class as storing page furniture: a body that
satisfies the cache without being the article is worse than no body, because it
also earns the cluster-pick length bonus and becomes the copy the listener
hears. Below `TEASER_CHARS` (1500) we now try once to better it and keep the
longer of the two - 12 of 14 real cases upgraded, 8.7x source text, zero
regressions; the 2 that did not are Reddit and kept their teaser.

**Do not test full-text-ness by comparing content against summary.** That
misses feeds whose body lives in `<description>`. Take the max of both, then
calibrate against the article page once per source; a truncation-marker
heuristic ("Continue reading", ends mid-sentence) was measured and fires on
genuinely-full feeds while missing genuinely-truncated ones.

`pipeline/source_health.check_body_yield()` runs at the end of scoring and
notifies when a source with 8+ recent stories carries a usable body in under 15%
of them. On 2026-09-04 it flags 18 sources; several (WSJ 3/55, MarketWatch 8/60)
are pre-fix numbers that the browser-header and TLS work already improves, and
phys.org 2/185 and pbs.org 1/91 are rate limits rather than blocks.

**The gate is `_no_narratable_source`, and it requires EVIDENCE.** A story is
dropped only when all four hold: we ATTEMPTED a fetch (`article_attempts > 0`),
got under 400 chars, the summary is under 45 words, and `base_score < 0.6`.
Predicting that a fetch would fail is how a working publisher gets silently
dropped, so a story nobody tried is never gated.

The threshold is measured, not chosen: across the four episodes of 2026-09-03
every story user 1 flagged as too short sat at `base_score <= 0.5` (Swiss
inflation 0.50, August jobs 0.40, midterm trades 0.40, Jay Leno 0.50), while
everything worth keeping sat at `>= 0.6` - Gloria Steinem's obituary at 1.00,
Bessent on energy prices 0.60, the Trump drone tariffs 0.60, the Nature and
GLP-1 science 0.80. user 1 wants timely obituaries of significant figures, so the
gate must not take them. At 0.6 it drops 1-7 stories per episode, 0-5% of the
length.

**Coverage is limited by when we fetch, not by the gate.** The scorer only
fetches when a summary is under `THIN_SUMMARY_WORDS` (20), so a story like the
August jobs report - 36-word summary, no body - is never attempted and therefore
never gated. Widening that net to 45 words would cost ~267 extra fetches a day;
most of those stories are never narrated, so it is real added load on
publishers, not merely work moved earlier. Not done: weigh it against the 429s
phys.org and pbs.org already return.

## Why a Story Was Left Out Is Recorded

`UserStoryScore.exclusion_reason` carries the whole funnel: the specific stage-1
predicate (`opinion_or_service`, `listicle_or_service`, `product_review`, ...),
then `llm_relevance`, `identical_title`, `llm_dedup`, and `budget` for stories
that survived everything and lost only to the chapter word budget. Previously the
only record of an exclusion was the story's absence.

`_junk_reason()` replaced a fifteen-clause boolean chain and reports WHICH
predicate fired. Verified against 5456 real stories: **0 drop-decision
mismatches**. Live distribution: opinion_or_service 72, listicle_or_service 35,
product_review 31, content_mill 19, podcast_source 16, promo_deal 15.

## A Source's Declared Topic Is Evidence the Scorer Does Not Have

`better_topic` may NARROW a topic but not WIDEN it into its generic parent.
`GENERIC_PARENT` in `scorer.py` maps homelab, cybersecurity, wearables, gaming
and ai_technology to `technology`, and a reclassification into the parent is
refused.

A Phoronix article is homelab content by virtue of being on Phoronix. The model
sees only a title, reasonably calls "Linux's IO_uring Sees Some Crazy Patches"
technology, and the story lands in the feed of somebody who never asked for it:
**user 2 subscribes to technology but NOT homelab or cybersecurity**, and thumbed
down io_uring patches and an Ubuntu installer bug on 2026-09-12 for exactly this
reason.

Measured since 08-25: **homelab -> technology was 141 moves, the fourth largest
reclassification in the system**, taking 26 of Phoronix's 27 stories,
ServeTheHome 33/69, XDA 20/29, HowToGeek 20/30. 12% of user 2's narrated
technology stories arrived from a niche topic she never subscribed to.

It was also hollowing out homelab itself: every editorial source drained into
technology while the Reddit feeds stayed put (r/selfhosted 353 of 421), which is
why the topic still looked Reddit-dominated after four good sources were added.

Only widening is blocked. `technology -> ai_technology`, the single largest move
at 275, is a NARROWING and still allowed, as is `homelab -> entertainment` for a
HowToGeek piece about Netflix.

## Validate a Routing Judgement With a SECOND Model Family (2026-09-14)

The health-cluster `GENERIC_PARENT` additions rest on judging 39 real stories.
Gemma made the original routing decisions in production, so asking Gemma whether
they were right is the self-agreement circularity that made relevance score
+0.0pp for months. Three runs, deliberately:

    Gemma :9931, source topic always option A       35 source / 3 generic / 1 ?
    Gemma :9931, options PRESENTED IN REVERSE       0 of 37 decided answers
                                                    flipped -> no position bias
    qwen3.8:27b-mlx :11434, order randomised        agrees on every decided item

**Zero disagreements across two model families and three presentations.** Hand
labels were written to disk BEFORE any judge output was read and scored 94.9%
against that consensus - the guard this project's screening tool lacked when it
manufactured 79.3% of its findings.

Result: the guard correctly keeps 35 of 39 and wrongly holds 4 (a Baker's cyst
explainer, sunscreen and skin cancer, peanut allergies, marriage vs heart
disease). Shipped, because the costs are asymmetric: a wrongly-held story is
still narrated, just under a slightly-off chapter heading, and both listeners
subscribe to all four topics - while a wrongly-widened story drains an
already-starved topic into one carrying 228 stories a week.

**The interesting part is that Gemma contradicts itself.** It routed these into
longevity_health in production and puts 35 of 39 back in the source topic when
asked directly with both options named. The model is not wrong about the topic;
it is wrong because of how the scorer asks it. Same shape as "the batch is the
problem, not the prompt" - a routing error is worth checking against a direct
question before anyone edits the scoring prompt.

A note on the position control: presenting the correct answer as A every time
would have made the whole run worthless, and a full swap is cheaper and stricter
than randomisation because it tests every item both ways.

## Source Count Is Not Supply, and a Dead Blog Still Counts (2026-09-14)

Personalisation is supply-limited, and the thin topics look served because the
UI counts sources. `parenting_family` lists seven and reads as covered; one has
been dead since March, two yield nothing, and the topic produces 18 stories a
week against user 2's 1.5 weight.

**Every zero-yield source is a healthy fetch.** All 31 enabled sources in
subscribed topics that produced nothing in 30 days returned HTTP 200 with a
well-formed feed. Not one was a fetcher, header, TLS or parsing problem. So no
fetch-level signal could ever have found them, and `consecutive_empty` sat at 0
throughout. The discriminating evidence is the age of the newest entry the feed
OFFERS, which the aggregator now records on `Source.newest_entry_at` at no
request cost. The two populations separate with clear air between them:

    still publishing   Precision Nutrition 17d, Adventure Journal 19d,
                       WunderTech 30d, Wirecutter Camping 35d,
                       Barbell Medicine 36d, Mad Fientist 40d
    publisher stopped  Stronger By Science 95d, Electrek Solar 114d,
                       Mr. Money Mustache 151d, InsideTracker 168d,
                       Parenting Science 171d, Karpathy 214d, Mark Manson 262d,
                       Sleep Foundation 293d, Breaking Muscle 559d,
                       Chip Huyen 607d

`check_stale_publishers()` reports at 90 days and recommends disabling at 180.
Five sources past 180 were retired with the reason recorded on the row.

**Some topics are genuinely supply-limited and no source fixes them.** This was
measured, so it should not be re-searched. Candidate feeds were fetched and
scored on their 72h INGESTION WINDOW, not their front page:

| candidate | in 72h window | verdict |
|---|---|---|
| Google News GLP-1 (brands) | **20 unique** | SHIPPED - topic had 9 a WEEK |
| Google News parenting x3 | 0-1 | all three worse than nothing |
| Psychology Today parenting | 404 | the topic feed does not exist |
| Child Mind Institute | 0 (newest 12d) | alive, a trickle |
| Fatherly / Motherly | 0 (4d, 5d) | alive, slow |
| NPR Family | 8 | NOT parenting - measles, ChatGPT, longevity |
| T-Nation | 7 | a community forum; top post was a steroid cycle |
| Men's Health Fitness | 0 (newest 3d) | just outside the window |
| MedPage Endocrinology | 3 | bleeds - CDC budgets, patient billing |

The parenting queries fail in an instructive way: `"parenting strategy"` matched
"Goshen Community Schools hold parenting strategy summit", and `"child
development"` matched India's Women & Child Development Minister. Narrow exact
phrases select for local-news filler that happens to contain the phrase, which
is the opposite of what a niche topic needs. The queries that work are BROAD
subject terms plus NEGATIVE commerce terms - that is what makes Sexual Wellness
154/30d and Fertility 166/30d.

**Prefer under-filtering at the source.** A tightened GLP-1 query was measured
head to head: it removed 3 junk items (a shopper summit, a celebrity item, an
ad) and also 2 real stories (a Taiwan regulatory fine, an Australian trend
piece), 16 against 20. The light query shipped. Supply is this topic's binding
constraint, stage 1 and relevance already exist to drop promo and celebrity
content, and a story that never enters the pool cannot be recovered downstream
while an extra junk item can.

## Score a Feed's INGESTION WINDOW, Not Its Front Page

When evaluating a candidate source, score the entries that fall inside the 72h
window `fetch_rss` actually admits - not the feed's 20 most recent items.

Liliputing was added on 2026-09-11 on a measured 0.50 median / 0.53 mean, the
best of four candidates. It then produced only "News Roundup" digests, because
its feed carries 20 entries but just **two** inside the window, and both are
digests. Its score was earned by articles production never sees. Phoronix, by
contrast, puts 28 of 32 entries inside the window and is the best performer of
the four at 0.46 mean.

The same window discipline applied to three sources that had been disabled with
no recorded reason: Healthcare IT News 0.70 median / 0.77 mean (best in its
topic), MobiHealthNews 0.55, and Endpoints News 0.10 - the last left OFF despite
having the MOST volume of the three, because it is pharma trade news. **Volume is
not supply.**

## A Source Producing Nothing Raises Nothing

`consecutive_empty` counts feeds that return no ITEMS, and every silent-failure
case found on 2026-09-11 returned plenty. `source_health.check_zero_yield()` runs
after scoring and reports the CAUSE, because the cause is the whole value:

  Docker Blog     1 story ever. `filter_keywords` written when the blog was about
                  containers and compose; Docker now publishes about agents and
                  hardened images, so 9 of 10 posts were dropped by a filter that
                  looked perfectly healthy.
  OpenAI News     0 stories - a duplicate of OpenAI Blog, which wins URL dedup.
  Electrek (EV)   0 stories - its topic is subscribed by NO user, so
                  `active_sources` never selects it.
  Guardian x5     0 stories - GUARDIAN_API_KEY was unset, and a missing key is
                  deliberately NOT counted as a fetch failure, so the only trace
                  was a log line nobody reads. FIXED 2026-09-14.

**The Guardian key had TWO things wrong, and the second would have wasted the
first.** `compose.yaml` whitelists environment variables explicitly, so
`GUARDIAN_API_KEY` set in `.env` reached nothing - the container never saw it.
Anyone setting the key and testing it would have watched it fail for a reason
that has nothing to do with the key. Any new env var needs a line in BOTH files.

Now keyed, these are the best narratable-text sources in the system: **68 stories
in the 72h window, 68 of them carrying full article text, median ~4,500
chars** - environment 10, science 4, technology 15, us-news 20, world 19.
Compare that to the ~73% body rate of a general HTTP fetch, with no blocking
risk at all because it is an official API. `bodyText` lands in `article_text`,
NOT `content` - reading the wrong field makes a perfect source look empty.

**A low keyword pass rate alone is NOT a fault.** STAT News (GLP-1) passes 0 of
20 entries on a normal day and has 73 stories, because the filter exists to pull
GLP-1 items out of a general health feed. The first version of this check
reported 87 sources and was useless; gating on "produced nothing AND is not
merely a quiet publisher" brings it to 14 real ones.

## Topic Routing

`us_news`/`world_news`/`local_news` are GEOGRAPHIC buckets. 249 entities carry
one as `home_topic`, so entity voting used to decide geography - a US politics
story mentioning Israel was moved to world_news. Entity home_topics can no longer
move a story into or out of a geographic bucket.

## UI: Rated-State Contrast

The now-playing story row is tinted `rgba(76,175,80,0.15)`. Any "you rated this" fill must be
**opaque** - a translucent green composites with that tint into contrast 1.35 and becomes
invisible exactly when the user is most likely to rate. This shipped twice (chips, then thumbs).
`tests/test_ui_rated_state_contrast.py` guards it for both components.

Ratings paint only after the server confirms (that is the only proof they persisted); give
instant tap feedback with a separate `pending` state instead of an optimistic write, and surface
failures - a POST missing `user_id` returns 400 and was previously swallowed.

**Keep expensive work out of the playback render path.** `ScriptPreview` re-renders on every
`timeupdate` (~4x/second). The paragraph-to-story matching used to run inside its render body, so
the browser re-split every chapter, re-normalised every word and rebuilt a Set per paragraph four
times a second across the whole episode. On a phone that saturates the main thread, which starves
promise callbacks: a thumbs-up POST returned in milliseconds but its state update did not paint
for tens of seconds, which reads as a dead button. Measured server-side at 3ms including during an
active audio stream, so the backend was never involved. `computeChapterLayout` is memoised on
`script`; `StoryFeedbackButtons` and `RatedChips` are `React.memo`.

The pending state must BRIGHTEN, not dim. Dimming to 0.4 and scaling down reads as "disabled"
rather than "pressed", which is why a registered tap looked like no tap at all.

## Implicit Signal: Listens and Skips

`/api/episodes/<id>/story-listened` fires at >50% heard and applies a gentle
positive preference (source +0.002, entity/concept +0.001). Skips were dropped
entirely, which threw away the most abundant negative signal we have - a
listener skips several stories an episode but rarely leaves a thumbs-down.

`/api/episodes/<id>/story-skipped` records the other half. Three kinds, and they
are NOT equal evidence:

- `button`  - pressed "Next story" in the sticky player. The clearest statement
              short of a thumbs-down. Full weight.
- `bailout` - was inside the story (>=3s heard) and seeked FORWARD out of it
              before the quarter mark. Full weight.
- `jumped`  - leapt clean over it to reach something further down. HALF weight,
              and HELD until they prove they are not coming back: confirmed
              after 20s past the landing point, cancelled if they seek back
              before where they landed. They may never have seen what they
              passed.

Full weight is twice the implicit-listen magnitude, ~1/25th of a thumbs-down.

- Forward jumps only - seeking backward is a replay, positive if anything.
- The 3s floor is what excludes the resume-on-load seek; a story merely passed
  over becomes a `jumped` candidate rather than a bail-out.
- The story they jumped INTO is never a skip - it is what they wanted.
- Cancellation compares against WHERE THEY LANDED, not the start of the earliest
  skipped story: seeking back into that story leaves you past its own start, so
  the cancel would never fire.
- `tests/test_skip_signal.py` pulls the real predicate out of `index.html` and
  runs scenarios through node, so loosening the rule fails the test rather than
  merely rewording it.

## Admin Roles

`is_admin` boolean on User model. First user is admin by default. `require_admin` decorator on write endpoints for sources, entities, topics, user management, settings import. Non-admins can rate stories, flag, change own settings, view sources/entities read-only. System and Prompts tabs are admin-only.

## TTS Speech Correctness

`_preprocess_for_tts` is the deterministic backstop for everything the model is
asked to do but does not always do.

- **Numbers**: rules existed for millions and billions only, so comma-grouped
  thousands reached Kokoro intact - 38 of 900 shipped segments carried one
  ("400,000 students", "5,794 cases"). `_spell_integer` now covers them. Bare
  years have no comma and are deliberately untouched.
- **Defanged indicators**: security feeds write `213[.]139[.]77[.]109`, read out
  bracket by bracket. Restored and spoken as "213 dot 139 dot ...".
- **URLs**: reduced to their domain. A listener cannot act on a spoken path.
- **Pronunciations**: `PRONUNCIATION_FIXES`. Audit with
  `scripts/check_pronunciations.py`, which must build the G2P **with the espeak
  fallback**, exactly as KPipeline does. Without it every name outside misaki's
  lexicon returns a "?" marker and the output looks catastrophically broken -
  "Spotify", "Putin" and "Brian" all appear unpronounceable, and they are fine.
  Real defects found this way: "Bloomberg" -> blˈumɜɹɡ (the b is dropped),
  "Amodei" -> "AM-oh-dye", "Mangione" -> "man-GY-oh-nee", "Supermicro" ->
  "super-MY-crow".

## Memory & Swap

Both LLM and podbrief containers have `memswap_limit` set equal to `mem_limit` to disable swap. On cgroup v2 (Ubuntu 22.04+), `deploy.resources.limits.memory` does NOT restrict swap - use service-level `mem_limit` + `memswap_limit` instead. The `mem_swappiness` option is silently ignored on cgroup v2.

The LLM process uses `--load-mode mmap+mlock` to lock the model file in RAM (~14GB). Without swap disabled, KV cache and allocator metadata (~4-5GB) can be paged out, degrading inference speed.

The podbrief container sets `MALLOC_ARENA_MAX=4` to prevent glibc malloc arena bloat. Without this, pipeline scoring threads create ~100 x 64MB arenas that are never returned to the OS, causing the container to balloon from ~60MB to 12+GB.

**IMPORTANT**: `docker compose restart` does NOT apply compose.yaml changes. Use `docker compose up -d --force-recreate <service>` to apply memory limits, environment variables, or other compose changes. Verify with `cat /sys/fs/cgroup/system.slice/docker-$(docker inspect <container> --format '{{.Id}}').scope/memory.swap.max`.

## Pipeline Duration & Throughput

**Segment generation is sequential, and should stay that way.** llama.cpp runs
with `--parallel 2`, so concurrency looks free. Measured against the real
server it is not: 4 segments took 142s sequentially and 151s with two workers
(0.94x). Gemma is CPU-bound (`-t 10 -tb 12`) and the two slots share the same
cores, so each request runs at half speed and throughput is unchanged.
`--parallel` helps when the bottleneck is latency, not when the cores are
saturated. If revisited, parallelise the ARTICLE FETCH (network-bound), not the
generation.

**Scoring dominates the run, not segments.** A 250-story day is ~13 batches at
~360s = ~78 minutes before scripting even starts. Optimising segment cost has a
smaller ceiling than it appears.

## Morning and Afternoon Are Not the Variable; Time Since the Last FETCH Is

Measured over 40 real runs, 2026-09-05 to 09-14. The pipeline turns out to be
almost perfectly linear, which is the useful part:

    scoring    0.382 min per NEW story    sd 0.040  (CV 10%)
    scripting  1.107 min per POOL story   sd 0.219

So `total ~= 0.382*new + 1.107*pool + ~10`. Everything else is a consequence.

**Afternoon runs are longer because more news was PUBLISHED since the previous
fetch, not because of the hour.** Two separate mechanisms:

- **Run order.** user 2's run is queued behind user 1's and starts the moment his
  finishes - her gap to the previous run is 0.0-1.6h on nearly every run, against
  user 1's 2.4-10.9h. She fetches only the delta, so her runs are roughly half as
  long. This is an artifact of serialisation, not of her settings.
- **Publication rate by hour.** user 1's morning run covers a long, quiet
  overnight window; his afternoon run covers a shorter, much busier business-day
  window. EP410 spanned 10.3 overnight hours for 225 new stories (22/h); EP412
  spanned 4.5 midday hours for 408 (91/h). The rate is noisy - EP398 managed
  59/h over a morning gap - so treat this as two regimes, not a formula.

**Sequence-aware estimation is barely worth it on its own.** Backtested over 28
runs, taking the max of the last three runs OF THE SAME SEQUENCE instead of any
sequence moves MAE from 75 to 69 minutes and leaves the same 7 under-estimates.
The split is real (seq0 mean 130 min, seq1 mean 183) but the estimator's error is
dominated by something else.

| estimator | MAE | under-estimates | worst |
|---|---|---|---|
| current: max of last 3, any sequence | 75 min | 7 of 34 | -82 min |
| max of last 3, same sequence | 69 min | 7 of 28 | -69 min |
| linear: `0.382*new + 1.107*pool + 10` | **15 min** | 18 of 40 | -56 min |

**The linear model is 5x more accurate and cannot schedule a start**, because
`new` and `pool` are not known until the run has fetched and scored. It is
unbiased (mean error +1 min) rather than conservative, so it under-estimates
about half the time and would need a margin before anything depended on it. What
it CAN do is drive an accurate "ready by" once the fetch is done - the fetch
takes 0.5 min, so `new` is known 30 seconds in.

To predict a start time properly, the thing to model is `new`, from the gap since
the last fetch and the publication rate for those hours. Not built.

**A conservative estimate is currently load-bearing, so do not "fix" it
casually.** user 1's estimate sits at the 300-minute cap because it inherits an
afternoon outlier, which starts his morning run at 01:30 for a run that takes
~160. That over-estimate is what leaves room for user 2's serialised run to finish
before her 08:15 target. Making the estimate accurate would start him later and
REMOVE that headroom. Fix the capacity question and the estimator together, or
neither.

**The duration estimate is a high-water mark, not a mean.** `_estimate_pipeline_duration`
takes the WORST of the three most recent runs plus 15%. A mean lags a step
change and the two errors are not symmetric: finishing early costs nothing,
finishing late means the episode is not there. Durations went 46 -> 175 minutes
in two days (bigger segment context, more chapters, no cache reuse after a
prompt version bump) and a mean would have started the next run ~90 minutes too
late.

Scheduled runs are serialised (`_generation_running()`), so two listeners'
desired-by times must be far enough apart to fit two full runs. At ~200 minutes
each they no longer are - watch this when durations climb.

## Scheduling

Per-user from ScheduledRun table (NOT env vars). Desired-by timing with duration estimation. Scheduler in app.py runs every minute. Recovery runs synchronously at startup.
