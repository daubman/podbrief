"""Runtime prompt selection: baseline vs DSPy-optimized.

Checks PromptConfig for each prompt_key. If an optimized prompt is
enabled, returns it instead of the baseline. Supports A/B testing
via ab_test_pct (0-100).

The pipeline works identically until an admin explicitly enables
an optimized prompt via the UI.
"""
import hashlib
import threading
import time

_cache = {}
_cache_lock = threading.Lock()
_CACHE_TTL = 60


# How production consumes each managed prompt is declared in prompt_registry.
# The contract exists because DSPy optimises a COMPLETE prompt while production
# splices the text into a template that owns the data section and the output
# schema - so a candidate can be excellent by its own metric and still be
# unservable. See pipeline/prompt_registry.py for the measured details.


def candidate_is_servable(text, prompt_key=None):
    """Can this optimised prompt be used in its slot? Returns (ok, reason)."""
    if prompt_key is None:
        # Backwards-compatible shallow check.
        if not text:
            return False, "empty"
        import re
        found = sorted(set(re.findall(r"\{[a-z][a-z0-9_]{2,}\}", text)))
        return (False, f"unsubstituted placeholders: {found[:4]}") if found else (True, "")
    from pipeline.prompt_registry import validate_candidate
    return validate_candidate(prompt_key, text)


def _in_test_bucket(prompt_key, pct, bucket):
    """Deterministic A/B assignment.

    `random.randint` per CALL meant a single episode mixed variants: some
    chapters written under the candidate, some under the baseline, with no way
    to attribute a quality change to either. Worse, `check_quality_regression`
    compares listener feedback before and after an auto-enable, and that
    comparison is meaningless if both arms are interleaved inside every episode.

    Hashing a stable bucket keeps a whole episode - or a whole day - on one
    side. The default bucket is the UTC date, so an A/B splits across days
    rather than within them.
    """
    if pct >= 100:
        return True
    if pct <= 0:
        return False
    if bucket is None:
        bucket = time.strftime("%Y-%m-%d", time.gmtime())
    digest = hashlib.sha1(f"{prompt_key}:{bucket}".encode()).hexdigest()
    return (int(digest[:8], 16) % 100) < pct


def get_prompt(prompt_key, baseline_prompt, baseline_system=None, bucket=None):
    """Return (prompt, system, variant) where variant is 'baseline' or 'optimized'.

    `bucket` keeps an A/B assignment stable across every call that belongs to
    the same unit of work - pass the episode date, or f"{user_id}:{date}".
    """
    config = _get_cached_config(prompt_key)
    if not config or not config.get("enabled") or not config.get("optimized_prompt"):
        return baseline_prompt, baseline_system, "baseline"

    ok, why = candidate_is_servable(config["optimized_prompt"], prompt_key)
    if not ok:
        # Fail SAFE to the baseline rather than serving a broken prompt. An
        # enabled-but-unservable candidate is otherwise invisible: the pipeline
        # keeps running and the output degrades silently.
        _warn_once(prompt_key, why)
        return baseline_prompt, baseline_system, "baseline"

    if not _in_test_bucket(prompt_key, config.get("ab_test_pct", 0), bucket):
        return baseline_prompt, baseline_system, "baseline"

    opt_prompt = config["optimized_prompt"]
    opt_system = config.get("optimized_system") or baseline_system
    return opt_prompt, opt_system, "optimized"


def _get_cached_config(prompt_key):
    with _cache_lock:
        entry = _cache.get(prompt_key)
        if entry and time.time() - entry["ts"] < _CACHE_TTL:
            return entry["data"]

    try:
        from models.db import get_session, PromptConfig
        session = get_session()
        try:
            pc = session.query(PromptConfig).filter_by(prompt_key=prompt_key).first()
            if pc:
                data = {
                    "enabled": pc.enabled,
                    "optimized_prompt": pc.optimized_prompt,
                    "optimized_system": pc.optimized_system,
                    "ab_test_pct": pc.ab_test_pct or 0,
                }
            else:
                data = None
            with _cache_lock:
                _cache[prompt_key] = {"data": data, "ts": time.time()}
            return data
        finally:
            session.close()
    except Exception:
        return None


def invalidate_cache(prompt_key=None):
    with _cache_lock:
        if prompt_key:
            _cache.pop(prompt_key, None)
        else:
            _cache.clear()


_warned = set()


def _warn_once(prompt_key, why):
    """Log an unservable candidate once per process, not once per call."""
    if prompt_key in _warned:
        return
    _warned.add(prompt_key)
    try:
        from pipeline.progress import log
        log(f"[Prompts] '{prompt_key}' is enabled but its optimized prompt is not "
            f"servable ({why}); using the baseline. DSPy optimises a complete "
            f"prompt while production splices it in as a preamble.")
    except Exception:
        pass
