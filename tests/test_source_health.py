

def test_zero_yield_reports_a_cause_not_just_a_count():
    """Three different faults produce the same symptom - an enabled source with
    no stories - and none of them raises anything today. The cause is the whole
    value of the check: a stale filter_keywords list looks healthy."""
    from pipeline import source_health
    assert hasattr(source_health, "check_zero_yield")
    assert source_health.ZERO_YIELD_DAYS >= 7


def test_zero_yield_reports_only_the_actionable_classes():
    """The first run produced 87 findings, which nobody acts on. 42 had an
    unsubscribed topic (never fetched), and 30 were low-frequency blogs that had
    simply gone quiet - Stronger By Science has 244 stories and last posted six
    weeks ago. Only sources that have produced NOTHING are returned."""
    import inspect

    from pipeline import source_health
    src = inspect.getsource(source_health.check_zero_yield)
    assert "if src.topic not in subscribed:" in src and "continue" in src
    assert "quiet.append" in src, "quiet publishers must not be alerted on"


def test_a_missing_api_key_is_named_as_a_setup_gap():
    """A Guardian source with no key is deliberately NOT counted as a fetch
    failure, so five full-text feeds sat enabled and dark since creation behind
    one log line. The check has to say so."""
    import inspect

    from pipeline import source_health
    src = inspect.getsource(source_health.check_zero_yield)
    assert "GUARDIAN_API_KEY" in src and "SETUP" in src


def test_a_low_keyword_pass_rate_alone_is_not_a_fault():
    """STAT News (GLP-1) passes 0 of 20 entries on a normal day and has 73
    stories, because the filter exists to take GLP-1 items out of a general
    health feed. Only a low pass rate AND no production is a finding."""
    import inspect

    from pipeline import source_health
    src = inspect.getsource(source_health.check_zero_yield)
    # the function must gate on recent production before looking at anything else
    assert "if recent:" in src and "continue" in src


def test_popularity_filter_is_generic_and_inert_without_a_number():
    """The engagement threshold lives beside filter_keywords in the aggregator,
    on a `popularity` field any fetcher can set - not as a Hacker News special
    case. A source whose feed carries no such number must never be filtered."""
    import inspect

    from pipeline import aggregator
    src = inspect.getsource(aggregator)
    assert "min_popularity" in src
    # inert when the fetcher supplies nothing
    assert "pop is not None and pop < min_popularity" in src


def test_hackernews_emits_the_generic_field():
    import inspect

    from sources import hackernews
    src = inspect.getsource(hackernews)
    assert '"popularity"' in src


def test_a_newly_added_source_is_not_alarmed_on():
    """Liliputing was flagged within hours of being added, before any run could
    have fetched it. Alerting on that trains people to ignore the alert."""
    import inspect

    from pipeline import source_health
    assert source_health.NEW_SOURCE_GRACE_DAYS >= 1
    src = inspect.getsource(source_health.check_zero_yield)
    assert "NEW_SOURCE_GRACE_DAYS" in src


# --- stale publishers -------------------------------------------------------
#
# Measured 2026-09-14 over the 31 zero-yield sources in subscribed topics. Every
# one returned HTTP 200 with a well-formed feed, so no fetch-level signal could
# ever have found them; the only discriminating evidence was the age of the
# newest entry the feed offered.

REAL_QUIET = [          # still publishing, must NOT be flagged
    ("Precision Nutrition", 17), ("Adventure Journal", 19),
    ("WunderTech", 30), ("Wirecutter Camping", 35),
    ("Barbell Medicine", 36), ("Mad Fientist", 40),
    ("ScienceDaily Fertility", 41),
]
REAL_GONE = [           # publisher stopped, must be flagged
    ("Stronger By Science", 95), ("Electrek (Solar)", 114),
    ("Mr. Money Mustache", 151), ("InsideTracker Blog", 168),
    ("Parenting Science", 171), ("Andrej Karpathy", 214),
    ("Mark Manson", 262), ("Sleep Foundation", 293),
    ("Breaking Muscle", 559), ("Chip Huyen", 607),
]


