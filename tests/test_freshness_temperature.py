"""Freshness runs at temperature 0, and relevance does not. Both are measured.

`llm_complete_json` defaults to 0.7. Freshness never chose that - it simply did
not pass an override, which put the pipeline's LARGEST filter (42-58% of
candidates removed) on a sampler.

Measured 2026-09-16 on the M5 against gemma-4-26b, the weights production serves,
over the same 136 real candidates:

    0.7   77.9  68.4  70.6  67.6  66.9  69.9    range 66.9-77.9, mean 70.2
    0.0   72.1  72.1  72.1                      deterministic, 98/136 every time

11 points of keep rate decided by sampling, and temperature 0 is NOT more
exclusive - it sits above the 0.7 mean and inside its range.

Relevance was put to the SAME test and failed it: temp 0 gave 18.6% against a
0.7 range of 13.0-17.9, i.e. systematically more exclusive, so relevance stays at
0.7. Do not "make them consistent" - the difference is the measurement.
"""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _calls_without_comments(path):
    tree = ast.parse((ROOT / path).read_text())
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body[0].value.value = ""
    return ast.unparse(tree)


def test_freshness_passes_temperature_zero():
    """The call must pass temperature=0 explicitly. Omitting it inherits 0.7."""
    src = _calls_without_comments("pipeline/scriptwriter.py")
    # find the freshness call and assert the kwarg is on it
    i = src.find("freshness_prompt,")
    assert i > 0, "the freshness llm_complete_json call moved"
    window = src[i:i + 400]
    assert "temperature=0" in window, (
        "freshness must pass temperature=0; without it the largest filter in "
        "the pipeline swings 11 points of keep rate on sampling alone")


def test_relevance_is_left_at_the_default():
    """Relevance FAILED this same test and must not be changed to match."""
    src = _calls_without_comments("pipeline/scriptwriter.py")
    assert "temperature=0" not in src[max(0, src.find("exclude_indices") - 2000):
                                      src.find("exclude_indices") + 2000], (
        "relevance was measured at temp 0 and refused - 18.6% exclusion against "
        "a 0.7 range of 13.0-17.9, systematically shorter episodes")
