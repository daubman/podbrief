# Entity chip salience: the complaint is real, the obvious filter is not the fix

2026-09-16. Prompted by User 1 flagging two stories.

## The complaint

> "Why is Meta a topic chip? Semiconductors?"
> - on "China tightens travel restrictions for citizens"

    entities: ["China", "Meta", "Manus", "semiconductors", "travel restrictions"]

**These are not hallucinations.** The BBC body genuinely contains both, once each:

> "China keeps close scrutiny on sectors like semiconductors and AI..."
> "the co-founders of Manus - an AI company that had been acquired by Meta -
>  were reportedly barred from leaving China."

So extraction was accurate. The defect is SALIENCE: chips carry every proper
noun in the body rather than what the story is about. That is not cosmetic -
`/api/episodes/<id>/story-listened` and the rating handlers resolve a story's
entities and apply preference deltas, so rating this story teaches the system
something about Meta and semiconductors on the basis of one clause.

A second flag - "United States Senate vs Senate topic chips?" - was a genuine
entity-splitting defect and is FIXED (see `_US_SPELLING`), but the same story
also carried `politics` and `United States` as chips, which is this same class.

## The obvious filter, measured and REJECTED

Candidate: keep only entities whose name appears in the title or the summary.
It is deterministic, free, and it handles the flagged case exactly - it drops
Meta, Manus and semiconductors while keeping China and travel restrictions.

Measured over **738 recent stories / 3,447 entity mentions**, token-run matched
(no substrings, same discipline as `_is_token_run`):

    appear in title or summary : 2,248  (65.2%)
    body-only                  : 1,199  (34.8%)
    median chips per story      4 -> 3
    stories losing EVERY chip   10 (1.4%)

**34.8% is far too much collateral, and the losses are central, not incidental:**

    'Dave Shea'   on "The CSS Zen Garden dream, finally shipped"  - he CREATED it
    'Mozilla'     on the same story
    'FDA'         on "Health Care Roundup: Market Talk"
    'Rinse'       on "Archiving pirate radio station Kool FM"

A story's subject is frequently named first in the body, especially where the
headline is a pun or a teaser. So "not in the title" is not evidence of
"not central", and this filter would trade one salience error for a larger one.

**Not shipped.** Recorded so it is not re-proposed: the appeal of this heuristic
is that it fixes the exact case that was flagged, which is precisely the
condition under which this project has shipped bad rules before.

## What would actually be needed

Salience is a judgement about centrality, not a string test. The candidates, in
rough order of cost:

1. Ask the scorer for the entities the story is ABOUT, not the entities it
   MENTIONS. One word of prompt change - and `CLAUDE.md` records three separate
   measurements that adding a rule makes this model more conservative rather
   than more discriminating, plus the `foreign_domestic` result showing that
   adding one FIELD moved `better_topic` on 18% of stories. So this must be
   measured on the scorer's other outputs, not just on the chips.
2. Rank by frequency in the body and keep the top k. Cheap, but a story's
   subject is often named once and then pronouns take over.
3. Cosine of the entity against the story's own title/summary, using the
   embedding service that already exists. This is the one case in this project
   where embeddings answer the right question - "how related are these two
   things" - rather than "which of my categories is this", which is what the
   k-NN topic router got wrong (73% vs production's 87%).

None is shipped today. The class is documented and the flags are marked
reviewed with this finding rather than left open.
