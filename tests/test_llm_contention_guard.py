"""Optimisation blocks only on a GENUINE endpoint clash.

Production inference runs on the server's own llama.cpp (LLAMACPP_BASE_URL);
DSPy runs on the M5 (DSPY_TASK_LM_BASE_URL) or Anthropic. Those are different
machines, so a pipeline and an optimisation SHOULD be able to run in parallel -
that is the point of having both. An earlier version blocked unconditionally on
the false premise that production had moved onto the M5.
"""
import inspect
from pipeline import dspy_optimize
import routes.prompts


def test_guard_keys_off_a_separate_dspy_endpoint():
    src = inspect.getsource(dspy_optimize.run_optimization)
    assert "DSPY_TASK_LM_BASE_URL" in src, \
        "the busy-check must consider whether DSPy has its own endpoint"
    assert "dspy_uses_server_llm" in src


def test_guard_is_not_unconditional():
    src = inspect.getsource(dspy_optimize.run_optimization)
    # A bare `if is_llm_busy():` would block parallel use of two machines.
    assert "if is_llm_busy():" not in src


def test_endpoint_applies_the_same_rule():
    src = inspect.getsource(routes.prompts.trigger_optimization)
    assert "DSPY_TASK_LM_BASE_URL" in src


def test_local_proposer_defaults_to_a_non_reasoning_model():
    """Qwen returned empty text after reasoning past its budget.

    The 2026-08-30 logs show hundreds of lines of deliberation ending in
    {'text': '', 'reasoning_content': '...'}, which DSPy scores as nothing.
    """
    src = inspect.getsource(dspy_optimize._configure_dspy)
    # Check the DEFAULT expression, not the comment explaining why. The comment
    # necessarily names the model we are avoiding.
    code = "\n".join(ln for ln in src.splitlines() if not ln.strip().startswith("#"))
    assert 'os.getenv("DSPY_PROPOSER_MODEL", LLM_MODEL)' in code, \
        "the local proposer must default to the production (non-reasoning) model"
    assert "qwen" not in code.lower(), \
        "no reasoning model should appear in the proposer default path"
