"""Alert when a source stops yielding narratable text.

A feed can be perfectly healthy - returning items every run, so
`consecutive_empty` never fires - while every one of those items is a headline
and a one-line summary. The listener hears the difference immediately: a
thirty-word segment that restates the title. The listener flagged three of them in a
single episode ("Too short, what effects?", "Too short, what's the title mention
of Haitians about, story doesn't mention").

Sources fall into three classes, and the class is measurable:

  feed-complete   the body arrives in content:encoded, no fetch needed
                  (Ars Technica 98%, Hugging Face 100%)
  fetch-ok        no feed body, but the article fetches
                  (ScienceDaily 86% body from 0% feed)
  fetch-blocked   neither
                  (the nine NYT feeds: 364 stories, 0% body, ~100% thin summary)

Only the third class needs an alert, and it is invisible from feed yield alone.
"""
from pipeline.progress import log

# A source needs at least this many recent stories before its yield means
# anything; below it, one blocked article looks like a dead publisher.
MIN_STORIES = 8

# Share of recent stories that must carry a usable body.
BODY_YIELD_FLOOR = 0.15

# Days of history the check considers.
WINDOW_DAYS = 3

# A body shorter than this is a stub, not an article - the same floor
# article_cache uses before it will store one.
MIN_BODY_CHARS = 400


def check_body_yield(notify=True):
    """Report sources whose recent stories carry no narratable text.

    Returns a list of (source_name, with_body, total). Never raises: a health
    check must not be able to fail a pipeline run.
    """
    from datetime import datetime, timedelta, timezone

    from models.db import Story, decompress_text, get_session

    findings = []
    session = get_session()
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
        rows = session.query(Story).filter(Story.episode_date >= cutoff).all()
        by_source = {}
        for r in rows:
            name = r.source.name if r.source else None
            if not name:
                continue
            body = decompress_text(r.article_text) or (r.content or "")
            got, tot = by_source.get(name, (0, 0))
            by_source[name] = (got + (1 if len(body) >= MIN_BODY_CHARS else 0), tot + 1)

        for name, (got, tot) in sorted(by_source.items()):
            if tot < MIN_STORIES:
                continue
            if got / tot >= BODY_YIELD_FLOOR:
                continue
            findings.append((name, got, tot))

        if findings:
            log(f"[SourceHealth] {len(findings)} source(s) yielding almost no "
                f"article text over the last {WINDOW_DAYS} days")
            for name, got, tot in findings:
                log(f"[SourceHealth]   {name}: {got}/{tot} stories with a usable body")
        if notify and findings:
            _notify(findings)
    except Exception as e:
        log(f"[SourceHealth] check failed: {e}")
    finally:
        session.close()
    return findings


def _notify(findings):
    """One notification for the whole sweep, not one per source."""
    try:
        from routes.helpers import _create_notification
    except Exception:
        return
    worst = sorted(findings, key=lambda f: (f[1] / max(f[2], 1)))[:6]
    detail = "\n".join(f"{n}: {g}/{t} stories had article text" for n, g, t in worst)
    if len(findings) > len(worst):
        detail += f"\n...and {len(findings) - len(worst)} more"
    detail += (
        "\n\nThese produce headline-only segments. Either the publisher blocks "
        "us (nytimes.com is the only confirmed hard block) or the extractor is "
        "failing on their markup. Check one URL by hand before disabling a feed."
    )
    try:
        _create_notification(
            "source_health",
            f"{len(findings)} source(s) yielding no article text",
            detail=detail,
            level="warning",
        )
    except Exception as e:
        log(f"[SourceHealth] could not create notification: {e}")


# An enabled source producing NOTHING is invisible: `consecutive_empty` counts
# feeds that return no ITEMS, and every case found on 2026-09-11 returned plenty.
# Three distinct causes, none of which raises anything:
#
#   Docker Blog     1 story ever. `filter_keywords` written when the blog was
#                   about containers and compose; Docker now publishes about
#                   agents, sandboxes and hardened images, so 9 of 10 posts were
#                   dropped by a filter that looked healthy.
#   OpenAI News     0 stories. A duplicate of OpenAI Blog, which wins the URL
#                   dedup race and carries 111. No content was lost - but the
#                   fetch ran every time for nothing.
#   Electrek (EV)   0 stories. Its topic is not subscribed by ANY user, so
#                   `active_sources` never selects it.
#
# A low keyword pass rate on its own is NOT a fault and must not be reported as
# one: STAT News (GLP-1) passes 0 of 20 entries today and has 73 stories,
# because the filter exists to take GLP-1 items out of a general health feed.
# The signal is a low pass rate AND no recent production.
ZERO_YIELD_DAYS = 14
# A newly added source has not necessarily had a run yet.
NEW_SOURCE_GRACE_DAYS = 2


