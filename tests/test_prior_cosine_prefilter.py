"""Cosine pre-filter for the cross-day prior gate. BUILT, MEASURED, LEFT OFF.

A replication of the deterministic gate rejected on 2026-09-10, with one
variable changed: cosine of qwen3-embedding in place of entity/title overlap.
Same population, same labels, same bar - and it clears the bar the entity
features failed:

    entity + title overlap   53.1% removed / 12.8% lost, CI spans BOTH limits
    cosine (local, 0.56)     67.5% removed /  9.8% lost, CI spans NEITHER

It is still not enabled, and these tests pin that. Both reasons for building it
turned out to be false on this hardware:

  - "the win is the CAP" - verdicts cache on `related_verified`, and 89.6% of
    9,893 links now carry one, so MAX_VERIFY barely binds.
  - "affordable at a quarter of the volume" - it is 93% MORE expensive:
    5.70 s/pair to embed on the E-cores plus 0.26 x 3.40s to verify survivors,
    against the gate's own measured 3.40 s/pair.

On a GPU the arithmetic inverts. The tests here guard the two things that would
otherwise bite: the threshold is per SERVING STACK, and the compose default must
not switch it on by itself.
"""
import inspect

from pipeline import prior_gate as pg


def test_the_threshold_is_the_one_whose_bootstrap_held():
    """Twice now the higher point estimate was the wrong answer.

    0.60 scored higher on a partial run of 832 pairs and FAILED at 1,200 - loss
    CI [9.5, 15.1], breaching the 15% limit. That gave 0.58.

    0.58 was then measured on the M5's OLLAMA vectors, and does not transfer:
    re-running the SAME 1,200 pairs through the local llama.cpp Q4_K_M service -
    same model, same size, same 2560 dims - scores AUC 0.891 against 0.907, and
    0.58 there loses 13.9% of CONTINUES. A threshold belongs to a serving stack,
    not to a model name.

    0.56 is the value whose bootstrap holds on BOTH stacks, which matters because
    `_embed` prefers the local service and falls back to the M5 - so the endpoint
    that answers is not fixed, and the constant has to be inside the bar either
    way.
    """
    assert pg.COSINE_SEPARATE_BELOW == 0.56


def test_the_prefilter_is_off_unless_deliberately_enabled():
    """It costs 93% MORE than the LLM gate it was meant to make affordable:
    5.70 s/pair to embed on the E-cores plus 0.26 x 3.40s to verify what
    survives, against the gate's own measured 3.40 s/pair. `EMBED_BASE_URL` used
    to default to http://embed:8090 in compose.yaml, which would have enabled it
    on the next recreate of the app container without anyone choosing to.
    """
    from pathlib import Path
    compose = (Path(__file__).resolve().parents[1] / "compose.yaml").read_text()
    lines = [ln for ln in compose.splitlines()
             if "EMBED_BASE_URL=" in ln and not ln.strip().startswith("#")]
    assert lines, "EMBED_BASE_URL is no longer declared in compose.yaml"
    for ln in lines:
        assert ln.strip().endswith("EMBED_BASE_URL:-}"), (
            f"EMBED_BASE_URL must default to EMPTY, got: {ln.strip()}")


def test_it_fails_open():
    """Same direction as the rest of the module. With no embeddings nothing is
    marked SEPARATE and every pair goes to the LLM - exactly today's behaviour,
    so a dead endpoint cannot silently unlink a listener's coverage."""
    src = inspect.getsource(pg.cosine_prefilter)
    assert "return set(), set(range(len(pairs)))" in src
    esrc = inspect.getsource(pg._embed)
    assert "except Exception" in esrc and "return None" in esrc


def test_no_embeddings_means_no_change(monkeypatch):
    monkeypatch.setattr(pg, "_embed", lambda texts: None)
    pairs = [{"title": "a", "prior_title": "b"},
             {"title": "c", "prior_title": "d"}]
    sep, rem = pg.cosine_prefilter(pairs)
    assert sep == set() and rem == {0, 1}


def test_it_splits_on_the_threshold(monkeypatch):
    # pair 0 identical -> cosine 1.0 -> kept; pair 1 orthogonal -> 0.0 -> SEPARATE
    monkeypatch.setattr(pg, "_embed",
                        lambda texts: [[1, 0], [1, 0], [1, 0], [0, 1]])
    pairs = [{"title": "x", "prior_title": "x"},
             {"title": "y", "prior_title": "z"}]
    sep, rem = pg.cosine_prefilter(pairs)
    assert sep == {1} and rem == {0}


def test_the_unauthenticated_endpoint_is_not_used():
    """:11434 has no auth at all and its bind disappears off the home network.
    Shipping code must not depend on it; :9931 serves the same model at the same
    2560 dims."""
    # Comments and docstrings are STRIPPED: the rule is written down in this
    # module, so a raw grep flags the explanation as the violation. That trap
    # has now been hit three times in this suite - Ollama, safe-deploy, here.
    import ast
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent
           / "pipeline" / "prior_gate.py").read_text()
    lits = [n.value for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    docstrings = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Module)):
            d = ast.get_docstring(n, clean=False)
            if d:
                docstrings.add(d)
    offenders = [v for v in lits if "11434" in v and v not in docstrings]
    assert not offenders, f"unauthenticated endpoint referenced: {offenders}"
    assert "task_lm_headers" in inspect.getsource(pg._embed)


def test_the_cap_now_applies_to_the_SURVIVORS():
    """MAX_VERIFY used to truncate the raw list, so most links were never
    judged. It must now index the post-filter list or the pre-filter buys
    nothing."""
    src = inspect.getsource(pg.verify_pairs)
    assert "order = sorted(remaining)" in src
    assert "min(len(order), MAX_VERIFY)" in src
    assert "range(min(len(pairs), MAX_VERIFY)" not in src


def test_embeddings_prefer_the_LOCAL_service():
    """The M5 is a LAPTOP. Measured unreachable from host, server and container
    at 07:00 on 2026-09-16, while the morning pipeline runs 00:15-06:15 - so an
    M5-only pre-filter no-ops during exactly the runs that matter, and does it
    silently because fail-open looks identical to 'nothing was SEPARATE'."""
    src = inspect.getsource(pg._embed)
    assert "EMBED_BASE_URL" in src
    assert src.index("EMBED_BASE_URL") < src.index("task_lm_base"), (
        "local must be tried BEFORE the laptop")


def test_both_endpoints_serve_the_same_model():
    """Calibrated on Qwen3-Embedding-4B at 2560 dims on BOTH endpoints. A
    different model means a different vector space; note that even the same
    model under a different SERVER moved the operating point (0.58 -> 0.56)."""
    assert pg.EMBED_MODEL == "qwen3-embedding"
