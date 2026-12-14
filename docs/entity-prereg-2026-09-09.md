# Pre-registration: entity extraction candidate
Written 2026-09-09 before the result. Baseline and noise floor known; candidate
result NOT seen.

## Why this metric is worth trusting
NYT per/org/geo facets are the first ground truth in this project that is not
derived from our own model's output. Every other pool restates what the model
answered, which is how relevance scored +0.0pp run after run.

## Measured before the run
  baseline recall of newsroom entities   0.507
  baseline entities extracted            4.7 / story (newsroom tags 3.8)
  self-check, IDENTICAL prompt both arms mean +0.0044, 95% CI [-0.011, +0.020]
                                         -> null behaves, floor is about 0.015
  power at n=120, draws=3                smallest detectable effect 0.037

That floor is ten times tighter than the segment metric's, which is why this
experiment is worth running where the segment ones were not.

## Hypothesis
We extract MORE than the newsroom (4.7 vs 3.8) and still recall only half, so
the budget is being spent on the wrong things. The instruction caps at "4-6"
and reserves 1-2 slots for lowercase subject concepts; the misses are
institutions and people - Defense Department, House of Representatives, Senate,
Putin, Zelensky, Merz. The candidate removes the cap, names government bodies
and regions as entities explicitly, and demotes concepts to at most one.

## PRIMARY - the only comparison that decides
  metric   mean paired difference in recall (candidate - baseline)
  design   n=120, k=3 draws per cell, temperature 0.7
  SHIP IF  95% CI excludes zero AND direction positive
           AND mean entities/story <= 8 (an unbounded list is not extraction)

## DO NOT
  - decide on any secondary cut
  - decide on a sign test or a bare p value
  - pool this with a later run that disagrees
