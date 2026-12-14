"""Every optimisable prompt must be wired to production, in a servable shape.

On 2026-09-03 the pipeline held 1,414 labelled examples across six prompts and
not one could improve production:

  - `segment` (296 labels, and it writes every word the listener hears) and
    `dedup` (209) were not wired to `prompt_manager` at all, so an optimised
    prompt could never be served.
  - `scorer`, `relevance` and `freshness` were wired, but DSPy produced complete
    standalone prompts while production splices the text into a template that
    owns the data section and the output schema. Each stored candidate carried
    placeholders or its own output spec.

These tests fail if either half of that regresses.
"""
from pathlib import Path

import pytest

from pipeline.prompt_registry import (SLOTS, baseline_for, render_preview,
                                      validate_candidate)

ROOT = Path(__file__).resolve().parents[1]

# Keys DSPy can optimise, from the optimiser's own metric table.
OPTIMISABLE = {"scorer", "relevance", "freshness", "dedup", "segment"}


def _source(rel):
    return (ROOT / rel).read_text()


def test_every_optimisable_prompt_has_a_declared_slot():
    missing = OPTIMISABLE - set(SLOTS)
    assert not missing, (
        f"{sorted(missing)} can be optimised but production does not declare how "
        f"it consumes the result")


def test_every_declared_slot_is_actually_wired_to_its_call_site():
    """A slot nobody reads is an optimisation that can never ship."""
    for key, slot in SLOTS.items():
        src = _source(slot["call_site"])
        assert f'"{key}"' in src, (
            f"{key} declares call_site {slot['call_site']} but that file never "
            f"requests it from prompt_manager")
        assert "prompt_manager import get_prompt" in src, (
            f"{slot['call_site']} does not go through prompt_manager, so an "
            f"optimised {key} prompt cannot reach production")


def test_each_baseline_satisfies_its_own_slot_contract():
    """If the text production already serves would be refused, the contract is
    wrong - not the candidate."""
    for key in SLOTS:
        base = baseline_for(key)
        assert base, f"{key} has no resolvable baseline"
        ok, why = validate_candidate(key, base)
        assert ok, f"{key} baseline violates its own contract: {why}"


def test_placeholders_are_refused_but_json_examples_are_not():
    ok, why = validate_candidate("scorer", "Story: {story_title}\nTopic: {story_topic}")
    assert not ok and "story_title" in why
    assert validate_candidate("relevance", 'Reply {"exclude": true} and nothing else.')[0]


def test_an_instruction_slot_may_not_declare_its_own_output_format():
    ok, why = validate_candidate(
        "relevance", "Judge the story.\n\n### Output Format:\nA JSON object.")
    assert not ok and "output format" in why.lower()


def test_a_system_slot_may_carry_structure():
    """segment is passed verbatim as the system prompt, so it owns its own
    shape - the instruction-slot restrictions must not apply to it."""
    ok, _ = validate_candidate(
        "segment", "You write one paragraph.\n\nRULES:\n- Never pad.\n- Spend the source.")
    assert ok


def test_render_preview_shows_what_production_would_send():
    """An offline score only transfers if it was measured on this string."""
    rendered = render_preview("dedup", baseline_for("dedup"), "Stories:\n[...]")
    assert rendered.startswith("Group these news stories")
    assert rendered.rstrip().endswith("[...]")
    # A system slot is passed through untouched.
    seg = baseline_for("segment")
    assert render_preview("segment", seg) == seg


@pytest.mark.parametrize("key,rel", [
    ("segment", "pipeline/segments.py"),
    ("dedup", "pipeline/dedup.py"),
])
def test_the_previously_unwired_prompts_stay_wired(key, rel):
    """These two were the disconnected ones. Losing the wiring again would
    silently strand their labelled examples."""
    src = _source(rel)
    assert 'get_prompt as _gp' in src or 'get_prompt(' in src
    assert f'"{key}"' in src


