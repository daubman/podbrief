import httpx
from config import LLM_PROVIDER, ANTHROPIC_API_KEY, OPENAI_API_KEY, OLLAMA_BASE_URL, LLAMACPP_BASE_URL, LLM_MODEL
from pipeline.progress import log


def _strip_thinking(text):
    import re
    return re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL).strip()


_consecutive_failures = 0
_MAX_CONSECUTIVE_FAILURES = 5

# --- Truncation: never swallow, always alert -------------------------------
#
# A response that stopped because it hit its output ceiling is NOT an answer.
# Returned as one it becomes a wrong answer, and a wrong answer is far more
# damaging than a failed call: a truncated JSON scores as a bad judgement, a
# truncated segment ships as a cut-off sentence, and a DSPy candidate gets
# penalised for reasoning at length rather than for being wrong. The
# 2026-09-01 relevance run logged "LM response was truncated due to exceeding
# max_tokens=4000" and every one of those evaluated as an incorrect answer.
#
# So: detect it, refuse to return it, retry with real headroom, and count it
# somewhere a human will see.

CONTEXT_LIMIT = 14000          # leave headroom below the server's 16K
MIN_VIABLE_OUTPUT = 900        # Gemma reasons ~600 tokens before a short answer
MAX_OUTPUT_CEILING = 8000


class LLMTruncated(RuntimeError):
    """The model hit its output ceiling. Never treat the text as an answer."""


class LLMContextExhausted(RuntimeError):
    """The input leaves no room for a usable answer. Shrink the input."""


_truncations = []


