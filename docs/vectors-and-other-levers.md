# Would embeddings help? Where, where not, and the lever that dwarfs them

Analysis 2026-09-15. Grounded in measurements already in this repo, not in
general enthusiasm. NOT BUILT - the embedding model on the M5
(`qwen3-embedding:4b`) currently answers `Invalid API Key` on both
`/api/embed` and `/api/embeddings`, and `:9931` does not serve it at all, so
none of this could be tested today.

## Ranked by MEASURED problem size x fit

### 1. Cross-day prior linking - the best fit in the system

`related_to` decides whether freshness is even asked the right question, and
**61.8% of 7,395 links describe a SEPARATE story**. A deterministic gate over
the two existing features was pre-registered and REJECTED: the bootstrap CI
spanned both limits, and the (3,0) bucket - most entity overlap, no shared title
word - is 42% SEPARATE. The recorded conclusion was **"more shared entities does
not mean more related"**.

That is a semantic-similarity problem currently solved with set overlap of
entity strings. It is the textbook case for embeddings, the failure mode is
documented, and there is already a labelled set: 179 hand-judged pairs plus
4,569 gate verdicts. **Highest expected value, and directly testable against
existing labels.**

### 2. Topic routing - could replace what shipped today at ~zero cost

Measured this morning: a dedicated topic prompt routes **+12.7pp** better, but
costs **+49%** on scoring because the cached shape breaks the scorer. A k-NN or
logistic classifier over embeddings of ~60,000 already-topiced stories would
cost roughly nothing per story.

It does NOT have to beat the LLM to be worth it - it only has to beat the
combined prompt's `better_topic`, which is the thing actually in production.
Evaluate on today's 150-story set: 30 hand labels and an independent judge's
verdict on 19 disagreements are already on disk.

### 3. Dedup pre-filter - cheap win, bounded

`_titles_match` is word overlap with a hand-tuned stop list, and the LLM dedup
call runs over ~60 candidates. An embedding pre-filter would shrink what reaches
the LLM. Bounded by the fact that dedup already scores 90% on 50 hand-verified
pairs, so there is not much headroom.

### 4. Entity variants - a WORSE fit than it looks

Today's sweep merged 259 split mentions with hand-written rules. Embeddings look
like the generalisation, but the traps are exactly where embeddings fail:
"Washington University" and "University of Washington" are near-identical
strings and different institutions; so are Miami University and the University
of Miami, York University and the University of York. Cosine similarity would
merge all three pairs confidently. **Use embeddings to PROPOSE, never to apply.**

### 5. Personalisation ranking - the weakest case here, though it is where
people reach first

Measured 2026-09-12: median relevance delta between listeners 0.059, 40% differ
by >=0.10. **Ranking already differentiates; supply is the constraint.**
`muscle_building` has 4 stories a fortnight. A better ranker over an empty pool
changes nothing.

## On RAG specifically, there is local evidence against the obvious form

Retrieval-augmented routing - fetch the k nearest previously-routed stories as
few-shot examples - is the natural design. But this codebase has a MEASURED case
of retrieved examples cancelling a real effect: on the segment prompt, the
read-back mechanism alone beat baseline **28-10**; the same mechanism plus three
worked examples scored **11-13**, and examples alone 20-20. Adding examples
destroyed the win.

So retrieval-as-few-shot must be measured, not assumed. Retrieval as a
RETRIEVER - finding candidate priors and duplicates, item 1 above - carries no
such evidence against it and is the form to build first.

## The lever that dwarfs all of this

Everything above is algorithmic. The measured hardware gap is not:

    production llama.cpp (server CPU)   prefill ~45 tok/s   decode ~14 tok/s
    the M5 on the LAN                                       decode 118-140 tok/s

**Roughly 8-10x on decode**, which is 65% of a scorer call. No embedding scheme
in this document is worth 8x. The M5 is not used for production inference
because it is a laptop that sleeps and changes networks, and the pipeline cannot
depend on it - that is a real constraint, not an oversight. But it means any
conversation about pipeline latency should start with "can this stage run on the
M5 when it is awake, and fall back to the server when it is not", which is
exactly the pattern `DSPY_TASK_LM_BASE_URL` already implements for DSPy.

A stage that is idempotent, resumable and non-deadline-critical - scoring
qualifies, since it already resumes from the DB - is the natural candidate.

## What to do first

1. Unblock `qwen3-embedding:4b` on the M5 (currently 401s).
2. Prior linking: embed the 179 hand-judged pairs, see whether cosine separates
   CONTINUES from SEPARATE where entity overlap provably did not. Cheap,
   decisive, uses labels that already exist.
3. Only if that works, topic routing against today's 150-story set.
4. Independently: measure what a scorer batch costs on the M5 versus the server,
   and whether an opportunistic "use the M5 if healthy" path is safe for scoring.
