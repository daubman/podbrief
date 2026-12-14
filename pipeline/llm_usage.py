"""One ledger for every LLM call, wherever it runs.

`llm_spend` began as an Anthropic-only cost ledger, so local inference - which is
the pipeline's entire critical path - was invisible. Three endpoints are in play
and nothing in the app could answer "which machine is busy, doing what, and why":

    http://llm:8080              the server's llama.cpp, serves the pipeline
    http://192.0.2.11:8081       the M5, serves DSPy and experiments
    api.anthropic.com            the DSPy proposer and the judge

Local calls are recorded with `cost_usd = 0`. Free is not the same as costless:
scoring is ~360s per 20-story batch and dominates episode duration, so call
volume and latency per stage are the numbers that actually matter here.

AGGREGATED, NOT PER CALL. A row is (day, endpoint, model, source, prompt_key)
with `calls`, summed tokens, summed `duration_ms` and `errors`. The pipeline
makes thousands of calls a day; a row each would dwarf the stories table and buy
nothing a mean cannot give. Mean latency is duration_ms / calls.

PURPOSE IS SET BY THE CALLER, not inferred. `llm.py` cannot know whether it is
scoring, judging freshness or writing a segment, and guessing from a stack frame
is the kind of inference this codebase has been burned by. `purpose()` is a
context manager the call sites wrap themselves in; anything unwrapped records as
"unattributed", which is honest and greppable.
"""
import contextlib
import contextvars
import datetime
import os
import threading

_PURPOSE = contextvars.ContextVar("llm_purpose", default=("unattributed", None))
_lock = threading.Lock()


def machine(endpoint):
    """Stable name for the HOST, not the address it answered on.

    The M5 moves between wired ethernet (192.0.2.10), WiFi (192.0.2.11)
    and the VPN tunnel (192.0.2.12), and `DSPY_TASK_LM_BASE_URL` lists all
    three so a run survives the laptop changing interface. Keyed by URL, one
    machine would appear as up to three endpoints and its call volume would be
    split across them - the chart would say the M5 was idle when it was merely
    on a different cable.

    Addresses are read from the env rather than hardcoded, so moving the M5
    again is a config change and not a code change.
    """
    ep = (endpoint or "").strip()
    if not ep:
        return "unknown"
    if "anthropic" in ep:
        return "anthropic"
    task = {c.strip() for c in os.getenv("DSPY_TASK_LM_BASE_URL", "").split(",")
            if c.strip()}
    if ep in task:
        return "m5 (task model)"
    from config import LLAMACPP_BASE_URL
    if ep == (LLAMACPP_BASE_URL or "").strip():
        return "server llama.cpp"
    return ep


@contextlib.contextmanager
def purpose(source, prompt_key=None):
    """Tag every LLM call made inside this block.

    `source` is the stage - scoring, freshness, segment, dspy, experiment.
    `prompt_key` is the registry slot when there is one.
    """
    token = _PURPOSE.set((source, prompt_key))
    try:
        yield
    finally:
        _PURPOSE.reset(token)


def current_purpose():
    return _PURPOSE.get()


def record(endpoint, model, input_tokens=0, output_tokens=0, duration_ms=0,
           ok=True, source=None, prompt_key=None):
    """Fold one call into today's aggregate row. Never raises.

    Instrumentation must not be able to fail a pipeline: a bad write here costs
    a metric, and raising would cost an episode.
    """
    try:
        from models.db import LLMSpend, get_session
        if source is None:
            source, pk = current_purpose()
            prompt_key = prompt_key or pk
        day = datetime.datetime.utcnow().date()
        provider = "anthropic" if "anthropic" in (endpoint or "") else "llamacpp"
        endpoint = machine(endpoint)
        with _lock:
            s = get_session()
            try:
                row = s.query(LLMSpend).filter(
                    LLMSpend.endpoint == endpoint,
                    LLMSpend.model == model,
                    LLMSpend.source == source,
                    LLMSpend.prompt_key == prompt_key,
                    LLMSpend.provider == provider,
                    LLMSpend.created_at >= datetime.datetime.combine(
                        day, datetime.time.min),
                ).first()
                if row is None:
                    row = LLMSpend(provider=provider, model=model or "?",
                                   source=source, prompt_key=prompt_key,
                                   endpoint=endpoint, calls=0, input_tokens=0,
                                   output_tokens=0, cost_usd=0.0,
                                   duration_ms=0, errors=0)
                    s.add(row)
                row.calls = (row.calls or 0) + 1
                row.input_tokens = (row.input_tokens or 0) + int(input_tokens or 0)
                row.output_tokens = (row.output_tokens or 0) + int(output_tokens or 0)
                row.duration_ms = (row.duration_ms or 0) + int(duration_ms or 0)
                if not ok:
                    row.errors = (row.errors or 0) + 1
                s.commit()
            finally:
                s.close()
    except Exception:
        pass


def tagged(source, prompt_key=None):
    """Decorator form, for tagging a whole stage rather than each call.

    A stage makes several LLM calls and sometimes nests them; tagging the
    function covers all of them with one line and cannot drift out of sync with
    the call sites the way a per-call argument does.
    """
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            with purpose(source, prompt_key):
                return fn(*a, **kw)
        return wrapper
    return deco
