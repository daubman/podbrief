# Staging the scorer: what the numbers say

Analysis 2026-09-15. NOT BUILT. Records the measurements that make a staged,
gated pipeline worth building, the one that makes part of it NOT worth building,
and the ordering the dependency graph actually allows.

## The measurement that reframes the whole question

The scorer is **decode-bound**, not prefill-bound. Median per batch call, from
1,221 logged prompts and responses:

    input   3,800 tokens   ->  ~74 s prefill  (@ 51 tok/s MEASURED 2026-09-15)
    output  1,790 tokens   ->  ~128 s decode  (@ 14 tok/s measured)

**CORRECTION.** The first version of this file put prefill at ~13 s by assuming
300 tok/s, called that "a conservative CPU estimate", and concluded prefill was
~10% of the cost. Measured on the real server it is **51 tok/s** - six times
slower - so prefill is **~37%** of a scorer call, not 10%. Decode still
dominates, but prefill is far too large to re-pay per stage.

That makes prompt caching load-bearing rather than a nice-to-have, and it is
worth far more than the staging itself.
That inverts the usual instinct: a staged pipeline does NOT get expensive because
it re-sends the stories, it gets cheaper if later stages generate less.

## What the scorer actually generates, per story

57 tokens of output per story, and it is not evenly spread:

| field | share | who needs it |
|---|---|---|
| `summary` (clean_summary) | **58.3%** | dedup and scoring ONLY - segments must never use it |
| `entities` | 25.4% | chips, preference learning, cross-day linking |
| `entity_relationships` | 4.3% | entity graph |
| `better_topic` | **3.7%** | routing - the field a topic gate turns on |
| `secondary_topic` | 3.1% | dual-topic stories |
| `id` / `duplicate_of` / `score` | 5.3% | bookkeeping, dedup, ranking |

**A topic-only first stage costs 3.7% of the current output to decide whether
the other 96% is worth generating.** That is the whole case for gating, in one
number.

## But the obvious gate does NOT pay for itself

Gating on "is this topic subscribed by anyone" drops **8.4%** of stories
(measured: 1,097 of 13,067 since 09-01). Run the arithmetic on a 316-story day:

    today          57 tok x 316                     = 18,012 tok
    topic-gated    9 x 316  +  52 x 289             = 17,872 tok

**A saving of 0.8%.** The gate is not selective enough to pay for the extra
stage. Anyone proposing this should stop here unless they gate on something
sharper.

## The gate that DOES pay is much later, and it is the summary

Only about **27% of scored stories ever reach the scriptwriter** (316 scored ->
86 in `used_story_ids` on 2026-09-15), and ~11% are narrated. The funnel that
removes the rest - relevance (~18%), freshness (42-58%), dedup, budget - all
runs AFTER the scorer has already written a `clean_summary` for every story.

Deferring `summary` (58% of output) to the survivors:

    stage A  route     id + better_topic + score      ~11 tok x 316  = 3,476
    stage B  tag       entities + secondary + rels    ~21 tok x 289  = 6,069
    stage C  condense  summary + duplicate_of         ~37 tok x  86  = 3,182
                                                              total = 12,727

**~29% less decode than today**, and the saving comes from not condensing 230
stories that were going to be thrown away.

**It is safe by construction.** Every consumer already reads
`clean_summary or summary` - segments.py, entities.py, story_audio.py,
routes/stories.py, routes/entities.py. A story that never reaches stage C simply
keeps its raw summary, which is what those call sites fall back to today.

## MEASURED: data-first caching works, 6.3x on every stage after the first

