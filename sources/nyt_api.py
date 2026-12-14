"""NYT Top Stories API - authoritative entity tags for the one publisher we
cannot fetch.

This does NOT solve the NYT text problem and is not meant to. Measured against
the live API on 2026-09-08, every NYT endpoint returns the same short summary the
RSS feed already gives us:

    Article Search  abstract 139 chars, snippet identical, NO lead_paragraph field
    Top Stories     abstract median 147 chars
    Most Popular    abstract median 135 chars
    our RSS         summary  median 147 chars

So NYT segments stay short. What the API adds is the newsroom's OWN tagging,
which is markedly better than what the scorer extracts from a headline:

    "A Far-Right Win Puts New Pressure on Germany's Leader"
      ours  Friedrich Merz, Germany
      NYT   Merz Friedrich, Alternative for Germany, Christian Democratic Union,
            Saxony-Anhalt, Right-Wing Extremism, Politics and Government

That is load-bearing rather than cosmetic. `_days_running` needs two shared
distinct entities to see a running thread and `_cross_day_grouping` needs two
(or one plus a shared title word) to pick prior coverage; extracting exactly two
puts every NYT story on the threshold, which is how a story gets the wrong prior
or no thread at all.

RATE LIMITS: the developer portal is not machine-readable (WebFetch is refused
for that host) so the published figures could not be verified. The most
conservative commonly-published limit is assumed - 5 requests/minute, 500/day -
and the pacing below is stricter still. A 429 stops the whole pass for the run
rather than retrying: getting this key banned costs more than one enrichment.
"""
import json
import os
import re
import threading
import time

import httpx

BASE = "https://api.nytimes.com/svc/topstories/v2"

# Assumed limit is 5/min; 13s spacing gives under 5/min with margin. The whole
# pass is ~10 calls, so a run costs about two minutes of wall clock and nothing
# else is waiting on it.
MIN_SPACING_SECONDS = 13.0
# 4 runs a day x 10 sections = 40 calls, comfortably inside a 500/day budget.
MAX_CALLS_PER_PASS = 12

# Sections worth polling, mapped from the NYT feeds actually seeded.
SECTIONS = ("world", "us", "science", "health", "technology", "business",
            "food", "travel", "realestate", "climate")

_lock = threading.Lock()
_last_call = [0.0]
_cooldown_until = [0.0]


class NYTRateLimited(RuntimeError):
    """A 429. Stop the pass; do not retry inside it."""


def api_key():
    key = (os.getenv("NYT_API_KEY") or "").strip()
    if key:
        return key
    for path in ("/app/secrets/nyt-api-key.txt", "secrets/nyt-api-key.txt"):
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError:
            continue
    return ""


def _pace():
    """One in-flight request at a time, spaced. Shared across threads."""
    with _lock:
        if time.time() < _cooldown_until[0]:
            raise NYTRateLimited("in cooldown after a 429")
        wait = MIN_SPACING_SECONDS - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()


def fetch_section(section, key=None):
    """Top stories for one section. Returns [] on anything but a clean 200."""
    key = key or api_key()
    if not key:
        return []
    _pace()
    try:
        r = httpx.get(f"{BASE}/{section}.json", params={"api-key": key},
                      timeout=20)
    except Exception:
        return []
    if r.status_code == 429:
        # Back off for a long time. The daily budget is the scarce resource and
        # a banned key is not recoverable by waiting.
        with _lock:
            _cooldown_until[0] = time.time() + 3600
        raise NYTRateLimited("NYT API returned 429")
    if r.status_code != 200:
        return []
    try:
        return r.json().get("results") or []
    except json.JSONDecodeError:
        return []


# NYT writes names "Last, First M Suffix" and decorates entities with
# parentheticals and corporate suffixes: "Kennedy, Robert F Jr",
# "Hughes, Chris (1983- )", "Washington (DC)", "Nature (Journal)", "Google Inc".
# Without normalisation those never match what we extract, and a recall metric
# built on them measures punctuation rather than extraction - which is exactly
# what made the first entity candidate look like a null.
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "jr.", "sr."}
_CORP_TAIL = re.compile(
    r"\s+(inc|inc\.|corp|corp\.|co|co\.|llc|ltd|plc|labs|lp|nv|sa|ag|gmbh)$",
    re.I)


def normalize_facet(name):
    """Strip NYT's decorations so a comparison is about the name itself."""
    n = (name or "").strip()
    # Both closed "(DC)" and NYT's unclosed "(1983- " form. The unclosed one is
    # what produced entities like "Josh (1979- Turek" and
    # "Mohamed bin Zayed al- (1961- Nahyan" in the live entity table.
    n = re.sub(r"\s*\([^)]*\)", " ", n)
    n = re.sub(r"\s*\([^)]*$", " ", n)
    n = _CORP_TAIL.sub("", n)
    return " ".join(n.split())


def _person(name):
    """NYT writes people as "Merz, Friedrich". Our entities are "Friedrich Merz"."""
    name = normalize_facet(name)
    if "," not in name:
        return name
    last, _, first = name.partition(",")
    first, last = first.strip(), last.strip()
    if not first:
        return last
    parts = [p for p in first.split() if p]
    # A generational suffix belongs to the surname, not the forename:
    # "Kennedy, Robert F Jr" is Robert Kennedy Jr, not "Robert F Jr Kennedy".
    suffix = ""
    if parts and parts[-1].lower().strip(".") in {s.strip(".") for s in _SUFFIXES}:
        suffix = parts.pop()
    # Drop a middle initial - we never extract one.
    if len(parts) > 1 and len(parts[-1].rstrip(".")) == 1:
        parts = parts[:-1]
    out = f"{' '.join(parts)} {last}".strip()
    return f"{out} {suffix}".strip() if suffix else out


def entities_for(result):
    """Named entities from one Top Stories result.

    per/org/geo only. `des_facet` is deliberately EXCLUDED: it carries subject
    labels like "Politics and Government", "International Relations" and
    "Artificial Intelligence", which are exactly the bare subject words the
    entity blocklist exists to keep out - 15% of stories already carry one and
    counting them let two unrelated stories look like the same thread.
    """
    out = []
    for name in (result.get("per_facet") or []):
        out.append(_person(name))
    for key in ("org_facet", "geo_facet"):
        for name in (result.get(key) or []):
            n = normalize_facet(name)
            if n:
                out.append(n)
    seen, uniq = set(), []
    for e in out:
        k = e.lower()
        if e and k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq


def collect(sections=SECTIONS, key=None):
    """{url: [entities]} for the current NYT front pages.

    Stops cleanly at the first 429 and returns what it already has, so a
    rate limit degrades this to a partial enrichment rather than an error.
    """
    key = key or api_key()
    if not key:
        return {}
    by_url = {}
    calls = 0
    for section in sections:
        if calls >= MAX_CALLS_PER_PASS:
            break
        try:
            results = fetch_section(section, key=key)
        except NYTRateLimited:
            break
        calls += 1
        for r in results:
            url = (r.get("url") or "").strip()
            if not url:
                continue
            ents = entities_for(r)
            if ents:
                by_url.setdefault(url, ents)
    return by_url
