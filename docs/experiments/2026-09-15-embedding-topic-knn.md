# Pre-registration: can k-NN over embeddings replace the LLM topic stage?

Written 2026-09-15 22:10 EDT, before any embedding was computed.

## Why tonight

The topic stage shipped today is measured good - 0 niche-into-technology
widenings against the combined prompt's 10, and a 29% re-topic rate against
yesterday's 32%, so it is not over-moving. It also costs **+49% on scoring**,
which turned an already-late afternoon into a later one.

If cosine k-NN routes as well, the cost goes to roughly zero: one embedding call
per batch instead of a full generation.

## Test set

The 150 real stories from this morning's A/B, which already carry:
- 30 hand labels written before any arm output was read
- an independent judge's verdict on all 19 arm disagreements
- production's own recorded `better_topic`

## Training labels

Stories where the source's declared topic SURVIVED production's routing
(`source_topic == final topic`). Those are cases where the model and the source
agree, which is the strongest cheap label available. Test stories are excluded.

This deliberately does NOT train on `better_topic`, which would distil the
combined prompt's errors - the very thing being replaced.

## Pre-registered bar

Accuracy measured on the 30 hand labels, which is the only human ground truth.

    arm A, production combined prompt   87%   (already measured)
    arm B, dedicated LLM topic stage    97%   (already measured)

- **k-NN >= 93%** -> it is within reach of the LLM stage. Ship it as the router
  and turn the LLM stage off, keeping the LLM for ties.
- **87% <= k-NN < 93%** -> it beats production but not the stage. Report only;
  the stage stays.
- **k-NN < 87%** -> worse than what is already live. Abandon.

VOID if fewer than 25 of the 30 hand-labelled stories can be scored.

## Result

### ABANDON. k-NN tops out at 73%, below the 87% already in production.

6,000 training vectors, 30 hand-labelled test stories, distance-weighted vote:

    k= 1   70%
    k= 3   70%
    k= 5   73%   <- best
    k=10   70%
    k=20   70%

    production combined prompt   87%
    dedicated LLM topic stage    97%

The pre-registered rule for <87% was abandon, because it is worse than what is
already live. No threshold, no k, and no amount of extra training data rescues a
14-point gap.

### Why this fails where the prior gate succeeded

Both are "embed the text, compare vectors", and the outcomes are opposite -
AUC 0.907 there, worse-than-baseline here. The difference is what the task
actually is:

- **Prior linking asks "are these two texts about the same thing".** That is
  pure semantic similarity between two pieces of text, which is exactly what an
  embedding measures.
- **Topic routing asks "which of 37 editorial buckets does this belong to".**
  The buckets are a LISTENER'S taxonomy, not a property of the text, and the
  rules that matter are not semantic at all: never widen homelab into
  technology, us_news and world_news are GEOGRAPHIC not topical, sports results
  go to Sports but a story about a league's finances does not. A
  nearest-neighbour vote cannot represent "narrow but never widen" - it has no
  notion of the source's declared topic as evidence, which is the single
  strongest signal the LLM prompt uses.

**The general rule this supports:** embeddings answer "how similar are these two
things", and are the wrong instrument for "which of my categories is this",
whenever the categories encode rules rather than similarity.

### So the +49% stands for now

The LLM topic stage stays, because nothing cheaper reaches it. The cost problem
is unsolved, and the honest next candidates are a smaller model for this one
call, or the cached shape, which is blocked on the scorer reorder having broken
its other outputs.