def test_a_slot_is_only_shippable_when_its_signature_models_production():
    """Optimising a prompt that answers a different question than production
    asks measures something real and ships something wrong.

    Verified 2026-09-03: `segment` optimises a JUDGE ("did this paragraph use
    its source?") while production WRITES the paragraph; `dedup` optimised a
    PAIRWISE comparison while production clusters a list of stories into groups;
    `scorer` optimised a single-story subset of a batch call that also returns
    clean_summary and duplicate_of. Scorer and dedup signatures were rewritten
    batch-native on 2026-10-20 (ScoreStoryBatch / ClusterDuplicatesBatch, with
    slice- and pair-level gold) - the remaining mismatches are `segment` and
    `freshness`.
    """
    from pipeline.prompt_registry import task_mismatch

    # Two still mismatch. Relevance was the one that cost real quality
    # (the single-story candidate won by +12.5pp, then excluded 18% of a
    # real batch against the baseline's 10% and removed real_estate
    # entirely) - it is the reason the gate exists, and the reason it was
    # converted to a batch-native signature (FilterRelevanceBatch:
    # stories in, exclude_indices out) rather than left skipped.
    for key in ("segment", "freshness"):
        assert task_mismatch(key), (
            f"{key} is marked shippable, but its DSPy signature models a "
            f"different task than production runs")

    # Scorer and dedup model production's batch tasks now; if a signature
    # regresses to one-story/pairwise the slot must go back to
    # optimisable: False - the same gate that caught relevance's +12.5pp
    # winner.
    for key in ("scorer", "dedup", "relevance"):
        assert task_mismatch(key) == "", (
            f"{key} is marked not-shippable, but its signature is "
            f"batch-native")


def test_relevance_signature_models_the_batch_task():
    """The signature must answer the same question production asks: a list of
    stories in, the idx values to exclude out. If this regresses to one-story,
    the slot has to go back to optimisable: False - the +12.5pp winner that
    shipped 18% exclusion is the measured cost of that gap."""
    import ast
    from pipeline.prompt_registry import task_mismatch

    tree = ast.parse(_source("pipeline/dspy_optimize.py"))
    batch_sig = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "FilterRelevanceBatch":
            batch_sig = node
    assert batch_sig is not None, "FilterRelevanceBatch signature is missing"
    field_names = {
        t.id for stmt in batch_sig.body
        for t in getattr(stmt, "targets", []) if isinstance(t, ast.Name)}
    assert {"stories", "exclude_indices"} <= field_names
    assert task_mismatch("relevance") == ""


def test_batch_prompts_are_recorded_as_batch():
    """Production freshness returns "the idx values of FRESH stories only" over
    a list. Its signature still takes a single story."""
    from pipeline.prompt_registry import task_mismatch

    src = _source("pipeline/scriptwriter.py")
    assert "Return the idx values of FRESH stories only" in src
    assert "exclude_indices" in src
    assert "BATCH" in task_mismatch("freshness"), (
        "freshness's mismatch should name the batch-vs-single problem")


def test_entity_prompts_are_registered_and_logged():
    """These three had no management and no logging at all, so alias
    resolution - which `_days_running` and cross-day linking both depend on -
    could not be optimised or even audited."""
    from pipeline.prompt_registry import SLOTS

    src = _source("pipeline/entities.py")
    for key in ("entity_alias", "entity_type", "story_concepts"):
        assert key in SLOTS, f"{key} is not a declared slot"
        assert f'"{key}"' in src, f"{key} is not requested from prompt_manager"
    assert "_log_entity_example" in src, "entity prompts still capture no examples"
    assert src.count("_log_entity_example(") >= 4, "not every entity call logs"


def test_auto_enable_requires_servability_and_task_match():
    src = _source("pipeline/auto_optimizer.py")
    assert "task_mismatch" in src and "validate_candidate" in src, (
        "auto-enable can still put an unshippable prompt on live traffic")
    assert "AUTO_ENABLE_START_PCT" in src, (
        "auto-enable jumps straight to 100% of traffic, leaving no control group "
        "for check_quality_regression to compare against")


def test_ab_assignment_is_stable_within_a_bucket():
    """Per-CALL randomisation put one episode on both variants at once, which
    makes a quality comparison meaningless."""
    from pipeline.prompt_manager import _in_test_bucket

    assert all(_in_test_bucket("relevance", 50, "2026-09-03") ==
               _in_test_bucket("relevance", 50, "2026-09-03") for _ in range(50))
    days = [f"2026-09-{d:02d}" for d in range(1, 29)]
    on = sum(1 for d in days if _in_test_bucket("relevance", 50, d))
    assert 8 <= on <= 20, f"50% split produced {on}/28 - not a split"


