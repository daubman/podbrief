# Prompt Optimization with DSPy

Technical reference for PodBrief's automated prompt optimization system.

## Overview

PodBrief's pipeline makes 5 distinct LLM calls per episode: scoring/enrichment, freshness checking, relevance filtering, duplicate detection, and chapter writing. All 5 run on a local Gemma 4 26B model via llama.cpp with JSON Schema grammar enforcement.

The prompts for these calls were originally hand-tuned. DSPy automates the process of finding better instructions and few-shot examples by:

1. Collecting every LLM call's input and output as a training example
2. Labeling examples as "good" or "bad" via user feedback (thumbs up/down, flags) and manual admin review
3. Running MIPROv2 optimization to rewrite prompt instructions and select few-shot demonstrations
4. Evaluating the optimized prompt against a validation set
5. Optionally deploying the optimized prompt (with rollback if quality regresses)

DSPy was chosen over manual prompt engineering alone because it systematically tests instruction variants against labeled data, producing measurable accuracy improvements. It was chosen over fine-tuning because the local Gemma model lacks LoRA infrastructure, and the optimization loop (collect examples, optimize, deploy, monitor) runs entirely in-process without external training jobs.

## Architecture

```
Pipeline Run
    |
    v
LLM Call (scorer/freshness/relevance/chapter/dedup)
    |
    +--> llm_logger.log_llm_call() --> LLMExample table (unlabeled)
    |
    v
User Feedback (thumbs up/down, flags)
    |
    +--> backfill_label() --> LLMExample.label = "good"/"bad"
    |
    v
Auto-Optimizer (scheduled) or Admin (manual trigger)
    |
    +--> dspy_optimize.run_optimization()
    |        |
    |        +--> Load labeled examples from DB
    |        +--> Split 75/25 train/val
    |        +--> Evaluate baseline accuracy on val set
    |        +--> Run MIPROv2 (Claude Sonnet 5) or BootstrapFewShot (local Gemma)
    |        +--> Evaluate optimized accuracy on val set
    |        +--> Store results in PromptConfig + OptimizationRun
    |
    v
prompt_manager.get_prompt()
    |
    +--> If PromptConfig.enabled: return optimized instruction
    +--> Else: return baseline prompt (no change to pipeline)
```

Key files:

- `pipeline/dspy_optimize.py` - DSPy signatures, metrics, optimization runner
- `pipeline/auto_optimizer.py` - Scheduled triggers, approval gates, regression detection
- `pipeline/llm_logger.py` - Async LLM call capture
- `pipeline/prompt_manager.py` - Runtime prompt selection with caching
- `routes/prompts.py` - Admin API for the Prompts tab
- `routes/ratings.py` - Feedback backfill (lines 252-272)
- `models/db.py` - LLMExample, PromptConfig, OptimizationRun tables

## Pipeline Prompts

### 1. Scorer / Enrichment (`scorer`)

**What it does**: Scores each story 0.0-1.0 for newsworthiness, extracts 4-6 named entities, writes a clean 1-2 sentence summary, detects in-batch duplicates, suggests topic reclassification, identifies secondary topics, and discovers entity relationships.

**Prompt location**: `pipeline/scorer.py` around line 283.

**Current status**: Enabled, optimized. Baseline 60% to 68% accuracy.

The scorer prompt is the most complex - it asks the LLM to do 7 things per story in one call. The baseline DSPy signature instruction is generic ("Rate each story's newsworthiness..."), but the actual pipeline prompt is much more detailed with specific rules about entity extraction depth, summary quality, duplicate semantics, and topic reclassification categories. DSPy's optimization didn't substantially rewrite the instruction for this one - it kept the original signature text but selected 2 few-shot examples that demonstrated good scoring behavior.

**Example counts**: 379 total (135 good, 167 bad, 77 unlabeled)

### 2. Freshness Check (`freshness`)

**What it does**: Given a candidate story and previous episode coverage, determines if the story is FRESH (genuinely new development) or STALE (rehash of already-covered content).

**Prompt location**: `pipeline/scriptwriter.py` around line 1096.

**Current status**: Enabled, optimized. Baseline 64% to 80% accuracy - the largest improvement.

DSPy rewrote the freshness instruction substantially. The baseline was a brief "Determine if a news story represents genuinely new information or is a rehash." MIPROv2 expanded this into a detailed persona-based instruction that frames the task as a news editor at a major organization, adds an explicit analysis framework (Entity Matching, Information Novelty, Temporal Context), defines specific FRESH/STALE criteria, and adds a note about credibility consequences. No few-shot examples were selected - the improved instruction alone drove the 16 percentage point gain.

**Example counts**: 726 total (412 good, 40 bad, 274 unlabeled)

### 3. Relevance Filter (`relevance`)

**What it does**: Evaluates stories against exclusion criteria (promotional content, foreign domestic issues, celebrity gossip, thin self-help, medical oddities) and returns indices to exclude.

