import json
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, quote_plus
from models.db import (get_session, Source, Story, StoryStatus, TopicWeight,
                       UserStoryScore, User, Episode, compress_text)
from sources.rss import fetch_rss
from sources.hackernews import fetch_hackernews
from sources.web_scrape import fetch_web_scrape
from pipeline import progress as prog
from pipeline.progress import log


def _resolve_user_location(user_id, prefer_home=False):
    """Look up a user's location and resolve it to city/state via geocoding.

    prefer_home=True uses home_location (for local news), otherwise uses
    current location (for weather).
    """
    session = get_session()
    try:
        user = session.query(User).get(user_id)
        if not user:
            return None
        if prefer_home:
            location_str = user.home_location or user.location
        else:
            location_str = user.location or user.home_location
        if not location_str:
            return None
    finally:
        session.close()

    from sources.weather import _geocode
    geo = _geocode(location_str)
    if not geo:
        return None
    return {"city": geo["name"], "state": geo.get("admin1", "")}


def _build_google_news_local_url(city, state):
    """Build a Google News RSS URL for local news based on city/state.

    Uses the GEO section, not a keyword search. A search for a small town
    returns almost nothing recent and Google backfills with archives: on
    2026-09-08 `"<town>" news` came back with 100 entries whose MEDIAN age
    was 15,319 hours - about 1.7 years - so every one failed the 72h window and
    local_news had shipped nothing for ten consecutive runs. The alert said
    "returned 0 items", which read as a broken feed; the feed was fine and the
    query was wrong.

    The geo section resolves the place and serves the surrounding area, which
    is what a listener means by local: `geo/<town>` returns 70 entries, all
    within 72h, covering the surrounding towns. It takes no query
    terms, so the obituary exclusion moves downstream to
    `_is_obituary_or_notice`, which already handles it.
    """
    if not city:
        return ("https://news.google.com/rss/search?q=local+news"
                "&hl=en-US&gl=US&ceid=US:en")
    place = f"{city}, {state}" if state else city
    return (f"https://news.google.com/rss/headlines/section/geo/{quote(place)}"
            "?hl=en-US&gl=US&ceid=US:en")


def _build_google_news_local_search_url(city):
    """Keyword fallback, used only when the geo section yields nothing."""
    query = (f'"{city}" news -obituary -obituaries -"funeral home" -legacy.com'
             if city else "local news")
    return (f"https://news.google.com/rss/search?q={quote_plus(query)}"
            "&hl=en-US&gl=US&ceid=US:en")


def _record_fetch_failure(source_id, source_name, error_msg):
    session = get_session()
    try:
        source = session.query(Source).get(source_id)
        if source:
            source.consecutive_failures = (source.consecutive_failures or 0) + 1
            if source.consecutive_failures >= 3:
                from models.db import Notification
                existing = session.query(Notification).filter(
                    Notification.source_id == source_id,
                    Notification.category == "fetch_error",
                    Notification.resolved == False,
                ).first()
                if not existing:
                    detail_parts = [error_msg]
                    if source.url:
                        detail_parts.append(f"URL: {source.url}")
                    detail_parts.append(f"Type: {source.source_type}")
                    if "timeout" in error_msg.lower():
                        detail_parts.append("Suggestion: The source may be slow or down. Try Test in Sources, or disable if persistent.")
                    elif "403" in error_msg or "401" in error_msg:
                        detail_parts.append("Suggestion: Check authentication settings or the source may be blocking automated access.")
                    elif "404" in error_msg:
                        detail_parts.append("Suggestion: The feed URL may have changed. Check the source website for a new feed URL.")
                    session.add(Notification(
                        level="warning" if source.consecutive_failures < 5 else "error",
                        category="fetch_error",
                        source_id=source_id,
                        title=f"Source '{source_name}' has failed {source.consecutive_failures} consecutive fetches",
                        detail=" | ".join(detail_parts),
                    ))
            session.commit()
    finally:
        session.close()