def record_truncation(where, input_tokens, max_tokens, retried):
    from datetime import datetime, timezone
    entry = {
        "where": where,
        "input_tokens": input_tokens,
        "max_tokens": max_tokens,
        "retried": retried,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    _truncations.append(entry)
    del _truncations[:-50]
    remedy = ("Retried with more headroom." if retried else
              "NOT retried - no context room left, so the call FAILED rather "
              "than returning a fragment.")
    log(f"[LLM] TRUNCATED at {where}: input ~{input_tokens} tok, "
        f"max_tokens={max_tokens}. {remedy} "
        f"Fix: raise max_tokens at the call site, or shorten the input "
        f"(context limit ~{CONTEXT_LIMIT} tok).")
    # Surface it where a human actually looks. A log line is not an alert - the
    # 4000-token truncations in the relevance run sat in the logs unnoticed
    # while every one of them scored as a wrong answer.
    try:
        from routes.helpers import _create_notification
        _create_notification(
            "llm_truncation",
            f"LLM output truncated at {where}",
            detail=(f"Input ~{input_tokens} tokens, max_tokens={max_tokens}, "
                    f"context limit ~{CONTEXT_LIMIT}. {remedy}\n\n"
                    f"A truncated response is not an answer: it parses as a bad "
                    f"judgement or ships as a cut-off sentence. Raise max_tokens "
                    f"at this call site, or shorten what is sent."),
            level="error" if not retried else "warning",
        )
    except Exception:
        pass
    return entry


def get_truncation_stats():
    """Recent truncations, for the system status panel."""
    return {"count": len(_truncations), "recent": _truncations[-10:]}


def _finish_reason(data):
    try:
        return (data.get("choices") or [{}])[0].get("finish_reason")
    except Exception:
        return None


def _output_budget(input_tokens, requested):
    """How many output tokens actually fit, or raise if not enough do.

    The old behaviour here was to quietly clamp to as little as 500 - below the
    measured floor for this model - which manufactured the very truncation it
    was trying to avoid, and only logged it.
    """
    room = CONTEXT_LIMIT - input_tokens
    if room < MIN_VIABLE_OUTPUT:
        raise LLMContextExhausted(
            f"input ~{input_tokens} tokens leaves only {room} for output; "
            f"need >= {MIN_VIABLE_OUTPUT}. Shorten the prompt "
            f"(context limit ~{CONTEXT_LIMIT})."
        )
    return max(MIN_VIABLE_OUTPUT, min(requested, room))


def reset_circuit_breaker():
    global _consecutive_failures
    _consecutive_failures = 0



def _where_with_purpose(where):
    """Name the CALL SITE, not just the function.

    A truncation reported as "at llm_complete_json" is unactionable: seven
    different stages call it, each with its own max_tokens, and the advice
    "raise max_tokens at the call site" cannot be followed without knowing
    which site. The usage ledger already carries the stage in a contextvar, so
    this costs nothing.
    """
    try:
        from pipeline.llm_usage import current_purpose
        source, prompt_key = current_purpose()
        if source and source != "unattributed":
            return f"{where}[{source}{'/' + prompt_key if prompt_key else ''}]"
    except Exception:
        pass
    return where


def _retry_on_truncation(call, prompt, system, max_tokens, where):
    """Run `call`, and if it truncates, retry ONCE with real headroom.

    CPU time is the cheap resource here; a silently wrong answer is not. If the
    context cannot fit a bigger answer the truncation is re-raised, because the
    honest outcome is a loud failure the caller can see rather than a plausible
    sentence that stops mid-clause.
    """
    where = _where_with_purpose(where)
    input_tokens = _estimate_tokens(prompt + (system or ""))
    try:
        return call(max_tokens)
    except LLMTruncated:
        room = CONTEXT_LIMIT - input_tokens
        bigger = min(MAX_OUTPUT_CEILING, max(max_tokens * 2, max_tokens + 2000), room)
        if bigger <= max_tokens:
            record_truncation(where, input_tokens, max_tokens, retried=False)
            raise
        record_truncation(where, input_tokens, max_tokens, retried=True)
        try:
            return call(bigger)
        except LLMTruncated:
            # Truncated again even with headroom. Record this one too, or the
            # only trace of the harder failure is the first, softer warning.
            record_truncation(where, input_tokens, bigger, retried=False)
            raise


def llm_complete(prompt, system=None, max_tokens=4000, context_size=None):
    global _consecutive_failures
    if _consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
        # Try a health check - if LLM server is back, reset
        try:
            if LLM_PROVIDER == "llamacpp":
                resp = httpx.get(f"{LLAMACPP_BASE_URL}/health", timeout=5)
            elif LLM_PROVIDER == "ollama":
                resp = httpx.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
            else:
                resp = None
            if resp and resp.status_code == 200:
                log(f"[LLM] Circuit breaker reset - {LLM_PROVIDER} is responding")
                _consecutive_failures = 0
        except Exception:
            pass
        if _consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
            raise RuntimeError(f"LLM circuit breaker open: {_consecutive_failures} consecutive failures")
    if LLM_PROVIDER == "llamacpp":
        try:
            result = _strip_thinking(_retry_on_truncation(
                lambda mt: _llamacpp_complete(prompt, system, mt),
                prompt, system, max_tokens, "llm_complete"))
            _consecutive_failures = 0
            return result
        except Exception as e:
            _consecutive_failures += 1
            log(f"[LLM] Failure {_consecutive_failures}/{_MAX_CONSECUTIVE_FAILURES}: {e}")
            raise
    if LLM_PROVIDER == "ollama":
        try:
            result = _strip_thinking(_ollama_complete(prompt, system, max_tokens, context_size))
            _consecutive_failures = 0
            return result
        except Exception as e:
            _consecutive_failures += 1
            log(f"[LLM] Failure {_consecutive_failures}/{_MAX_CONSECUTIVE_FAILURES}: {e}")
            if _consecutive_failures == 3:
                try:
                    print("[LLM] Attempting model reload...")
                    httpx.delete(f"{OLLAMA_BASE_URL}/api/generate", timeout=10)
                    import time
                    time.sleep(5)
                except Exception:
                    pass
            raise
    if LLM_PROVIDER == "openai":
        return _openai_complete(prompt, system, max_tokens)
    return _anthropic_complete(prompt, system, max_tokens)


def _ollama_complete(prompt, system, max_tokens, context_size=None):
    timeout = min(max(max_tokens / 5, 120), 600)  # scale timeout with output size
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    resp = httpx.post(
        f"{OLLAMA_BASE_URL}/api/chat",
        json={
            "model": LLM_MODEL,
            "messages": messages,
            "stream": False,
            "options": {
                "num_predict": max_tokens,
                "num_ctx": context_size or 4096,
                "num_thread": 10,
            },
            "think": False,
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()["message"]["content"]


def _estimate_tokens(text):
    """Rough token estimate: ~4 chars per token for English text."""
    return len(text) // 4


def _usage_record(endpoint, input_tokens, output_tokens, t0, ok=True):
    """Fold one llama.cpp call into the usage ledger. Never raises.

    Instrumentation must not be able to fail a pipeline: a bad write costs a
    metric, raising would cost an episode.
    """
    try:
        import time as _t

        from pipeline.llm_usage import record
        record(endpoint, LLM_MODEL, input_tokens=input_tokens,
               output_tokens=output_tokens,
               duration_ms=int((_t.monotonic() - t0) * 1000), ok=ok)
    except Exception:
        pass


def _llamacpp_complete(prompt, system, max_tokens):
    timeout = min(max(max_tokens / 3, 180), 900)
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    input_tokens = _estimate_tokens(prompt + (system or ""))
    # Raises rather than clamping to something unusable.
    max_tokens = _output_budget(input_tokens, max_tokens)

    payload = {
        "model": LLM_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.7,
        "reasoning_effort": "none",
    }

    import time
    last_err = None
    for attempt in range(3):
        _t0 = time.monotonic()
        try:
            resp = httpx.post(
                f"{LLAMACPP_BASE_URL}/v1/chat/completions",
                json=payload,
                timeout=timeout,
            )
            if resp.status_code == 400:
                err = resp.text[:300]
                log(f"[LLM] 400 error (est {input_tokens} input tokens): {err}")
            resp.raise_for_status()
            data = resp.json()
            _usage_record(LLAMACPP_BASE_URL, input_tokens,
                          (data.get("usage") or {}).get("completion_tokens", 0), _t0)
            choice = data["choices"][0]["message"]
            content = choice.get("content", "")
            if not content and choice.get("reasoning_content"):
                content = choice["reasoning_content"]
            if _finish_reason(data) == "length":
                raise LLMTruncated(
                    f"llamacpp prose response hit max_tokens={max_tokens} "
                    f"(input ~{input_tokens} tok)")
            return content
        except LLMTruncated:
            # Not a transport failure - sleeping and repeating the same request
            # would truncate identically. Surfaced to the caller, which decides
            # whether to retry with more headroom.
            raise
        except Exception as e:
            last_err = e
            _usage_record(LLAMACPP_BASE_URL, input_tokens, 0, _t0, ok=False)
            if attempt < 2:
                wait = 10 * (attempt + 1)
                log(f"[LLM] llamacpp attempt {attempt+1} failed ({e}), retrying in {wait}s...")
                time.sleep(wait)
    raise last_err


def _anthropic_complete(prompt, system, max_tokens):
    import anthropic
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    kwargs = {
        "model": LLM_MODEL,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = system
    resp = client.messages.create(**kwargs)
    return resp.content[0].text


def _openai_complete(prompt, system, max_tokens):
    from openai import OpenAI
    client = OpenAI(api_key=OPENAI_API_KEY)
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    resp = client.chat.completions.create(
        model=LLM_MODEL,
        max_tokens=max_tokens,
        messages=messages,
    )
    return resp.choices[0].message.content


def llm_complete_json(prompt, schema, system=None, max_tokens=4000,
                      temperature=0.7):
    """Call LLM with structured JSON output enforcement.
    Returns parsed JSON object. Uses grammar-based enforcement on llama.cpp
    for guaranteed valid output.

    `temperature` defaults to the 0.7 every existing caller has always used, so
    passing nothing changes nothing. A pure SELECTION prompt - one that returns
    the indices of a list rather than writing prose - should pass 0. Replaying
    the same relevance prompt twice over 373 real stories at 0.7 flipped 18% of
    them and moved the exclusion rate from 22.0% to 36.7%; at 0 the same replay
    was perfectly deterministic, 0 of 373. Sampling buys nothing on a
    classification task, and it also means a prompt VALIDATED at temperature 0
    is not the prompt that runs - the prior gate was measured at 0 and dropped
    58.8% of links, then dropped 4 of 40 on its first real batch at 0.7.
    """
    global _consecutive_failures
    if _consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
        raise RuntimeError(f"LLM circuit breaker open: {_consecutive_failures} consecutive failures")

    if LLM_PROVIDER == "llamacpp":
        try:
            result = _retry_on_truncation(
                lambda mt: _llamacpp_complete_json(prompt, schema, system, mt,
                                                   temperature=temperature),
                prompt, system, max_tokens, "llm_complete_json")
            _consecutive_failures = 0
            return result
        except Exception as e:
            _consecutive_failures += 1
            log(f"[LLM] JSON failure {_consecutive_failures}/{_MAX_CONSECUTIVE_FAILURES}: {e}")
            raise
    # Fallback: use regular completion + manual parse for other providers
    import json
    text = llm_complete(prompt, system=system, max_tokens=max_tokens)
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    return json.loads(text)


def _llamacpp_complete_json(prompt, schema, system, max_tokens, temperature=0.7):
    import json
    timeout = min(max(max_tokens / 3, 180), 900)

    input_tokens = _estimate_tokens(prompt + (system or ""))
    # The old code clamped to as little as 500 output tokens and logged it.
    # That is below the ~600 this model spends reasoning before it answers, so
    # the clamp GUARANTEED a truncated response, and the truncation was then
    # returned as if it were an answer. Refuse instead: an oversized prompt is
    # a caller bug and the caller has to shrink it.
    max_tokens = _output_budget(input_tokens, max_tokens)

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    body = {
        "model": LLM_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "reasoning_effort": "none",
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "response",
                "strict": True,
                "schema": schema,
            },
        },
    }

    import time as _t
    _t0 = _t.monotonic()
    try:
        resp = httpx.post(
            f"{LLAMACPP_BASE_URL}/v1/chat/completions",
            json=body,
            timeout=timeout,
        )
    except Exception:
        _usage_record(LLAMACPP_BASE_URL, input_tokens, 0, _t0, ok=False)
        raise
    if resp.status_code == 400:
        err_detail = resp.text[:300]
        log(f"[LLM] 400 error detail: {err_detail}")
    if resp.status_code >= 400:
        _usage_record(LLAMACPP_BASE_URL, input_tokens, 0, _t0, ok=False)
    resp.raise_for_status()
    data = resp.json()
    _usage_record(LLAMACPP_BASE_URL, input_tokens,
                  (data.get("usage") or {}).get("completion_tokens", 0), _t0)
    choice = data["choices"][0]["message"]
    content = choice.get("content", "")
    if not content and choice.get("reasoning_content"):
        content = choice["reasoning_content"]
    content = _strip_thinking(content)
    if _finish_reason(data) == "length":
        raise LLMTruncated(
            f"llamacpp JSON response hit max_tokens={max_tokens} "
            f"(input ~{input_tokens} tok); schema-constrained output was cut off")
    return json.loads(content)


def has_llm_key():
    if LLM_PROVIDER == "llamacpp":
        try:
            resp = httpx.get(f"{LLAMACPP_BASE_URL}/health", timeout=5)
            return resp.status_code == 200
        except Exception:
            return False
    if LLM_PROVIDER == "ollama":
        try:
            resp = httpx.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
            return resp.status_code == 200
        except Exception:
            return False
    if LLM_PROVIDER == "openai":
        return bool(OPENAI_API_KEY)
    return bool(ANTHROPIC_API_KEY)
