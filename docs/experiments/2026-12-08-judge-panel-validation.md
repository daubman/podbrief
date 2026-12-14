# Judge panel validation: nemotron lane, clef triage, 30 hand-labeled pairs

2026-12-08. Question 1: is Nemotron-3.5-Lightning-30B a viable 4th judge lane
for the M5 screen? Question 2: does clef-triage (decision model decides
confident pairs, generative ensemble takes the uncertain middle) match pure
ensemble accuracy at lower cost?

## Gold

30 pairs sampled from the week's pass C dedup audit files, stratified across
vote patterns (split/unanimous-same/unanimous-new), hand-labeled BEFORE any
model output per measurement discipline. 21 same / 9 new. This is a HARD gold:
real production pairs including the arc-angle class, not clean synthetic
contrasts. n=30 means one pair = 3.3pp; treat differences under ~7pp as noise.

The Nov 28 eval gold (171 pairs) was lost with the M5's /tmp on reboot - the
harness is rebuilt here and the gold is committed with this doc's data in
`/tmp` no longer; the extraction script is repeatable from audit files.

## Result 1: nemotron is NOT servable as a judge lane

| lane | new acc | same acc | total |
|---|---|---|---|
| gpt-oss-120b | 8/9 | 19/21 | **90%** |
| qwen3.8-27b | 3/9 | 20/21 | 77% |
| gemma-4-26b | 5/9 | 16/21 | 70% |
| nemotron-3.5-lightning | 0/9 | 21/21 | degenerate |
| ensemble3 (majority) | 6/9 | 19/21 | 83% |

nemotron answered "same" for EVERY pair, including Chase-Sapphire-vs-T-Mobile
and two unrelated Harvard Crimson op-eds. Reproduced in isolation through the
exact production NEWDEV_PROMPT at temperature 0: it answers "same" to
obviously-unrelated pairs. In a simplified one-line prompt shape it answers
correctly, so the failure is prompt-shape-specific - but the production shape
is what the lane must serve. Negative validation; not a judge candidate in
this shape. 0.6s/pair latency is irrelevant when the output carries no
information.

## Result 2: gpt-oss is the strongest single lane, beating the ensemble

gpt-oss at 90% outperforms the 3-model majority ensemble (83%) it belongs to:
gemma and qwen share a same-bias on hard arc pairs (both miss 4-6 of 9 gold-new
pairs, several of them the SAME pairs), so majority vote amplifies their
correlated error rather than correcting it. An ensemble underperforms its best
member when the members' errors correlate. The ensemble design assumed
independent-family errors; measured, the gemma/qwen lane errors are NOT
independent on the hard class.

## Result 3: clef triage matches pure-ensemble accuracy at ~40% less cost

clef probs on new-gold cluster low [0.04-0.32], on same-gold spread wide
[0.12-0.93] - separation direction correct, overlap real on this harder gold
(clef same-acc at 0.5 threshold only 33% here vs 72.5% on the cleaner Nov 28
gold; gold hardness differs, do not read as regression).

| operating point | accuracy | pairs clef decides | cost vs pure ensemble |
|---|---|---|---|
| pure ensemble3 | 83% (25/30) | 0% | 1.0x |
| triage [0.2, 0.8] | **83% (25/30)** | 43% | ~0.6x |
| triage [0.1, 0.9] | 87% (26/30) | 23% | ~0.8x |
| triage [0.3, 0.7] | 63% (19/30) | 73% | degraded |

At [0.2, 0.8] triage exactly matches pure-ensemble accuracy while deciding
43% of pairs at 0.1s prefill-only cost. At [0.3, 0.7] clef's midrange is not
trustworthy - the confident thresholds must be wide. Note clef only adds value
because its confident answers are correct; within the escalation window the
ensemble is what decides, so triage quality is bounded by ensemble quality
(83%), which is itself bounded by the gemma/qwen correlated-bias problem.

## What ships: nothing yet

- nemotron: rejected as a judge lane.
- clef triage: documented operating points. Before shipping, needs validation
  on production pass C/E volume (hundreds of pairs), and the value is capped
  by the ensemble's own ceiling.
- The higher-value finding is gpt-oss single-lane dominance (90%): if it
  replicates on a bigger sample, the panel design should be rethought around
  it - possibly gpt-oss deciding with clef triage in front, gemma/qwen only
  for disagreement resolution. Needs n>100 before any conclusion.

## Scorer metric redesign (same commit)

Separate but related measurement-infrastructure fix: the scorer DSPy metric
was structurally un-promotable since the batch-native rewrite - (1) any
structural failure on one labeled slice zeroed the whole batch while the
trivial baseline was computed analytically with no such risk; (2) the trivial
baseline counted batch-level example labels while the metric scored per-slice
hits (unit mismatch); (3) slice labels are 92% bad (admin-correction-shaped),
so plain accuracy grades majority mimicry at 92%. Fixed: per-slice partial
credit, slice-level inverse-frequency class weighting (balanced accuracy,
trivial baseline 0.5 at any skew). Scorer optimization can now in principle
promote; watch the next weekly run.
