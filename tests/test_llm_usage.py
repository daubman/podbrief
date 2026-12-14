"""The M5 moves between interfaces; metrics must follow the machine."""


def test_all_task_model_addresses_collapse_to_one_machine(monkeypatch):
    """DSPY_TASK_LM_BASE_URL lists wired, WiFi and VPN so a run survives the
    laptop changing interface. Keyed by URL, one machine would appear as three
    endpoints and the chart would say the M5 was idle when it was on a
    different cable."""
    monkeypatch.setenv("DSPY_TASK_LM_BASE_URL",
                       "http://192.0.2.148:8081,http://192.0.2.141:8081,"
                       "http://192.0.2.100:8081")
    from pipeline.llm_usage import machine
    names = {machine(u) for u in ("http://192.0.2.148:8081",
                                  "http://192.0.2.141:8081",
                                  "http://192.0.2.100:8081")}
    assert names == {"m5 (task model)"}


def test_the_pipeline_endpoint_is_named_separately(monkeypatch):
    monkeypatch.setenv("DSPY_TASK_LM_BASE_URL", "http://192.0.2.148:8081")
    from config import LLAMACPP_BASE_URL
    from pipeline.llm_usage import machine
    assert machine(LLAMACPP_BASE_URL) == "server llama.cpp"
    assert machine("https://api.anthropic.com") == "anthropic"


def test_addresses_come_from_the_env_not_the_code():
    """Moving the M5 again must be a config change, not a code change."""
    import inspect

    from pipeline import llm_usage
    src = inspect.getsource(llm_usage.machine)
    assert "DSPY_TASK_LM_BASE_URL" in src
    # strip the docstring - it names the addresses to EXPLAIN them, which is
    # documentation, not a hardcoded dependency
    body = src.split('"""')[-1]
    assert "192.168" not in body, "addresses must not be hardcoded in the body"


def test_scripts_probe_rather_than_taking_the_first_address():
    """Every experiment script took .split(',')[0] blind, so it failed whenever
    the first address was the one that was down - exactly what the failover list
    exists to prevent."""
    import pathlib
    import ast
    bad = []
    for p in (pathlib.Path(__file__).resolve().parent.parent / "scripts").glob("*.py"):
        t = p.read_text()
        if "DSPY_TASK_LM_BASE_URL" not in t:
            continue
        # compare against the CODE, not the prose - lib_endpoint's own docstring
        # quotes the bad pattern in order to explain why it was removed
        try:
            tree = ast.parse(t)
        except SyntaxError:
            continue
        code = "\n".join(
            ast.unparse(n) for n in ast.walk(tree)
            if isinstance(n, ast.Subscript))
        if '.split(\',\')[0]' in code.replace('"', "'"):
            bad.append(p.name)
    assert not bad, f"these take the first endpoint without probing: {bad}"


def test_task_model_requests_carry_a_bearer_token():
    """The M5 required no auth until 2026-09-14; every request without
    `Authorization: Bearer <key>` now returns 401, including from localhost.
    Each experiment script posts to the task model and must send it."""
    import pathlib
    bad = []
    root = pathlib.Path(__file__).resolve().parent.parent
    for p in (root / "scripts").glob("*.py"):
        t = p.read_text()
        if "/v1/chat/completions" not in t or p.name == "lib_endpoint.py":
            continue
        if "task_lm_headers()" not in t:
            bad.append(p.name)
    assert not bad, f"these post to the task model without auth: {bad}"


def test_dspy_does_not_send_the_placeholder_key():
    """`api_key="not-needed"` was correct when the M5 was open and fails every
    call now."""
    import inspect

    from pipeline import dspy_optimize
    for fn in (dspy_optimize._task_lm,):
        src = inspect.getsource(fn)
        assert '"not-needed"' not in src.split("return dspy.LM")[-1], \
            "task LM must use the real key"


def test_health_is_probed_at_the_root_not_under_v1():
    """Health is the only unauthenticated route and sits at the root, so a base
    written with /v1 must still probe correctly."""
    import inspect

    import lib_endpoint
    src = inspect.getsource(lib_endpoint.task_lm_base)
    assert 'endswith("/v1")' in src