def check_zero_yield(notify=True):
    """Enabled sources producing nothing, split by whether a human can act.

    The first run of this found 87, which is not a report anyone acts on. Most
    were benign and the classes are genuinely different:

      42  their topic is subscribed by NO user, so `active_sources` never selects
          them. Inert, costs nothing, not worth a line.
      30  produced before and nothing lately - almost all low-frequency blogs
          whose entries are simply older than the 72h window. Stronger By
          Science has 244 stories and last posted six weeks ago; that is the
          blog being quiet, not a fault.
      15  never produced ANYTHING. This is where the real faults are.

    Only the actionable classes are notified. A SETUP GAP is called out by name
    because it is invisible by design: a Guardian source with no
    GUARDIAN_API_KEY is deliberately NOT counted as a fetch failure (that would
    trip the 3-failure alert on every source every run), so five full-text
    Guardian feeds sat enabled and dark since creation behind a single log line.
    """
    import os
    from datetime import datetime, timedelta

    from models.db import Source, Story, TopicWeight, get_session
    session = get_session()
    actionable, quiet = [], []
    try:
        cutoff = (datetime.utcnow() - timedelta(days=ZERO_YIELD_DAYS)).strftime("%Y-%m-%d")
        subscribed = {t.topic for t in session.query(TopicWeight).all()}
        for src in session.query(Source).filter(Source.enabled == True).all():  # noqa: E712
            recent = session.query(Story).filter(
                Story.source_id == src.id,
                Story.episode_date >= cutoff).count()
            if recent:
                continue
            # Never fetched at all - no fault, and reporting it is noise.
            if src.topic not in subscribed:
                continue
            # A source added in the last couple of days has not necessarily had
            # a run yet - Liliputing was flagged within hours of being added.
            # Alerting on that trains people to ignore the alert.
            created = getattr(src, "created_at", None)
            if created and (datetime.utcnow() - created).days < NEW_SOURCE_GRACE_DAYS:
                continue
            ever = session.query(Story).filter(Story.source_id == src.id).count()
            if (src.source_type or "") == "guardian" and not os.getenv(
                    "GUARDIAN_API_KEY", "").strip():
                actionable.append((src.name, "SETUP: GUARDIAN_API_KEY is not set, so "
                                   "this source is skipped on every run. A free "
                                   "non-commercial key at "
                                   "open-platform.theguardian.com enables it."))
            elif ever == 0:
                cause = "has never produced a story - check the URL and type by hand"
                if isinstance(src.config, dict) and src.config.get("filter_keywords"):
                    cause = ("has never produced a story and has filter_keywords - "
                             "check the list still matches what the publisher writes")
                actionable.append((src.name, cause))
            else:
                # Produced before. Usually just a quiet publisher; recorded but
                # not alerted on, because 30 low-frequency blogs is not a report.
                quiet.append((src.name, ever))
    finally:
        session.close()

    if quiet:
        log(f"[SourceHealth] {len(quiet)} source(s) produced before but nothing in "
            f"{ZERO_YIELD_DAYS} days (usually a quiet publisher, not a fault)")
    if actionable:
        log(f"[SourceHealth] {len(actionable)} enabled source(s) have produced "
            f"NOTHING and need a human")
        if notify:
            _notify_zero_yield(actionable)
    return actionable


def _notify_zero_yield(findings):
    try:
        from routes.helpers import _create_notification
    except Exception:
        return
    detail = "\n".join(f"{n}: {c}" for n, c in findings[:12])
    if len(findings) > 12:
        detail += f"\n...and {len(findings) - 12} more"
    detail += ("\n\nThese have produced NOTHING and raise no error today. Sources "
               "that merely went quiet are excluded - this list is meant to be "
               "short enough to act on.")
    try:
        _create_notification(
            "source_health",
            f"{len(findings)} enabled source(s) have never produced a story",
            detail=detail, level="warning")
    except Exception as e:
        log(f"[SourceHealth] could not create notification: {e}")


# A publisher that has not posted in this long cannot contribute to an episode
# under any circumstance - the ingestion window is 72 hours - but it may still
# come back, so this tier only reports.
STALE_PUBLISHER_DAYS = 90

# At this age, coming back is no longer the way to bet, and the source is
# occupying a slot while implying coverage that does not exist.
ABANDONED_PUBLISHER_DAYS = 180


