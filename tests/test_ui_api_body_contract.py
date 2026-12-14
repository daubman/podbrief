"""api() stringifies opts.body - a caller that stringifies too double-encodes.

User 2's NYT cookie appeared to save and did not: the panel passed
JSON.stringify(...) into a helper that already calls JSON.stringify, so the
server received a JSON *string*, request.get_json() returned a str, and
data.get("domain") raised - a 400 the UI reported as success.
"""
import re
from pathlib import Path

HTML = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()


def test_api_helper_still_stringifies_the_body():
    """If this ever changes, every caller below must change with it."""
    helper = HTML[HTML.index("async function api("):][:900]
    assert "JSON.stringify(opts.body)" in helper


def test_no_caller_passes_an_already_stringified_body():
    bad = []
    for m in re.finditer(r"api\((?:`|')[^\n]*\{[^}]*?body:\s*JSON\.stringify",
                         HTML, re.S):
        bad.append(HTML[max(0, m.start() - 60):m.end()].strip()[-110:])
    assert not bad, "double-encoded api() body:\n" + "\n".join(bad)
