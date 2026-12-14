"""The topic stage: a second, single-job call that shares the scorer's prefix.

Measured 2026-09-15 over 150 real stories, judged by a different model family
with the arms randomised and blind: the dedicated prompt routes +12.7pp better
(18 of 19 disagreements) and produces 1 niche-into-technology widening against
the combined prompt's 10.

It is affordable ONLY via the shared cached prefix - 32.4s becomes 5.1s,
cached_tokens 1428 of 1442 - which is why the ordering and the single
serialisation below are load-bearing rather than stylistic.
"""
import inspect

from pipeline import scorer


def _batch_fn_src():
    """The prompt lives in `_score_batch_enriched`, not in `score_stories`."""
    return _src(scorer._score_batch_enriched)


def _src(fn):
    """Raw source with COMMENT lines removed.

    ast.unparse rewrites f-strings, which is exactly what these tests need to
    inspect, so the AST route is wrong here. Comments are stripped because a
    comment describing a hazard is not the hazard - that mistake has been made
    twice already in this suite.
    """
    return "\n".join(ln for ln in inspect.getsource(fn).splitlines()
                      if not ln.lstrip().startswith("#"))


def test_the_scorer_prompt_was_NOT_reordered():
    """The cached shape this stage was designed for does not exist.

    Moving the story block before the instructions - wording verified
    byte-identical, 4,683 chars both sides - broke the scorer's other outputs.
    Measured over the same 20 real stories at temperature 0, against a noise
    floor taken by running the IDENTICAL prompt twice:

                        reordered   noise floor   bar
        score  mean |d|     0.095         0.015   <=0.05
        entities Jaccard    0.471         0.906   >=0.80
        summary overlap     0.526         0.823   >=0.70

    Entity extraction is the striking one: 0.47 agreement where re-running the
    same prompt gives 0.91. Word ORDER is not cosmetic to this model, and the
    pre-registered gate reverted it."""
    src = _batch_fn_src()
    i_instr = src.index("For each story, provide")
    i_data = src.index("Stories:")
    assert i_instr < i_data, (
        "instructions must come FIRST - the data-first reorder was measured "
        "and rejected")


def test_the_stage_is_off_by_default():
    """Without a shared prefix it pays a full re-prefill: ~96s on a 20-story
    batch, +49% on scoring, for +12.7pp routing accuracy. That trade belongs to
    the operator, not to a default."""
    import os
    src = _src(scorer._topic_stage)
    assert 'os.getenv("SCORER_TOPIC_STAGE", "0")' in src
    old = os.environ.pop("SCORER_TOPIC_STAGE", None)
    try:
        assert scorer._topic_stage("[]", {"technology": "Technology"}) == {}
    finally:
        if old is not None:
            os.environ["SCORER_TOPIC_STAGE"] = old


def test_the_stage_fails_soft():
    """A broken topic stage must cost nothing: it returns {} and the scorer's
    own better_topic is used, exactly as before this existed."""
    src = _src(scorer._topic_stage)
    assert "except Exception" in src
    assert "return {}" in src
    # and the caller must treat empty as "change nothing"
    caller = _batch_fn_src()
    assert "if topic_overrides:" in caller


def test_there_is_an_off_switch():
    src = _src(scorer._topic_stage)
    assert "SCORER_TOPIC_STAGE" in src


def test_only_real_topics_are_accepted():
    """A label the model invents must not become a topic. The combined prompt
    emitted 'glp-1_and_weight_loss,' - trailing comma and all - during the
    experiment; that must not reach a Story row."""
    src = _src(scorer._topic_stage)
    assert "if key in topic_labels" in src


def test_the_prompt_states_the_widening_rule():
    """10 of the combined prompt's routing errors were niche topics widened into
    technology - the exact thing GENERIC_PARENT exists to undo afterwards."""
    src = _src(scorer._topic_stage)
    for word in ("homelab", "cybersecurity", "wearables", "gaming",
                 "ai_technology", "GEOGRAPHIC"):
        assert word in src
