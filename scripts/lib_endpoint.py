"""Reach the M5 task model: pick a live address, and carry the bearer token.

`DSPY_TASK_LM_BASE_URL` is a comma-separated list because the M5 moves - wired
ethernet, WiFi, and the VPN tunnel. `dspy_optimize` has probed that list since
2026-09-07, but every experiment script written afterwards took `.split(",")[0]`
and used it blind, so a script failed outright whenever the first address was the
one that was down. Probe, in order, so the env expresses preference.

TWO THINGS CHANGED ON 2026-09-14 and both break a naive client:

  PORT AND PATH. The server moved from :8081 to :9931 and is OpenAI-compatible
  under /v1. Base URLs here deliberately EXCLUDE the /v1 suffix, so
  `{base}/v1/chat/completions` keeps working unchanged and `{base}/health` still
  resolves - health sits at the root and is the only unauthenticated route.

  AUTH IS REQUIRED, including from localhost. Every request without
  `Authorization: Bearer <key>` returns 401. The key lives in
  secrets/m5-api-key.txt (gitignored, chmod 600) or DSPY_TASK_LM_API_KEY.

Also worth knowing when reading a response: this server splits reasoning out, so
`message.content` can be EMPTY while `message.reasoning_content` holds the
answer. Always fall back to it.
"""
import os
import urllib.request


def task_lm_key():
    """Bearer token for the task model, or "" if none is configured."""
    key = (os.getenv("DSPY_TASK_LM_API_KEY") or "").strip()
    if key:
        return key
    for path in ("/app/secrets/m5-api-key.txt", "secrets/m5-api-key.txt",
                 os.path.expanduser("~/.config/llama/api-key")):
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError:
            continue
    return ""


def task_lm_headers():
    """Headers for a task-model request, including auth when we have a key."""
    h = {"Content-Type": "application/json"}
    key = task_lm_key()
    if key:
        h["Authorization"] = f"Bearer {key}"
    return h


def task_lm_base(timeout=3):
    """First reachable endpoint from DSPY_TASK_LM_BASE_URL, or "".

    Health needs no auth, so an unreachable host and a bad key stay
    distinguishable: this returns "" only when nothing answers at all.
    """
    for candidate in [c.strip().rstrip("/") for c in
                      os.getenv("DSPY_TASK_LM_BASE_URL", "").split(",")
                      if c.strip()]:
        # tolerate a base written with /v1 - health lives at the root
        root = candidate[:-3].rstrip("/") if candidate.endswith("/v1") else candidate
        try:
            urllib.request.urlopen(f"{root}/health", timeout=timeout).read()
            return root
        except Exception:
            continue
    return ""


def judge_lm_base(timeout=3):
    """First reachable secondary judge endpoint from DSPY_JUDGE_BASE_URL, or ""."""
    for candidate in [c.strip().rstrip("/") for c in
                      os.getenv("DSPY_JUDGE_BASE_URL", "").split(",")
                      if c.strip()]:
        root = candidate[:-3].rstrip("/") if candidate.endswith("/v1") else candidate
        # Probe Ollama (/api/tags) or standard OpenAI/health endpoints
        for probe_path in ("/api/tags", "/health", "/v1/models"):
            try:
                urllib.request.urlopen(f"{root}{probe_path}", timeout=timeout).read()
                return root
            except Exception:
                continue
    return ""


def judge_lm_model(base=None):
    """The model ID to use for secondary referee evaluations."""
    override = (os.getenv("DSPY_JUDGE_MODEL") or "").strip()
    if override:
        return override
    return "qwen3.8:27b-mlx"



# The family AND size the task model must be. "gemma" alone is not enough: the
# M5's Ollama endpoint serves gemma4:26b-a4b, gemma4:26b-mlx AND gemma4:12b-mlx,
# so a loose family match would happily return a 12B where production runs a
# 26B - precisely the silent substitution this whole function refuses to make,
# slipping through on a technicality.
TASK_LM_MUST_MATCH = ("gemma", "26b")


def task_lm_model(base=None, want=TASK_LM_MUST_MATCH):
    """The model id THIS endpoint answers to.

    `config.LLM_MODEL` is "gemma-4-26b-a4b", which the production server accepts
    because it serves exactly one model and ignores the name. The M5 runs a
    ROUTER holding several models and matches the id exactly, so the same string
    returns HTTP 400 there. Asking the endpoint what it serves survives both,
    and survives the next rename.

    Falls back to DSPY_TASK_LM_MODEL, then to config.LLM_MODEL, so a probe
    failure degrades to the old behaviour rather than to nothing. It does NOT
    fall back to another model the endpoint happens to serve - see below.

    ONE MODEL PER WORKLOAD. The M5 router holds one model at a time and cannot
    be raised past that, so every alternation costs a ~19s reload. PodBrief owns
    `gemma4-26b` and must not touch nemotron-30b or qwen3.8-27b there, both for
    that reason and because fidelity with production depends on identical
    weights.
    """
    import json
    override = (os.getenv("DSPY_TASK_LM_MODEL") or "").strip()
    if override:
        return override
    base = base or task_lm_base()
    if base:
        try:
            req = urllib.request.Request(f"{base}/v1/models",
                                         headers=task_lm_headers())
            ids = [m["id"] for m in
                   json.load(urllib.request.urlopen(req, timeout=10))["data"]]
            need = (want,) if isinstance(want, str) else tuple(want)
            for i in ids:
                if all(w.lower() in i.lower() for w in need):
                    return i
            # NEVER fall back to whatever else is loaded. The M5 gained
            # nemotron-30b and qwen3.8-27b on 2026-09-14, and silently switching
            # to one would break the only thing that makes these measurements
            # transfer: the task model must be the SAME weights production
            # serves. A missing Gemma is a fault to surface, not to paper over.
            raise RuntimeError(
                f"{base} serves {ids} - none matches all of {need!r}. Refusing "
                f"to substitute a different model: measurements only transfer "
                f"while the task model matches production's.")
        except RuntimeError:
            raise
        except Exception:
            pass
    try:
        from config import LLM_MODEL
        return LLM_MODEL
    except Exception:
        return "gemma-4-26b-a4b"
