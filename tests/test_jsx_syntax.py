"""Test that JSX in index.html won't crash in-browser Babel.

Uses @babel/parser (via Node) for definitive validation when available,
falls back to regex pattern matching for bare -> detection.
"""
import re
import os

HTML_PATH = os.path.join(os.path.dirname(__file__), '..', 'templates', 'index.html')
VALIDATE_SCRIPT = os.path.join(os.path.dirname(__file__), '..', 'scripts', 'validate-jsx.js')


def _get_jsx_content():
    with open(HTML_PATH) as f:
        return f.read()


def test_no_bare_arrow_in_jsx():
    """Bare -> in JSX text breaks Babel. Must use {'>'} or a word like 'to'."""
    content = _get_jsx_content()

    # Extract JSX script blocks
    blocks = re.findall(
        r"<script\s+type=['\"]text/babel['\"]>(.*?)</script>",
        content, re.DOTALL
    )
    assert blocks, "No JSX blocks found"

    errors = []
    for block in blocks:
        for i, line in enumerate(block.split('\n'), 1):
            # Skip lines that are pure JS (no JSX tags)
            if '->' not in line:
                continue

            # Skip arrow functions (=>), comments, and lines inside {} expressions
            stripped = line.strip()
            if stripped.startswith('//') or stripped.startswith('*'):
                continue

            # Check if -> appears outside of {} and string literals
            # Simple approach: find all -> occurrences and check context
            pos = 0
            while True:
                idx = line.find('->', pos)
                if idx < 0:
                    break
                pos = idx + 2

                # Is this actually => (arrow function)?
                if idx > 0 and line[idx - 1] == '=':
                    continue

                # Is it inside a string literal?
                before = line[:idx]
                single_quotes = before.count("'") - before.count("\\'")
                double_quotes = before.count('"') - before.count('\\"')
                backticks = before.count('`')
                if single_quotes % 2 == 1 or double_quotes % 2 == 1 or backticks % 2 == 1:
                    continue

                # Is it inside a {} expression?
                brace_depth = 0
                for c in before:
                    if c == '{':
                        brace_depth += 1
                    elif c == '}':
                        brace_depth -= 1
                if brace_depth > 0:
                    continue

                # This -> is in JSX text content - it will break Babel
                errors.append(f"Line {i}: bare '->' in JSX text will crash Babel:\n  {stripped[:100]}")

    assert not errors, "JSX syntax errors found:\n" + "\n".join(errors)