# A feed that returns nothing for this many fetches AND this long is dead in
# practice, even though every fetch "succeeded". The fetch COUNT alone was
# calibrated at two runs a day (~5 days); the shared enrichment loop fetches
# every 30 minutes, so the same count fired after 5 hours and produced 19
# alerts overnight. The streak must now be at least 48 hours old - above a
# weekly publication's cadence, so a genuinely slow blog is not flagged.
EMPTY_YIELD_ALERT = 10
EMPTY_YIELD_MIN_AGE_H = 48


def _record_fetch_success(source_id, yielded=None, source_name=None,
                          count_empty=True, newest_entry=None):
    """Record a successful fetch, and how much it actually returned.

    Success is not the same as usefulness. A source can return HTTP 200 with
    zero items forever: no exception is raised, consecutive_failures stays 0,
    and it looks perfectly healthy while contributing nothing. Measured on
    2026-09-02, 147 of 271 enabled sources had produced no stories in two days
    and roughly two thirds of a sample returned zero items on demand - a third
    of the feed list was dead and nothing anywhere said so.
    """
    session = get_session()
    try:
        source = session.query(Source).get(source_id)
        if not source:
            return
        if source.consecutive_failures:
            source.consecutive_failures = 0
        # Only ever move this FORWARD. A 304 or a transient empty response
        # carries no date, and letting it clear the column would make an
        # abandoned feed indistinguishable from one we simply have not read yet
        # - which is the exact ambiguity the column exists to remove.
        if newest_entry is not None and (
                source.newest_entry_at is None
                or newest_entry.replace(tzinfo=None) > source.newest_entry_at):
            source.newest_entry_at = newest_entry.replace(tzinfo=None)
        if yielded is not None:
            source.last_yield = yielded
            if yielded > 0:
                was_empty = (source.consecutive_empty or 0) > 0
                source.consecutive_empty = 0
                source.empty_since = None
                # The counter was reset here and the NOTIFICATION was not, so a
                # feed that recovered left its warning open forever. r/homelab
                # sat flagged "0 items for 10 runs" while serving 25 entries.
                if was_empty:
                    try:
                        from routes.helpers import _resolve_notification
                        if _resolve_notification("source_empty", source.id):
                            log(f"[Aggregator] '{source_name or source.name}' is "
                                f"producing again; cleared its empty-feed warning")
                    except Exception:
                        pass
            elif not count_empty:
                pass          # 304, or entries present but all outside the window
            else:
                source.consecutive_empty = (source.consecutive_empty or 0) + 1
                if source.empty_since is None:
                    source.empty_since = datetime.now(timezone.utc)
                # Time-based, not count-based: the enrichment loop can reach the
                # count threshold inside a single day of a healthy-but-quiet feed.
                _es = source.empty_since
                if _es is not None and _es.tzinfo is None:
                    _es = _es.replace(tzinfo=timezone.utc)
                _age_h = ((datetime.now(timezone.utc) - _es).total_seconds() / 3600
                          if _es is not None else 0)
                if (source.consecutive_empty >= EMPTY_YIELD_ALERT
                        and _age_h >= EMPTY_YIELD_MIN_AGE_H):
                    try:
                        from routes.helpers import _create_notification
                        _create_notification(
                            "source_empty",
                            f"Source '{source_name or source.name}' has returned "
                            f"0 items for {source.consecutive_empty} fetches "
                            f"over {_age_h:.0f}h",
                            detail=("The fetch SUCCEEDS every time - this is not a "
                                    "fetch failure and will never appear as one. The "
                                    "feed is returning an empty or fully-deduplicated "
                                    "list, so the topic it feeds is quietly starving. "
                                    "Check the URL, then disable it or replace it."),
                            level="warning", source_id=source.id)
                    except Exception:
                        pass
        session.commit()
    finally:
        session.close()


