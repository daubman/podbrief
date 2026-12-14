# AGENTS.md

PodBrief generates a personalised daily news podcast for **two listeners** from
~278 RSS/API sources, scored and narrated by a local Gemma 4 26B model, and
published to Spotify. It runs unattended four times a day.

This file is the short version of how to work here and is not specific to any one
agent or model. `CLAUDE.md` is the long-form engineering record - start with its
**CURRENT STATE** section, which is what is true right now, then use the rest as
reference. Most plausible-sounding changes in this codebase have already been
tried and measured; several made things worse and are documented as rejected.

`HANDOFF.md` (gitignored, per-install - a fresh clone starts without one)
carries session-to-session state: what the previous session had in
flight, what is known-broken and deliberately unfixed, and what is still unknown.
Read it when resuming a task, and update it when you stop.

## The single most important thing

**The listeners are two real people and a broken run means no episode.** There is
no staging environment. A pipeline runs at 02:00, ~04:45, ~11:45 and ~16:00 local
and takes hours. Before touching anything that runs in a pipeline, check nothing
is in flight, and prefer a change that fails open.

## Orientation in ten minutes

```
pipeline/aggregator.py    fetch RSS -> Story rows            (shared)
pipeline/scorer.py        LLM enrichment: score, entities,
                          clean_summary, duplicate_of         (shared)
pipeline/scriptwriter.py  freshness, relevance, selection,
                          chapter assembly                    (PER LISTENER)
pipeline/segments.py      one narration paragraph per story   (shared, cached)
pipeline/tts.py           Kokoro                              (per listener)
pipeline/uploader.py      Spotify                             (per listener)
pipeline/orchestrator.py  runs the above, owns the rounds loop and the reserve
app.py                    scheduler; _estimate_pipeline_duration lives here
```

`docs/continuous-enrichment.md` has the measured split: **86% of LLM time is
shared, user-independent work**, 14% is genuinely per-listener. That number
shapes most architecture decisions here.

## Before you change anything

```bash
.venv/bin/ruff check .
.venv/bin/python -m pytest tests/ -x \
  --ignore=tests/test_story_selection.py \
  --ignore=tests/test_llm_integration.py \
  --ignore=tests/test_weather.py
node scripts/validate-jsx.js          # required if templates/index.html changed
```

1,174 tests. Many encode a measured lesson rather than a unit behaviour - if one
fails, read its docstring before changing it. Several deliberately strip comments
and docstrings with `ast` before searching source, because a raw grep has three
times matched a rule's *documentation* instead of the rule.

## Deploying

**Always `./scripts/safe-deploy.sh --all`.** Never scp by hand, never
`docker compose up -d --force-recreate`, never `restart` without deploying.

- It GATES on an in-flight pipeline or DSPy run and exits non-zero. It fails
  CLOSED: an unreadable probe is itself a reason to refuse.
- Python caches imported modules, so files must ship *and* the container must
  restart. Scoring resumes from the DB, so restarts are cheap.
- `--all` sends everything that differs and re-checks drift afterwards. Naming
  files by hand is how code silently stops shipping.
- **A `restart` does not apply `compose.yaml` changes.** Env vars need
  `up -d --force-recreate`, which kills a running pipeline - gate it separately.
- If the gate refuses, wait in a loop. `FORCE=1` exists and has never been right.

## Measurement discipline

This project's failure mode is a confident number that does not survive contact
with production. Every rule below was paid for.

1. **Measure how often the pattern actually occurs** before building a rule for
   it. A filter for 3 stories in 1,165 was correctly rejected.
2. **Pre-register the criterion and the interpretation of every outcome** before
   running. Never move a threshold to admit a result.
3. **Use a control group** for anything that judges a batch. Changing one entry
   perturbs the whole prompt; without a control that churn reads as effect.
4. **Decide on the confidence interval, not the point estimate.**
5. **Temperature is part of the prompt.** A prompt validated at 0 must RUN at 0.
   An A/B at 0.7 measures sampling unless it clears an ~8-18% churn floor.
6. **Check the INPUT before blaming the prompt.** About half the "prompt problems"
   here were corrupt inputs: a wrong prior, a missing field, page furniture
   stored as an article.
7. **A logged answer is not a label.** Grading against what production answered
   makes the objective "reproduce the previous prompt" and returns +0.0pp forever.
8. **Validate a judge before believing it, and accept that it may fail.**
   Hand-label a sample and write it to disk BEFORE reading any model output. On
   2026-09-17 two judges from different families scored 75% and 71% against the
   same hand labels **with opposite biases** - which is itself the finding: the
   task was a threshold, not an error rate. If your judge disagrees with
   production in the same direction as your hypothesis, suspect the judge.
9. **Wait for the run to finish.** A partial result extrapolated as converged is
   the same error as trusting one sampled draw. A rate read at 2 chunks of 10
   said 43.5%; the full population said 61.8%.
10. **Attribute the cost before arguing about architecture.** 33% of LLM time was
    one unnamed bucket until it was tagged with `purpose()`; it turned out to
    contain three shared stages and changed the conclusion.

## Compute

| where | env var | what for |
|---|---|---|
| server llama.cpp | `LLAMACPP_BASE_URL` (`http://llm:8080`) | the production pipeline |
| M5 `:9931` | `DSPY_TASK_LM_BASE_URL` | experiments, bearer auth required |
| M5 `:11434` | (none) | Ollama, **NO AUTH**, home LAN only |

- The M5 is a **laptop on DHCP**, reached by IP from a comma-separated failover
  list. `.local` mDNS does not resolve from the server or the container.
- **Never reference `:11434` in shipping code** - no authentication of any kind.
  A test enforces this. It is fine for a script that only ever runs on the LAN.
- Any A/B whose winner will ship must run `gemma4-26b`, the same weights
  production serves. `task_lm_model()` raises rather than substituting.
- For an INDEPENDENT judge use a different family - but validate it (see rule 8).
- `/health` is at the ROOT, not `/v1/health`. Read `reasoning_content` when
  `content` is empty. Pass `reasoning_effort: "none"` or the whole token budget
  goes to thinking and you get an empty answer that looks like data.
- Never run LLM work against the production endpoint while a pipeline is active.
- Long jobs must be launched detached; an ssh-backgrounded process dies with the
  session.

## Reporting

Report substance: a measured result, a bug found and fixed, a negative result
with its interval. Not status updates asking permission to continue. Say plainly
when something is unmeasured, blocked or reverted - and when a number you gave
earlier turns out to be wrong, correct it and say what changed. Several entries
in `CLAUDE.md` are corrections of its own earlier claims; that is the intended
standard, not an embarrassment.
