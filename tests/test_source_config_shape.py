"""A malformed source config must not silently kill a feed.

Nine feeds added on 2026-09-01 were stored with `config` as the STRING '{}'
rather than a dict. Every fetch raised "'str' object has no attribute 'items'"
before the request was even made, and `_record_fetch_failure` counted it as a
source failure - so the feeds appeared broken ("failed 3 consecutive fetches")
while the URLs were perfectly healthy, returning 8-13 stories each when fetched
by hand. The topics those feeds were added to strengthen (wearables, beauty,
outdoor, relationships) stayed starved and had to be rescued by the per-topic
freshness floor.

The lesson that cost the most time: the failure NOTIFICATION named the source
and hid the exception, so it read as "these feeds are dead" for two check-ins.
The one-line log with the real error settled it instantly.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")

ROOT = Path(__file__).resolve().parent.parent


def _normalise(cfg):
    """The same normalisation _fetch_one applies."""
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg) if cfg.strip() else None
        except Exception:
            cfg = None
        if not isinstance(cfg, dict):
            cfg = None
    return cfg


def test_guard_runs_before_cfg_is_used_as_a_dict():
    src = (ROOT / "pipeline" / "aggregator.py").read_text()
    body = src[src.index("def _fetch_one("):]
    body = body[:body.index("_record_fetch_success")]
    guard = body.index("isinstance(cfg, str)")
    uses = [body.index(u) for u in (".items()", "cfg or {}).get(") if u in body]
    assert uses, "cfg is no longer used as a dict; this guard may be stale"
    assert guard < min(uses), "cfg is used as a dict before being normalised"


def test_string_configs_normalise_to_something_safe():
    # '{}' parses to an EMPTY DICT, which is entirely safe - .items() and
    # .get() both work on it. Only non-dict results collapse to None.
    for raw, expected in (('{}', {}), ('', None), ('   ', None),
                          ('null', None), ('not json', None), ('[]', None),
                          ('{"max_items": 5}', {"max_items": 5})):
        assert _normalise(raw) == expected, raw


def test_real_dicts_and_none_pass_through_untouched():
    assert _normalise(None) is None
    assert _normalise({"max_items": 7}) == {"max_items": 7}


def test_a_normalised_config_supports_what_the_fetcher_calls():
    cfg = _normalise('{}') or {}
    assert cfg.get("max_items", 20) == 20
    assert {k: v for k, v in cfg.items() if k.startswith("auth_")} == {}


def test_the_underlying_exception_is_still_logged():
    """The failure count alone made healthy feeds look dead."""
    src = (ROOT / "pipeline" / "aggregator.py").read_text()
    assert re.search(r"Error fetching \{name\}: \{e\}", src), \
        "the real exception must be logged, not just the failure count"
