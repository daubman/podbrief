"""DSPy-based prompt optimization for PodBrief LLM calls.

Uses labeled examples from the llm_examples table to optimize prompts.
Prefers Claude as the optimizer model (better instruction generation),
falls back to the local Gemma model if no API key is configured.

The optimization produces improved instruction text and curated few-shot
examples that are stored in PromptConfig for optional deployment.
"""
import json
import logging
import re
import threading
from datetime import datetime, timezone

from pipeline.progress import log
from pipeline.spend_tracker import record, watermark

_optimize_lock = threading.Lock()
_is_optimizing = False
_live_status = {
    "prompt_key": None,
    "step": None,
    "trial": 0,
    "total_trials": 0,
    "best_score": 0,
    "current_score": 0,
    "baseline_score": 0,
    "trial_scores": [],
    "instructions_proposed": [],
    "started_at": None,
}


def get_live_status():
    return dict(_live_status)


def is_llm_busy():
    """Is a PIPELINE THREAD alive. Not a statement about any LLM or the M5.

    The name is misleading and has caused a real error: surfaced as `llm_busy`
    in /api/prompts/status, it was read as "the M5 is serving the pipeline" and
    reported that way in three consecutive status updates, leaving the M5 idle
    for ~50 minutes. The pipeline runs on the server's own llama.cpp
    (LLAMACPP_BASE_URL) and DSPy runs on the M5 (DSPY_TASK_LM_BASE_URL) - they
    are different machines and are MEANT to run in parallel.

    This is only a contention signal when DSPy would fall back onto the
    server's LLM, which is exactly how run_optimization() uses it.
    """
    from routes.helpers import _pipeline_threads
    return any(t.is_alive() for t in _pipeline_threads.values())


def _resolve_task_model_id(base):
    """The model id `base` answers to. The M5 is a ROUTER: it matches the
    request's `model` field exactly and returns HTTP 400 for anything else,
    while the production server serves one model and ignores the name. So
    LLM_MODEL is wrong on the router - sending "gemma-4-26b-a4b" there made
    every auto-optimizer call of 2026-11-01/02 fail LMInvalidRequestError.
    Probe /v1/models like scripts/lib_endpoint.task_lm_model does: pick the
    served id matching gemma+26b, never a different family."""
    import os
    from config import LLM_MODEL
    override = (os.getenv("DSPY_TASK_LM_MODEL") or "").strip()
    if override:
        return override
    if base:
        import urllib.request
        try:
            req = urllib.request.Request(
                f"{base}/v1/models",
                headers={"Authorization": f"Bearer {_bearer_for_task_lm()}"})
            ids = [m["id"] for m in
                   json.load(urllib.request.urlopen(req, timeout=10))["data"]]
            for i in ids:
                if "gemma" in i.lower() and "26b" in i.lower():
                    return i
            log(f"[DSPy] {base} serves {ids}, none gemma+26b - "
                f"falling back to {LLM_MODEL}")
        except Exception as e:
            log(f"[DSPy] /v1/models probe on {base} failed ({e}) - "
                f"falling back to {LLM_MODEL}")
    return LLM_MODEL


def _task_lm():
    """The model that will actually RUN the optimized prompt in production.

    This has to be the local Gemma, not Claude. Optimizing a prompt as executed
    by Sonnet and then deploying it to Gemma 4 measures the wrong thing
    entirely: on the dedup task Sonnet scores 100% at baseline, so there is
    nothing for the optimizer to improve, while the Gemma that actually ships
    the prompt sits at 48%. It also means nearly every paid call in a run was
    Sonnet doing task execution rather than instruction proposal.

    DSPY_TASK_LM_BASE_URL points this at a faster llama.cpp/MLX endpoint (for
    example one running on the M5 Max over the LAN) without changing which model
    production uses. It must serve the SAME model as production or the
    measurement stops transferring.
    """
    import os
    import dspy
    from config import LLAMACPP_BASE_URL

    # Comma-separated CANDIDATES, tried in order. The fast endpoint is a laptop:
    # it sleeps, and its address changes with the network - on the LAN it may be
    # 192.0.2.11, but when the machine is remote and VPNed in the server
    # reaches it on the tunnel address instead. A single hardcoded host meant
    # every run silently fell back to the server's own CPU the moment the laptop
    # moved, which both slows the run and contends with a live pipeline.
    candidates = [c.strip() for c in
                  os.getenv("DSPY_TASK_LM_BASE_URL", "").split(",") if c.strip()]
    base = ""
    for candidate in candidates:
        import urllib.request
        # A base may be written with or without the /v1 suffix. Health lives at
        # the ROOT and is the only unauthenticated route, so strip it here and
        # keep `base` suffix-free - every caller appends /v1 itself.
        candidate = candidate.rstrip("/")
        root = candidate[:-3].rstrip("/") if candidate.endswith("/v1") else candidate
        try:
            urllib.request.urlopen(f"{root}/health", timeout=3).read()
            base = root
            log(f"[DSPy] Task model: using fast endpoint at {base}")
            break
        except Exception as e:
            log(f"[DSPy] Fast task endpoint {candidate} unreachable ({e})")
    if candidates and not base:
        # Do NOT quietly fall back. The server runs the SAME model file, so
        # fidelity is fine - the problem is contention: that endpoint serves the
        # live pipeline, and competing for it has caused pipeline thread
        # timeouts. A run that waits costs nothing; a run that stalls an episode
        # costs the listener. Set DSPY_ALLOW_SERVER_LM=1 to override.
        if os.getenv("DSPY_ALLOW_SERVER_LM", "").strip() not in ("1", "true", "yes"):
            raise RuntimeError(
                f"No fast task endpoint reachable (tried {', '.join(candidates)}). "
                f"Refusing to fall back to {LLAMACPP_BASE_URL}, which serves the "
                f"live pipeline. Bring the fast endpoint up, or set "
                f"DSPY_ALLOW_SERVER_LM=1 to accept the contention.")
        log(f"[DSPy] No fast endpoint reachable; DSPY_ALLOW_SERVER_LM is set, "
            f"falling back to {LLAMACPP_BASE_URL} despite pipeline contention")
    if not base:
        base = LLAMACPP_BASE_URL
    model = _resolve_task_model_id(base)
    log(f"[DSPy] Task model: {model} at {base}")
    return dspy.LM(
        model=f"openai/{model}",
        api_base=f"{base}/v1",
        api_key=_bearer_for_task_lm(),
        # A hung request must not block the run forever. There was no timeout
        # here, so a single stalled call froze a 24-case A/B after one case and
        # produced nothing for six and a half hours. Over a VPN this is the
        # expected failure, not an exotic one: a tunnel re-key can leave a
        # half-open connection that never returns AND never errors, so the
        # client waits indefinitely for a reply that will not come.
        #
        # Generous, because Gemma reasons for a long time before answering on a
        # big prompt - the point is to bound the hang, not to cut off real work.
        timeout=300,
        num_retries=2,
        # Gemma 4 reasons before answering: ~1100 characters of
        # reasoning_content precede a 29-character JSON answer. At
        # max_tokens=200 it returns an EMPTY string with finish_reason=length,
        # and at 1000 a longer deliberation does the same - which is what
        # produced "The LM returned an empty or null response" for every DSPy
        # evaluation on 2026-08-30. Measured: 600 is the floor for a trivial
        # judgement, so leave real headroom.
        #
        # 4000 was still not enough: the relevance run of 2026-09-01 logged
        # "LM response was truncated due to exceeding max_tokens=4000" during a
        # full evaluation. A truncated response parses as no answer and scores
        # as WRONG, so a candidate that reasons at length is penalised for
        # reasoning rather than for being wrong - and the penalty lands
        # unevenly across candidates, which is worse than a uniform one. CPU
        # time is the cheap resource here; a wasted trial is not.
        max_tokens=int(os.getenv("DSPY_TASK_MAX_TOKENS", "12000")),
        cache=True,
    )



# The thread that first calls dspy.configure() OWNS the global settings; DSPy
# 3.x raises "dspy.settings can only be changed by the thread that initially
# configured it" for any other thread. Each optimisation runs on its own thread,
# so only the FIRST run after a container restart could ever succeed - every
# later one died instantly, including the auto-optimizer's scheduled runs. The
# fix is to set the task LM thread-locally instead, which any thread may do.
_dspy_owner_thread = None


def _set_task_lm(task):
    """Point DSPy at the task model from whichever thread we are on."""
    import threading
    import dspy
    global _dspy_owner_thread
    me = threading.get_ident()
    if _dspy_owner_thread is None or _dspy_owner_thread == me:
        try:
            dspy.configure(lm=task)
            _dspy_owner_thread = me
            return
        except RuntimeError:
            pass
    # Another thread owns the global settings. dspy.context() is thread-local
    # and always permitted; entering it without a `with` block sets it for the
    # remainder of THIS thread, which is exactly the run's lifetime.
    try:
        dspy.settings.configure(lm=task)
    except RuntimeError:
        ctx = dspy.context(lm=task)
        ctx.__enter__()
        log("[DSPy] Task LM set thread-locally (global settings owned by "
            "another thread); this is normal for any run after the first.")


def _configure_dspy():
    """Set up DSPy with the best available model.

    Two distinct roles, deliberately split:
    - prompt_model (Claude Sonnet 5): proposes candidate instructions. Few calls
      per run, and worth a strong model.
    - task_model (local Gemma): executes the prompts under evaluation. Hundreds
      of calls per run, free, and the only thing whose score transfers to
      production.

    Two layers of caching on the paid side:
    - DSPy local cache (cache=True): identical inputs skip API calls entirely
    - Anthropic prompt caching (cache_control_injection_points): marks system
      messages and last user message for server-side caching, giving 90% discount
      on repeated prefixes within 5-min windows
    """
    import os
    import dspy
    from config import ANTHROPIC_API_KEY, LLAMACPP_BASE_URL, LLM_MODEL

    # DSPY_PROPOSER=local keeps a run entirely free.
    #
    # Point it at the GEMMA endpoint, not Qwen. Qwen 3.8 reasons at extreme
    # length on judgement tasks - the 2026-08-30 logs show hundreds of lines of
    # deliberation ("Wait, let's re-read Rule 7...") ending in an EMPTY text
    # field, which DSPy then scores as nothing. Raising the budget to 12000 did
    # not help because the traces run longer than that. Gemma answers directly.
    #
    # Override with DSPY_PROPOSER_MODEL / DSPY_PROPOSER_BASE.
    # DSPY_TASK_LM_BASE_URL is a comma-separated FAILOVER LIST, not a URL. Taken
    # raw it produced api_base="http://a,http://b/v1", which cannot resolve - so
    # the local proposer never worked when more than one address was configured.
    # Probe it the same way the task model does.
    proposer_base = os.getenv("DSPY_PROPOSER_BASE", "").strip()
    if not proposer_base:
        import urllib.request as _u
        for _c in [c.strip().rstrip("/") for c in
                   os.getenv("DSPY_TASK_LM_BASE_URL", "").split(",") if c.strip()]:
            _root = _c[:-3].rstrip("/") if _c.endswith("/v1") else _c
            try:
                _u.urlopen(f"{_root}/health", timeout=3).read()
                proposer_base = _root
                break
            except Exception:
                continue
    if os.getenv("DSPY_PROPOSER", "").lower() == "local" and proposer_base:
        model = os.getenv("DSPY_PROPOSER_MODEL", LLM_MODEL)
        lm = dspy.LM(
            model=f"openai/{model}",
            api_base=f"{proposer_base}/v1",
            timeout=300,
            num_retries=2,
            api_key=_bearer_for_task_lm(),
            max_tokens=4000,
            cache=True,
        )
        log(f"[DSPy] Proposer: local {model} (no API spend)")
        task = _task_lm()
        _set_task_lm(task)
        return lm

    if ANTHROPIC_API_KEY:
        lm = dspy.LM(
            model="claude-sonnet-5",
            api_key=ANTHROPIC_API_KEY,
            max_tokens=1000,
            cache=True,
            cache_control_injection_points=[
                {"location": "message", "role": "system"},
                {"location": "message", "index": -1},
            ],
        )
        log("[DSPy] Proposer: Claude Sonnet 5 with Anthropic prompt caching")
    else:
        lm = dspy.LM(
            model=f"openai/{LLM_MODEL}",
            api_base=f"{LLAMACPP_BASE_URL}/v1",
            api_key="not-needed",
            max_tokens=1000,
            temperature=0.7,
        )
        log("[DSPy] Using local Gemma (add ANTHROPIC_API_KEY for Claude)")

    # Evaluation runs on the task model, so configure that globally and hand the
    # paid proposer to MIPROv2 separately.
    task = _task_lm()
    _set_task_lm(task)
    return lm


# --- DSPy Signatures ---

