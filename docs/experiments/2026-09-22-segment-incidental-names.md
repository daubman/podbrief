# How often do segments name people the listener does not need?

Date: 2026-09-22
Trigger: User 2 flagged "Unmasking zombie cells" (story 78009) with "No need for
all the names", and the 09-22 morning scripts carry two more of the shape
("a team led by Christian Tackenberg and postdoctoral researcher Rebecca
Weber, in collaboration with a group headed by Ruslan Rust"; "Drexel's Joke
Bradt ... Eric Garland ... Debra Burns").
Verdict: **REAL BUT RARE - no prompt change.** 3-6% of segments; below the
bar this project applies before adding a rule (a filter for 3 in 1,165 was
rejected; adding a rule to the segment prompt has measured worse three times).

## Method

160 narrated segments of >= 60 words sampled at random from `story_segments`
since 2026-09-15. Judge: Qwen3.8-27B on the M5 `:9931` at temperature 0,
`reasoning_effort: none`, JSON schema - a different family from the Gemma that
wrote the segments. Asked to split every personal name into `subject_names`
(the story is about them) and `incidental_names` (study authors, analysts,
spokespeople, "a team led by X" - the sentence loses nothing if it said
"researchers"). 160/160 parsed. Results in `/tmp/names_prevalence.jsonl` at the
time of writing; not kept.

## Result

| incidental names in segment | segments |
|---|---|
| 0 | 123 (76.9%) |
| 1 | 28 (17.5%) |
| 2 | 4 |
| 3 | 2 |
| 4 | 2 |
| 5 | 1 |

>= 2 incidental names: **9 of 160 (5.6%)**; >= 3: 5 (3.1%). Of the five >= 3
cases, two are lists of heads of state in a diplomacy story (Waltz, Zelenskyy,
Xi; Tusk, Vucic, Dan) that the judge over-counted as incidental, so the honest
rate for the flagged pattern is closer to **3-4%**. Where it happens is the
research-paper topics: relationships, longevity_health, ai_technology (2 of 5
sampled ai_technology segments), never travel_points, solar, homelab or
cybersecurity.

## Decision

Do not touch the segment prompt for this. It is a real defect at 3-4% and it
concentrates in research-paper stories, which is exactly the shape a future
per-topic instruction could target - but the segment prompt is the one where
"mechanism alone beat baseline 28-10; mechanism plus three examples lost 11-13"
(2026-09-08). If it is ever revisited, pre-register: run only on
research-topic stories, judge with a different family, and require that facts
retained do not drop.