def fetch_all_stories(user_id, episode_date):
    """Fetch stories from RSS sources. Stories are shared across users - only fetched once."""
    session = get_session()
    sources = session.query(Source).filter(Source.enabled == True).all()
    user_topics = {
        tw.topic: tw
        for tw in session.query(TopicWeight).filter(TopicWeight.user_id == user_id).all()
    }
    source_data = [(s.id, s.name, s.source_type, s.url, s.topic, s.config) for s in sources]
    session.close()

    active_sources = [(sid, name, stype, url, topic, cfg) for sid, name, stype, url, topic, cfg in source_data if topic in user_topics]

    # Pre-resolve user location if any google_news_local sources are active
    # Local news uses home_location (stable); weather uses current location
    user_location = None
    if any(stype == "google_news_local" for _, _, stype, _, _, _ in active_sources):
        user_location = _resolve_user_location(user_id, prefer_home=True)
        if not user_location:
            log(f"[Aggregator] No location set for user {user_id}, skipping google_news_local sources")

    total_sources = len(active_sources)
    all_new = []
    fetched_count = [0]  # mutable for closure

    def _fetch_one(source_tuple):
        sid, name, stype, url, topic, cfg = source_tuple
        # A config stored as a JSON STRING instead of a dict raised
        # "'str' object has no attribute 'items'" on every fetch, which the
        # caller counted as a source failure - nine feeds added on 2026-09-01
        # were silently dead from the moment they were created, and the only
        # symptom was a "failed 3 consecutive fetches" notification that made
        # the feeds look broken when the row was malformed.
        if isinstance(cfg, str):
            try:
                cfg = json.loads(cfg) if cfg.strip() else None
            except Exception:
                cfg = None
            if not isinstance(cfg, dict):
                cfg = None
        try:
            if stype == "rss":
                auth = {k: v for k, v in (cfg or {}).items() if k.startswith("auth_")} if cfg else None
                max_items = (cfg or {}).get("max_items", 20)
                fetch_stats = {}
                raw_stories = fetch_rss(url, max_items=max_items,
                                        auth_config=auth if auth else None,
                                        stats=fetch_stats)
            elif stype == "hackernews":
                raw_stories = fetch_hackernews()
            elif stype == "google_news_local":
                if not user_location:
                    return []
                local_url = _build_google_news_local_url(
                    user_location["city"], user_location["state"]
                )
                log(f"[Aggregator] Fetching local news for {user_location['city']}, {user_location['state']}")
                raw_stories = fetch_rss(local_url)
                if not raw_stories:
                    # The geo section can be empty for an unrecognised place.
                    # Fall back to the keyword search rather than shipping an
                    # empty local_news chapter.
                    raw_stories = fetch_rss(
                        _build_google_news_local_search_url(user_location["city"]))
            elif stype == "web_scrape":
                raw_stories = fetch_web_scrape(url, cfg)
            elif stype == "guardian":
                from sources.guardian import GuardianKeyMissing, fetch_guardian
                fetch_stats = {}
                try:
                    raw_stories = fetch_guardian(url,
                                                 max_items=(cfg or {}).get("max_items", 20),
                                                 stats=fetch_stats)
                except GuardianKeyMissing as e:
                    # No key configured is a SETUP gap, not a broken feed. Counting
                    # it as a fetch failure would trip the "3 consecutive failures"
                    # alert on every source every run and bury the one line that
                    # says what to actually do about it.
                    log(f"[Aggregator] Skipping Guardian source {name}: {e}")
                    return []
            else:
                return []
        except Exception as e:
            print(f"Error fetching {name}: {e}")
            _record_fetch_failure(sid, name, str(e))
            return []

        # A 304 means "nothing new since last time", which is a HEALTHY feed and
        # must not count towards the empty-yield alert - otherwise every stable
        # source eventually reads as starving. Same for a feed whose entries are
        # all outside the 72h window: it published, just not recently. An HTTP
        # error is a soft failure, also unknown state - a rate-limited endpoint
        # flapping between 404 and 200 is neither an empty feed nor a healthy one.
        stats = locals().get("fetch_stats") or {}
        unchanged = (bool(stats.get("not_modified")) or bool(stats.get("entries"))
                     or bool(stats.get("http_error")))
        _record_fetch_success(sid, yielded=len(raw_stories or []),
                              source_name=name,
                              count_empty=not unchanged,
                              newest_entry=stats.get("newest_entry"))
        filter_keywords = (cfg or {}).get("filter_keywords")
        # A community-vote threshold, in the SAME place and shape as
        # filter_keywords rather than as a per-fetcher special case. Any fetcher
        # that can supply an engagement count sets `raw["popularity"]`; a source
        # whose feed carries no such number leaves it None and is never filtered,
        # so this is inert everywhere it cannot be evaluated.
        #
        # DEFAULT OFF EVERYWHERE, deliberately. Measured over 60 HN top stories
        # judged at temperature 0, `hn_score` correlates with usefulness at only
        # +0.308 (comments +0.317). A `>=150` cut does lift mean quality from
        # 0.432 to 0.617, but its errors are the wrong shape for a daily brief:
        # it KEEPS "Don't let anyone take away your big box of cables" (683
        # points, judged 0.00) and "Ask HN: Can we please limit the AI news
        # flood?" (441, 0.00), while DROPPING "DeepSeek 4.1 Flash" (36 points,
        # 0.90) and "Cognition's SWE-2 achieves 92.8 on Terminal-Bench" (63,
        # 0.90). Votes accumulate with TIME, so a raw threshold systematically
        # penalises news that broke an hour ago - which is the news we most want.
        # The same run caught "DeepSeek v4.1 Flash" at 977 points and "DeepSeek
        # 4.1 Flash" at 36: one story, two submissions, and a threshold keeps the
        # arbitrary one while dedup would have merged them anyway.
        #
        # So this exists to be measured and applied per-source where it earns its
        # place, not switched on globally.
        min_popularity = (cfg or {}).get("min_popularity")
        results = []
        for raw in raw_stories:
            if filter_keywords:
                text = f"{raw['title']} {raw.get('summary', '')}".lower()
                if not any(kw.lower() in text for kw in filter_keywords):
                    continue
            if min_popularity is not None:
                pop = raw.get("popularity")
                if pop is not None and pop < min_popularity:
                    continue
            results.append((sid, topic, raw))
        return results

    from concurrent.futures import ThreadPoolExecutor, as_completed
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {executor.submit(_fetch_one, src): src for src in active_sources}
        for future in as_completed(futures):
            fetched_count[0] += 1
            src = futures[future]
            prog.update(user_id, episode_date, "fetching",
                        f"Fetching {src[1]} ({fetched_count[0]}/{total_sources})",
                        int(fetched_count[0] / max(total_sources, 1) * 100))
            try:
                all_new.extend(future.result())
            except Exception as e:
                print(f"Error fetching {src[1]}: {e}")

    batch_session = get_session()
    try:
        existing_urls = set()
        try:
            today = datetime.strptime(episode_date, "%Y-%m-%d")
            recent_dates = [(today - timedelta(days=d)).strftime("%Y-%m-%d") for d in range(7)]
        except ValueError:
            recent_dates = [episode_date]

        # Check ALL stories (not per-user) for URL dedup
        for s in batch_session.query(Story.url).filter(
            Story.episode_date.in_(recent_dates),
        ).all():
            if s[0]:
                existing_urls.add(s[0])

        # When two sources hand us the SAME url, the first one inserted wins and
        # the other copy is dropped whole - including its article text, which is
        # never merged in later. Sources fetch through a ThreadPoolExecutor, so
        # "first" was decided by thread completion order: a coin flip. Measured
        # on 20 real Guardian world stories, 2 arrived from both the RSS feed and
        # the content API, and the API copy carried 7838 chars against the feed's
        # 534. Half the time we threw the article away and then tried to re-fetch
        # a page we already had in hand.
        #
        # Sorting richest-body-first makes the best copy win deterministically.
        # It only reorders inserts; nothing else here depends on feed order.
        all_new.sort(key=lambda t: len(t[2].get("article_text") or ""), reverse=True)

        added = 0
        for sid, topic, raw in all_new:
            if raw["url"] in existing_urls:
                continue
            existing_urls.add(raw["url"])
            batch_session.add(Story(
                user_id=0,  # shared story (0 = not user-specific)
                source_id=sid,
                title=raw["title"],
                url=raw["url"],
                summary=raw.get("summary", ""),
                # Feed-supplied full text, stored at insert. This is strictly
                # better than an HTTP re-fetch: it is free, deterministic, and
                # cannot be blocked or paywalled - the publisher put it in the
                # feed on purpose.
                article_text=compress_text(raw.get("article_text") or "") or None,
                topic=topic,
                published_at=raw.get("published"),
                # Kept so a vote threshold can be measured against real outcomes
                # instead of set by eye. Correlation with judged usefulness was
                # only +0.308 on HN, so this is evidence to work with, not a
                # lever to pull blind.
                popularity=raw.get("popularity"),
                episode_date=episode_date,
                status=StoryStatus.PENDING,
            ))
            added += 1

        batch_session.commit()
        total = batch_session.query(Story).filter(
            Story.episode_date == episode_date,
        ).count()
    finally:
        batch_session.close()

    prog.update(user_id, episode_date, "fetch_done", f"Fetched {total} stories ({added} new)", 100)
    return [None] * total