def _build_signatures():
    import dspy

    class ScoreStoryBatch(dspy.Signature):
        """Analyze each story for a daily news podcast."""
        # The managed slot is only the preamble above; the criteria spec and
        # the story list are production's fixed data section, reproduced here
        # in the field description so the task matches what production asks.
        stories = dspy.InputField(
            desc="JSON list of stories to enrich, each with id, title, summary, "
                 "topic and source. For each story provide: score (0.0-1.0 "
                 "timeliness/significance/uniqueness), entities (key people, "
                 "orgs, places, named programs plus 1-2 lowercase concepts), "
                 "summary (clean 1-2 sentence fact), duplicate_of (id of a "
                 "story in this batch covering the EXACT SAME event, else "
                 "null), better_topic (reclassification or null), "
                 "secondary_topic or null, entity_relationships (optional "
                 "child/parent/type entries)")
        results = dspy.OutputField(
            desc='JSON object {"stories": [{id, score, entities, summary, '
                 'duplicate_of, better_topic, secondary_topic, '
                 'entity_relationships}]}')

    class CheckFreshness(dspy.Signature):
        """Determine if a news story represents genuinely new information or is a rehash of previously covered content. Fresh means a new event, escalation, outcome, or development. Stale means the same situation rehashed, an opinion piece, or updated numbers on an already-covered event."""
        story_title = dspy.InputField(desc="Today's candidate story headline")
        story_entities = dspy.InputField(desc="Key entities in the story")
        previous_coverage = dspy.InputField(desc="What was previously covered about this topic")
        judgment = dspy.OutputField(desc="JSON with: fresh (true/false), reasoning (one sentence explaining why)")

    class FilterRelevance(dspy.Signature):
        """Decide if a news story should be excluded from a personal daily podcast. Exclude foreign domestic issues with no global impact, celebrity gossip, product listings, local crime without policy angle, personal anecdotes, and niche trade publications. A story sitting in a topic the listener SUBSCRIBED to has already been chosen by subject matter; do not exclude it for being niche."""
        story_title = dspy.InputField(desc="News story headline")
        story_topic = dspy.InputField(desc="Assigned topic category")
        story_source = dspy.InputField(desc="News source name")
        listener_location = dspy.InputField(desc="Listener's location")
        listener_context = dspy.InputField(desc="Topics the listener subscribed to")
        judgment = dspy.OutputField(desc="JSON with: exclude (true/false), reason (one sentence)")

    class ClusterDuplicatesBatch(dspy.Signature):
        """Group these news stories by the specific event they cover.

        RULES:
        - Group stories covering the EXACT SAME event from different sources.
        - Do NOT group stories just because they share a topic, entity, or person.
        - Single stories get their own group."""
        stories = dspy.InputField(
            desc="JSON list of stories to group, each with idx, topic, source "
                 "and title")
        groups = dspy.OutputField(
            desc='JSON object {"groups": [[idx, ...]]} covering every story '
                 'exactly once')

    class FilterRelevanceBatch(dspy.Signature):
        """You are an editorial filter for a personalized daily news podcast. Evaluate each story and identify those that should be EXCLUDED.

        Most stories that reach you have already passed scoring and topic filters. Remove the clear misfits, not the borderline ones - typically 10-20% of a batch warrants exclusion, and excluding too much is worse than letting a mediocre story through."""
        stories = dspy.InputField(desc="JSON list of stories to judge, each with idx, title, topic, source and summary")
        listener_location = dspy.InputField(desc="Listener's location")
        listener_context = dspy.InputField(desc="Topics the listener subscribed to")
        exclude_indices = dspy.OutputField(desc="JSON list of the idx values of stories to EXCLUDE")

    class WriteChapter(dspy.Signature):
        """Write a podcast chapter covering news stories. Be a reporter, not a commentator. Cover ALL provided stories with roughly equal space. Use specific facts, names, numbers. Never fabricate content. Use neutral transitions between unrelated stories."""
        chapter_info = dspy.InputField(desc="Topic, number of stories, and story titles to cover")
        quality_assessment = dspy.OutputField(desc="JSON with: coverage_complete (true/false), n_stories_covered, has_filler (true/false), has_hallucination (true/false)")

    class WriteSegment(dspy.Signature):
        """Compare a story's summary against the narration paragraph written from it.

        Frame this as a CHECKABLE COMPARISON, never as a quality verdict. Asking
        the model whether a paragraph was "good" or "bad" came back
        systematically inverted: the good paragraphs are the long ones and the
        model reads brevity as quality, so it called detailed narration bad and
        headline restatements good. Measured on the same 220 labelled segments,
        that framing scored 0.26 balanced accuracy untuned and 0.47 after
        MIPROv2 - both below the 0.50 trivial baseline. Asking instead whether
        the specifics in the summary survived into the narration scored 0.64
        with no optimization at all.
        """
        story_info = dspy.InputField(desc="Source name, title and summary of a single story")
        segment_text = dspy.InputField(desc="The narration paragraph written for this story")
        quality_assessment = dspy.OutputField(
            desc='Exactly one word. "USED" if the narration carries most of the '
                 'concrete specifics the summary offers - names, numbers, dates, '
                 'places, and the mechanism of what happened. "OMITTED" if it '
                 'leaves most of them out, refers to something it never states, '
                 'or contradicts the summary. If the summary itself has almost no '
                 'specifics, answer USED: there was nothing to leave out. Do not '
                 'reward brevity and do not penalise length.')

    class ChapterJudge(dspy.Signature):
        """Score a podcast chapter 0-10 on four dimensions. Be strict: 5 is average, 7+ requires good work."""
        source_stories = dspy.InputField(desc="Story titles that should be covered")
        chapter_text = dspy.InputField(desc="The chapter text to evaluate")
        scores = dspy.OutputField(desc="JSON: {coverage: 0-10, faithfulness: 0-10, quality: 0-10, flow: 0-10}")

    return {
        "scorer": ScoreStoryBatch,
        "freshness": CheckFreshness,
        "relevance": FilterRelevanceBatch,
        "dedup": ClusterDuplicatesBatch,
        "chapter": WriteChapter,
        "segment": WriteSegment,
        "chapter_judge": ChapterJudge,
    }


# --- Metrics ---

