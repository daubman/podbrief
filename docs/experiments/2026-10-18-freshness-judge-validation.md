# Judge validation for the freshness_batch labeling campaign - FAILED

2026-10-18. Protocol per `docs/m5-nemotron-bolt-judge.md` and `AGENTS.md` rule 8:
96 hand-labeled stories written to disk BEFORE any judge output
(`2026-10-18-freshness-batch-hand-labels.json`), then both candidate judges
replayed the byte-identical production `freshness_batch` prompts at temp 0.

## Result

| comparison | agreement |
|---|---|
| qwen3.8-27b (snap mode) vs hand | 58.3% (56/96) |
| nemotron-30b (referee) vs hand | 45.2% (38/84 scored; 12 malformed) |
| hand vs production gemma | 65.6% (63/96) |
| qwen vs production | 59.4% (57/96) |

The ~84% agreement bar (the measured 26B ceiling on this task family) is not
close for either judge. **The bulk labeling campaign does not run.**

## Direction of misses (the finding, per protocol)

- Both judges err stale-ward: qwen called 28 hand-FRESH items stale (vs 12 the
  other way); nemotron 34 vs 12.
- On the 40 qwen-hand disagreements the referee did not arbitrate: 19 sided
  hand, 15 sided qwen, 6 went a third way. This is not one judge being wrong;
  three independent systems draw the fresh/stale boundary in different places.
  Same shape as the 2026-09-17 two-judge split: the task is a threshold, not
  an error rate.
- 5 items had ALL THREE systems (production gemma + both judges) disagreeing
  with the hand label - settled per protocol step 4, and 4/5 flips went
  stale-ward. The draft hand labels ran systematically too generous on FRESH:
  routine market moves and procedural regulatory steps got labeled fresh when
  everything that applies the bar daily calls them stale.

## Mechanics worth recording

- `reasoning_effort` and `enable_thinking` do not suppress Qwen's reasoning on
  this router - `enable_thinking: false` only relocates the reasoning into
  `content` where it can no longer be separated from the answer. Reasoning is
  unbounded (~7k tokens and up) and truncates at any fixed `max_tokens`,
  leaving `content` empty.
- An assistant prefill (`{"role":"assistant","content":"{\"fresh_indices\": [",
  "prefix": true}`) forces an immediate answer: ~2-25s/call vs ~400s. The
  numbers above are the SNAP-mode judge - a different judge than the
  deliberating one, and the validation says it is not good enough.
- Parse strictly: the answer channel only. A regex fallback over prose once
  matched bracketed numbers inside reasoning narration and produced
  garbage verdicts that looked like data.
- Under contention with a MIPROv2 eval, calls exceed a 300s read timeout; a
  single timeout killed an unguarded script. Retry + 600s timeout now in
  `scripts/judge_validation_freshness.py`.

## Interpretation and open paths

The labels are not worthless - the 41 all-three-agree items (33 FRESH, 8
STALE) plus 5 settled flips are solid. What failed is the cheap judge.

Options, in rough order of leverage:

1. **Human read on the ~35 contested items.** They are enumerated in
   `judge_out_prefill.json`/`judge_out_nemotron.json` with all three verdicts
   attached. After review the 96-item pool becomes trustworthy ground truth.
2. **Reframe the task.** "Would the listener have heard this before" is
   objective coverage retrieval; "is it stale" is the threshold everyone
   draws differently. A coverage-match question may validate better than a
   freshness verdict.
3. **Deliberating qwen at a higher budget** (~10k tokens/call, ~4-6min) is
   possible but unproven - its reasoning also truncated mid-thought, and at
   that rate the 6.7k bulk campaign is days, not overnight.
4. **Contrastive validation (from the Harness note)** applies to the
   scorer/dedup signature migrations, not to freshness truth - it answers
   "did the reshape change the answer", which is label-free and still worth
   doing for those two slots.

## Retry, 2026-10-20 - five more paths, still no validated judge

Same 96 labels (post-flip). New paths measured:

| path | agreement | miss direction |
|---|---|---|
| gpt-oss-120b batch snap prefill | **81.3%** (78/96) | balanced: 8 F->S, 10 S->F |
| gpt-oss-120b batch, reasoning_effort=low | 71.9% (69/96) | stale-ward: 4/23 |
| gpt-oss-120b per-story snap (batch size 1) | 78.1% (75/96) | fresh-ward: 21/0 |
| majority(qwen+nemotron+gpt-oss snap) | 72.2% (65/90) | - |
| conj(batch,per-story) / disj | 81.3% / 78.1% | identical to the members |

The per-story run is the interesting datum: same prompt, same coverage block,
one-story candidate list - and the miss direction INVERTS. Batch context
makes judges over-cull (see repetition); isolation makes them under-cull
(miss that the event is covered). The threshold is shape-dependent, which is
exactly what the contrastive migration measures for scorer/dedup.

Of the 21 per-story fresh-ward misses, roughly a third sit on items where the
other judges lean FRESH too (India battery forecast, Trump appeal filing,
PS5 llama.cpp) - i.e., the corrected hand labels may sit slightly stale of
the consensus boundary, same axis the first pass corrected. The residual
genuine disagreement concentrates on d2-d4 continuing coverage and analysis
pieces, where "update what they understand" is subjective.

**Conclusion: no bulk freshness labeling.** Seven paths tried across three
model families and two task shapes; best is gpt-oss batch snap at 81.3%
against an ~84% bar. The remaining paths from the original list still stand:
human read on the ~35 contested items, or the coverage-match reframe
(objective "is this event in the coverage block" rather than the fresh/stale
threshold). The per-story path's fresh-ward skew suggests one more candidate:
a per-story judge whose prompt carries the coverage block verbatim worked -
the misses were boundary, not blindness to context.

`JUDGE_REASONING` env knob added to `judge_validation_freshness.py` selects
the light-reasoning mode instead of the snap prefill;
`scripts/judge_validation_perstory.py` is the batch-size-1 replay.

## qwen3.8-flash-next (2026-10-22)

Snap mode on the same 96 labels: **80.2%** (77/96), 0 malformed, 15
stale-ward vs 4 fresh-ward - second-best after gpt-oss snap (81.3%), still
under the bar, same over-cull bias as every batch judge. Mechanically
excellent: 3.5-12s per batch call after a ~57s first-call load, the
fastest judge tested by ~2-50x. Under `reasoning_effort:"low"` it ignores
the JSON shape and narrates per-story markdown (verdicts recoverable via
the `**FRESH stories:` line, scored malformed by the strict parser); each
call runs minutes. Fifth family, fifth failure - the threshold-fuzziness
conclusion holds. Flash-next remains a candidate judge for tasks whose
boundary is less fuzzy (topic routing, score adjudication) - its speed
makes it the natural first try on those.

## Artifacts

- `scripts/judge_validation_freshness.py` - the replay+compare harness
- `scripts/judge_validation_perstory.py` - batch-size-1 replay
- `/tmp/labels.json` (in container) - 96 items with context
- `/tmp/judge_out_prefill.json`, `/tmp/judge_out_nemotron.json`,
  `/tmp/judge_out_gptoss.json`, `/tmp/judge_out_gptoss_low.json`,
  `/tmp/judge_out_perstory.json` - per-story verdicts + raw outputs
- `2026-10-18-freshness-batch-hand-labels.json` - labels incl. 5 settled flips