def test_the_task_model_is_never_silently_substituted():
    """The M5 router gained nemotron-30b and qwen3.8-27b on 2026-09-14. Falling
    back to whichever model happens to be served would break the one property
    that makes these measurements transfer - the task model must be the same
    weights production serves. And the router holds ONE model at a time, so an
    alternation also costs a ~19s reload."""
    import inspect

    import lib_endpoint
    src = inspect.getsource(lib_endpoint.task_lm_model)
    assert "return ids[0]" not in src, "must not substitute another model"
    assert "RuntimeError" in src, "a missing Gemma must surface, not be papered over"


def test_the_task_model_match_pins_size_not_just_family():
    """A loose "gemma" match would have let the guard be defeated on a
    technicality. The M5's Ollama endpoint serves gemma4:26b-a4b, gemma4:26b-mlx
    AND gemma4:12b-mlx, so family alone can return a 12B where production runs a
    26B - a silent substitution, which is the exact thing task_lm_model refuses
    to do."""
    import lib_endpoint
    need = lib_endpoint.TASK_LM_MUST_MATCH
    assert "gemma" in need and "26b" in need

    def picks(ids):
        return [i for i in ids
                if all(w.lower() in i.lower() for w in need)]

    assert picks(["gemma4:12b-mlx"]) == []
    assert picks(["gemma-4-26B-A4B-it-qat-UD-Q4_K_XL"]) == [
        "gemma-4-26B-A4B-it-qat-UD-Q4_K_XL"]
    # The real M5 list: nemotron and qwen must never match.
    real = ["gemma-4-26B-A4B-it-qat-UD-Q4_K_XL",
            "ggml-org/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF:Q4_0",
            "ggml-org/Qwen3.8-27B-GGUF:Q4_K_M"]
    assert picks(real) == ["gemma-4-26B-A4B-it-qat-UD-Q4_K_XL"]


def test_ollama_is_never_a_fallback_for_the_authenticated_endpoint():
    """:11434 has NO authentication of any kind - anything that can route to it
    can list, run and delete models - and it only exists on the home LAN. It is
    fine for a measurement script that will only ever run here, and wrong for
    anything that might run elsewhere. The pipeline must never point at it."""
    import ast
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    offenders = []
    for sub in ("pipeline", "routes", "sources", "models"):
        for f in (root / sub).rglob("*.py"):
            text = f.read_text()
            if "11434" not in text:
                continue
            # A COMMENT naming the port is documentation; a string literal is a
            # dependency. Only the latter can send a request anywhere. Grepping
            # the raw file flagged this very rule being written down.
            tree = ast.parse(text)
            # Docstrings are Constants too, and the rule gets WRITTEN DOWN in
            # the modules it governs, so an explanation reads as a violation.
            # Third occurrence of this trap in this suite.
            docs = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                     ast.ClassDef, ast.Module)):
                    d = ast.get_docstring(node, clean=False)
                    if d:
                        docs.add(d)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if "11434" in node.value and node.value not in docs:
                        offenders.append(f"{f.relative_to(root)}:{node.lineno}")
    assert not offenders, f"unauthenticated Ollama endpoint referenced in {offenders}"


def test_a_truncation_names_the_call_site():
    """"LLM output truncated at llm_complete_json" is unactionable: seven stages
    call it, each with its own max_tokens, and the notification's own advice -
    "raise max_tokens at the call site" - cannot be followed without knowing
    which one. The stage is already in a contextvar for the usage ledger."""
    import pipeline.llm as llm
    from pipeline.llm_usage import purpose
    assert llm._where_with_purpose("llm_complete_json") == "llm_complete_json"
    with purpose("scriptwriter", "freshness"):
        assert llm._where_with_purpose("llm_complete_json") == \
            "llm_complete_json[scriptwriter/freshness]"
    with purpose("scorer"):
        assert llm._where_with_purpose("llm_complete_json") == \
            "llm_complete_json[scorer]"