def _warn_if_empty(raw, where):
    """A local reasoning model that returns nothing is a budget problem."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        log(f"[DSPy] Empty response in {where} - a reasoning model likely spent "
            f"its whole token budget before emitting content")
        return True
    return False


def _parse_json_safe(text):
    try:
        if isinstance(text, dict):
            return text
        return json.loads(text)
    except Exception:
        try:
            import re
            m = re.search(r'\{[^{}]+\}', str(text))
            if m:
                return json.loads(m.group())
        except Exception:
            pass
    return {}


def _scorer_metric(example, prediction, trace=None, slice_weights=None):
    """Fraction of LABELED slices the batch enrichment gets right.

    Production enriches ~20 stories per call and returns {"stories": [...]}.
    `example._slice_gold` maps story id -> a per-slice check:
      {"kind": "score", "want": bool}  - the story deserved a score >=0.45
                                       (or below it); user ratings and admin
                                       demotes carry this.
      {"kind": "topic"}                - a wrong_topic flag: production's
                                         better_topic was wrong, so a pass is
                                         emitting a DIFFERENT non-null reroute
                                         (or any reroute when it emitted none).
      {"kind": "topic_match", "want": t} - a reviewed correction names the
                                         right topic; pred must emit it.

    The score half of the check is gated on the slice's output being
    structurally sound - parsable, a numeric score, a usable entity list -
    for the same reason the old metric gated classification on entities: a
    candidate could sharpen the 0.45 boundary while quietly breaking the
    fields nothing labels.
    """
    pred = _parse_json_safe(getattr(prediction, "results", None))
    entries = pred.get("stories") if isinstance(pred, dict) else None
    if not isinstance(entries, list) or not entries:
        return False
    by_id = {str(e.get("id")): e for e in entries
             if isinstance(e, dict) and e.get("id") is not None}
    gold = getattr(example, "_slice_gold", None)
    if not gold:
        return False

    def _norm(v):
        return (v or "").strip().lower().replace(" ", "_").replace("&", "and")

    blocked = None
    hits = 0
    total_w = 0.0
    # Per-slice credit, never batch-zeroing. Until 2026-12-08 any structural
    # failure on one labeled slice zeroed the WHOLE batch (`return False`),
    # while the always-majority trivial baseline was computed analytically
    # from label counts and never suffered the same risk. A real candidate at
    # temperature could therefore never beat the floor no matter how good its
    # boundary judgement: measured candidates plateaued at ~47% against a 74%
    # "trivial" that was structurally perfect by construction. A structural
    # failure now counts as a miss on that slice only, which also gives the
    # optimizer a smoother reward to climb.
    for sid, want in gold.items():
        e = by_id.get(str(sid))
        if e is None:
            continue
        if want.get("kind") == "topic_match":
            c = _norm(e.get("better_topic")) == _norm(want.get("want"))
            hits += c
            if slice_weights:
                total_w += 1.0
            continue
        if want.get("kind") == "topic":
            got = _norm(e.get("better_topic"))
            c = bool(got) and got != _norm(want.get("logged"))
            hits += c
            if slice_weights:
                total_w += 1.0
            continue
        ents = e.get("entities")
        # Catch genuine degradation - no entities at all, all generic filler, or
        # an absurd list - without letting entity COUNT dominate the metric.
        # Requiring two dropped the measured baseline to 21% on a balanced set,
        # because the model routinely returns a single correct entity
        # ("entities": ["Six Flags"]). One real entity is thin, not broken.
        if not isinstance(ents, list) or len(ents) > 12:
            continue
        if blocked is None:
            from pipeline.entities import _get_blocked_entities
            blocked = _get_blocked_entities()
        real = [x for x in ents if isinstance(x, str) and x.strip()
                and x.strip().lower() not in blocked]
        if not real:
            continue
        score = e.get("score")
        if not isinstance(score, (int, float)):
            continue
        correct = (score >= 0.45) == bool(want.get("want"))
        if slice_weights:
            w = slice_weights.get(bool(want.get("want")), 1.0)
            hits += w if correct else 0.0
            total_w += w
        else:
            hits += correct
    if slice_weights and total_w:
        # Weighted mean: a constant predictor scores the weight-share of one
        # class per batch, so the trivial floor is the class balance, not the
        # raw majority rate - at the measured 92/8 slice skew plain accuracy
        # would grade majority mimicry at 92% and discrimination below it.
        return hits / total_w
    return hits / len(gold)


# A label written under the CORRECTNESS convention says whether production's
# answer was right. Earlier labels for these prompts were derived mechanically
# from the output itself ('good' iff the model said fresh), so they restate the
# answer rather than judging it - flipping on those would invent disagreements
# that no one ever recorded. Only these sources may flip a target.
REVIEWED_CORRECTNESS_SOURCES = ("opus_review_v2", "admin_verdict")

# Prompts whose output is a single boolean decision. For these, `_label` means
# "was production RIGHT", which is a different axis from the class itself - so
# anything that needs the CLASS (stratifying a split, weighting a metric) must
# go through _example_class, not _label. For detector-style prompts (segment,
# chapter) the label IS the class and _example_class falls through to it.
BINARY_FIELDS = {"freshness": "fresh", "relevance": "exclude", "dedup": "duplicate"}

# Prompts that consume per-story slice labels (llm_example_slice_labels) as
# ground truth: their logged examples are batches, so the label lives on the
# (example_id, story_id) pair rather than the row.
SLICE_LABELED_KEYS = {"relevance", "scorer", "dedup"}

# Sources that carry a real human or reviewed verdict - the only ones allowed
# to act as ground truth (flip a logged verdict or feed the metric). User
# ratings and flags are the want itself; reviewed sources are verified
# corrections. Anything else risks restating the answer it would grade.
_GROUND_SOURCES = REVIEWED_CORRECTNESS_SOURCES + ("user_rating",)


def _src_is_ground(src):
    s = str(src or "")
    return s.startswith(_GROUND_SOURCES) or s.startswith("flag_")


def _binary_target(example, field):
    """Ground truth for a binary prompt: the logged answer, corrected by review.

    `example.judgment` is what production ANSWERED, which is not the same thing
    as what was true. Comparing a candidate against it makes the objective
    "reproduce the previous prompt", whose ceiling is the previous prompt -
    relevance measured +0.0pp against a 79.9% baseline for exactly this reason,
    and the same circularity already had to be removed from the scorer's
    better_topic grading. A reviewed 'bad' means the logged answer was wrong,
    so the target is its negation.
    """
    expected = _parse_json_safe(getattr(example, "judgment", "") or "").get(field)
    if not isinstance(expected, bool):
        return None
    src = str(getattr(example, "_label_source", "") or "")
    if (src.startswith(REVIEWED_CORRECTNESS_SOURCES)
            and getattr(example, "_label", None) == "bad"):
        return not expected
    return expected


def _example_class(example, prompt_key=None):
    """The example's TRUE class, for stratifying and weighting.

    Not the same as `_label`. After labels came to mean "was production right",
    stratifying on `_label` splits errors from non-errors - useful, but it is
    not the class prior, and weighting on it would balance the metric across
    correctness rather than across fresh/stale. Both matter and they are
    orthogonal, so they are tracked separately.
    """
    field = BINARY_FIELDS.get(prompt_key or "")
    if field:
        target = _binary_target(example, field)
        if target is not None:
            return "pos" if target else "neg"
    sg = getattr(example, "_slice_gold", None)
    if sg is not None:
        if not sg:
            return None
        vals = list(sg.values())
        if isinstance(vals[0], dict):
            # Scorer slice gold: {"kind","want"} dicts. "pos" = at least one
            # slice the model should score high (or a topic fix it must make).
            return "pos" if any(v.get("want", True) for v in vals) else "neg"
        return "pos" if any(vals) else "neg"
    pg = getattr(example, "_pair_gold", None)
    if pg is not None:
        if not pg and not getattr(example, "_must_group", None):
            return None
        return "pos" if any(pg.values()) else "neg"
    return getattr(example, "_label", None)


def _freshness_metric(example, prediction, trace=None):
    target = _binary_target(example, "fresh")
    return target is not None and _parse_json_safe(prediction.judgment).get("fresh") == target


def _relevance_metric(example, prediction, trace=None):
    """Fraction of LABELED slices the candidate's exclude set gets right.

    `example._slice_gold` maps batch idx -> ground-truth exclude verdict for
    every slice with a real signal (user rating, flag, admin verdict, or a
    reviewed-source label). Unlabeled slices carry only production's own
    answer, which is circular - so they contribute nothing to the score.
    """
    pred = _parse_json_safe(getattr(prediction, "exclude_indices", None))
    if isinstance(pred, dict):
        pred = pred.get("exclude_indices")
    if not isinstance(pred, list):
        return False
    pred_set = {i for i in pred if isinstance(i, int)}
    gold = getattr(example, "_slice_gold", None)
    if not gold:
        return False
    hits = sum(1 for i, want in gold.items() if (i in pred_set) == want)
    return hits / len(gold)


def _dedup_metric(example, prediction, trace=None):
    """Fraction of verified same-event judgments the batch grouping matches.

    `example._pair_gold` maps (idx_a, idx_b) -> want_same for pairs with real
    ground truth: seeded pairwise rows (the logged verdict corrected by a
    reviewed label) and batch slices carrying a slice label. A 'good' slice
    certifies every pair touching that story; a 'bad' slice on a grouped story
    falsifies its merge pairs, and a 'bad' slice on an alone story lands in
    `_must_group` - production wrongly left it out, and any multi-member group
    containing it passes.
    """
    pred = _parse_json_safe(getattr(prediction, "groups", None))
    gs = pred.get("groups") if isinstance(pred, dict) else pred
    if not isinstance(gs, list):
        return False
    groups = [set(g) for g in gs if isinstance(g, list)]

    def _same(a, b):
        return any(a in g and b in g for g in groups)

    pair_gold = getattr(example, "_pair_gold", None) or {}
    must = getattr(example, "_must_group", None) or set()
    checks = [(a, b, w) for (a, b), w in pair_gold.items()]
    checks += [(i, None, True) for i in must]
    if not checks:
        return False
    hits = 0
    for a, b, want in checks:
        got = (any(a in g and len(g) > 1 for g in groups)
               if b is None else _same(a, b))
        hits += (got == want)
    return hits / len(checks)


def _chapter_metric(example, prediction, trace=None):
    """LLM-as-judge metric for chapter writing quality.

    Fast path: use the ground-truth label when available.
    Slow path: call the LLM judge for unlabeled examples during optimization.
    Returns True/False for compatibility with DSPy's optimization loop.
    """
    # Fast path: use existing label
    if hasattr(example, '_label') and example._label:
        pred = _parse_json_safe(prediction.quality_assessment)
        if example._label == "good":
            return pred.get("coverage_complete", True) and not pred.get("has_hallucination", False)
        else:
            return not pred.get("coverage_complete", True) or pred.get("has_hallucination", False) or pred.get("has_filler", False)

    # Slow path: call LLM judge
    try:
        chapter_info = _parse_json_safe(example.chapter_info)
        titles = chapter_info.get("story_titles", [])
        chapter_text = prediction.quality_assessment
        if titles and chapter_text and len(chapter_text) > 50:
            score, _ = llm_judge_chapter(titles, chapter_text)
            return score >= 3
    except Exception:
        pass

    return True


# Judging is rubric scoring, not generation, so the cheaper model is enough:
# Haiku is still far stronger than the Gemma 4 output it evaluates, which is
# what avoids self-enhancement bias. The judge runs on every chapter forever,
# so it is the recurring cost; the optimizer runs rarely and stays on Sonnet.
# Use JUDGE_MODEL_SPOT_CHECK periodically to confirm the two still agree.
JUDGE_MODEL = "claude-haiku-4-5-20251001"
JUDGE_MODEL_SPOT_CHECK = "claude-sonnet-5"

_judge_lms = {}


def _get_judge_lm(model=None):
    """Get or create the Claude LM used for chapter judging."""
    import dspy
    from config import ANTHROPIC_API_KEY
    if not ANTHROPIC_API_KEY:
        return None
    model = model or JUDGE_MODEL
    if model in _judge_lms:
        return _judge_lms[model]
    _judge_lms[model] = dspy.LM(
        model=model,
        api_key=ANTHROPIC_API_KEY,
        max_tokens=150,
        cache=True,
        cache_control_injection_points=[
            {"location": "message", "role": "system"},
            {"location": "message", "index": -1},
        ],
    )
    return _judge_lms[model]


def _local_judge(story_titles, chapter_text, timeout=300):
    """Judge with the local Qwen via Ollama's native API. Returns text or None.

    Ollama's OpenAI-compatible layer gives no way to signal reasoning effort, and
    Qwen 3.8 defaults to xhigh - on a rubric this small that burns thousands of
    tokens before emitting anything, and with a modest max_tokens it returns an
    empty string. The native endpoint takes `think` as a real parameter.

    Measured on the 100 reviewed dedup pairs: 94.7% vs Haiku's 93.6%, i.e. a
    one-example difference, for nothing per call.
    """
    import json as _json
    import os
    import urllib.request

    # Same candidate-list handling as the task LM: the judge runs on the same
    # laptop, so its address moves with the network too.
    base = ""
    for candidate in [c.strip() for c in
                      os.getenv("DSPY_JUDGE_BASE_URL", "").split(",") if c.strip()]:
        try:
            urllib.request.urlopen(f"{candidate}/api/tags", timeout=3).read()
            base = candidate
            break
        except Exception:
            continue
    if not base:
        return None
    model = os.getenv("DSPY_JUDGE_MODEL", "qwen3.8:27b-mlx")
    # Calibration matters more than the rubric. Without anchors this judge gave
    # 521 of 630 segments a 10-equivalent, which is useless for ranking: a score
    # everything passes cannot find the bad ones. The same technique fixed the
    # relevance filter (69% -> 15% wanted exclusion).
    prompt = (
        "Score this podcast text against the stories it was written from.\n\n"
        "Stories:\n" + "\n".join(f"- {t}" for t in story_titles) +
        "\n\nText:\n" + chapter_text[:4000] +
        "\n\nCALIBRATION - most text is competent but not exceptional.\n"
        "  10 = flawless and genuinely hard to improve. RARE: fewer than 1 in 10.\n"
        "   8 = solid, does the job, nothing wrong with it. This is the COMMON case.\n"
        "   5 = usable but noticeably weak in this dimension.\n"
        "   2 = a real defect a listener would notice.\n"
        "If you are about to give 10, ask what specifically could not be improved. "
        "If you cannot name something, give 8.\n\n"
        "Score each dimension 1-10:\n"
        "  coverage      - are the source stories actually covered?\n"
        "  faithfulness  - is every claim supported by the source? Any detail borrowed\n"
        "                  from another story, or any invented fact, caps this at 3.\n"
        "  quality       - specific facts, names and numbers rather than vague filler.\n"
        "                  Padding ('terms were not disclosed', 'it remains to be seen')\n"
        "                  caps this at 4.\n"
        "  flow          - reads naturally aloud.\n\n"
        "Respond with JSON only:\n"
        '{"coverage": N, "faithfulness": N, "quality": N, "flow": N}'
    )
    # Ollama's native `format` takes a JSON schema and is GRAMMAR-CONSTRAINED,
    # which is a different mechanism from the OpenAI-compatible
    # `response_format` (that one is ignored outright, and asking for it makes
    # output worse). With the grammar the judge cannot return prose, a markdown
    # fence, or invented keys - all of which it did previously.
    body = _json.dumps({
        "model": model, "prompt": prompt, "stream": False, "think": False,
        "format": {
            "type": "object",
            "properties": {
                "coverage": {"type": "integer", "minimum": 1, "maximum": 10},
                "faithfulness": {"type": "integer", "minimum": 1, "maximum": 10},
                "quality": {"type": "integer", "minimum": 1, "maximum": 10},
                "flow": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["coverage", "faithfulness", "quality", "flow"],
        },
        "options": {"temperature": 0, "num_predict": 128},
    }).encode()
    req = urllib.request.Request(f"{base}/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return _json.loads(r.read()).get("response", "")
    except Exception as e:
        log(f"[Judge] Local judge unavailable ({e}); falling back to the API judge")
        return None


def llm_judge_chapter(story_titles, chapter_text, model=None):
    """Use Claude as judge to evaluate chapter quality on a rubric.

    Returns (score, dimension_breakdown) where score is 1-5.
    Defaults to Haiku; pass model=JUDGE_MODEL_SPOT_CHECK to cross-check
    a sample with Sonnet.
    """
    import dspy

    # Prefer the local judge unless a specific model was requested (the Sonnet
    # spot-check passes one explicitly).
    if model is None:
        raw = _local_judge(story_titles, chapter_text)
        if raw:
            scores = _parse_json_safe(raw)
            if scores:
                c = scores.get("coverage", 5)
                f = scores.get("faithfulness", 5)
                q = scores.get("quality", 5)
                fl = scores.get("flow", 5)
                composite = (c * 0.35 + f * 0.30 + q * 0.20 + fl * 0.15) / 10.0
                return max(1, min(5, round(composite * 5))), f"c={c} f={f} q={q} fl={fl}"
            log("[Judge] Local judge returned unparseable output; using the API judge")

    judge_lm = _get_judge_lm(model)
    if not judge_lm:
        return 3, "No API key for LLM judge"

    sigs = _build_signatures()
    judge_sig = sigs.get("chapter_judge")
    if not judge_sig:
        return 3, "No judge signature"

    mark = watermark(judge_lm)
    source = "judge_spot_check" if model and model != JUDGE_MODEL else "judge"

    try:
        with dspy.context(lm=judge_lm):
            judge = dspy.Predict(judge_sig)
            result = judge(
                source_stories="\n".join(f"- {t}" for t in story_titles),
                chapter_text=chapter_text[:4000],
            )
        record(judge_lm, mark, source, prompt_key="chapter")
        scores = _parse_json_safe(result.scores)
        coverage = scores.get("coverage", 5)
        faithfulness = scores.get("faithfulness", 5)
        quality = scores.get("quality", 5)
        flow = scores.get("flow", 5)
        composite = (coverage * 0.35 + faithfulness * 0.30 + quality * 0.20 + flow * 0.15) / 10.0
        int_score = max(1, min(5, round(composite * 5)))
        return int_score, f"c={coverage} f={faithfulness} q={quality} fl={flow}"
    except Exception as e:
        record(judge_lm, mark, source, prompt_key="chapter")
        log(f"[Judge] Chapter evaluation failed: {e}")
        return 3, f"Judge error: {e}"


def _segment_metric(example, prediction, trace=None):
    """Did the narration carry the specifics its source offered?

    One word out, not a four-field verdict. Every "bad" label in the set means
    the same thing - the paragraph dropped what the source gave - so a
    conjunction of four booleans added brittleness without adding signal.
    """
    raw = str(getattr(prediction, "quality_assessment", "") or "").upper()
    # Take the LAST occurrence: a model that reasons aloud may mention both.
    used_at = raw.rfind("USED")
    omitted_at = raw.rfind("OMITTED")
    # "OMITTED" does not contain "USED", so the two are unambiguous.
    predicted_good = used_at > omitted_at
    if hasattr(example, "_label") and example._label:
        return predicted_good if example._label == "good" else not predicted_good
    return predicted_good



METRICS = {
    "scorer": _scorer_metric,
    "freshness": _freshness_metric,
    "relevance": _relevance_metric,
    "dedup": _dedup_metric,
    "chapter": _chapter_metric,
    "segment": _segment_metric,
}

INPUT_FIELDS = {
    "scorer": ["stories"],
    "freshness": ["story_title", "story_entities", "previous_coverage"],
    "relevance": ["stories", "listener_location", "listener_context"],
    "dedup": ["stories"],
    "chapter": ["chapter_info"],
    "segment": ["story_info", "segment_text"],
}

OUTPUT_FIELDS = {
    "scorer": "results",
    "freshness": "judgment",
    "relevance": "exclude_indices",
    "dedup": "groups",
    "chapter": "quality_assessment",
    "segment": "quality_assessment",
}



_listener_ctx_cache = {}


def _listener_context(user_id):
    """(location, subscribed-topics) for a listener, as production supplies them.

    Cached: _load_examples calls this once per row and the answer changes about
    never.
    """
    key = user_id or 0
    if key in _listener_ctx_cache:
        return _listener_ctx_cache[key]
    loc, topics = "United States", ""
    try:
        from models.db import get_session, User, TopicWeight
        session = get_session()
        try:
            # 948 of 1249 relevance examples predate user_id being logged. They
            # were still produced FOR a listener, so falling back to a generic
            # "United States" with no topics reintroduces exactly the
            # context-free question this fix exists to remove. Use the primary
            # listener - both share a location and nearly identical topic sets.
            u = session.get(User, user_id) if user_id else \
                session.query(User).order_by(User.id).first()
            if u:
                loc = u.home_location or u.location or loc
                subs = [tw.topic for tw in session.query(TopicWeight).filter(
                    TopicWeight.user_id == u.id, TopicWeight.weight > 0).all()]
                topics = ", ".join(sorted(subs))
        finally:
            session.close()
    except Exception:
        pass
    _listener_ctx_cache[key] = (loc, topics)
    return loc, topics


def _load_examples(prompt_key, limit=800):
    """Load labeled examples from DB and convert to DSPy Example format."""
    import dspy
    from models.db import get_session, LLMExample

    session = get_session()
    try:
        # Prompts with a known production prior are sampled to MATCH it, so the
        # model learns the right decision boundary. Balanced accuracy (see
        # make_class_weights) keeps the metric informative despite the skew.
        prior = PRODUCTION_PRIORS.get(prompt_key)
        if prompt_key in BINARY_FIELDS:
            # `label` here means "was production right", so shaping the pool by
            # it would be shaping the ERROR rate, not the class prior - it would
            # manufacture a pool that is 18% wrong when production is ~8% wrong.
            # The class prior is carried by the answers themselves and preserved
            # by the cross-stratified split. What this pool needs is every scrap
            # of ground truth, then recent rows to fill.
            prior = None
            wanted = ()
        elif prior:
            # Sample to MATCH production's class balance so the model learns the
            # right decision boundary. A 50/50 pool taught a 50% exclusion prior
            # and produced a candidate that wanted to drop 33% of a real batch.
            # Balanced accuracy keeps the metric informative despite the skew.
            expected, _ = prior
            n_bad = max(1, int(limit * expected))
            n_good = limit - n_bad
            wanted = (("good", n_good), ("bad", n_bad))
        else:
            # Otherwise take the newest of EACH label, not the newest overall.
            # Labelling happens in batches (a backfill marks a block good, a
            # curation pass marks a block bad), so "newest 100" returned 100 rows
            # of a single class - which no stratification downstream can rescue.
            half = max(1, limit // 2)
            wanted = (("good", half), ("bad", half))

        # Hand-verified examples come first. They are the only rows whose target
        # is the TRUTH rather than whatever production happened to answer, and
        # there are few of them, so ordering by recency alone would let newer
        # self-agreement rows crowd the ground truth out of the pool entirely.
        from sqlalchemy import case
        reviewed_first = case(
            (LLMExample.label_source.in_(REVIEWED_CORRECTNESS_SOURCES), 0),
            else_=1,
        )

        rows = []
        slice_labels = {}
        if prompt_key in BINARY_FIELDS:
            rows = session.query(LLMExample).filter(
                LLMExample.prompt_key == prompt_key,
                LLMExample.label.isnot(None),
                LLMExample.label_source.in_(REVIEWED_CORRECTNESS_SOURCES),
            ).order_by(LLMExample.created_at.desc()).limit(limit).all()
            if len(rows) < limit:
                have = {r.id for r in rows}
                for r in session.query(LLMExample).filter(
                    LLMExample.prompt_key == prompt_key,
                    LLMExample.label.isnot(None),
                ).order_by(LLMExample.created_at.desc()).limit(limit * 2).all():
                    if r.id not in have:
                        rows.append(r)
                    if len(rows) >= limit:
                        break
        for label, want in wanted:
            rows.extend(session.query(LLMExample).filter(
                LLMExample.prompt_key == prompt_key,
                LLMExample.label == label,
            ).order_by(reviewed_first, LLMExample.created_at.desc()).limit(want).all())

        if prompt_key in SLICE_LABELED_KEYS:
            # Batch examples carry no example-level label - their ground truth
            # lives in slice rows, so pull those rows in too. Runs for every
            # slice-labeled key, binary or not: scorer's batch rows are
            # example-unlabeled exactly like relevance's.
            from models.db import LLMExampleSliceLabel
            slice_ids = {r[0] for r in session.query(
                LLMExampleSliceLabel.example_id).filter(
                LLMExampleSliceLabel.prompt_key == prompt_key
            ).distinct()}
            if slice_ids:
                have = {r.id for r in rows}
                for r in session.query(LLMExample).filter(
                    LLMExample.prompt_key == prompt_key,
                    LLMExample.id.in_(slice_ids),
                ).order_by(LLMExample.created_at.desc()).limit(limit).all():
                    if r.id not in have:
                        rows.append(r)
            for sl in session.query(LLMExampleSliceLabel).filter(
                LLMExampleSliceLabel.prompt_key == prompt_key,
                LLMExampleSliceLabel.example_id.in_(
                    [r.id for r in rows])).all():
                slice_labels.setdefault(sl.example_id, []).append(sl)

        # If one class is short, backfill from the other so the pool still fills.
        if len(rows) < limit and not prior:
            have = {r.id for r in rows}
            extra = session.query(LLMExample).filter(
                LLMExample.prompt_key == prompt_key,
                LLMExample.label.isnot(None),
            ).order_by(LLMExample.created_at.desc()).limit(limit * 2).all()
            for r in extra:
                if len(rows) >= limit:
                    break
                if r.id not in have:
                    rows.append(r)

        input_keys = INPUT_FIELDS.get(prompt_key, [])
        output_key = OUTPUT_FIELDS.get(prompt_key, "output")

        # The segment prompt's most important input is the fetched article, and
        # it is NOT in input_text - the body lives once on the story, so that an
        # example does not carry a duplicate 6KB copy. Rehydrate it here, in one
        # query, and slice it to the ctx_chars the production call actually used.
        #
        # Without this, a segment optimisation grades candidates on summary-only
        # inputs while production writes from summary PLUS article. The candidate
        # that wins is then the one best at padding a thin summary, which is the
        # exact pathology the v7 prompt was written to remove.
        articles = {}
        story_rows = {}
        if prompt_key == "segment":
            from models.db import Story, decompress_text
            sids = {sid for r in rows for sid in (r.story_ids or [])}
            if sids:
                for st in session.query(Story).filter(Story.id.in_(sids)).all():
                    story_rows[st.id] = st
                    body = decompress_text(st.article_text) or (st.content or "")
                    if body:
                        articles[st.id] = body

        examples = []
        for row in rows:
            labeled = None
            pair_gold = None
            must_group = None
            # Try structured JSON from input_text first (seeded examples),
            # fall back to metadata_json.stories (pipeline examples)
            try:
                input_data = json.loads(row.input_text) if isinstance(row.input_text, str) else row.input_text
            except Exception:
                input_data = {}
            meta = row.metadata_json or {}

            fields = {}
            if prompt_key == "scorer":
                # Batch-native: production enriches ~20 stories per call and
                # returns {stories: [...]}. Seeded single-story rows become
                # batches of one; pipeline rows replay meta["stories"] whole.
                # _slice_gold maps story id -> the per-slice check: score
                # class from ratings/demotes, a reroute check from
                # wrong_topic flags, an exact target from reviewed rows.
                slices = slice_labels.get(row.id, [])
                labeled = {}
                if input_data.get("title"):
                    sids = row.story_ids or [0]
                    batch = [{"id": sids[0], "title": input_data["title"],
                              "summary": input_data.get("summary", ""),
                              "topic": input_data.get("topic", ""),
                              "source": input_data.get("source", "")}]
                    if row.label in ("good", "bad"):
                        out = _parse_json_safe(row.output_text)
                        entry = (out.get("stories") or [out])[0] \
                            if isinstance(out, dict) else {}
                        want_topic = (entry.get("better_topic")
                                      if row.label == "good"
                                      and _src_is_ground(row.label_source)
                                      else None)
                        labeled[sids[0]] = (
                            {"kind": "topic_match", "want": want_topic}
                            if want_topic else
                            {"kind": "score", "want": row.label == "good"})
                elif meta.get("stories"):
                    batch = meta["stories"]
                    sids = row.story_ids or []
                    out = _parse_json_safe(row.output_text)
                    logged = ({str(e.get("id")): e
                               for e in (out.get("stories") or [])
                               if isinstance(e, dict)}
                              if isinstance(out, dict) else {})
                    for sl in slices:
                        e = logged.get(str(sl.story_id))
                        if sl.label_source == "flag_wrong_topic":
                            labeled[sl.story_id] = {
                                "kind": "topic",
                                "logged": (e or {}).get("better_topic")}
                        else:
                            labeled[sl.story_id] = {
                                "kind": "score", "want": sl.label == "good"}
                    if row.label in ("good", "bad") and len(sids) == 1:
                        e = logged.get(str(sids[0])) or {}
                        want_topic = (e.get("better_topic")
                                      if row.label == "good"
                                      and _src_is_ground(row.label_source)
                                      else None)
                        labeled[sids[0]] = (
                            {"kind": "topic_match", "want": want_topic}
                            if want_topic else
                            {"kind": "score", "want": row.label == "good"})
                else:
                    continue
                if not labeled:
                    continue
                fields["stories"] = json.dumps(batch)
                fields[output_key] = row.output_text
            elif prompt_key == "freshness":
                # Seeded: {title, entities, previously_covered_as}
                # Pipeline: candidates[] in metadata
                if input_data.get("title"):
                    fields["story_title"] = input_data["title"]
                    fields["story_entities"] = json.dumps(input_data.get("entities", []))
                    # Production sees the explicit prior AND the recent-coverage
                    # block. Feeding only the prior makes the candidate answer a
                    # question production never asked.
                    _prior = input_data.get("previously_covered_as", "")
                    _cov = input_data.get("recent_coverage", "")
                    if _cov and _cov != _prior:
                        fields["previous_coverage"] = (
                            f"Previously covered as: {_prior}\n"
                            f"Other recent coverage: {_cov}")
                    else:
                        fields["previous_coverage"] = _prior
                    # The bar rises as a thread ages, and production tells the
                    # prompt how old the thread is. Omitting it here asks an
                    # easier question than the one that shipped: "is this new
                    # information" instead of "would a listener who heard the
                    # earlier coverage have to UPDATE what they understand".
                    _days = input_data.get("days_covered")
                    if _days:
                        fields["previous_coverage"] += (
                            f"\nThis thread has already run on {_days} previous "
                            f"episode day(s).")
                elif meta.get("candidates"):
                    cand = meta["candidates"][0] if meta["candidates"] else {}
                    fields["story_title"] = cand.get("title", "")
                    fields["story_entities"] = json.dumps(cand.get("entities", []))
                    fields["previous_coverage"] = cand.get("previously_covered_as", "")
                else:
                    continue
                fields[output_key] = row.output_text
            elif prompt_key == "relevance":
                # Batch-native: production judges the whole list at once and
                # returns exclude_indices. Seeded single-story rows become
                # batches of one; pipeline rows recover their batch from
                # metadata.stories + story_ids. `labeled` carries the slices
                # with real ground truth (reviewed source or user signal):
                # the gold exclude set is the logged answer corrected there,
                # and only those slices feed the metric.
                slices = slice_labels.get(row.id, [])
                labeled = {}
                if input_data.get("title"):
                    batch = [{"idx": 0, "title": input_data["title"],
                              "topic": input_data.get("topic", ""),
                              "source": input_data.get("source", ""),
                              "summary": input_data.get("summary", "")}]
                    out = _parse_json_safe(row.output_text)
                    want = bool(out.get("exclude"))
                    gold = {0} if want else set()
                    if _src_is_ground(row.label_source):
                        if row.label == "bad":
                            want = not want
                            gold = {0} if want else set()
                        labeled[0] = want
                elif meta.get("stories"):
                    batch = meta["stories"]
                    sids = row.story_ids or []
                    out = _parse_json_safe(row.output_text)
                    gold = {i for i in out.get("exclude_indices", [])
                            if isinstance(i, int)}
                    for sl in slices:
                        try:
                            i = sids.index(sl.story_id)
                        except ValueError:
                            continue
                        was = i in gold
                        want = was if sl.label == "good" else not was
                        (gold.add if want else gold.discard)(i)
                        labeled[i] = want
                else:
                    continue
                if not labeled:
                    continue
                fields["stories"] = json.dumps(batch)
                # Production builds this prompt with the listener's real
                # location, their SUBSCRIBED TOPICS and their downvoted
                # sources. Hardcoding "United States" and omitting the rest
                # asked the candidate a strictly harder, context-free question
                # than the one production answers - and the missing piece was
                # exactly the instruction that protects niche-but-subscribed
                # content ("do not exclude it for being niche"). A candidate
                # optimised without it wanted to exclude 40% of a live batch.
                loc, topics = _listener_context(row.user_id)
                fields["listener_location"] = loc
                fields["listener_context"] = topics
                fields[output_key] = json.dumps(sorted(gold))
            elif prompt_key == "dedup":
                # Batch-native: production clusters a LIST of stories and
                # returns {"groups": [[idx, ...]]}. Seeded pairwise rows
                # become two-story batches; pipeline rows replay
                # meta["stories"] whole. Ground truth is per PAIR:
                # _pair_gold[(i,j)] = want_same, from the logged groups
                # certified/corrected by slice labels ('good' certifies every
                # pair touching the story; 'bad' falsifies its merge pairs,
                # or - when production wrongly left it alone - puts it in
                # _must_group).
                slices = slice_labels.get(row.id, [])
                pair_gold = {}
                must_group = set()
                if isinstance(input_data, dict) and "story_a" in input_data:
                    batch = [
                        {"idx": 0, "title": input_data["story_a"].get("title", ""),
                         "topic": input_data["story_a"].get("topic", ""),
                         "source": input_data["story_a"].get("source", "")},
                        {"idx": 1, "title": input_data["story_b"].get("title", ""),
                         "topic": input_data["story_b"].get("topic", ""),
                         "source": input_data["story_b"].get("source", "")},
                    ]
                    want = _parse_json_safe(row.output_text).get("duplicate")
                    if isinstance(want, bool):
                        if _src_is_ground(row.label_source) and row.label == "bad":
                            want = not want
                        pair_gold[(0, 1)] = want
                else:
                    # Logged batch rows keep the story list inside the
                    # prompt text ("Stories:\n<json>") - metadata only has
                    # batch_size/groups_found.
                    batch = meta.get("stories")
                    if not batch:
                        m = re.search(r"Stories:\s*\n?(\[.*\])\s*$",
                                      row.input_text or "", re.S)
                        try:
                            batch = json.loads(m.group(1)) if m else []
                        except Exception:
                            batch = []
                    if not isinstance(batch, list) or not batch:
                        continue
                    sids = row.story_ids or []
                    if isinstance(sids, str):
                        sids = json.loads(sids)
                    out = _parse_json_safe(row.output_text)
                    logged_groups = [set(g) for g in (out.get("groups") or [])
                                     if isinstance(g, list)] \
                        if isinstance(out, dict) else []

                    def _same(i, j):
                        return any(i in g and j in g for g in logged_groups)

                    idx_at = [e.get("idx") if isinstance(e, dict) else None
                              for e in batch]
                    for sl in slices:
                        try:
                            k = sids.index(sl.story_id)
                        except ValueError:
                            continue
                        if k >= len(idx_at) or idx_at[k] is None:
                            continue
                        i = idx_at[k]
                        merged = set()
                        for g in logged_groups:
                            if i in g:
                                merged |= g - {i}
                        if sl.label == "good":
                            for j in idx_at:
                                if j is not None and j != i:
                                    pair_gold[(i, j)] = _same(i, j)
                        elif merged:
                            for p in merged:
                                pair_gold[(i, p)] = False
                        else:
                            must_group.add(i)
                if not pair_gold and not must_group:
                    continue
                fields["stories"] = json.dumps(batch)
                fields[output_key] = row.output_text
            elif prompt_key == "segment":
                # One story in, one paragraph out - a much cleaner labelling
                # unit than a whole chapter of three to five bundled stories.
                if not input_data.get("title"):
                    continue
                _info = {
                    "source": input_data.get("source", ""),
                    "title": input_data.get("title", ""),
                    "summary": input_data.get("summary", ""),
                }
                _sids = row.story_ids or []
                _body = articles.get(_sids[0]) if _sids else None
                if _body:
                    # Same slice production used. Newer rows record ctx_chars
                    # directly; older ones predate it, so recompute the budget
                    # from the story with the SAME function segments.py uses -
                    # a hardcoded fallback under-fed exactly the high-value
                    # stories the top tier exists for.
                    _ctx = meta.get("ctx_chars")
                    if not _ctx:
                        from pipeline.segments import context_budget
                        _st = story_rows.get(_sids[0])
                        _ctx = context_budget(
                            _st, len((_info["summary"] or "").strip()) < 150) if _st else 1600
                    _info["article"] = _body[:int(_ctx)]
                fields["story_info"] = json.dumps(_info)
                fields["segment_text"] = input_data.get("segment_text") or row.output_text
                fields[output_key] = row.output_text
            elif prompt_key == "chapter":
                fields["chapter_info"] = row.input_text
                fields[output_key] = row.output_text

            ex = dspy.Example(**fields).with_inputs(*input_keys)
            ex._label = row.label
            ex._label_source = row.label_source
            if labeled is not None:
                ex._slice_gold = labeled
            if pair_gold or must_group:
                ex._pair_gold = pair_gold
                ex._must_group = must_group
            examples.append(ex)

        return examples
    finally:
        session.close()


# Populated by every _evaluate call so the caller can see how much of a score
# was actually measured versus inferred from failures.
_LAST_EVAL = {}

# Above this share of failed calls, a score is not a measurement of the prompt.
MAX_EVAL_FAILURE_RATE = 0.02


def _evaluate(program, examples, metric, prompt_key):
    """Score a program, counting infrastructure failures SEPARATELY.

    This used to do `except Exception: total += 1`, which scored a timeout or a
    truncated response as a WRONG ANSWER. That is the worst possible handling:
    a candidate that reasons at length gets penalised for reasoning rather than
    for being wrong, and the penalty lands unevenly across candidates, which
    corrupts the comparison rather than merely lowering it. The 2026-09-01
    relevance run hit max_tokens during a full evaluation and every one of
    those counted against the candidate.

    Failures are now excluded from the denominator and reported. Excluding is
    not free either - truncation correlates with long inputs, so it can bias a
    class - which is why the rate is surfaced loudly rather than smoothed away.
    """
    correct = 0
    scored = 0
    failures = []
    input_keys = INPUT_FIELDS.get(prompt_key, [])
    for ex in examples:
        try:
            kwargs = {k: ex[k] for k in input_keys if k in ex}
            pred = program(**kwargs)
            if metric(ex, pred):
                correct += 1
            scored += 1
        except Exception as e:
            failures.append(type(e).__name__)

    n = len(examples)
    rate = len(failures) / max(n, 1)
    _LAST_EVAL.clear()
    _LAST_EVAL.update({"scored": scored, "failed": len(failures),
                       "total": n, "failure_rate": rate,
                       "kinds": sorted(set(failures))})
    if failures:
        level = "ALERT" if rate > MAX_EVAL_FAILURE_RATE else "note"
        log(f"[DSPy] {level}: {len(failures)}/{n} evaluation calls FAILED "
            f"({rate:.1%}) - {', '.join(sorted(set(failures))[:4])}. "
            f"Excluded from the score, which is now over {scored} examples. "
            f"If these are truncations, raise DSPY_TASK_MAX_TOKENS; a failed "
            f"call scored as a wrong answer would understate every candidate.")
    return correct / max(scored, 1)


# A validation set more lopsided than this makes any reported accuracy
# uninterpretable: "always guess the majority" already scores above the
# deployment floor, so a run costs money and cannot yield a promotable prompt.
# Share of the labelled pool used for TRAINING, the rest for validation.
#
# Deliberately the inverse of a conventional ML split, and it matches DSPy's own
# design: when MIPROv2 is given no valset it takes
#   valset_size = int(len(trainset) * 0.80)
# (mipro_optimizer_v2._set_and_validate_datasets), i.e. 20% train / 80% val.
# Prompt optimizers overfit a small trainset quickly, and the valset is what
# ranks candidates, so stability there matters more than volume here.
#
# We previously used 0.75 AND passed no valset, so DSPy re-split our trainset:
# the effective trainset was 0.75 * 0.20 = 15% of the pool and candidates were
# ranked on an unstratified internal slice.
TRAIN_FRACTION = 0.25

# Held out of BOTH training and candidate selection, so it can be scored once at
# the end for an unbiased read. Kept small enough that the valset stays usable.
HOLDOUT_FRACTION = 0.20


def _stratum_split(rows, fraction):
    """Split one label stratum into (held_out, remaining), preserving order.

    Stratified so the holdout carries the same class mix as the pool; a holdout
    that happened to be all one class would make its accuracy meaningless in
    exactly the way the single-class valsets did before the stratified split.
    """
    n = int(round(len(rows) * fraction))
    return rows[:n], rows[n:]

MAX_TRIVIAL_BASELINE = 0.75


# Prompts that no longer write anything. `chapter` became a fallback when
# chapters moved to assembled per-story segments; its examples describe an output
# shape nothing produces now. Offering it for optimisation wastes M5 time and
# reports a misleading "not ready" instead of "not applicable".
RETIRED_PROMPTS = {"chapter"}


class _MiproProgressHandler(logging.Handler):
    """Mirror MIPROv2's own progress into _live_status.

    MIPROv2 reports trials only through the logging module, so the Prompts tab
    sat at "trial 0/13" for the whole of an 80-minute run with no sign it was
    alive. Parsing its log lines is the only hook available - it takes no
    callback - and a parse failure must never disturb the run, hence the blanket
    except.
    """

    _TRIAL = re.compile(r"==\s*Trial (\d+)\s*/\s*(\d+)")
    _SCORE = re.compile(r"Score: ([\d.]+) on minibatch")
    _BEST = re.compile(r"Best full score so far: ([\d.]+)")

    def emit(self, record):
        try:
            msg = record.getMessage()
            m = self._TRIAL.search(msg)
            if m:
                _live_status["trial"] = int(m.group(1))
                _live_status["total_trials"] = int(m.group(2))
                return
            m = self._SCORE.search(msg)
            if m:
                score = float(m.group(1)) / 100.0
                _live_status["current_score"] = score
                _live_status["trial_scores"].append(round(score, 4))
                return
            m = self._BEST.search(msg)
            if m:
                _live_status["best_score"] = float(m.group(1)) / 100.0
        except Exception:
            pass


class OptimizationCancelled(BaseException):
    """Raised inside the metric to unwind a run the operator asked to stop.

    Deliberately a BaseException, not an Exception. DSPy's Evaluate catches
    Exception per example and carries on, so a cancellation raised as a normal
    exception was counted as an evaluation error and the run kept going - the
    first version of this took a cancel request and ignored it. BaseException
    passes straight through that handler. run_optimization catches this class
    explicitly, before its generic handler.
    """


_cancel_requested = False


def request_cancel():
    """Ask the running optimization to stop at its next metric call.

    MIPROv2 offers no cancellation hook, so the only place with control that
    runs often enough is the metric - it is called once per example, so a run
    unwinds within a few seconds. Before this the only way to stop a run was to
    restart the container, which also killed anything else running in it.
    """
    global _cancel_requested
    if not _live_status.get("prompt_key") or _live_status.get("step") in (None, "idle"):
        return False
    _cancel_requested = True
    return True


def _clear_cancel():
    global _cancel_requested
    _cancel_requested = False


def _cancellable(metric):
    """Wrap a metric so a cancel request unwinds the compile."""
    def _m(example, prediction, trace=None):
        if _cancel_requested:
            raise OptimizationCancelled()
        return metric(example, prediction, trace)
    return _m


def preflight_check(prompt_key, max_examples=800):
    """Report whether a prompt has data worth optimizing. Costs nothing.

    Recomputes the same stratified split run_optimization uses so the numbers
    shown in the UI match what the run would actually see.
    """
    if prompt_key in RETIRED_PROMPTS:
        return {"prompt_key": prompt_key, "ready": False, "retired": True,
                "reason": "Retired: chapters are assembled from per-story segments. "
                          "This prompt is a fallback only and is not tuned."}
    try:
        examples = _load_examples(prompt_key, limit=max_examples)
    except Exception as e:
        return {"prompt_key": prompt_key, "ready": False, "reason": f"Could not load examples: {e}"}

    good = [e for e in examples if e._label == "good"]
    bad = [e for e in examples if e._label == "bad"]

    if len(examples) < 10:
        return {"prompt_key": prompt_key, "ready": False, "examples": len(examples),
                "good": len(good), "bad": len(bad),
                "reason": f"Need at least 10 labeled examples, have {len(examples)}"}

    import random as _random
    rng = _random.Random(42)
    g_shuf, b_shuf = list(good), list(bad)
    rng.shuffle(g_shuf)
    rng.shuffle(b_shuf)
    # The holdout is carved off BEFORE train/val, so preflight has to carve it
    # too or it reports a validation set larger than the run will actually see.
    # It did not, and told us `segment` was "Ready to optimize" moments before
    # the run refused it for having 23 minority examples where 25 are needed.
    # A preflight that disagrees with the run is worse than none: its entire
    # job is to predict, for free, what the run will do.
    _, g_shuf = _stratum_split(g_shuf, HOLDOUT_FRACTION)
    _, b_shuf = _stratum_split(b_shuf, HOLDOUT_FRACTION)
    v_good = len(g_shuf) - int(len(g_shuf) * TRAIN_FRACTION)
    v_bad = len(b_shuf) - int(len(b_shuf) * TRAIN_FRACTION)
    val_size = v_good + v_bad

    if val_size < 5:
        return {"prompt_key": prompt_key, "ready": False, "examples": len(examples),
                "good": len(good), "bad": len(bad), "val_size": val_size,
                "reason": f"Validation set too small ({val_size}); need more labeled examples"}

    # A prompt with a production prior is scored with BALANCED accuracy (see
    # make_class_weights, applied in run_optimization), whose trivial baseline is
    # 0.5 however skewed the pool is. Judging it by the always-majority baseline
    # instead blocked the run for the very skew the loader creates on purpose:
    # relevance was reported "not ready, baseline 79%, label 40 more bad" while
    # holding 497 labelled bad examples, because the loader had deliberately
    # sampled 144 of them to match production's 18% exclusion rate. What such a
    # prompt actually needs is enough of the minority class for balanced accuracy
    # to be stable, not a balanced pool.
    weighted = prompt_key in PRODUCTION_PRIORS
    minority_n = min(v_good, v_bad)
    if weighted:
        trivial = 0.5
        ready = minority_n >= MIN_MINORITY_VAL
    else:
        trivial = max(v_good, v_bad) / val_size
        ready = trivial <= MAX_TRIVIAL_BASELINE
    minority = "bad" if v_bad < v_good else "good"

    # A binary prompt graded against its own logged answers measures
    # self-agreement, so a pool of them can look abundant and still be worth
    # nothing: relevance held 1048 "labelled" examples whose label was derived
    # mechanically from the output ('good' iff the model kept the story) and
    # returned +0.0pp against a 79.9% baseline, run after run, for ~$1.50 each.
    # Only a hand-verified error tells the optimizer something the current
    # prompt does not already do, so gate on how many of those the val set has.
    reviewed_errors = sum(
        1 for e in bad
        if str(getattr(e, "_label_source", "") or "").startswith(REVIEWED_CORRECTNESS_SOURCES)
    )
    v_reviewed_errors = reviewed_errors - int(reviewed_errors * TRAIN_FRACTION)
    if prompt_key in ("freshness", "relevance", "dedup") and v_reviewed_errors < MIN_MINORITY_VAL:
        short = int((MIN_MINORITY_VAL - v_reviewed_errors) / (1 - TRAIN_FRACTION))
        return {
            "prompt_key": prompt_key, "ready": False,
            "examples": len(examples), "good": len(good), "bad": len(bad),
            "val_size": val_size, "val_good": v_good, "val_bad": v_bad,
            "trivial_baseline": round(trivial, 3), "minority": minority,
            "reviewed_errors": reviewed_errors, "needed": short,
            "reason": (
                f"Only {reviewed_errors} hand-verified errors ({v_reviewed_errors} in val); "
                f"need {MIN_MINORITY_VAL}. The rest of the pool is labelled from the model's "
                f"own output, so a run would measure self-agreement, not quality. Review more "
                f"examples and record where the call was wrong."
            ),
        }

    # How many more minority examples would pull the baseline under the cap.
    needed = 0
    if not ready and weighted:
        needed = int((MIN_MINORITY_VAL - minority_n) / (1 - TRAIN_FRACTION))
    elif not ready:
        maj, mino = max(v_good, v_bad), min(v_good, v_bad)
        while (maj / (maj + mino + needed)) > MAX_TRIVIAL_BASELINE and needed < 10000:
            needed += 1
        needed = int(needed / (1 - TRAIN_FRACTION))

    return {
        "prompt_key": prompt_key,
        "ready": ready,
        "examples": len(examples),
        "good": len(good),
        "bad": len(bad),
        "val_size": val_size,
        "val_good": v_good,
        "val_bad": v_bad,
        "trivial_baseline": round(trivial, 3),
        "max_trivial_baseline": MAX_TRIVIAL_BASELINE,
        "metric": "balanced accuracy" if weighted else "accuracy",
        "val_minority": minority_n,
        "reason": ("Ready to optimize" if ready else
                   f"Balanced accuracy needs at least {MIN_MINORITY_VAL} '{minority}' examples "
                   f"in the validation set, have {minority_n}; label roughly {needed} more "
                   if weighted else
                   f"Always-majority baseline is {trivial:.0%}; label roughly {needed} more "
                   f"'{minority}' examples to make a win measurable"),
    }


def run_optimization(prompt_key, max_examples=800, trigger_source="manual", force=False):
    """Run DSPy optimization for a specific prompt.

    Aborts before any paid API call if the labeled data is too skewed for a
    win to be believable (see MAX_TRIVIAL_BASELINE). Pass force=True to run
    anyway.
    """
    global _is_optimizing

    if not _optimize_lock.acquire(blocking=False):
        return {"error": "Optimization already running"}

    try:
        _is_optimizing = True

        from config import ANTHROPIC_API_KEY
        # Contention only matters when DSPy would use the SAME endpoint as the
        # pipeline. Production inference runs on the server's own llama.cpp
        # (LLAMACPP_BASE_URL, http://llm:8080); DSPy runs on the M5
        # (DSPY_TASK_LM_BASE_URL) or on Anthropic. Those are different machines,
        # so a pipeline and an optimisation can safely run in parallel - which is
        # the point of having both.
        #
        # Block only when DSPy would fall back onto the server's LLM.
        import os as _os
        dspy_uses_server_llm = not _os.getenv("DSPY_TASK_LM_BASE_URL", "").strip()
        if dspy_uses_server_llm and is_llm_busy():
            return {"error": "No separate DSPy endpoint is configured, so optimisation "
                             "would compete with the running pipeline for the server's "
                             "LLM. Set DSPY_TASK_LM_BASE_URL or wait until idle."}

        import dspy
        from models.db import get_session, PromptConfig, OptimizationRun

        session = get_session()
        try:
            config = session.query(PromptConfig).filter_by(prompt_key=prompt_key).first()
            if not config:
                return {"error": f"Unknown prompt key: {prompt_key}"}
            if prompt_key in RETIRED_PROMPTS and not force:
                return {"error": f"{prompt_key} is retired and no longer writes episodes; "
                                 f"pass force=true to optimise it anyway"}

            run = OptimizationRun(
                prompt_key=prompt_key,
                status="running",
                optimizer="MIPROv2" if ANTHROPIC_API_KEY else "BootstrapFewShot",
                trigger_source=trigger_source[:50] if trigger_source else "manual",
                started_at=datetime.now(timezone.utc),
            )
            session.add(run)
            session.commit()
            run_id = run.id
        finally:
            session.close()

        opt_lm = None
        opt_mark = 0
        try:
            opt_lm = _configure_dspy()
            opt_mark = watermark(opt_lm)
            examples = _load_examples(prompt_key, limit=max_examples)

            if len(examples) < 10:
                _update_run(run_id, "failed", error=f"Need at least 10 labeled examples, have {len(examples)}")
                return {"error": f"Need at least 10 labeled examples, have {len(examples)}"}

            good = [e for e in examples if e._label == "good"]
            bad = [e for e in examples if e._label == "bad"]
            log(f"[DSPy] Starting {prompt_key} optimization: {len(good)} good, {len(bad)} bad examples")

            _live_status.update({
                "prompt_key": prompt_key,
                "step": "loading",
                "trial": 0,
                "total_trials": 13,
                "best_score": 0,
                "current_score": 0,
                "baseline_score": 0,
                "trial_scores": [],
                "instructions_proposed": [],
                "started_at": datetime.now(timezone.utc).isoformat(),
            })

            # Stratified, seeded, three-way split.
            #
            # Stratified on the CROSS of (true class x was production right).
            # Those are two different axes and both matter. Class prevalence has
            # to survive into val and holdout or the reported number does not
            # describe deployment; verified errors have to reach val or there is
            # nothing to measure an improvement against. Splitting the cross
            # preserves both proportionally in one step.
            #
            # Examples are inserted in label-grouped batches, so a naive
            # time-ordered split yields a single-class validation set where
            # "always guess the majority" scores 100%.
            #
            # The holdout is carved off FIRST and shown to nothing. MIPROv2
            # selects its winner on the valset, so a valset score is the best of
            # ~13 tries against that exact sample and is biased upward by
            # construction; the holdout is the unbiased read.
            import random as _random
            rng = _random.Random(42)

            cells = {}
            for e in examples:
                key = (_example_class(e, prompt_key), getattr(e, "_label", None))
                cells.setdefault(key, []).append(e)

            holdout, trainset, valset = [], [], []
            for key in sorted(cells, key=lambda k: (str(k[0]), str(k[1]))):
                rows = cells[key]
                rng.shuffle(rows)
                held, rest = _stratum_split(rows, HOLDOUT_FRACTION)
                cut = int(len(rest) * TRAIN_FRACTION)
                holdout += held
                trainset += rest[:cut]
                valset += rest[cut:]
            rng.shuffle(trainset)
            rng.shuffle(valset)
            rng.shuffle(holdout)

            if len(valset) < 5:
                _update_run(run_id, "failed",
                            error=f"Validation set too small ({len(valset)}); need more labeled examples")
                return {"error": f"Validation set too small ({len(valset)})"}

            v_good = sum(1 for e in valset if e._label == "good")
            v_bad = len(valset) - v_good
            # Which baseline applies depends on how this prompt is SCORED. A
            # prompt with a production prior is graded on balanced accuracy
            # (weights applied a few lines below), whose trivial baseline is 0.5
            # at any skew - that is the entire purpose of make_class_weights.
            # Judging it by the always-majority baseline aborted the run for the
            # very skew _load_examples creates deliberately: relevance was
            # refused at "79% baseline" while holding 497 labelled bad examples,
            # 144 of which had been sampled on purpose to match production's 18%
            # exclusion rate. Keep the strict guard for unweighted prompts, where
            # a lopsided val set really does make a win unmeasurable.
            weighted_scoring = prompt_key in PRODUCTION_PRIORS
            minority_n = min(v_good, v_bad)
            if weighted_scoring:
                trivial_baseline = 0.5
                too_skewed = minority_n < MIN_MINORITY_VAL
            elif prompt_key == "scorer":
                # The scorer metric grades per-SLICE, and slice labels are
                # admin-correction-shaped: measured 2026-12-08 at 352 bad / 29
                # good, because admins mostly demote. Plain accuracy at that
                # skew grades majority mimicry at 92% - no discriminating
                # candidate can ever beat it, which is why every scorer run
                # since the batch-native rewrite reported an un-promotable
                # 47%-vs-74% (and the 74% itself was the wrong unit: batch-level
                # example labels, not slices). The fix mirrors the
                # production-priors reasoning: weight each slice inversely to
                # its class frequency, making the score balanced accuracy,
                # whose trivial baseline is 0.5 at any skew.
                trivial_baseline = 0.5
                sw_hi = sw_lo = 0
                for e in list(trainset) + list(valset):
                    for want in (getattr(e, "_slice_gold", None) or {}).values():
                        if want.get("kind") == "score":
                            if want.get("want"):
                                sw_hi += 1
                            else:
                                sw_lo += 1
                too_skewed = min(sw_hi, sw_lo) < MIN_MINORITY_VAL
                if not too_skewed and sw_hi and sw_lo:
                    _slice_weights = {True: 1.0 / sw_hi, False: 1.0 / sw_lo}
                else:
                    _slice_weights = None
            else:
                trivial_baseline = max(v_good, v_bad) / len(valset)
                too_skewed = trivial_baseline > MAX_TRIVIAL_BASELINE
            log(f"[DSPy] Val set: {v_good} good, {v_bad} bad "
                f"({'balanced accuracy' if weighted_scoring else 'always-majority'} "
                f"baseline = {trivial_baseline:.0%})")

            # Abort before spending anything. A run that cannot produce a
            # promotable prompt is not worth the tokens.
            if too_skewed and not force:
                minority = "bad" if v_bad < v_good else "good"
                if weighted_scoring:
                    msg = (f"Not enough minority examples: balanced accuracy needs at least "
                           f"{MIN_MINORITY_VAL} '{minority}' in the validation set, have "
                           f"{minority_n} (val set {v_good} good / {v_bad} bad). Label more "
                           f"'{minority}' examples, or re-run with force=true. Nothing spent.")
                else:
                    msg = (f"Data too skewed: always-majority baseline is {trivial_baseline:.0%} "
                           f"(val set {v_good} good / {v_bad} bad). A candidate would have to beat "
                           f"that to be promoted. Label more '{minority}' examples, or re-run with "
                           f"force=true. No API tokens spent.")
                log(f"[DSPy] {prompt_key}: {msg}")
                _update_run(run_id, "skipped", num_examples=len(examples), error=msg)
                return {"error": msg, "skipped": True, "trivial_baseline": trivial_baseline,
                        "val_good": v_good, "val_bad": v_bad}

            signatures = _build_signatures()
            sig = signatures[prompt_key]
            metric = METRICS[prompt_key]
            if prompt_key == "scorer" and _slice_weights:
                _sw = _slice_weights
                _base = metric
                def metric(example, prediction, trace=None, _b=_base, _w=_sw):
                    return _b(example, prediction, trace, slice_weights=_w)

            # A production-shaped pool makes plain accuracy meaningless ("always
            # keep" scores 82%). Weighting each example by its class turns the
            # average into BALANCED accuracy, whose trivial baseline is 0.5 no
            # matter how skewed the data.
            if prompt_key in PRODUCTION_PRIORS:
                weights = make_class_weights(trainset + valset, prompt_key)
                metric = weighted_metric(metric, weights, prompt_key)
                trivial_baseline = 0.5
                log(f"[DSPy] {prompt_key}: production-shaped pool, scoring with "
                    f"balanced accuracy (trivial baseline 50%)")

            _clear_cancel()
            metric = _cancellable(metric)

            baseline = dspy.Predict(sig)  # runs on the task model (see _configure_dspy)
            _live_status["step"] = "baseline_eval"
            baseline_score = _evaluate(baseline, valset, metric, prompt_key)
            base_eval = dict(_LAST_EVAL)
            if base_eval.get("failure_rate", 0) > MAX_EVAL_FAILURE_RATE:
                msg = (f"Baseline evaluation failed on {base_eval['failed']}/"
                       f"{base_eval['total']} examples "
                       f"({base_eval['failure_rate']:.1%}; "
                       f"{', '.join(base_eval['kinds'][:4])}). A run measured on "
                       f"top of that many broken calls cannot be compared to "
                       f"anything. Fix the cause (usually output truncation - "
                       f"raise DSPY_TASK_MAX_TOKENS) and re-run.")
                log(f"[DSPy] ABORTING: {msg}")
                _update_run(run_id, "failed", error=msg)
                _live_status.update({"step": "failed", "prompt_key": None})
                return {"error": msg, "eval_stats": base_eval}
            log(f"[DSPy] Baseline accuracy: {baseline_score:.1%}")

            _live_status["baseline_score"] = baseline_score
            _live_status["step"] = "optimizing"
            # Attach once. The handler outlives the run, so adding it again on
            # every optimization would stack duplicates that all parse the same
            # lines.
            _mipro_log = logging.getLogger("dspy.teleprompt.mipro_optimizer_v2")
            if not any(isinstance(h, _MiproProgressHandler) for h in _mipro_log.handlers):
                _mipro_log.addHandler(_MiproProgressHandler())
            _live_status["trial_scores"] = []
            _update_run(run_id, "running", metric_before=baseline_score)

            if ANTHROPIC_API_KEY:
                try:
                    optimizer = dspy.MIPROv2(
                        metric=metric,
                        prompt_model=opt_lm,   # Claude proposes instructions
                        task_model=dspy.settings.lm,  # local Gemma runs them
                        auto="light",
                        num_threads=1,
                        seed=DSPY_SEED,
                    )
                    optimized = optimizer.compile(
                        dspy.Predict(sig),
                        trainset=trainset,
                        # Without an explicit valset MIPROv2 carves 80/20 out of
                        # the trainset and picks the winning candidate on THAT.
                        # Every candidate was therefore selected against an
                        # unstratified internal slice, while the stratified,
                        # production-shaped valset built above was only used for
                        # our own before/after numbers. The split that decides
                        # which prompt ships has to be the one we reasoned about.
                        valset=valset,
                        # Minibatch trials must contain enough of the MINORITY
                        # class for balanced accuracy to mean anything. At the
                        # 18% production prior the default size of 35 yields
                        # about six 'bad' examples, so each one moves the score
                        # by a twelfth and trial ranking is largely sampling
                        # luck. Sized so the minority count is ~12+, still well
                        # under the valset size.
                        minibatch_size=_minibatch_size(prompt_key, len(valset)),
                        max_bootstrapped_demos=2,
                        max_labeled_demos=2,
                        seed=DSPY_SEED,
                        requires_permission_to_run=False,
                    )
                except Exception as e:
                    log(f"[DSPy] MIPROv2 failed ({e}), falling back to BootstrapFewShot")
                    optimizer = dspy.BootstrapFewShot(
                        metric=metric,
                        max_bootstrapped_demos=2,
                        max_labeled_demos=2,
                    )
                    optimized = optimizer.compile(dspy.Predict(sig), trainset=trainset)
            else:
                optimizer = dspy.BootstrapFewShot(
                    metric=metric,
                    max_bootstrapped_demos=2,
                    max_labeled_demos=2,
                )
                optimized = optimizer.compile(dspy.Predict(sig), trainset=trainset)

            # SHIP WHAT YOU MEASURE. MIPROv2 optimises a complete standalone
            # prompt, but production serves only the slot - so a winner arrives
            # with an "Input Metadata" block of `{story_title}` placeholders and
            # its own output spec, both of which production supplies itself.
            # Trim it to the slot FIRST, then score the trimmed text, so the
            # number belongs to the artifact that would actually run. Scoring
            # the untrimmed prompt and shipping the trimmed one is precisely why
            # holdout gains did not transfer.
            try:
                from pipeline.prompt_registry import sanitize_for_slot
                _raw_instr = getattr(getattr(optimized, "signature", None),
                                     "instructions", None)
                if _raw_instr:
                    _lean = sanitize_for_slot(prompt_key, _raw_instr)
                    if _lean and _lean != _raw_instr:
                        optimized.signature = optimized.signature.with_instructions(_lean)
                        log(f"[DSPy] Trimmed candidate to its slot: "
                            f"{len(_raw_instr)} -> {len(_lean)} chars "
                            f"(dropped the data block and output spec production owns); "
                            f"scoring the trimmed version")
            except Exception as e:
                log(f"[DSPy] Could not trim candidate to slot: {e}")

            opt_score = _evaluate(optimized, valset, metric, prompt_key)
            log(f"[DSPy] Optimized accuracy: {opt_score:.1%}")

            # BEHAVIOUR GATE. Accuracy says whether a candidate agrees with our
            # labels; it says nothing about how it will act on a real batch.
            # production_behaviour_warning existed for exactly this and was
            # never called from the run path - so on 2026-09-02 a relevance
            # candidate with +11.3pp on unseen holdout data turned out to
            # exclude 40% of a live batch against an expected ~18%, dropping
            # state-primary coverage and music-industry lawsuits. A
            # holdout win is necessary, not sufficient.
            behaviour_note = None
            try:
                field = BINARY_FIELDS.get(prompt_key)
                if field and valset:
                    pos = 0
                    seen = 0
                    for ex in valset:
                        try:
                            kw = {k: ex[k] for k in INPUT_FIELDS.get(prompt_key, []) if k in ex}
                            pred = _parse_json_safe(optimized(**kw).judgment)
                        except Exception:
                            continue
                        v = pred.get(field)
                        if isinstance(v, bool):
                            seen += 1
                            pos += 1 if v else 0
                    if seen >= 20:
                        rate = pos / seen
                        behaviour_note = production_behaviour_warning(prompt_key, rate)
                        log(f"[DSPy] Candidate {field}-rate on the val set: {rate:.0%} "
                            f"over {seen} examples")
                        if behaviour_note:
                            log(f"[DSPy] BEHAVIOUR GATE: {behaviour_note}")
            except Exception as e:
                log(f"[DSPy] Behaviour check skipped: {e}")

            # Unbiased read: the holdout was shown to neither training nor
            # candidate selection. A candidate that beats baseline on the valset
            # but not here won the selection lottery rather than the task.
            hold_before = hold_after = None
            if len(holdout) >= 20:
                hold_before = _evaluate(baseline, holdout, metric, prompt_key)
                hold_after = _evaluate(optimized, holdout, metric, prompt_key)
                log(f"[DSPy] Holdout ({len(holdout)} unseen): "
                    f"baseline {hold_before:.1%} -> candidate {hold_after:.1%} "
                    f"({(hold_after - hold_before) * 100:+.1f}pp)")
                if (opt_score - baseline_score) > 0 and (hold_after - hold_before) <= 0:
                    log("[DSPy] WARNING: gain on the valset did NOT reproduce on unseen "
                        "data - treat the valset improvement as selection noise.")
            else:
                log(f"[DSPy] Holdout too small to score ({len(holdout)}); "
                    f"valset numbers are the optimizer's own selection set.")

            few_shots = []
            if hasattr(optimized, 'demos'):
                for demo in optimized.demos:
                    few_shots.append({k: str(v) for k, v in demo.items()})

            opt_instruction = None
            if hasattr(optimized, 'signature') and hasattr(optimized.signature, 'instructions'):
                opt_instruction = optimized.signature.instructions

            import time
            duration = int(time.time() - run.started_at.timestamp()) if run.started_at else 0

            _update_run(run_id, "completed",
                        num_examples=len(examples),
                        metric_before=baseline_score,
                        metric_after=opt_score,
                        few_shots=few_shots,
                        optimized_prompt=opt_instruction,
                        holdout_before=hold_before,
                        holdout_after=hold_after,
                        duration=duration)

            session = get_session()
            try:
                config = session.query(PromptConfig).filter_by(prompt_key=prompt_key).first()
                if config:
                    # Never overwrite a live (enabled) prompt with a candidate that
                    # fails the deployment bar. The candidate is still recorded on the
                    # OptimizationRun for admin review; only the live prompt is protected.
                    # Comparison is within-run (same validation set) so it is apples-to-apples.
                    from pipeline.auto_optimizer import MIN_ACCURACY
                    promote = True
                    if opt_score <= trivial_baseline:
                        promote = False
                        log(f"[DSPy] {prompt_key}: candidate {opt_score:.0%} does not beat the "
                            f"always-majority baseline {trivial_baseline:.0%}; not promoting")
                    elif behaviour_note:
                        log(f"[DSPy] {prompt_key}: NOT promoting - {behaviour_note}")
                        promote = False
                    elif opt_score - baseline_score < _required_margin(len(valset)):
                        # A win smaller than sampling noise is not a win. On a
                        # 26-example validation set one example is 3.8pp and the
                        # standard error is ~9.8pp, so anything under ~20pp is
                        # indistinguishable from chance. Requiring a real margin
                        # is what stops us shipping a coin flip.
                        need = _required_margin(len(valset))
                        promote = False
                        log(f"[DSPy] {prompt_key}: candidate {opt_score:.1%} vs baseline "
                            f"{baseline_score:.1%} = {(opt_score-baseline_score)*100:+.1f}pp, "
                            f"below the {need*100:.0f}pp needed to exceed noise on "
                            f"{len(valset)} validation examples; keeping the baseline")
                    elif config.enabled and opt_score < MIN_ACCURACY:
                        promote = False
                        log(f"[DSPy] {prompt_key}: candidate {opt_score:.0%} is below the "
                            f"{MIN_ACCURACY:.0%} deployment floor; live prompt left unchanged")

                    if promote:
                        # A candidate that cannot be SERVED is not a candidate,
                        # however well it scored. DSPy optimises a complete
                        # standalone prompt while production splices the text
                        # into a template that owns the data section and the
                        # output schema, so a winning candidate routinely
                        # carries `{story_title}` placeholders that would reach
                        # the model literally. Storing one is worse than storing
                        # nothing: it looks promotable in the UI and silently
                        # degrades the pipeline the moment somebody enables it.
                        from pipeline.prompt_registry import (task_mismatch,
                                                              validate_candidate)
                        # A candidate is only shippable if the signature models
                        # the SAME task production runs. Three do not: `segment`
                        # optimises a JUDGE while production WRITES, `dedup`
                        # optimises a PAIRWISE question while production clusters
                        # a list, and `scorer` optimises a single-story subset of
                        # a batch call. Those runs still MEASURE something real -
                        # they just must not overwrite the served prompt.
                        mismatch = task_mismatch(prompt_key)
                        if mismatch:
                            promote = False
                            log(f"[DSPy] {prompt_key}: candidate scored "
                                f"{opt_score:.1%} but the signature does not model "
                                f"production's task ({mismatch}); measured, not "
                                f"promoted.")
                            try:
                                run.gate_reason = f"task mismatch: {mismatch}"[:500]
                            except Exception:
                                pass
                        servable, why = validate_candidate(prompt_key, opt_instruction)
                        if promote and not servable:
                            promote = False
                            log(f"[DSPy] {prompt_key}: candidate scored "
                                f"{opt_score:.1%} but is NOT SERVABLE in its slot "
                                f"({why}); keeping the previous prompt. Optimise "
                                f"the slot production actually consumes.")
                            try:
                                run.gate_reason = f"unservable: {why}"[:500]
                            except Exception:
                                pass

                    if not promote:
                        session.commit()
                        return {
                            "ok": True,
                            "run_id": run_id,
                            "baseline": baseline_score,
                            "optimized": opt_score,
                            "examples_used": len(examples),
                            "promoted": False,
                            "reason": "candidate did not clear deployment bar; live prompt unchanged",
                        }

                    config.previous_prompt = config.optimized_prompt
                    config.previous_few_shots = config.optimized_few_shots
                    config.previous_accuracy = config.accuracy_optimized
                    config.optimized_prompt = opt_instruction
                    config.optimized_few_shots = few_shots
                    config.optimized_at = datetime.now(timezone.utc)
                    config.accuracy_baseline = baseline_score
                    config.accuracy_optimized = opt_score
                    config.optimization_log = {
                        "run_id": run_id,
                        "examples": len(examples),
                        "good": len(good),
                        "bad": len(bad),
                        "baseline": baseline_score,
                        "optimized": opt_score,
                        "trivial_baseline": trivial_baseline,
                        "beats_trivial": opt_score > trivial_baseline,
                        "optimizer": "MIPROv2" if ANTHROPIC_API_KEY else "BootstrapFewShot",
                        "few_shots": len(few_shots),
                    }
                session.commit()
            finally:
                session.close()

            from pipeline.prompt_manager import invalidate_cache
            invalidate_cache(prompt_key)

            return {
                "ok": True,
                "run_id": run_id,
                "baseline": baseline_score,
                "optimized": opt_score,
                "examples_used": len(examples),
                "few_shots": len(few_shots),
                "optimizer": "MIPROv2" if ANTHROPIC_API_KEY else "BootstrapFewShot",
                "instruction_optimized": opt_instruction is not None,
            }

        except OptimizationCancelled:
            # Not a failure. MIPROv2 wraps metric exceptions, so also match on
            # the message in case the class identity is lost through its
            # error handling.
            log(f"[DSPy] {prompt_key}: cancelled by request")
            _update_run(run_id, "cancelled", num_examples=len(examples),
                        metric_before=baseline_score,
                        error="Cancelled by request")
            return {"cancelled": True, "prompt_key": prompt_key,
                    "baseline_score": baseline_score}

        except Exception as e:
            if _cancel_requested or "OptimizationCancelled" in str(e):
                log(f"[DSPy] {prompt_key}: cancelled by request")
                _update_run(run_id, "cancelled", error="Cancelled by request")
                return {"cancelled": True, "prompt_key": prompt_key}
            log(f"[DSPy] Optimization failed: {e}")
            import traceback
            log(f"[DSPy] {traceback.format_exc()}")
            _update_run(run_id, "failed", error=str(e)[:500])
            return {"error": str(e)}

        finally:
            _clear_cancel()
            # Bill the run even if it failed partway - a crashed run still spent.
            if opt_lm is not None:
                spend = record(opt_lm, opt_mark, "optimizer",
                               prompt_key=prompt_key, run_id=run_id)
                if spend:
                    log(f"[DSPy] {prompt_key} run cost ${spend['cost']:.4f} "
                        f"({spend['calls']} calls, {spend['cached_calls']} cached)")

    finally:
        _is_optimizing = False
        _optimize_lock.release()


# A prompt trained on a balanced pool learns a decision boundary calibrated to a
# 50% prior. Production is nothing like that: only ~18% of stories reaching the
# relevance filter should be excluded. A candidate can therefore score +14pp on
# balanced labels while wanting to exclude 33% of a real batch - which is how
# episodes get gutted. Accuracy alone is not sufficient evidence to deploy.
# Balanced accuracy over fewer than this many minority examples is noise.
MIN_MINORITY_VAL = 25

# Fixed so two runs over the same labels are comparable. MIPROv2 defaults to 9
# and reseeds its own sampling, so leaving it implicit made run-to-run deltas
# partly noise.
DSPY_SEED = 42

# MEASURED production class prevalence, 2026-09-01. These are the deployment
# distributions the val and holdout sets must reflect for their numbers to mean
# anything. Two of them are not what we assumed:
#
#   relevance  48.7% exclude across 1238 logged calls, and hand-reviewed ground
#              truth agrees at 48.8% of 490. The old 0.18 here came from the
#              live pipeline's wanted-exclusion rate AFTER the calibration
#              anchor; the logged example pool is a different population.
#   freshness  92.0% fresh across all 474 logged calls, but only 59.7% fresh
#              among the 119 candidates that carry a `previously_covered_as` -
#              and the DSPy pool is entirely that subpopulation. 60/40 is the
#              prevalence that matters here; 92/8 describes a population this
#              prompt is never evaluated on.
#   dedup      59.5% duplicate, but that pool was hand-curated, so it is not a
#              production prevalence at all and must not be treated as one.
#
# NOTE: these are CLASS priors. They are no longer used to shape the pool by
# `label` (which now means "was production right"); the cross-stratified split
# carries class prevalence into every split instead.
MEASURED_CLASS_PRIORS = {
    "relevance": {"exclude": 0.487, "n": 1238, "reviewed_agreement": 0.488},
    "freshness": {"fresh_all_calls": 0.920, "fresh_given_prior": 0.597,
                  "n": 474, "note": "pool is the given_prior subpopulation"},
    "dedup": {"duplicate": 0.595, "n": 309, "note": "curated pool, not a prior"},
}

PRODUCTION_PRIORS = {
    # prompt_key: (expected positive rate, tolerated multiple of it)
    #
    # These are CLASS priors and they are used for two things: warning when a
    # candidate would behave very differently from production
    # (production_behaviour_warning) and sizing minibatches so the minority
    # class survives them. They are NOT used to shape the pool by `label` any
    # more - for binary prompts `label` means "was production right".
    #
    # relevance 0.18 is the LIVE PIPELINE exclusion rate after the calibration
    # anchor landed (69% -> 35% -> 15% wanted-exclusion, CLAUDE.md). That is the
    # behaviour a candidate must not wander far from. It is deliberately NOT the
    # 48.7% measured over the logged example pool: those are different
    # populations, and the guard is about what ships. See MEASURED_CLASS_PRIORS.
    "relevance": (0.18, 1.6),
    # Measured twice. 220 segments sampled across v1-v3 came out 17.3% bad
    # (2026-08-31). 48 sampled from v6 output came out 4.2% bad (2026-09-01) -
    # the specificity mandate, teaser ban, thin-segment deferral and the larger
    # context ceiling together cut the defect rate roughly fourfold.
    #
    # The prior tracks the POOL (38 bad of 268), not the 4.2% shipping rate. At
    # 4% a production-shaped sample would starve the judge of the negative
    # examples it exists to recognise. Over-representing the rare class is the
    # right trade for a detector; balanced accuracy keeps the metric honest.
    "segment": (0.142, 1.6),
}


def production_behaviour_warning(prompt_key, observed_rate):
    """Return a warning string if a candidate's real-world rate looks wrong."""
    prior = PRODUCTION_PRIORS.get(prompt_key)
    if not prior or observed_rate is None:
        return None
    expected, tolerance = prior
    if observed_rate > expected * tolerance:
        return (f"{prompt_key}: candidate excludes {observed_rate:.0%} of a real batch "
                f"against an expected ~{expected:.0%}. Balanced training data teaches a "
                f"50% prior; production is not balanced. Do not enable on accuracy alone.")
    return None