def check_stale_publishers(notify=True):
    """Report enabled sources whose PUBLISHER has stopped, not whose fetch broke.

    `check_zero_yield` deliberately drops "produced before, nothing lately" into
    a quiet bucket on the grounds that a slow blog is not a fault. That is right
    as far as it goes, and it cannot go further, because a story count is the
    same zero either way. The distinguishing evidence is in the FEED: how old is
    the newest entry it offers.

    Measured on 2026-09-14 over the 31 zero-yield sources in subscribed topics.
    Every one returned HTTP 200 with a well-formed feed - the fetcher was never
    at fault in a single case - and the ages separate cleanly:

        quiet, still publishing    Precision Nutrition 17d, Adventure Journal 19d,
                                   WunderTech 30d, Wirecutter Camping 35d,
                                   Barbell Medicine 36d, Mad Fientist 40d,
                                   ScienceDaily Fertility 41d
        gone                       Stronger By Science 95d, Electrek Solar 114d,
                                   Mr. Money Mustache 151d, InsideTracker 168d,
                                   Parenting Science 171d, Andrej Karpathy 214d,
                                   Mark Manson 262d, Sleep Foundation 293d,
                                   Breaking Muscle 559d, Chip Huyen 607d

    The cost is not the wasted fetch, which is trivial. It is that a topic's
    source count overstates its coverage: `parenting_family` lists seven sources
    and reads as served, while one has been dead since March and two more yield
    nothing, leaving 18 stories a week against user 2's 1.5 weight. Source count
    is not supply, the same way volume is not supply.

    Costs no requests. `newest_entry_at` is recorded by the aggregator from the
    feed it already fetched.
    """
    from datetime import datetime

    from models.db import Source, TopicWeight, get_session
    session = get_session()
    stale, abandoned = [], []
    try:
        subscribed = {t.topic for t in session.query(TopicWeight).filter(
            TopicWeight.weight > 0).all()}
        now = datetime.utcnow()
        for src in session.query(Source).filter(Source.enabled == True).all():  # noqa: E712
            # A topic nobody subscribes to is never fetched, so its date is
            # meaningless rather than old. Same exclusion check_zero_yield makes.
            if src.topic not in subscribed:
                continue
            if not src.newest_entry_at:
                continue
            days = (now - src.newest_entry_at).days
            if days >= ABANDONED_PUBLISHER_DAYS:
                abandoned.append((src.name, src.topic, days))
            elif days >= STALE_PUBLISHER_DAYS:
                stale.append((src.name, src.topic, days))
    finally:
        session.close()

    if stale:
        log(f"[SourceHealth] {len(stale)} source(s) have not published in "
            f"{STALE_PUBLISHER_DAYS}+ days")
    if abandoned:
        log(f"[SourceHealth] {len(abandoned)} source(s) look ABANDONED "
            f"({ABANDONED_PUBLISHER_DAYS}+ days)")

    # A resolved alert for the same source means a human already judged it and
    # chose to keep the feed: resolving clears the row but the condition still
    # holds, so the check re-fired the identical warning every morning -
    # "Stronger By Science" was resolved-and-kept and re-alerted daily.
    # A resolved verdict is respected for 14 days, then the question is worth
    # asking again.
    judged = set()
    try:
        from datetime import timedelta
        from models.db import Notification
        session2 = get_session()
        try:
            cutoff = datetime.utcnow() - timedelta(days=14)
            for n in session2.query(Notification).filter(
                    Notification.category == "source_health",
                    Notification.resolved == True,  # noqa: E712
                    Notification.created_at > cutoff).all():
                for line in (n.detail or "").splitlines():
                    line = line.strip()
                    if " (" in line and "last post" in line:
                        judged.add(line.split(" (", 1)[0].strip().lower())
        finally:
            session2.close()
    except Exception as e:
        log(f"[SourceHealth] resolved-verdict lookup skipped: {e}")
    if judged:
        stale = [s for s in stale if s[0].lower() not in judged]
        abandoned = [a for a in abandoned if a[0].lower() not in judged]

    if notify and (stale or abandoned):
        _notify_stale(stale, abandoned)
    return stale, abandoned


def _notify_stale(stale, abandoned):
    try:
        from routes.helpers import _create_notification
    except Exception:
        return
    lines = []
    if abandoned:
        lines.append("ABANDONED - recommend disabling:")
        lines += [f"  {n} ({t}) - last post {d} days ago"
                  for n, t, d in sorted(abandoned, key=lambda x: -x[2])]
    if stale:
        if lines:
            lines.append("")
        lines.append(f"Quiet for {STALE_PUBLISHER_DAYS}+ days - judge by hand:")
        lines += [f"  {n} ({t}) - last post {d} days ago"
                  for n, t, d in sorted(stale, key=lambda x: -x[2])]
    lines.append("")
    lines.append("These fetch fine and raise no error. The feed returns HTTP 200 "
                 "and parses; the publisher simply stopped. They cost nothing to "
                 "run, but they inflate a topic's source count and make a starved "
                 "topic look served.")
    total = len(stale) + len(abandoned)
    try:
        _create_notification(
            "source_health",
            f"{total} enabled source(s) have stopped publishing",
            detail="\n".join(lines), level="warning")
    except Exception as e:
        log(f"[SourceHealth] could not create notification: {e}")
