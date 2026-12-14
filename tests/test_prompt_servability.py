"""An optimised prompt must fit the shape production actually consumes.

Every consumer splices the returned text in as a PREAMBLE and then appends its
own instructions - the calibration anchor, listener context, numbered criteria
and output schema. The baseline preambles are one sentence:

    scorer     "Analyze each story for a daily news podcast."
    relevance  "You are an editorial filter for a personalized daily news podcast..."
    freshness  "You are a news editor filtering your wire feed for duplicate coverage..."

DSPy optimises a COMPLETE standalone prompt. Verified 2026-09-03 on the stored
candidates: scorer and relevance each carry four unsubstituted placeholders
(`{story_title}`, `{listener_location}`, ...) plus their own output spec. The
preamble is interpolated into an f-string, so those braces are never
substituted and reach the model literally.

This is why holdout gains do not transfer: DSPy measured a different artifact
than production would serve.
"""
import pipeline.prompt_manager as pm


REAL_RELEVANCE_CANDIDATE = """You are a sophisticated news curation agent.

### Input Metadata:
- **Story Title:** {story_title}
- **Story Topic:** {story_topic}
- **Listener Location:** {listener_location}

### Output Format:
`{"exclude": true, "reason": "..."}`"""


def test_a_one_sentence_preamble_is_servable():
    ok, why = pm.candidate_is_servable(
        "You are an editorial filter for a personalized daily news podcast. "
        "Evaluate each story and identify those that should be EXCLUDED.")
    assert ok, why


def test_the_real_stored_candidate_is_refused():
    ok, why = pm.candidate_is_servable(REAL_RELEVANCE_CANDIDATE)
    assert not ok
    assert "story_title" in why


def test_empty_is_refused():
    assert not pm.candidate_is_servable("")[0]
    assert not pm.candidate_is_servable(None)[0]


def test_get_prompt_falls_back_to_baseline_rather_than_serving_a_broken_prompt(monkeypatch):
    """An enabled-but-unservable candidate is otherwise invisible: the pipeline
    keeps running and the output degrades silently."""
    monkeypatch.setattr(pm, "_get_cached_config", lambda k: {
        "enabled": True, "optimized_prompt": REAL_RELEVANCE_CANDIDATE,
        "optimized_system": None, "ab_test_pct": 100})
    pm._warned.discard("relevance")
    prompt, system, variant = pm.get_prompt("relevance", "BASELINE", "SYS")
    assert variant == "baseline"
    assert prompt == "BASELINE"


def test_a_servable_candidate_is_still_served(monkeypatch):
    monkeypatch.setattr(pm, "_get_cached_config", lambda k: {
        "enabled": True, "optimized_prompt": "A better one-sentence framing.",
        "optimized_system": None, "ab_test_pct": 100})
    prompt, system, variant = pm.get_prompt("relevance", "BASELINE", "SYS")
    assert variant == "optimized"
    assert prompt == "A better one-sentence framing."


def test_disabled_config_still_returns_baseline(monkeypatch):
    monkeypatch.setattr(pm, "_get_cached_config", lambda k: {
        "enabled": False, "optimized_prompt": "whatever", "ab_test_pct": 100})
    assert pm.get_prompt("scorer", "BASELINE")[2] == "baseline"


def test_a_json_brace_example_is_not_mistaken_for_a_placeholder():
    # Output examples legitimately contain braces; only lowercase identifier
    # placeholders indicate an unsubstituted template field.
    ok, _ = pm.candidate_is_servable(
        'Reply with {"exclude": true, "reason": "a how-to guide"} and nothing else.')
    assert ok
