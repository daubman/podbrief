"""The admin header must be assigned during render, not in an effect.

React runs child effects before parent effects. When the admin header was set in
a parent useEffect, every admin panel mounted and fetched first, got 403, and -
because those fetches use empty dependency arrays - never retried. The Prompts
tab rendered permanently empty for an admin.
"""
import re
from pathlib import Path

INDEX = Path(__file__).resolve().parent.parent / "templates" / "index.html"


def test_admin_id_is_not_set_inside_an_effect():
    src = INDEX.read_text()
    # Find every useEffect body and make sure none of them assigns the header.
    for m in re.finditer(r"useEffect\(\(\)\s*=>\s*\{(.{0,400}?)\}\s*,\s*\[", src, re.S):
        assert "setAdminUserId" not in m.group(1), (
            "setAdminUserId is being called inside a useEffect. Child effects run "
            "before parent effects, so admin panels will fetch without the header "
            "and 403 on first mount."
        )


def test_admin_id_is_assigned_during_render():
    src = INDEX.read_text()
    assert re.search(r"^\s*setAdminUserId\(isAdmin \? activeUser\.id : null\);", src, re.M), \
        "expected a synchronous setAdminUserId(...) call in the render body"