Through the REAL production path (`/v1/chat/completions`, same body shape
`_llamacpp_complete_json` sends), 20 stories, ~1,440 prompt tokens:

    instructions first, data last, different system per stage   (today's shape)
        stage 1  28.5 s    cached_tokens = 1
        stage 2  32.2 s    cached_tokens = 1

    IDENTICAL system, data FIRST, task last                     (proposed)
        stage 1  32.4 s    cached_tokens = 1
        stage 2   5.1 s    cached_tokens = 1428   <- of 1442
        stage 3   5.0 s    cached_tokens = 1428

Two conditions, both required: the system message must be IDENTICAL across
stages (it is part of the prefix), and the story block must come before the
task. `cache_prompt` defaults to true on this build, so no server flag is
needed; `usage.prompt_tokens_details.cached_tokens` reports it, which is how
this was verified rather than inferred from wall time alone.

## Caching is not optional here, and the prompts are currently shaped wrong

Staging multiplies prefill by the number of stages: 13 s becomes ~40 s per batch
and eats most of the gain. llama.cpp's server reuses the KV cache for a shared
PREFIX within a slot, so the fix is ordering: put the DATA FIRST and the
INSTRUCTION LAST, so every stage over the same batch shares a cacheable prefix.

Every prompt in this codebase currently does the opposite -
`build_freshness_prompt` is `{preamble}{instructions}\n\nStories:\n{json}` -
so there is no shared prefix between stages at all. The server also has no
`--cache-reuse` flag set, which would allow reuse across a mid-prompt mismatch.

Both are cheap to change and must be done BEFORE staging, or the measurement
will show staging is slower and the conclusion will be wrong.

## The stronger argument is quality, not speed

Three separate measurements in CLAUDE.md say the combined prompt is the problem:

- **"Adding a rule makes the model more conservative, not more discriminating"**,
  demonstrated on dedup, segment and relevance. The proposed mechanism is
  attention: a long prompt spends the model's judgement on itself. The scorer
  currently does FIVE jobs in one prompt.
- **Adding ONE output field moved `better_topic` on 18% of stories.** A
  `foreign_domestic` flag, additive and touching nothing else by construction,
  changed routing on nearly a fifth of the batch. That is direct evidence the
  fields in this prompt interfere with each other.
- **Every DSPy prompt is `optimisable: False`** because each signature judges ONE
  story while production judges a BATCH. A dedicated topic stage - a list of
  stories in, a topic per story out - is the first slot whose signature would
  match production exactly. **Staging is what unblocks prompt optimisation.**

A dedicated topic prompt can also afford what the combined one cannot: the full
topic list with descriptions, the source's declared topic as evidence, and the
`GENERIC_PARENT` rule stated rather than patched afterwards.

## The ordering the dependency graph allows

    fetch
      stage 1  junk predicates (no LLM, already exists)
      stage A  ROUTE      better_topic + score        all stories
               GATE       unsubscribed topic -> stop
      stage B  TAG        entities + secondary_topic  survivors
               (entities must precede freshness: _days_running resolves them)
      per user RELEVANCE  indices only, already cheap
               FRESHNESS  needs entities + prior coverage
      stage C  CONDENSE   summary + duplicate_of      only what reached here
      stage D  SEGMENT    from RAW summary + article, never clean_summary

**A gated-out story keeps everything already computed.** Its `better_topic` is
recorded, so if the listener later subscribes to that topic the story is already
routed; its entities, if stage B ran, still feed the entity graph. Gating stops
work, it does not discard it.

## What to measure before building

1. Re-order one existing prompt to data-first and confirm the KV cache actually
   reuses across calls. `prompt_tokens_details.cached_tokens` is reported.
2. Does dedup hold up on raw summaries instead of clean ones? There are 50
   hand-verified pairs and a documented 90% baseline to compare against.
3. Head-to-head on real batches, not a holdout. The relevance episode is the
   proof that an offline win on a per-story signature does not transfer.


---

# VERDICT 2026-09-15: measured, and it does NOT pay. Not built.

Four hypotheses tested against the real production server with the afternoon
runs held. Three failed outright and the fourth came out break-even.

## 1. Data-first caching works - CONFIRMED, 6.3x

Identical system message, story block BEFORE the task, three stages over the
SAME batch:

    stage 1  32.4 s   cached_tokens = 1
    stage 2   5.1 s   cached_tokens = 1428  (of 1442)
    stage 3   5.0 s   cached_tokens = 1428

This is real and reliable. It is also the ONLY pattern that caches.

## 2. Cross-batch instruction caching does NOT happen - and cannot be made to

Three real scorer batches sharing an **identical 1,351-token instruction
prefix**, novel story data each time:

    default config          cached = 1, 1, 1        ~70 s prefill each
    --cache-reuse 256       cached = 0, 1, 1        no change
    -b 4096 -ub 2048        cached = 0, 1, 1240     no change to the RATE
    --parallel 1            cached = 0, 1, 1        no change

`--slot-prompt-similarity` defaults to 0.10 and the shared prefix is 43% of the
prompt, so selection should allow it; empirically it does not reuse. The single
1240 was a coincidence of two random samples sharing leading stories, not the
instruction prefix.

**Every scorer batch re-prefills ~3,000 tokens at ~45 tok/s (~68 s).** That is
about 18 minutes per run, and none of the levers above move it.

## 3. Prefill is ~45 tok/s and batch size does not change it

`-b 4096 -ub 2048` against `-b 2048 -ub 512`: identical. Reverted.

## 4. The staged scorer is break-even

Per 20-story batch, using measured rates (prefill 45 tok/s, decode 14 tok/s):

    today          prefill 3,050 = 68 s  +  decode 1,790 = 128 s  =  196 s
    staged (3x)    A  68 + 9    = 77 s
                   B   5 + 45   = 50 s   (prefill cached)
                   C   5 + 74   = 79 s   (prefill cached)
                                          = 206 s

Staging costs ~10 s more in un-cached per-stage tails than it saves, because
**prefill is paid once per batch either way** - caching only removes a cost that
staging itself introduces. The gain has to come entirely from a gate reducing
DECODE in later stages, and the topic gate drops 8.4%, which brings it back to
196 s. Break-even.

A sharper gate does not rescue it. Adding per-user relevance (18%) does not help
because stages B and C must serve the UNION of both listeners' survivors, which
is ~90% of the batch, not 82%.

## What would have to change for this to be worth building

- A gate that drops **>30%** before the expensive fields, available WITHOUT
  per-user context. Freshness is the only filter that selective, and it needs
  entities and cross-day coverage, so it cannot run before entity extraction.
- Or prefill getting materially faster, which would make the un-cached
  per-stage tails free and turn break-even into a real gain.

## What IS still worth doing, on quality grounds rather than speed

Unchanged by any of this, and still the strongest argument in the file above:
the scorer does five jobs in one prompt, this project has measured three times
that a longer prompt makes the model more conservative rather than more
discriminating, and adding ONE output field moved `better_topic` on 18% of
stories. A dedicated topic stage is also the first DSPy signature that would
match production's batch shape. **That case has to be argued and measured on
output QUALITY, not on latency - the latency argument is now closed.**

Production was returned byte-identical: same args, same image digest
`sha256:1888c11d`, grammar enforcement re-verified.
