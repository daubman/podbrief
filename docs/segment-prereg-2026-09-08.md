# Pre-registration: segment mechanism-only candidate
Written 2026-09-08 before the run. No result seen.

PRIMARY (the only comparison that decides shipping)
  arm        seg_cand_mech.txt (read-back mechanism, no worked examples)
             vs SEGMENT_SYSTEM v6
  population all 107 starved segments (<=70 words, >=1500 chars source,
             excluding travel_points offers)
  design     k=3 generations per (story, arm), averaged within cell
  metric     mean paired difference in dropped load-bearing facts (B - A)
  SHIP IF    95% CI excludes zero, direction negative, AND mean invention
             not higher than baseline
  DO NOT SHIP on a sign test, on p alone, or on any secondary arm

POWER (computed from the runs already done, not guessed)
  per-story sd of the paired difference at k=1 : 1.18
  expected sd at k=3                           : 1.18/sqrt(3) = 0.68
  SE at n=107, k=3                             : 0.066
  smallest detectable effect at 80% power      : ~0.18 facts
  At k=1 the same population detects only ~0.38, which is why every prior
  run was underpowered for the effect actually in play.

SECONDARY (reported, never used to decide)
  healthy-population control, same design - guards against bloat.

PRIOR ESTIMATES for this arm, both at k=1:
  run 1  mean -0.441  95% CI [-0.74, -0.14]
  run 2  mean -0.088  95% CI [-0.39, +0.21]
  Those CIs overlap on [-0.39,-0.14]; the honest read is a small effect or
  none, NOT the "p=0.005 finding" I reported.
