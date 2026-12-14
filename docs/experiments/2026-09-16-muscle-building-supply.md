# muscle_building is starved at 2 stories/week. One fix shipped, one declined.

2026-09-16. Found by comparing each listener's topic weights against 7-day supply.

## The gap

`muscle_building` produced **2 stories in 7 days** (4 in 30). User 2 weights it
**1.30** - User 2's 10th-highest topic of 25. User 1 weights it 0.80. It is the worst
supply-to-weight ratio in the system, worse than `parenting_family` (18/7d),
which `CLAUDE.md` already documents as investigated and genuinely limited.

## Every dedicated source is ALIVE and simply SLOW

Test-fetched all five. Not one is a fetch, header or TLS problem - the same
finding as the 2026-09-14 sweep:

    Renaissance Periodization   0 entries   <- BROKEN URL, see below
    Nerd Fitness                newest  6d ago
    Precision Nutrition         newest 19d ago
    Barbell Medicine            newest 38d ago
    Stronger By Science         newest 96d ago   (already flagged as stopped)

Four quality blogs each publishing roughly monthly is about 2 stories a week,
which is exactly what the topic produces. The cadence IS the constraint.

## SHIPPED: Renaissance Periodization had the wrong URL

    configured  https://rpstrength.com/blogs/all.atom       0 parseable entries
    working     https://rpstrength.com/blogs/articles.atom  30 entries

Cadence measured from the feed's own entry dates rather than its front page:
1 post in 7 days, 2 in 14, **4 in 30**, 12 in 90. Newest 6 days old. Content is
on-topic and evidence-based - "Creatine for Menopause: Benefits for Muscle, Mood
and Brain Fog", "Hydration myths that don't hold water", "The fiber cheat code".

That roughly DOUBLES the topic's supply on its own. URL corrected and the source
enabled; it had 0 stories ever, which is presumably why it was disabled.

## DECLINED: a Google News feed, and this is the measurement

Three query shapes, scored on the 72h INGESTION WINDOW:

    A  broad subject terms + negative commerce terms      9 in window
    B  narrow exact phrases ("hypertrophy study", ...)    0 in window
    C  broad subject terms, no negatives                 10 in window

B returning zero reproduces the documented parenting failure exactly - narrow
exact phrases do not select for a niche topic.

A and C are within one item of each other, so the negatives buy almost nothing.
The problem is COMPOSITION, not count. Of the 10:

    Jordan Brand Strength Training Collection Releases October 13th   sneaker commerce
    Planet Fitness in Hesperia gifts exercise gear to San Bernardino  local filler
    [solidcore] Introduces [solidcore] ascend ...                     press release
    Get Stronger With These 5 Movements                               listicle
    Strength Training 101: A Guide To Building Muscle Safely          service guide
    Should You Do Cardio Before or After Lifting Weights?             service explainer
    Preserving Muscle During GLP-1 Weight Loss (MedPage Today)        REAL
    Athlete Sally Gunnell on menopause and strength training          REAL

Roughly 2-3 of 10 would survive stage 1, which already has predicates for most of
the rest (`listicle_or_service`, `opinion_or_service`, `promo_deal`).

**Why this is declined even though `CLAUDE.md` says to prefer under-filtering at
the source.** That rule was written for the GLP-1 ship, where the candidate
returned **20 unique on-topic items in 72h** for a topic with 9 a WEEK. The bar
that justified it was a good feed, not merely a full one. Here the same query
shape returns a majority of commerce, listicle and local filler, and the two real
items per cycle are the same health-press stories `longevity_health` (222/7d)
and `glp1_weight_loss` (44/7d) already carry.

Revisit if the RP fix does not move the number: re-measure supply in a week.
