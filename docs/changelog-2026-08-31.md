# 2026-08-31 - Segment substance, exact story mapping, listener flags

All measurements below were run on the M5 (free local inference), not the
Anthropic API.

## The core finding: segments were restating headlines

Of 600 shipped segments, **212 (35%) came in under 50 words** and said nothing
the title had not. Two independent causes, both measured:

| Cause | Evidence |
|---|---|
| Narration read `clean_summary` | It is the SCORER's one-line condensation. Over 300 stories it had lost >50% of the raw summary's words in **87 (29%)**. Every story went through two lossy passes. |
| "Length follows the source" read as "be terse" | 51 short segments had a 45+ word summary the model discarded. A 170-word source became "a stateless webmail application". |

### Fixes
- Narrate from whichever of `summary` / `clean_summary` carries more material,
  after stripping feed boilerplate (`submitted by /u/...`, `[link] [comments]`).
- Prompt **v5**, adding:
  - **SPEND THE SOURCE** - every concrete fact must survive; being shorter than
    the source is as wrong as padding.
  - **NEVER TEASE** - do not refer to information you are not about to give.
  - Story age stated when older than two days.
  - Promotional offers capped at one or two sentences.
- Segments under 30 words lose their slot to a fuller story
  (`MIN_SEGMENT_WORDS`), and are only used to keep a chapter from emptying.

### Measured (A/B on the M5, article context fetched identically for both arms)

| Pool | v3 median | v5 median | under 50w |
|---|---|---|---|
| Mixed 24 stories | 70w | 93w | 11/24 -> 9/24 |
| Previously good (>=90w) | 96w | 116w | 0 regressions |
| Previously short (<50w) | 30w | 44w | 10/12 -> 8/12 |
| Teaser-shaped titles | 42w | 62w | 5/8 -> 1/8 |

The two stories the listener named are fixed: the smartwatch segment now states
the settings ("raise wrist to wake" on, "Always On Display" off) instead of
teasing them, and the Roth IRA one states the actual dispute.

## Article extraction

`soup.find("article")` returned the FIRST `<article>`, which on phys.org,
canarymedia and thehackernews is a related-story card - 12-23 words extracted
from pages carrying 400+. Replaced with `_best_container`, which scores
candidates by the total length of `<p>` blocks over 40 characters, plus a
raw-paragraph fallback when the winner is still thin.

- Previously-failing URLs: **12/40 -> 20/40** usable.
- Previously-working URLs: **0 regressions** in 30.
- The remaining failures are hard blocks, not parsing: NYT, WSJ, MarketWatch,
  Axios, PBS, FiercePharma, phys.org and Reddit all return 403 or a Cloudflare
  interstitial to every non-browser client, including `old.reddit.com` and the
  `.json` view. This is the ceiling on segment length for those stories.

## Story -> audio mapping is now exact

The UI rebuilt the story/sentence link by matching sentence vocabulary against
story titles and entities. It mis-assigned whole stories: one stayed highlighted
while the next played, and the play button seeked two rows up.

`assemble_chapter` joins segments in story order, so the map is known at
assembly time. The scriptwriter now emits `story_para_counts` per chapter and
TTS stamps every sentence with its `para` index. Counts rather than absolute
indices, because TTS splits on any newline and keeps paragraphs over 30
characters (a long header like "Now, in Personal Finance and FIRE." survives and
shifts every index by one) while the transcript view splits on blank lines,
keeps anything over 20, and drops the header. The heuristic remains as a
fallback for older episodes.

## From listener flags

| Flag | Fix |
|---|---|
| "No date mentioned, but I think this was a week ago" (x2) | `Story.published_at` added - the feed supplied it all along and the aggregator discarded it. Segments now state the date past two days. |
| "Too long, could be very brief" (x2, card bonuses) | `_is_offer()` - offers get one or two sentences. Measured 96w -> 33w and 110w -> 20w. |
| "Teaser leaves out details, what are the settings?" | NEVER TEASE rule, verified above. |

## Other defects found and fixed

- **Quick Hits dropped every story_id.** The merged chapter was built from
  title/topic/script alone, so 100-190 spoken words per episode had no story
  rows: nothing to rate, no play button, no highlight, no feedback signal.
- **"according to Phys."** - the repair's lookahead was `(?!\.)`, so any
  following period blocked it, including the sentence-ending one it existed to
  fix.
- **"Separately, Rising fertility costs"** - participles and adjectives added to
  `_COMMON_OPENERS`; the Quick Hits merge had no lowercasing path at all.
- **Playback position was saved every 5s and never read back.** The player now
  resumes and shows percent played.
- **Thumbs pending state dimmed to 0.4 and shrank**, reading as "disabled"
  rather than "pressed". Now brightens with a coloured ring, still visually
  distinct from the confirmed fill. Server-side latency was measured at 3ms
  including during an active audio stream, so the delay was never the backend.

## Note for tomorrow

Chapters are underfilling badly - `ai_technology: 2 stories, 46w` against a
462-word budget. The binding constraint is story supply and segment substance,
not the budget. v5 raises substance; whether breadth follows depends on feed
yield.
