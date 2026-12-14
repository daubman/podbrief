# Freshness vs. Listener Feedback Instrumentation

**Date**: 2026-09-17  
**Context**: Following the offline judge failure (`docs/experiments/2026-09-17-freshness-audit.md`), freshness filter calibration was shifted from synthetic LLM judges to real listener feedback.

## 1. The Core Schema Link

Prior to this change, freshness filter drops (`exclusion_reason = 'llm_freshness'`) and prior linkages (`Story.related_to`) were disconnected from listener reactions (`StoryFeedback` flags, `StoryEvent` skips).

We introduced:
1. `scripts/freshness_feedback_report.py`: An offline audit tool computing skip rates, Wilson confidence intervals, stale leaks, and topic starvation.
2. `routes/insights.py`: `GET /api/insights/freshness-health` returning empirical health metrics.
3. `templates/index.html`: An operational dashboard in the Insights tab visualizing lineage skip comparisons, recent stale leaks with priors and notes, and topic pruning rates.

## 2. Baseline Measurements (2026-09-17)

Measured across all recorded story events (N=771 since 2026-09-02) from production:

| Lineage | Evaluated Stories | Listened | Skipped | Skip Rate (95% CI) | Stale/Dupe Flags |
|---|---|---|---|---|---|
| **Novel** (no prior) | 385 | 374 | 11 | **2.86%** [1.6%, 5.0%] | 2 |
| **Follow-up** (has prior, passed freshness) | 386 | 373 | 13 | **3.37%** [2.0%, 5.7%] | 11 |

**Skip Rate Difference**: **+0.51 pp** (within noise).  
Listeners skip stories with a prior at virtually the identical rate as novel stories.

### Flag Distribution:
- 11 `dupe`/`stale` flags on follow-up stories.
- 84 `irrelevant` flags (7.6x more common than repeat complaints).
- 15 `too_short` flags (reflecting over-exclusion pressure).

## 3. Pre-Registered Decision Protocol

Before modifying `build_freshness_prompt` or freshness thresholds:

1. **Tightening Condition**:
   - IF follow-up skip rate exceeds novel baseline by $> +3.0\text{ pp}$ OR stale/dupe flag rate exceeds $5\%$ of follow-up stories:
   - THEN tighten `build_freshness_prompt` (e.g. increase threshold on `days_covered >= 1`).
2. **Loosening Condition**:
   - IF follow-up skip rate $\le$ novel baseline AND topic starvation causes episode duration shortfall / floor rescues:
   - THEN loosen `build_freshness_prompt` (allow incremental progress on high-weight topics).
3. **Retrieval Defect Condition**:
   - IF suspected leaks have unrelated priors (e.g. orangutans linked to solar import tariffs):
   - THEN do NOT modify the prompt; fix `pipeline/prior_gate.py` candidate pairing.
