# PodBrief: what we run, and how each piece fails

Written because too many problems were discovered late, by accident, while
debugging something else. Every entry below is a MEASURED observation with the
evidence that produced it - not documentation copied from a vendor.

---

## 1. Gemma 4 26B-A4B (the model that writes everything)

MoE, ~4B active parameters, Q4_K_XL GGUF, served by llama.cpp. Identical file on
the server (`llm:8080`) and the M5 (`:8081`) - md5 verified.

### IT REASONS BEFORE ANSWERING. This is the single most consequential fact.

Measured on one trivial relevance judgement:

| max_tokens | finish_reason | content | reasoning_content |
|---|---|---|---|
| 200 | `length` | **0 chars** | 674 chars |
| 600 | `stop` | 29 chars | 1121 chars |
| 1500 | `stop` | 29 chars | 1121 chars |

**~1100 characters of reasoning precede a 29-character answer.** If the budget
covers only the answer, the call returns an EMPTY STRING with no error.

This one fact caused at least five separate failures that were each
misdiagnosed as something else:

- DSPy evaluations returning "The LM returned an empty or null response"
  (task LM was at `max_tokens=1000`) - blamed on Qwen.
- Segments discarded as "too short" at `max_tokens=700`.
- The scorer's 21% baseline.
- A corrupted relevance optimisation run.
- A hand-written prompt A/B harness scoring 4% (115 of 120 unparsed).

**Rule: any call to this model needs the answer budget PLUS ~400 tokens of
reasoning headroom.** Current settings: `llm_complete` default 4000, segments
2000, DSPy task LM 4000.

### Other observed behaviour
- Returns JSON wrapped in ```json fences. Parsers must strip them.
- Emits 1 entity when asked for 4-6. Do not build metrics that require a count.
- Truncates source names ("Phys" for Phys.org). Prompt instructions do NOT fix
  this; repair deterministically after generation.
- Follows fetched article context OVER the title when they conflict - it will
  narrate an entirely different story. Guarded by `_article_matches()`.

---

## 2. Qwen 3.8 27B MLX (judge, via Ollama)

### Failure mode: reasons without limit, returns nothing
Worse than Gemma. On judgement tasks it produces hundreds of lines of
deliberation ("Wait, let's re-read Rule 7... *Self-Correction*...") and then an
empty `text` field with everything stranded in `reasoning_content`. Raising the
budget to 12000 did not fix it - the traces run longer than that.

Ollama's OpenAI-compatible endpoint **ignores** the `think` parameter. Only the
native `/api/generate` accepts `"think": false`, which does work.

**Therefore: never use Qwen through an OpenAI-compatible client.** The DSPy
proposer now defaults to Gemma for exactly this reason.

### Failure mode: will not spread its scores
As chapter/segment judge it gave **521 of 630 segments a top score**. Adding
explicit calibration anchors ("10 should be fewer than 1 in 10") moved a
40-segment A/B from 35/40 to 34/40. The same technique moved the relevance
filter 69% -> 15%, so the technique works; this model just will not rank.

**Use it to FIND bad output, not to label good output.** Its low scores were
accurate every time they were checked - including one segment that narrated a
completely different story.

### What does work
Ollama's native `format` parameter takes a JSON schema and is genuinely
grammar-constrained, unlike the OpenAI-compat `response_format` (which is
ignored, and asking for it makes output worse).

---

## 3. Feeds and article fetching

### 22 of 125 sources are headline-only
~1,800 stories. Hacker News alone: 582 stories, **median summary ZERO words**.
Also the Google News search feeds, Ars Technica (84% thin), Science Magazine.
Reddit is fine - it ships the full post body (104-174 words).

Mitigation: `_backfill_thin_summaries()` fetches the article before scoring for
summaries under 20 words, cached on `Story.content`. Verified: 6 of 8 HN stories
went from 0 to 350-457 words.

**Caveat: this only helps stories scored AFTER it shipped.** Anything scored
earlier keeps its thin summary permanently, which is why the 2026-08-30
afternoon episodes had 19-24 word segments in ai_technology and solar_energy.

### Google News URLs cannot be scraped
**4,073 stories** carry `news.google.com/rss/articles/CBMi...` redirect stubs.
They do not redirect over HTTP, the body contains no link, and the payload
decodes to Google's opaque `AU_yqLO...` identifier rather than a URL. Resolving
it requires their batchexecute endpoint - fragile and rate-limited.

**Treat Google News stories as summary-only.** Their segments will be short and
that is correct, not a defect.

### NYT is paywalled
Fetches return empty. Same practical consequence as Google News.

### Fetches can return the WRONG article
A paywall page, a homepage, or a neighbouring piece. The model then narrates
that instead: a segment for "The Cybersecurity Apocalypse Is Coming in Months"
described a Georgia police officer looking up licence plates. Guarded by
vocabulary overlap between the story and the fetched text.

---

## 4. Where inference runs (and what shares what)

| workload | endpoint | machine |
|---|---|---|
| production scoring, segments, chapters | `LLAMACPP_BASE_URL` = `http://llm:8080` | server |
| DSPy task + proposer | `DSPY_TASK_LM_BASE_URL` = M5 `:8081` | laptop |
| judge | `DSPY_JUDGE_BASE_URL` = M5 `:11435` relay | laptop |

**Production never depends on the laptop.** Episodes generate with it closed.

Concurrency measured at **1.02x** on the M5 - extra slots add memory, not
compute. So: one M5 job at a time, but M5 work and server work run in parallel
freely. An earlier guard that blocked optimisation whenever *any* pipeline ran
was based on a false premise and wasted the second machine.

In the example macOS setup used here, Ollama is loopback-only under a
LaunchAgent managed by the companion personal-infrastructure project (its
doctor script asserts this, and `brew services restart` regenerates the plist).
Reach it via the relay, which must run under `/usr/bin/python3` - the macOS
firewall blocks Homebrew's python3, so the relay binds but is silently
unreachable.

---

## 5. Measurement

Optimiser wins must clear sampling noise:

| val n | 1 example | std error | smallest detectable effect |
|---|---|---|---|
| 26 | 3.8pp | 9.8pp | **19.5pp** |
| 200 | 0.5pp | 3.5pp | 7.0pp |

Relevance returned 53.8% -> 57.7% on 26 examples - ONE example - and was
promoted before `_required_margin()` existed.

Other measurement traps found:
- `_load_examples` ordered by `created_at DESC LIMIT 100`, and labelling happens
  in batches, so it returned 100 rows of a SINGLE class. Every accuracy figure
  before that fix was measured on a pool containing one answer.
- An unparseable prediction fell through to `score=0.5`, which PASSES the "good"
  branch. Garbage was scored as correct, inflating the scorer baseline to 54%.
- Grading `better_topic` against stored examples is circular - those values are
  the model's own past output, not ground truth.

---

## 6. Known-unfixed

- Stories scored before the thin-summary backfill keep short summaries forever.
- Google News and NYT stories can never have full text.
- The freshness label set is thin (82/39, val=31) and many pairs carry a
  placeholder prior headline rather than a real one.
- The local judge cannot rank quality.
