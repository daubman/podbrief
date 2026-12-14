"""Every expensive LLM stage must name itself, or we cannot see where time goes.

Measured 2026-09-16: the pipeline spent **18.2 hours** of LLM wall clock that
day, and **6.06 of them (460 calls, 33%) were "unattributed"** - which is
freshness, segments and the chapter fallback, lumped together and
indistinguishable. That is exactly the work a shared/continuous enrichment
architecture would move, so it cannot be evaluated while it is invisible.

`purpose()` is a context manager the CALL SITE sets, deliberately, because
`llm.py` cannot know whether it is scoring or judging freshness and guessing
from a stack frame is the inference this codebase has been burned by.
"""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _with_blocks(path):
    """Return {purpose_tag: [llm calls enclosed]} - structural, not a grep."""
    tree = ast.parse((ROOT / path).read_text())
    out = {}
    for n in ast.walk(tree):
        if not isinstance(n, ast.With):
            continue
        tag = next((ast.unparse(i.context_expr) for i in n.items
                    if "purpose(" in ast.unparse(i.context_expr)), None)
        if not tag:
            continue
        body = ast.unparse(n)
        out[tag] = [c for c in ("llm_complete_json(", "llm_complete(") if c in body]
    return out


def test_freshness_and_chapter_calls_are_attributed():
    blocks = _with_blocks("pipeline/scriptwriter.py")
    tags = {k: v for k, v in blocks.items() if v}
    assert any("freshness" in t for t in tags), (
        "the freshness call is unattributed; it is the largest filter in the "
        "pipeline and its cost cannot be separated from segments")
    assert any("chapter" in t for t in tags), "the chapter fallback is unattributed"


def test_the_shared_segment_writer_is_attributed():
    tree = ast.parse((ROOT / "pipeline/segments.py").read_text())
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == "get_segment":
            decs = [ast.unparse(d) for d in n.decorator_list]
            assert any("tagged" in d and "segment" in d for d in decs), (
                f"get_segment must be tagged; decorators are {decs}")
            return
    raise AssertionError("get_segment not found")