def test_the_stale_threshold_separates_the_real_populations():
    """A negative control on the threshold itself. The point of 90 days is that
    it puts every measured quiet publisher on one side and every measured dead
    one on the other; a threshold that flags Mad Fientist (40d, still posting)
    would train everyone to ignore the alert."""
    from pipeline.source_health import STALE_PUBLISHER_DAYS
    for name, days in REAL_QUIET:
        assert days < STALE_PUBLISHER_DAYS, f"{name} at {days}d would be flagged"
    for name, days in REAL_GONE:
        assert days >= STALE_PUBLISHER_DAYS, f"{name} at {days}d would be missed"


def test_abandoned_is_a_stricter_tier_than_stale():
    """Two tiers, because 95 days and 607 days do not warrant the same advice.
    Only the second recommends disabling."""
    from pipeline.source_health import (ABANDONED_PUBLISHER_DAYS,
                                        STALE_PUBLISHER_DAYS)
    assert ABANDONED_PUBLISHER_DAYS > STALE_PUBLISHER_DAYS
    # Stronger By Science at 95d is gone but recent enough to judge by hand.
    assert 95 < ABANDONED_PUBLISHER_DAYS
    # Mark Manson at 262d is not coming back.
    assert 262 >= ABANDONED_PUBLISHER_DAYS


def test_the_check_costs_no_requests():
    """The date comes from the feed the aggregator already fetched. Re-fetching
    every quiet source on every scoring run would be real added load on
    publishers who have done nothing wrong, and the standing constraint is not
    to get the IP blocked."""
    import ast
    import inspect

    from pipeline import source_health
    tree = ast.parse(inspect.getsource(source_health.check_stale_publishers))
    fn = tree.body[0]
    # The docstring says "costs no requests"; grading against it would be the
    # same circularity as grading a prompt against its own previous answer.
    if (isinstance(fn.body[0], ast.Expr)
            and isinstance(fn.body[0].value, ast.Constant)):
        fn.body = fn.body[1:]
    body = ast.unparse(fn)
    for forbidden in ("httpx", "fetch_rss", "requests", "urlopen"):
        assert forbidden not in body, f"check must not fetch ({forbidden})"
    assert "newest_entry_at" in body


def test_an_unsubscribed_topic_is_not_a_stale_publisher():
    """A topic nobody subscribes to is never fetched, so its date is stale by
    construction rather than by the publisher stopping. Reporting it is the same
    noise that made the first zero-yield run return 87 findings."""
    import inspect

    from pipeline import source_health
    src = inspect.getsource(source_health.check_stale_publishers)
    assert "if src.topic not in subscribed:" in src


def test_the_newest_entry_date_only_moves_forward():
    """A 304, or a transient empty response, carries no date. Letting one clear
    the column would make an abandoned feed indistinguishable from one we have
    simply not read yet - the exact ambiguity the column exists to remove."""
    import inspect

    from pipeline import aggregator
    src = inspect.getsource(aggregator._record_fetch_success)
    assert "newest_entry is not None" in src
    assert "source.newest_entry_at is None" in src
    assert ">" in src.split("newest_entry is not None")[1][:400]


def test_http_error_is_not_counted_as_empty_yield():
    """YouTube's channel endpoint flaps between 404 and 200. Every 404 used to
    accrue toward the empty-yield alert and Jeff Nippard flagged '0 items for
    76 fetches' while live. An error response is unknown state - counted
    toward neither empty nor failure, and a permanently-404 feed is still
    caught by newest_entry_at going stale."""
    import inspect

    from sources import rss
    from pipeline import aggregator
    assert '"http_error"' in inspect.getsource(rss.fetch_rss)
    src = inspect.getsource(aggregator)
    assert 'stats.get("http_error")' in src


def test_a_resolved_verdict_is_not_re_alerted_for_a_fortnight():
    """Resolving 'Stronger By Science stopped publishing' while keeping the
    feed re-fired the identical alert every morning. A resolved row is a
    verdict: respect it for 14 days, then ask again."""
    import inspect

    from pipeline import source_health
    src = inspect.getsource(source_health.check_stale_publishers)
    assert "Notification.resolved" in src
    assert "days=14" in src


def test_the_feed_date_is_captured_regardless_of_the_72h_window():
    """The whole point is to see a feed whose entries are ALL outside the
    window. Capturing the date after the `continue` would record nothing for
    exactly the sources this is for."""
    import inspect

    from sources import rss
    src = inspect.getsource(rss.fetch_rss)
    capture = src.index('stats["newest_entry"] = published')
    skip = src.index("if age_hours > 72:")
    assert capture < skip, "date must be captured BEFORE the window filter"