def _minibatch_size(prompt_key, val_size, want_minority=12, default=35):
    """Minibatch large enough that the minority class is not noise.

    Returns the DSPy default for unweighted prompts, where plain accuracy over
    35 examples is already stable.
    """
    prior = PRODUCTION_PRIORS.get(prompt_key)
    if not prior:
        return min(default, val_size)
    expected, _ = prior
    needed = int(want_minority / max(expected, 0.01))
    # Never exceed the valset: DSPy raises if minibatch_size > len(valset).
    return min(max(default, needed), val_size)


def make_class_weights(examples, prompt_key=None):
    """Per-class weights so an imbalanced set still yields a fair metric.

    The tension: a BALANCED pool is measurable (trivial baseline 0.5) but teaches
    the model a 50% prior, and production is ~18% - which is how a +14pp
    "winner" ended up wanting to exclude 33% of a real batch. A
    PRODUCTION-SHAPED pool teaches the right prior but makes plain accuracy
    useless, because "always keep" already scores 82%.

    Weighting each example by 1/(2 * size of its class) resolves both: the
    average becomes BALANCED accuracy, whose trivial baseline is 0.5 no matter
    how skewed the data, while the examples themselves keep production's shape.
    """
    counts = {}
    for ex in examples:
        lab = _example_class(ex, prompt_key)
        counts[lab] = counts.get(lab, 0) + 1
    counts = {k: v for k, v in counts.items() if v}
    n_classes = len(counts) or 1
    total = sum(counts.values()) or 1
    # DSPy averages the metric over all N examples, so a correct answer must be
    # worth N / (n_classes * size_of_its_class). Then:
    #   sum(metric) / N == mean over classes of per-class recall == balanced accuracy
    # Check: 82 good + 18 bad, model always says "good" -> 82 * 100/(2*82) = 50,
    # divided by N=100 gives 0.5, not the misleading 0.82 plain accuracy reports.
    return {lab: total / (n_classes * n) for lab, n in counts.items()}