def test_a_proposer_prompt_is_trimmed_to_its_slot():
    """MIPROv2 writes a complete prompt; production serves only the slot. The
    trimmed text must validate, or a run can never produce anything shippable."""
    from pipeline.prompt_registry import sanitize_for_slot, validate_candidate

    candidate = (
        "You are an editorial filter for a daily news podcast.\n\n"
        "### Evaluation Criteria:\n"
        "- EXCLUDE how-to guides and listicles.\n"
        "- INCLUDE substantive reporting.\n\n"
        "### Input Metadata:\n"
        "- **Story Title:** {story_title}\n"
        "- **Listener Location:** {listener_location}\n\n"
        "### Output Format:\n"
        "Your output must be a valid JSON object.")
    assert not validate_candidate("relevance", candidate)[0]
    lean = sanitize_for_slot("relevance", candidate)
    ok, why = validate_candidate("relevance", lean)
    assert ok, why
    assert "Evaluation Criteria" in lean, "the substantive instruction must survive"
    assert "story_title" not in lean and "Output Format" not in lean


def test_a_system_slot_is_not_trimmed():
    """segment is passed verbatim, so it legitimately owns its whole structure."""
    from pipeline.prompt_registry import sanitize_for_slot

    text = "You write one paragraph.\n\n### Output Format:\nOne paragraph, no list."
    assert sanitize_for_slot("segment", text) == text.strip()


def test_the_trimmed_candidate_is_what_gets_scored():
    """Scoring the untrimmed prompt and shipping the trimmed one is exactly why
    holdout gains did not transfer."""
    src = _source("pipeline/dspy_optimize.py")
    trim_at = src.index("sanitize_for_slot")
    score_at = src.index("opt_score = _evaluate(optimized, valset")
    assert trim_at < score_at, "the candidate must be trimmed BEFORE it is scored"


def test_the_task_endpoint_accepts_several_candidates():
    """The fast endpoint is a laptop whose address changes with the network: on
    the LAN it answers on one host, and when it is remote and VPNed in the
    server reaches it on the tunnel address instead. A single hardcoded host
    meant every run silently fell back to the server's own CPU the moment the
    machine moved - slower, and contending with a live pipeline."""
    src = _source("pipeline/dspy_optimize.py")
    body = src[src.index("def _task_lm"):]
    body = body[:body.index("\ndef ")]
    assert 'split(",")' in body, "the endpoint is not a candidate list"
    assert body.count("urlopen") >= 1, "candidates must be probed, not assumed"
    assert "falling back to" in body, "must still fall back to the always-on server"


def test_a_run_refuses_rather_than_contending_with_the_pipeline():
    """The server runs the SAME model file, so falling back is fine on fidelity
    and wrong on contention: that endpoint serves the live pipeline, and
    competing for it has caused pipeline thread timeouts. A run that waits costs
    nothing; a run that stalls an episode costs the listener."""
    src = _source("pipeline/dspy_optimize.py")
    body = src[src.index("def _task_lm"):]
    body = body[:body.index("\ndef ")]
    assert "RuntimeError" in body, "an unreachable fast endpoint still falls back silently"
    assert "DSPY_ALLOW_SERVER_LM" in body, "there must be an explicit override"


def test_the_task_lm_bounds_a_hung_request():
    """There was no timeout, so one stalled call froze a 24-case A/B after a
    single case and produced nothing for six and a half hours. Over a VPN a
    tunnel re-key can leave a half-open connection that never returns and never
    errors, so the client waits forever for a reply that will not come."""
    src = _source("pipeline/dspy_optimize.py")
    body = src[src.index("def _task_lm"):]
    body = body[:body.index("\ndef ")]
    assert "timeout=" in body, "a hung LM request can still block the run forever"
    assert "num_retries=" in body, "a transient drop should be retried, not fatal"


def test_auto_optimizer_will_not_start_a_prompt_the_gate_would_refuse():
    """`task_mismatch` blocked PROMOTION but not the RUN. On 2026-09-14 six
    accumulated wrong_topic flags launched a `scorer` optimization that was
    structurally barred from shipping - it sat on baseline_eval, 0 of 13 trials,
    two hours into the task model. The check belongs at the trigger."""
    import inspect

    from pipeline import auto_optimizer
    src = inspect.getsource(auto_optimizer.run_auto_optimization_check)
    assert "task_mismatch" in src, "trigger must consult the promotion gate"
    assert "skip_auto.add(key)" in src


def test_every_currently_wired_slot_is_barred_so_the_check_is_load_bearing():
    """If this ever fails because a slot became optimisable, that is good news -
    but the skip logic above must then still be exercised by the others."""
    from pipeline.prompt_registry import SLOTS, task_mismatch
    barred = [k for k in SLOTS if task_mismatch(k)]
    assert barred, "no slot is barred; the trigger check would be dead code"
