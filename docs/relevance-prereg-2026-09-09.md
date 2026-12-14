# Pre-registration: relevance foreign-disaster candidate
Written 2026-09-09 before the run. Result NOT seen.

## Evidence this addresses
78 "irrelevant" flags. The pattern is not diffuse: Al Jazeera is 17 of 78 and
world_news is 38 of 78, and the titles are foreign accidents with no listener
connection - a Zimbabwe ferry, a Central African Republic mine collapse, a
Guinea landslide, an Indonesian ferry fire, a Granada earthquake, Australian
house prices.

## Root cause
The production rules contradict each other on exactly these stories:
  EXCLUDE  "foreign domestic issues with no global impact"
  KEEP     "stories newsworthy even if disturbing (mass events, disasters)"
The scorer compounds it by rating death tolls 0.90-0.95, so they arrive with a
high score attached. The candidate orders the two rules and gives four
checkable conditions under which a foreign disaster IS kept.

## Measured before the run
  relevance self-check, IDENTICAL prompt, 1026 stories
    temperature 0.7   16.4% of stories flipped
    temperature 0     0.1% flipped
So the A/B runs at temperature 0. At 0.7 a single run per arm measures sampling.

## PRIMARY
  metric   exclusion rate, and the DISAGREEMENT SET judged by hand
  design   real logged batches, temperature 0, baseline vs candidate
  SHIP IF  the candidate's extra exclusions are, on inspection, foreign-domestic
           stories of the flagged kind
  DO NOT SHIP if it excludes more of a SUBSCRIBED topic. That is the documented
           pathology: a +12.5pp holdout winner removed real_estate entirely from
           EP374 and was disabled. The rate alone decides nothing.