_weight_key_warned = set()


def weighted_metric(base_metric, weights, prompt_key=None):
    """Wrap a boolean metric so its average is BALANCED accuracy.

    The lookup MUST use the same key function as make_class_weights. When it
    did not - weights keyed by class ("pos"/"neg") and looked up by label
    ("good"/"bad") - every key missed, the 0.0 default applied, and every
    correct answer scored zero. The run reported "Baseline accuracy: 0.0%",
    which is not a number balanced accuracy can produce, and nothing raised.
    """
    def _m(example, prediction, trace=None):
        if not base_metric(example, prediction, trace):
            return 0.0
        key = _example_class(example, prompt_key)
        if key not in weights:
            # Never silently score zero for a key we failed to anticipate: that
            # reads as "the model got it wrong" instead of "we cannot weight
            # this". Warn once, then fall back to the mean weight.
            if key not in _weight_key_warned:
                _weight_key_warned.add(key)
                log(f"[DSPy] WARNING: no class weight for {key!r} "
                    f"(have {sorted(weights)}); using the mean weight. "
                    f"make_class_weights and weighted_metric must key alike.")
            return sum(weights.values()) / max(len(weights), 1)
        return weights[key]
    return _m


def _required_margin(n_val):
    """Minimum improvement that is distinguishable from sampling noise.

    Two standard errors on a proportion around 0.55. With 26 validation examples
    that is ~20pp; with 200 it is ~7pp. Without this, a one-example difference
    reads as a 3.8pp "win" and gets deployed.
    """
    import math
    if n_val <= 0:
        return 1.0
    se = math.sqrt(0.55 * 0.45 / n_val)
    return max(0.03, 2 * se)