**Prompt location**: `pipeline/scriptwriter.py` around line 700.

**Current status**: Enabled, optimized. Baseline 76% to 80% accuracy.

MIPROv2 restructured the relevance instruction with clearer "Core Filtering Principles" sections, added an explicit "Evaluation Process" with 4 diagnostic questions, and selected 2 few-shot examples - one excluding a niche trade publication (QXO naming an executive), one excluding a foreign domestic story (King of Norway's health).

**Example counts**: 309 total (134 good, 167 bad, 8 unlabeled)

### 4. Chapter Writing (`chapter`)

**What it does**: Writes podcast prose from story summaries and article text. This is the only free-text generation call - all others produce structured JSON.

**Prompt location**: `pipeline/scriptwriter.py` around line 1435 (user prompt) and lines 15-80 (system prompt `CHAPTER_SYSTEM`).

**Current status**: Not enabled. Optimization produced no improvement (78% to 78%).

The chapter prompt is by far the longest and most detailed, with extensive style rules, attribution rotation, specificity requirements, skip criteria, and organization guidelines. See the "Chapter Writing Challenge" section below for why DSPy struggles here.

**Example counts**: 365 total (175 good, 88 bad, 102 unlabeled). Labels improved by LLM-as-judge (Claude Haiku) which re-evaluated and corrected 44 heuristic labels.

### 5. Duplicate Detection (`dedup`)

**What it does**: Compares pairs of stories to determine if they cover the exact same event.

**Example counts**: 490 total (100 good, 182 bad, 208 unlabeled). Bad examples sourced from: 5 manually identified over-aggressive dedup pairs (different events sharing only a common entity like "Iran" or "OpenAI"), plus 177 cross-topic duplicate pairs (stories with `duplicate_of` set but different topics, which are suspicious over-groupings).

## Example Collection

### Automatic Logging

Every LLM call in the pipeline is logged via `llm_logger.log_llm_call()`. The logger:

1. Hashes the input for dedup
2. Queues the entry (prompt_key, input, output, story IDs, episode date, user ID, metadata)
3. Flushes to the `llm_examples` table in batches of 10 or every 5 seconds
4. Runs async in a background thread to avoid slowing the pipeline

Each prompt key captures different input formats:
- **scorer**: `{title, summary, topic, source}` per story
- **freshness**: Full freshness prompt with coverage context and candidate list
- **relevance**: Full relevance prompt with story list
- **chapter**: Chapter user prompt (story blocks, word target, already-covered list)
- **dedup**: Currently unused for optimization

### Label Backfill from User Feedback

When a user rates a story (thumbs up/down) or flags it with a category, the system backfills labels onto the corresponding LLM examples. This happens in `routes/ratings.py` lines 252-272.

**Rating mapping**:
- Thumbs up (+1) -> labels matching examples as "good"
- Thumbs down (-1) -> labels matching examples as "bad"

**Flag category routing** (defined in `auto_optimizer.py` `FLAG_TO_PROMPT`):

| Flag Category | Prompt Key | What it means |
|---|---|---|
| `dupe` | dedup | Story was a duplicate that should have been caught |
| `wrong_topic` | scorer | Story was assigned to the wrong topic |
| `ad` | relevance | Story was an ad/promotional content |
| `irrelevant` | relevance | Story was not relevant to the listener |
| `celebrity` | relevance | Story was celebrity gossip |
| `not_news` | relevance | Story was not real news |
| `stale` | freshness | Story was a rehash of previous coverage |
| `garbled` | chapter | Chapter text was garbled or low quality |

The backfill finds recent LLMExample rows (up to 200) that contain the flagged story's ID in their `story_ids` JSON array, then sets `label="bad"` and `label_source="flag_{category}"`.

### Current Example Counts (Production)

| Prompt Key | Total | Good | Bad | Unlabeled |
|---|---|---|---|---|
| scorer | 379 | 135 | 167 | 77 |
| freshness | 726 | 412 | 40 | 274 |
| relevance | 309 | 134 | 167 | 8 |
| chapter | 174 | 31 | 41 | 102 |
| dedup | 308 | 100 | 0 | 208 |

## DSPy Signatures and Metrics

### Signatures

Each prompt has a DSPy `Signature` class that defines the input/output schema. These are defined in `_build_signatures()` in `dspy_optimize.py`.

**ScoreStory**:
```
Inputs: story_title, story_summary, story_topic, story_source
Output: analysis (JSON with score, entities, better_topic)
```

**CheckFreshness**:
```
Inputs: story_title, story_entities, previous_coverage
Output: judgment (JSON with fresh boolean, reasoning)
```

**FilterRelevance**:
```
Inputs: story_title, story_topic, story_source, listener_location
Output: judgment (JSON with exclude boolean, reason)
```

**CheckDuplicate**:
```
Inputs: story_a_title, story_b_title, story_a_topic, story_b_topic
Output: judgment (JSON with duplicate boolean, reasoning)
```

**WriteChapter**:
```
Inputs: chapter_info
Output: quality_assessment (JSON with coverage_complete, n_stories_covered, has_filler, has_hallucination)
```

### Metrics

Each signature has a corresponding metric function that DSPy uses to evaluate whether a prediction is "correct."

**Scorer metric** (`_scorer_metric`): Uses the label directly. If the example was labeled "good," the prediction must score >= 0.45. If labeled "bad," it must score <= 0.45. This is a proxy - it doesn't measure entity extraction or summary quality, only whether the model agrees the story is newsworthy or not.

**Freshness metric** (`_freshness_metric`): Exact match on the `fresh` boolean. The prediction's fresh/stale judgment must match the labeled example's judgment. Straightforward and effective - this is why freshness optimization showed the biggest gain.

**Relevance metric** (`_relevance_metric`): Exact match on the `exclude` boolean. Same logic as freshness - binary classification is easy to measure.

**Dedup metric** (`_dedup_metric`): Exact match on the `duplicate` boolean. Not yet used in practice.

**Chapter metric** (`_chapter_metric` + `llm_judge_chapter`): Uses a two-tier approach. Fast path: for labeled examples, checks `coverage_complete` and `has_hallucination` flags. Full evaluation: calls `llm_judge_chapter()` which uses Claude Sonnet 5 as an external judge, scoring 4 dimensions (coverage 0.35, faithfulness 0.30, quality 0.20, flow 0.15) on a 0-10 rubric. The judge runs via `dspy.context(lm=judge_lm)` to isolate it from the task model. The `/api/prompts/judge-chapters` endpoint batch-evaluates and re-labels existing examples using the judge.

### Why Binary Metrics Work (and Where They Don't)

The freshness and relevance prompts are binary classification tasks (fresh/stale, include/exclude). DSPy's optimization is well-suited for these because:
- The metric is unambiguous
- Examples clearly demonstrate correct behavior
- MIPROv2 can generate instructions that improve decision boundaries

The scorer prompt is partially amenable because the newsworthy/not-newsworthy score threshold creates a binary signal, even though the actual output is much richer.

The chapter writing prompt is not amenable because:
- There's no ground truth for "good prose"
- The metric relies on self-assessment
- The quality criteria (no filler, no hallucination, complete coverage) are subjective
- Two very different chapter texts can both be "correct"

## Optimization Process

### How MIPROv2 Works

MIPROv2 (Multi-prompt Instruction Proposal Optimizer v2) is DSPy's main optimization algorithm. When an Anthropic API key is available (used for all production runs), the process is:

1. **Baseline evaluation**: Run the unoptimized `dspy.Predict(signature)` on the validation set
2. **Instruction proposal**: MIPROv2 generates candidate instruction rewrites using Claude Sonnet 5
3. **Few-shot selection**: It selects demonstrations from the training set that are most informative
4. **Trial evaluation**: Each candidate (instruction + few-shots) is evaluated on the validation set
5. **Best selection**: The combination with highest metric score wins

The `auto="light"` setting runs approximately 13 trials with `num_threads=1` (serial to avoid overloading the API). Each trial generates a new instruction variant and evaluates it.

**Fallback**: If MIPROv2 fails or no API key exists, the system falls back to `BootstrapFewShot`, which only selects few-shot examples (no instruction rewriting). This runs locally on Gemma but produces smaller improvements.

### What MIPROv2 Produces

The output is stored in `PromptConfig`:
- `optimized_prompt`: The rewritten instruction text (replaces the signature's docstring)
- `optimized_few_shots`: A list of input/output demonstrations (0-2 examples)
- `accuracy_baseline` and `accuracy_optimized`: Before/after metrics on the validation set

The optimizer also stores `previous_prompt`, `previous_few_shots`, and `previous_accuracy` for rollback.

### Data Split

Examples are split 75/25 train/validation, **stratified by label and shuffled with a fixed seed (42)**. Both classes are shuffled independently, then 25% of each is taken for validation, so train and validation preserve the good/bad ratio. Up to 100 labeled examples are loaded per run. A run fails outright if the validation set has fewer than 5 examples.

**Why stratification matters here.** Examples are written to `llm_examples` in label-grouped batches (a backfill pass labels a block of stories "good", a curation pass labels a block "bad"). A naive time-ordered split therefore produced *single-class* validation sets, where "always guess the majority" scores 100% and the reported accuracy carries no information at all. Every optimization run completed before this fix was scored that way:

| Prompt | Validation set as split | Trivial "always majority" score |
|---|---|---|
| scorer | 25 good, 0 bad | 100% |
| freshness | 25 good, 0 bad | 100% |
| relevance | 0 good, 25 bad | 100% |

So the historical "relevance 76% -> 80%" only means the candidate excluded 80% of stories, not that it excluded the right ones. Treat every number in the Results table below as unverified until the prompt is re-run under the stratified split.

### Trivial Baseline and the Preflight Gate

Every run now computes `trivial_baseline = max(val_good, val_bad) / len(valset)` and logs it. Two guards use it:

1. **Preflight gate (before any paid call).** If `trivial_baseline > MAX_TRIVIAL_BASELINE` (0.75), the run aborts immediately with status `skipped` and spends nothing. The reasoning: promotion requires beating the trivial baseline *and* clearing the 65% floor, and no candidate on these tasks reliably clears 80%+, so a lopsided run is ~$1.50 spent to relearn that the data is lopsided. The error message names the minority class and roughly how many more of those labels are needed. `force=true` overrides it.
2. **Promotion guard (after the run).** A candidate that does not beat the trivial baseline is never written to `PromptConfig.optimized_prompt`. Previously the run overwrote the live prompt unconditionally, and the approval gate only decided whether to *announce* it - which is how a rejected 48% scorer prompt ended up serving production traffic while the UI showed it as gated.

`GET /api/prompts/preflight` runs the same split arithmetic against every prompt and returns readiness with zero API cost. Check it before triggering anything.

Current stratified baselines: scorer 54%, relevance 54%, dedup 58%, freshness 88%, chapter 85%. Freshness and chapter are still too skewed to optimize - they need more `bad` examples before a win is measurable.

## Results

### Completed Optimization Runs

> **These numbers are not trustworthy.** All runs below predate the stratified split and were scored against single-class validation sets (see Data Split). They are kept for history, not as evidence.

| Run | Prompt | Optimizer | Before | After | Improvement | Duration | Examples |
|---|---|---|---|---|---|---|---|
| 1 | relevance | MIPROv2 | 76% | 80% | +4pp | 129s | 100 |
| 2 | relevance | MIPROv2 | 76% | 80% | +4pp | 491s | 100 |
| 4 | scorer | MIPROv2 | 60% | 68% | +8pp | 704s | 100 |
| 5 | freshness | MIPROv2 | 64% | 80% | +16pp | 710s | 100 |
| 9 | chapter | MIPROv2 | 78% | 78% | 0pp | 1928s | 72 |

### Prompt Diffs: Before and After DSPy

**Scorer (60% to 68%)**

Baseline preamble:
> Analyze each story for a daily news podcast.

DSPy-optimized preamble:
> You are scoring news stories for a daily personal podcast. Rate each story's newsworthiness (0.0-1.0) based on timeliness, significance, uniqueness, and relevance to an educated US-based listener interested in technology, finance, science, and health. Extract key named entities. Flag topic misassignment.

Key change: Added listener persona ("educated US-based listener interested in technology, finance, science, and health") which helps the model weight stories by relevance to these users, not just general newsworthiness. Two few-shot examples selected (science/health stories from Phys.org) that demonstrate good scoring calibration.

**Freshness (64% to 80% - biggest improvement)**

Baseline preamble (2 sentences):
> You are a news editor filtering your wire feed for duplicate coverage. Your editorial team relies on you to identify which stories represent genuinely novel developments versus rehashed coverage.

DSPy-optimized preamble (2,363 chars): MIPROv2 expanded this into a structured prompt with:
- Persona: "news editor at a major international media organization"
- Consequences framing: "Missing this distinction has real consequences: publishing redundant stories damages credibility"
- 3-part analysis framework: entity matching, information novelty, temporal context
- Explicit anchor descriptions for what makes something fresh vs stale
- Output format with chain-of-thought reasoning requirement

No few-shot examples needed - the instruction rewrite alone drove the 16pp improvement.

**Relevance (76% to 80%)**

Baseline preamble (1 sentence):
> You are an editorial filter for a personalized daily news podcast. Evaluate each story and identify those that should be EXCLUDED.

DSPy-optimized preamble (2,630 chars): MIPROv2 reorganized into:
- 3 numbered "Core Filtering Principles" (promotional content, foreign domestic, low-value local)
- 4-question "Evaluation Process" (is this genuine news or marketing? is this foreign domestic? etc.)
- Explicit output format requiring editorial justification for each decision

Two few-shot examples: a trade publication executive appointment (QXO/Honeywell - exclude) and a foreign monarch's health update (King of Norway - exclude).

**Chapter (78% to 78% - no improvement with self-assessment metric)**

The self-assessment metric couldn't distinguish between baseline and optimized. Now using LLM-as-judge metric (see below) which provides meaningful gradient for future optimization.

**Dedup (optimization pending)**

Running with Sonnet 5. Now has 182 bad examples (was 0) including 5 manually identified over-aggressive pairs and 177 cross-topic suspicious groupings.

### Currently Enabled Prompts

All three classification prompts (scorer, freshness, relevance) are enabled at 100% traffic via `prompt_manager.get_prompt()`. The chapter and dedup prompts are not enabled.

**Open question:** these three were enabled on the strength of degenerate-split numbers. They are not known to be worse than baseline, but they are also not known to be better. Re-running each under the stratified split is what settles it.

### Optimization Stack

| Component | Tool | Purpose |
|-----------|------|---------|
| Optimizer LM | Claude Sonnet 5 | Generates candidate instructions, evaluates trials |
| Hyperparameter search | Optuna (via MIPROv2) | Bayesian optimization over instruction + few-shot combinations |
| Chapter judge LM | Claude Haiku 4.5 | Rubric-based evaluation of generated chapter quality (volume) |
| Judge spot-check LM | Claude Sonnet 5 | Periodic agreement check against the Haiku judge |
| DSPy response cache | Local disk | Avoids re-calling API for identical inputs across trials |

**Caching (two layers):**
1. **DSPy local cache** (`cache=True`): Three-tier (in-memory LRU, disk FanoutCache, provider). Identical (prompt, input) pairs skip the API entirely. Most effective for optimization where evaluations repeat.
2. **Anthropic server-side prompt caching** (`cache_control_injection_points`): Marks system messages and the last user message for provider-side prefix caching. Gives up to 90% discount on repeated prefixes within 5-minute windows. Per DSPy docs, configured as:
```python
cache_control_injection_points=[
    {"location": "message", "role": "system"},   # cache stable system instructions
    {"location": "message", "index": -1},         # cache growing context prefix
]
```
Internal testing reports up to 50% cost reduction on some tasks.
| Task LM | Gemma 4 26B (local) | Runs the optimized prompts in production |

**Why Haiku for judging (with Sonnet spot-checks):** Research on LLM-as-judge (Zheng et al., "Judging LLM-as-a-Judge") says the judge should be stronger than the model being evaluated - it does not say the judge should be the strongest model available. We evaluate Gemma 4 26B output, and Haiku 4.5 clears that bar comfortably, which is what protects against self-enhancement bias (a different model family judging, not the same model grading itself). Judging is rubric scoring on four fixed dimensions, not open-ended generation, which is exactly the kind of task where the cheaper model closes the gap.

The economics decide the rest. The judge runs on every chapter, forever - roughly 20 chapters x 2 episodes/day - so it is the *recurring* cost, while the optimizer runs rarely. Per chapter: Sonnet $0.0030, Haiku $0.0015. Per month: Sonnet $3.60, Haiku $1.80. The optimizer stays on Sonnet 5 because MIPROv2 needs instruction-generation quality that Haiku does not match.

The risk of a cheaper judge is score drift, so `POST /api/prompts/judge-spot-check` re-judges a seeded 30-example sample with `JUDGE_MODEL_SPOT_CHECK` (Sonnet 5) and reports exact agreement, within-one-point agreement, and mean absolute deviation against the stored Haiku scores. Run it after any judge prompt change and periodically otherwise; if agreement degrades, switch `JUDGE_MODEL` back to Sonnet.

The scorer (`pipeline/scorer.py`), freshness, and relevance (`pipeline/scriptwriter.py`) prompts all call `prompt_manager.get_prompt()` at runtime. When `PromptConfig.enabled` is True for a prompt key, the DSPy-optimized instruction is used as the prompt preamble instead of the hardcoded baseline. The A/B test percentage (0-100) controls what fraction of calls use the optimized version. Setting `enabled=False` or clicking "Revert" immediately falls back to the baseline.

## Chapter Writing Challenge

Chapter writing is fundamentally different from the classification prompts because it's a generative task. The initial self-assessment metric (asking the model to evaluate its own output) produced 0% improvement because models rate their own output favorably.

### LLM-as-Judge Solution (Implemented)

The system now uses **Claude Haiku 4.5 as a judge** to evaluate chapters against a rubric. This is implemented as a DSPy Signature (`ChapterJudge`) that scores 4 dimensions on a 0-10 scale:

| Dimension | Weight | What it measures |
|-----------|--------|-----------------|
| Coverage | 0.35 | Did the chapter cover ALL provided stories with equal space? |
| Faithfulness | 0.30 | Does every claim trace to the source material? |
| Quality | 0.20 | Free of filler phrases and vague commentary? |
| Flow | 0.15 | Natural and honest transitions between stories? |

The judge runs via `dspy.context(lm=judge_lm)` to ensure Claude evaluates regardless of which LM is configured for the task. This avoids the self-assessment problem.

**Key function:** `llm_judge_chapter()` in `pipeline/dspy_optimize.py` returns a 1-5 score and reasoning. It's called by:
- The `/api/prompts/judge-chapters` endpoint to batch-evaluate and re-label existing examples
- The `_chapter_metric` function during DSPy optimization

**Impact:** Running the judge on 50 existing chapter examples re-labeled 44 of them (examples previously labeled "good" by heuristic were scored 1-2 by the judge). The chapter dataset now has 175 good and 88 bad examples with judge-corrected labels.

**Cost:** Uses Sonnet 5 for judging (~$0.005 per evaluation). Batch judging 50 examples costs ~$0.25.

### Why DSPy Still Has Limits for Chapter Writing

Even with the LLM judge, DSPy's MIPROv2 only optimizes the signature instruction (the chapter-specific user prompt), not the `CHAPTER_SYSTEM` prompt (90+ lines of detailed style rules). The system prompt is where most of the quality control lives. Direct prompt engineering of CHAPTER_SYSTEM, informed by the judge's scores and specific failure patterns, remains the most effective approach for chapter quality.

### What Further Improvement Requires

- **More judge-labeled examples**: Run the judge on all chapter examples periodically to maintain accurate labels
- **System prompt optimization**: A custom DSPy module that varies CHAPTER_SYSTEM sections would be the next level
- **Hybrid API approach**: Moving chapter writing to Claude API (~$9/month) would be the single largest quality improvement, as Claude follows complex system prompts far more reliably than the local Gemma model

## Auto-Optimizer

The auto-optimizer runs on two schedules via APScheduler:

1. **Weekly**: Sunday 22:00 UTC (`auto_optimizer_weekly`)
2. **Every 6 hours**: At :15 past the hour (`auto_optimizer_event_check`)

### Triggers

The auto-optimizer checks three conditions and runs optimization for any prompt key that triggers:

1. **Rating threshold** (50+ new labeled examples since last optimization): Checked per prompt key.
2. **Flag accumulation** (5+ flags of the same category since last optimization): Maps flag categories to prompt keys via `FLAG_TO_PROMPT`.
3. **Source/topic changes** (7+ days since last optimization for scorer/relevance, if 20+ labeled examples exist): Ensures prompts stay current as new topics/sources are added.

### Approval Gates

After optimization completes, `should_auto_approve()` checks three gates:

| Gate | Threshold | Rationale |
|---|---|---|
| Improvement | >= 3 percentage points | Prevents deploying marginal changes |
| Accuracy floor | >= 65% | Prevents deploying a prompt that's still bad |
| Minimum examples | >= 20 labeled examples | Prevents deploying on insufficient data |

If all gates pass, the optimized prompt is auto-enabled at 100% traffic and a notification is created. If any gate fails, the prompt is stored but not enabled, and a "ready for review" notification is created.

### Regression Detection and Rollback

On every check cycle (even with no new triggers), the auto-optimizer calls `check_quality_regression()`:

1. Finds all prompts that were auto-enabled within the last 7 days
2. Counts flags in the relevant categories since auto-enable vs. the 7 days before
3. If post-optimization flags are 50%+ higher than pre-optimization flags (and at least 3 flags), reverts:
   - Sets `enabled=False`
   - Restores `previous_prompt`, `previous_few_shots`, `previous_accuracy`
   - Creates a warning notification
   - Invalidates the prompt cache

### Manual Rollback

The admin API provides two levels of rollback:

- **Rollback** (`POST /api/prompts/{key}/rollback`): Swaps the current optimized prompt with the previous version. Useful when a newer optimization is worse than the last one.
- **Revert** (`POST /api/prompts/{key}/revert`): Clears all optimized state, returning to baseline. Nuclear option.

## Admin UI

The Prompts tab (admin-only) provides:

### Prompt List View
- Each of the 5 prompt types with display name and description
- Example counts (total, good, bad, unlabeled)
- Current accuracy (baseline vs optimized)
- Enable/disable toggle
- A/B test percentage slider (0-100%)

### Example Browser
- Filter by label (good, bad, unlabeled)
- Paginated list showing input preview, output preview, episode date, story IDs
- Click to view full input/output text
- Manual label assignment (good/bad/clear)

### Optimization Controls
- **Estimate**: Shows example counts, readiness check (need 10+ labeled with 3+ good and 3+ bad), estimated API calls, estimated cost
- **Optimize**: Triggers optimization in a background thread
- **Live status**: While running, shows current trial number, baseline score, best score so far
- **Run history**: Last 10 runs per prompt with before/after metrics, duration, optimizer used

### Config Management
- Enable/disable optimized prompt
- A/B test percentage (for gradual rollout)
- Rollback to previous optimized version
- Revert to baseline (clear all optimized state)

## The Local Judge Is a Screen, Not a Labeller

Qwen 3.8 as chapter/segment judge gives almost everything a top score: 521 of 630
segments scored 5, and after adding explicit calibration anchors ("10 should be
fewer than 1 in 10; if you cannot name what could be improved, give 8") a 40
segment A/B moved only 35/40 to 34/40. The same anchoring technique took the
relevance filter from 69% to 15% wanted exclusion, so the technique works - this
model just will not spread its scores on a quality rubric.

Consequences:
- **Trust its low scores, not its high ones.** Every 1 and 2 inspected was a real
  defect, including a segment that narrated an entirely different story. The 5s
  carry no information.
- **Use it to rank what a human should look at**, then label by hand. Admin
  verdicts in the Segments panel write `segment` examples directly.
- Do not spend further effort trying to calibrate it. Sonnet spot-checks
  (`/api/prompts/judge-spot-check`) remain available if a paid second opinion is
  ever worth it.

## Measurement Limits

Optimizer wins have to clear sampling noise, not just the baseline. With a
validation set of n examples, one example is 100/n percentage points and the
standard error on a proportion near 0.55 is `sqrt(0.55*0.45/n)`:

| val n | 1 example | std error | smallest detectable effect (2 SE) |
|---|---|---|---|
| 26 | 3.8pp | 9.8pp | **19.5pp** |
| 76 | 1.3pp | 5.7pp | 11.4pp |
| 200 | 0.5pp | 3.5pp | 7.0pp |
| 600 | 0.2pp | 2.0pp | 4.1pp |

Relevance run 17 returned 53.8% -> 57.7% on **26** validation examples. That is a
ONE example difference and was correctly refused: `_required_margin(n_val)` now
demands two standard errors before a candidate can be promoted, and the run log
states the shortfall explicitly.

The practical consequence is that at current data sizes only large effects are
visible. Direct prompt work has produced far bigger movements than any optimizer
run - recalibrating the relevance prompt took its wanted-exclusion rate from
**69% to 15%** on a fixed 60-story batch, which is far outside noise. Prefer
prompt engineering with a measured before/after until the label sets are large
enough for the optimizer to resolve small differences.

`_load_examples` now takes up to 300 examples (was 100), which roughly triples
validation sets and lowers the detectable effect from ~20pp to ~11pp.

## Cost

### Model Choice

Optimization uses Claude Sonnet 5 via the Anthropic API (`dspy.LM(model="claude-sonnet-5")`). This was chosen over Haiku for instruction quality - MIPROv2 needs a capable model to generate good instruction rewrites. DSPy's `cache=True` enables local response caching to avoid re-calling the API for identical inputs across trials.

Estimated cost per optimization run: the admin estimate endpoint calculates `min(examples, 100) * 8 * $0.002` = approximately $0.80-$1.60 per run with 100 examples. Actual costs vary by prompt length and number of trials.

The optimized prompts run on the local Gemma model at zero incremental cost. DSPy optimization is an episodic API expense that improves local model performance indefinitely.

### Measured Unit Costs

| Item | Sonnet 5 | Haiku 4.5 |
|---|---|---|
| One optimization run (~395 calls) | $1.58 | $0.79 |
| Judge, per chapter | $0.0030 | $0.0015 |
| Judge, per month (2 eps/day, ~20 chapters each) | $3.60 | $1.80 |

### Where the Money Actually Went

The first $11.74 of spend broke down as roughly 7 optimization runs (~$9-10) plus ~400 judge calls (~$2). About **$6 of that was structurally wasted**: two chapter runs and one dedup run that could not produce a promotable prompt, and one scorer run on bad data. The lesson is that the dominant cost lever is not model choice - it is not starting runs that cannot succeed.

### Token-Waste Controls

- **Preflight gate**: runs abort before the first paid call when the validation set is more lopsided than 75/25. `GET /api/prompts/preflight` reports readiness for free.
- **Promotion guard**: a run that cannot beat its trivial baseline leaves the live prompt untouched, so a wasted run cannot also cause a regression.
- **Judge deduplication**: `POST /api/prompts/judge-chapters` skips examples that already carry a `judge_score`. It previously re-judged the same 50 examples on every call and discarded the result. Pass `force=true` to deliberately re-score.
- **Haiku for volume judging**, Sonnet reserved for the optimizer and periodic spot-checks.
- **Chapter and dedup excluded from the auto-optimizer** (`skip_auto` in `auto_optimizer.py`) - their metrics are not reliable enough to justify unattended spend.
- **Two caching layers** (DSPy disk cache + Anthropic prefix caching) on both the optimizer and judge LMs.

### Spend Tracking (Prompts tab)

Every paid call is recorded in the `llm_spend` table with tokens, LiteLLM's computed cost, and what asked for it (`optimizer`, `judge`, `judge_spot_check`). DSPy sets `cost` to `None` on a local-cache hit, which is how the ledger separates "free because cached" from "actually billed".

| Endpoint | Returns |
|---|---|
| `GET /api/spend?days=30` | Daily cost/token series, breakdown by source and by model, cache hit rate |
| `GET /api/spend/runs?limit=20` | Cost per optimization run alongside the accuracy it bought |
| `GET /api/spend/anthropic?days=30` | Org-wide usage and cost from Anthropic's Admin API |

The Prompts tab renders this as a daily stacked bar chart (one colour per source), headline totals with a 30-day projection at the current rate, and a per-run cost table. Runs with status `skipped` show $0 - preflight refused them before any API call.

**Anthropic org-wide numbers need a separate key.** `GET /v1/organizations/usage_report/messages` and `/cost_report` reject a normal API key with `401 - "The Admin API requires an Admin API key or an organization-scoped API key."` (verified against our key). To enable the org section, an org owner creates an Admin key at console.anthropic.com -> Settings -> Admin keys and sets `ANTHROPIC_ADMIN_KEY` in the server `.env`. Without it the section explains why it is empty; the local ledger is unaffected and is the only source that can attribute cost to a feature.

### When Costs Are Incurred

- **Manual trigger**: Admin clicks "Optimize" in the UI (blocked by preflight unless forced)
- **Auto trigger**: Scheduled checks find enough new examples/flags
- **Judge**: Only for chapter examples that have no score yet
- **No cost**: Pipeline runs, prompt serving, example collection, preflight - all local

## Tools Considered and Not Chosen

### Manual Prompt Engineering Alone

The initial approach. Effective for the complex chapter system prompt where domain-specific rules matter, but doesn't scale for classification prompts where subtle instruction changes can shift accuracy by 10+ percentage points. Manual engineering can't systematically test variants against labeled data.

### LangChain

Evaluated as an orchestration layer. LangChain provides prompt templates and chain composition but has no built-in prompt optimization. It would add complexity without solving the core problem. PodBrief's prompts are already structured as direct LLM calls - wrapping them in LangChain chains would add abstraction without benefit.

### Weights & Biases Prompt Optimization

W&B provides experiment tracking and visualization but their prompt optimization is manual (log variants, compare metrics, pick the best). DSPy automates the variant generation and selection steps. W&B would be useful for experiment tracking alongside DSPy but isn't a replacement.

### OpenAI Fine-Tuning

Requires OpenAI API access and their model ecosystem. PodBrief runs a local Gemma model - fine-tuning would mean running a different model (GPT-4o-mini) or using a fine-tuning service that produces a model incompatible with the local inference server. Also, fine-tuning changes model weights to learn a task, while DSPy keeps the model fixed and optimizes the prompt. Prompt optimization is reversible; fine-tuning is not.

### LoRA/Adapter Training on Local Gemma

Would directly improve the local model's performance on PodBrief tasks. Not chosen because:
- Requires significant GPU memory for training (the server has no GPU - inference uses CPU)
- Training infrastructure (quantized LoRA, merged checkpoints) is complex to set up and maintain
- The Gemma 4 QAT model's quantization format complicates adapter training
- DSPy achieves measurable improvements through prompt changes alone, which are simpler to deploy and roll back

LoRA remains a future option if prompt optimization plateaus and the hardware improves.

### DSPy Assertions / Suggest

DSPy provides `dspy.Assert` and `dspy.Suggest` for adding runtime constraints (e.g., "the score must be between 0 and 1"). These aren't used yet because PodBrief's JSON Schema grammar enforcement already guarantees valid output structure. They could be useful for semantic constraints ("entities must include at least one person name") but that's a future refinement.

## Future Improvements

### More Labeled Examples

The freshness prompt has 726 total examples but only 40 bad ones. The dedup prompt has 0 bad examples. More balanced labeling would improve both optimization quality and metric reliability. Options:
- Active learning: surface the most uncertain examples for manual labeling
- Bulk labeling UI: show side-by-side comparisons of example pairs
- Import historical flags as labels (partially done via backfill)

### Better Chapter Metric

Replace the self-assessment metric with an LLM-as-judge:
1. Claude evaluates chapter text against the source stories on a rubric (0-10 for coverage, accuracy, style, specificity)
2. The rubric score becomes the DSPy metric
3. This lets MIPROv2 optimize the chapter instruction meaningfully

Cost: ~$0.01 per evaluation, so a 100-example optimization run would add ~$1 for judging.

### Hybrid Chapter Approach

Use Claude API for chapter writing on high-stakes episodes (weekend recaps, breaking news) and Gemma for daily runs. DSPy could optimize the Claude-targeted prompt separately, with higher-quality metrics.

### Optimizing the System Prompt

Currently DSPy only optimizes the signature instruction, not `CHAPTER_SYSTEM`. A custom DSPy module could treat the system prompt as an optimizable parameter, but this would need careful handling - the system prompt is 2000+ tokens and changes to it could have wide-ranging effects.

### DSPy Assertions for Semantic Validation

Add runtime constraints like:
- Scorer: extracted entities must include at least one entity from the title
- Freshness: if `previously_covered_as` is provided, reasoning must reference it
- Chapter: word count must be within target range

### A/B Testing

The `ab_test_pct` field on `PromptConfig` supports gradual rollout (e.g., 20% optimized, 80% baseline), but the pipeline doesn't currently log which variant was used per story. Adding variant tracking would enable comparing downstream metrics (user ratings, flag rates) between baseline and optimized prompts.

### Cross-Prompt Optimization

Currently each prompt is optimized independently. Joint optimization could help - e.g., if the scorer extracts better entities, the freshness check benefits from better `story_entities` input. DSPy supports multi-module programs that could optimize the scorer -> freshness -> relevance chain end-to-end, though the computational cost would be significantly higher.