def get_curated_stories(user_id, episode_date, exclude_story_ids=None):
    """Get stories for a user, using personalized scores from UserStoryScore if available."""
    from sqlalchemy.orm import joinedload
    session = get_session()
    try:
        # Get stories that have a personalized score for this user
        scored_query = session.query(Story).options(joinedload(Story.source)).join(
            UserStoryScore,
            (UserStoryScore.story_id == Story.id) & (UserStoryScore.user_id == user_id)
        ).filter(
            Story.episode_date == episode_date,
            Story.status.in_([StoryStatus.PENDING, StoryStatus.PROMOTED]),
        )
        scored_stories = scored_query.order_by(UserStoryScore.relevance_score.desc()).all()

        # Fall back to legacy per-story relevance_score if no UserStoryScore entries exist
        if not scored_stories:
            # Check for stories with legacy user_id scoring
            q = session.query(Story).options(joinedload(Story.source)).filter(
                Story.episode_date == episode_date,
                Story.status.in_([StoryStatus.PENDING, StoryStatus.PROMOTED]),
            )
            # Filter to stories in this user's topics
            user_topics = {tw.topic for tw in session.query(TopicWeight).filter(TopicWeight.user_id == user_id).all()}
            scored_stories = [s for s in q.order_by(Story.relevance_score.desc()).all() if s.topic in user_topics]

        if exclude_story_ids:
            scored_stories = [s for s in scored_stories if s.id not in exclude_story_ids]

        # Attach the personalized score as relevance_score for compatibility.
        # __dict__, not the ORM setter: this is an in-memory overlay (the rows
        # are expunged before return), and a plain assignment marks the session
        # dirty - every query below then autoflushes an UPDATE nobody commits,
        # churning write-lock acquisitions for nothing.
        score_map = {}
        for uss in session.query(UserStoryScore).filter(
            UserStoryScore.user_id == user_id,
            UserStoryScore.story_id.in_([s.id for s in scored_stories])
        ).all():
            score_map[uss.story_id] = uss.relevance_score

        for s in scored_stories:
            if s.id in score_map:
                s.__dict__["relevance_score"] = score_map[s.id]

        promoted = [s for s in scored_stories if s.status == StoryStatus.PROMOTED]
        pending = [s for s in scored_stories if s.status == StoryStatus.PENDING]
        result = promoted + pending

        base = datetime.strptime(episode_date, "%Y-%m-%d")
        used_ids = set(s.id for s in result)
        if exclude_story_ids:
            used_ids.update(exclude_story_ids)

        user_topics = {tw.topic for tw in session.query(TopicWeight).filter(
            TopicWeight.user_id == user_id, TopicWeight.weight > 0).all()}

        # Anything this user has already heard, across every recent episode,
        # is off the table for both the carryover below and the thin-day
        # backfill further down.
        HEARD_DAYS = 6
        heard_dates = [(base - timedelta(days=d)).strftime("%Y-%m-%d")
                       for d in range(HEARD_DAYS)]
        already_heard = set()
        for ep in session.query(Episode).filter(
                Episode.date.in_(heard_dates),
                Episode.user_id == user_id).all():
            ep_sids = ep.used_story_ids
            if isinstance(ep_sids, str):
                import json as _json_bf
                try:
                    ep_sids = _json_bf.loads(ep_sids)
                except Exception:
                    ep_sids = []
            if ep_sids:
                already_heard.update(ep_sids)

        # Feed listens count too: a story actually played in the continuous
        # feed must not come back in tonight's episode. used_story_ids covers
        # "delivered in an episode"; StoryEvent covers "actually heard".
        try:
            from pipeline.feed import heard_story_ids
            already_heard |= heard_story_ids(session, user_id, days=HEARD_DAYS)
        except Exception:
            pass

        from sqlalchemy import func as _func
        score_expr = _func.coalesce(UserStoryScore.relevance_score,
                                    Story.llm_score)

        # Always-on carryover: unheard, high-scoring stories from the last
        # couple of days compete with today's pool on relevance. They used to
        # resurface only when the day was thin (< MIN_STORIES), so a strong
        # story unheard yesterday starved on every full day - a 0.94-scored
        # report sat pending through 2026-09-24 while 255 lesser candidates
        # were curated ahead of it. Staleness is for the freshness stage to
        # judge; episode_date is not the arbiter.
        #
        # Scored-for-user is preferred, but a story in a subscribed topic with
        # no UserStoryScore row (fetched before the subscription existed, or
        # missed by a scoring pass) is still eligible on its universal
        # llm_score - the inner join here previously made such stories
        # unreachable forever.
        #
        # A prior exclusion only suppresses carryover when the verdict is
        # durable (freshness, dedup, entity-net, junk). 'budget' means "ran out
        # of room" and 'llm_relevance' is a stochastic single-pass call - both
        # earn another look.
        CARRYOVER_DAYS = 2
        CARRYOVER_MIN_SCORE = 0.6
        CARRYOVER_CAP = 100
        CARRYOVER_OK_REASONS = {None, "budget", "llm_relevance"}
        try:
            co_dates = [(base - timedelta(days=d)).strftime("%Y-%m-%d")
                        for d in range(1, CARRYOVER_DAYS + 1)]
            cand = session.query(Story).options(joinedload(Story.source)).outerjoin(
                UserStoryScore,
                (UserStoryScore.story_id == Story.id) & (UserStoryScore.user_id == user_id)
            ).filter(
                Story.episode_date.in_(co_dates),
                Story.topic.in_(user_topics),
                Story.status.in_([StoryStatus.PENDING, StoryStatus.PROMOTED]),
                Story.duplicate_of.is_(None),
                Story.id.notin_(used_ids | already_heard),
                score_expr >= CARRYOVER_MIN_SCORE,
            ).order_by(score_expr.desc()).limit(CARRYOVER_CAP * 2).all()

            uss_map = {u.story_id: u for u in session.query(UserStoryScore).filter(
                UserStoryScore.user_id == user_id,
                UserStoryScore.story_id.in_([s.id for s in cand]))} if cand else {}

            picked = []
            for st in cand:
                if len(picked) >= CARRYOVER_CAP:
                    break
                u = uss_map.get(st.id)
                hist = (u.exclusion_history if u else None) or {}
                latest = hist[max(hist)] if hist else None
                if latest not in CARRYOVER_OK_REASONS:
                    continue
                st.__dict__["relevance_score"] = (
                    u.relevance_score
                    if u and u.relevance_score is not None
                    else (st.llm_score if st.llm_score is not None else 0.3))
                picked.append(st)
                used_ids.add(st.id)
            if picked:
                result.extend(picked)
                log(f"[Carryover] {len(picked)} unheard scored stories from "
                    f"the last {CARRYOVER_DAYS} days join today's pool")
        except Exception as e:
            log(f"[Carryover] skipped: {e}")

        # Backfill from RECENT DAYS when today is thin.
        #
        # Feed yield is not constant: URL dedup runs over a 7-day window, so as
        # the corpus fills, feeds return progressively fewer genuinely new items.
        # Observed daily totals fell 1314 -> 978 -> 532 -> 190 across four days,
        # and the 190-story day produced a 13.8-minute episode instead of ~25.
        #
        # A one-day lookback was not enough on that day, so widen it. A scored,
        # unused story from three days ago is still worth hearing; it is only
        # excluded if the listener has actually been served it.
        MIN_STORIES = 200
        BACKFILL_DAYS = 5
        if len(result) < MIN_STORIES:
            try:
                today_count = len(result)
                back_dates = [(base - timedelta(days=d)).strftime("%Y-%m-%d")
                              for d in range(1, BACKFILL_DAYS + 1)]

                # Newest first, then by score, so a thin day reaches back only as
                # far as it needs to. Outerjoin + subscribed-topic filter: a
                # story in one of this listener's topics is eligible even with
                # no per-user score row (fetched before the subscription
                # existed), falling back to the universal llm_score.
                added_total = []
                for d in back_dates:
                    need = MIN_STORIES - len(result)
                    if need <= 0:
                        break
                    day_rows = session.query(Story).options(joinedload(Story.source)).outerjoin(
                        UserStoryScore,
                        (UserStoryScore.story_id == Story.id) & (UserStoryScore.user_id == user_id)
                    ).filter(
                        Story.episode_date == d,
                        Story.topic.in_(user_topics),
                        Story.status.in_([StoryStatus.PENDING, StoryStatus.PROMOTED]),
                        Story.id.notin_(used_ids | already_heard),
                    ).order_by(score_expr.desc()).limit(need).all()
                    if not day_rows:
                        continue
                    for s in day_rows:
                        uss = session.query(UserStoryScore).filter(
                            UserStoryScore.user_id == user_id,
                            UserStoryScore.story_id == s.id,
                        ).first()
                        if uss and uss.relevance_score is not None:
                            s.__dict__["relevance_score"] = uss.relevance_score
                        elif s.llm_score is not None:
                            s.__dict__["relevance_score"] = s.llm_score
                        used_ids.add(s.id)
                    result.extend(day_rows)
                    added_total.append((d, len(day_rows)))

                # --- per-topic top-up -------------------------------------
                # The count-based backfill above fills to a GLOBAL 200, which
                # world_news and us_news dominate because they have the most
                # stories. Sparse topics stay sparse even when plenty of unheard
                # material exists for them: on 2026-08-30 the afternoon episode
                # ran ai_technology with 3 stories (89 words) while 88 unheard
                # ai_technology stories scoring >=0.4 sat in the window, and
                # dropped travel_points entirely with 42 available.
                #
                # So top up each thin topic individually.
                MIN_PER_TOPIC = 6
                from collections import Counter as _Counter
                have_by_topic = _Counter(x.topic for x in result)
                topped = []
                for topic in sorted(user_topics):
                    need = MIN_PER_TOPIC - have_by_topic.get(topic, 0)
                    if need <= 0:
                        continue
                    extra = session.query(Story).options(joinedload(Story.source)).outerjoin(
                        UserStoryScore,
                        (UserStoryScore.story_id == Story.id) & (UserStoryScore.user_id == user_id)
                    ).filter(
                        Story.episode_date.in_(back_dates),
                        Story.topic == topic,
                        Story.status.in_([StoryStatus.PENDING, StoryStatus.PROMOTED]),
                        Story.id.notin_(used_ids | already_heard),
                    ).order_by(score_expr.desc()).limit(need).all()
                    if not extra:
                        continue
                    for st in extra:
                        uss = session.query(UserStoryScore).filter(
                            UserStoryScore.user_id == user_id,
                            UserStoryScore.story_id == st.id,
                        ).first()
                        if uss and uss.relevance_score is not None:
                            st.__dict__["relevance_score"] = uss.relevance_score
                        elif st.llm_score is not None:
                            st.__dict__["relevance_score"] = st.llm_score
                        used_ids.add(st.id)
                    result.extend(extra)
                    topped.append(f"{topic}+{len(extra)}")
                if topped:
                    log(f"[Backfill] Topic top-up: {', '.join(topped)}")

                if added_total:
                    detail = ", ".join(f"{n} from {d}" for d, n in added_total)
                    log(f"[Backfill] today had {today_count}; added {detail}")
            except Exception as e:
                log(f"[Backfill] Failed: {e}")

        session.expunge_all()
        return result
    finally:
        session.close()