def _update_run(run_id, status, num_examples=None, metric_before=None,
                metric_after=None, few_shots=None, optimized_prompt=None,
                error=None, duration=None, holdout_before=None,
                holdout_after=None):
    from models.db import get_session, OptimizationRun
    session = get_session()
    try:
        run = session.get(OptimizationRun, run_id)
        if run:
            run.status = status
            if num_examples is not None:
                run.num_examples = num_examples
            if metric_before is not None:
                run.metric_before = metric_before
            if holdout_before is not None:
                run.holdout_before = holdout_before
            if holdout_after is not None:
                run.holdout_after = holdout_after
            if metric_after is not None:
                run.metric_after = metric_after
            if few_shots is not None:
                run.optimized_few_shots = few_shots
            if optimized_prompt is not None:
                run.optimized_prompt = optimized_prompt
            if error:
                run.error_message = error
            if duration is not None:
                run.duration_seconds = duration
            if status in ("completed", "failed", "skipped"):
                run.completed_at = datetime.now(timezone.utc)
        session.commit()
    finally:
        session.close()


def get_optimization_status():
    return {"running": _is_optimizing, "llm_busy": is_llm_busy()}


def _bearer_for_task_lm():
    """Bearer token for the task model.

    The M5 required no auth until 2026-09-14; every request without
    `Authorization: Bearer <key>` now returns 401, including from localhost. The
    literal "not-needed" that used to sit here would fail every call.
    """
    import os as _os
    key = (_os.getenv("DSPY_TASK_LM_API_KEY") or "").strip()
    if key:
        return key
    for path in ("/app/secrets/m5-api-key.txt", "secrets/m5-api-key.txt"):
        try:
            with open(path) as f:
                k = f.read().strip()
                if k:
                    return k
        except OSError:
            continue
    return "not-needed"
