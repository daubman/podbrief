from sqlalchemy import (
    create_engine, Column, Integer, String, Text, Float, Boolean, UniqueConstraint,
    DateTime, ForeignKey, JSON, Enum as SAEnum, Index,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from datetime import datetime, timezone
import enum
import os

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "podbrief.db")
# The data directory is gitignored, so a fresh clone does not have it and
# sqlite cannot create the database file inside a missing directory.
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
engine = create_engine(
    f"sqlite:///{DB_PATH}",
    echo=False,
    connect_args={"timeout": 30},
    pool_pre_ping=True,
)
Session = sessionmaker(bind=engine)

from sqlalchemy import event as sa_event

@sa_event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, connection_record):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    # NORMAL is the recommended pairing with WAL: commits sync the WAL frame
    # headers but not every page, so each writer holds the lock for less time.
    # With FULL, every commit fsyncs - on this disk that stretched single
    # commits enough that background writers (llm_examples, metrics, segment
    # cache) were timing out at the 30s busy_timeout during runs.
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


# Write-transaction watchdog. SQLite WAL serializes writers, so the RESERVED
# lock is held from a transaction's first INSERT/UPDATE/DELETE until its
# COMMIT. A write txn that stays open across slow work (LLM calls, fetches,
# renders) starves every other writer past busy_timeout - the recurring
# "database is locked" storms. We record where the first write statement of
# each transaction ran, and if the transaction is still open >10s later at
# commit/rollback time, log that opening stack: it names the holder.
_WRITE_OPEN_WARN_S = 10.0


@sa_event.listens_for(engine, "before_cursor_execute")
def _mark_write_open(conn, cursor, statement, parameters, context, executemany):
    if not statement:
        return
    if statement.lstrip()[:6].upper() in ("INSERT", "UPDATE", "DELETE"):
        if "_write_open" not in conn.info:
            import threading as _th
            import traceback as _tb
            frames = _tb.extract_stack(limit=6)[:-1]
            import os as _os
            conn.info["_write_open"] = (
                __import__("time").time(),
                "; ".join(f"{_os.path.basename(f.filename)}:{f.lineno} {f.name}"
                          for f in frames),
                _th.current_thread().name,
            )


@sa_event.listens_for(engine, "commit")
def _write_close_commit(conn):
    _report_write_open(conn, "commit")


@sa_event.listens_for(engine, "rollback")
def _write_close_rollback(conn):
    conn.info.pop("_write_open", None)


def _report_write_open(conn, how):
    opened = conn.info.pop("_write_open", None)
    if not opened:
        return
    t0, where, tname = opened
    import time as _t
    held = _t.time() - t0
    if held >= _WRITE_OPEN_WARN_S:
        try:
            from pipeline.progress import log
            log(f"[DB] write txn held {held:.0f}s before {how} "
                f"(thread {tname}, opened at {where})")
        except Exception:
            pass
Base = declarative_base()


class StoryStatus(enum.Enum):
    PENDING = "pending"
    PROMOTED = "promoted"
    DEMOTED = "demoted"
    KILLED = "killed"


class EpisodeStatus(enum.Enum):
    DRAFT = "draft"
    SCRIPT_READY = "script_ready"
    AUDIO_READY = "audio_ready"
    UPLOADED = "uploaded"
    FAILED = "failed"


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    show_name = Column(String(200), nullable=False)
    spotify_show_id = Column(String(200))
    voice = Column(String(100), default="af_heart")
    edge_voice = Column(String(100))    # edge-tts voice override (NULL = EDGE_VOICE env)
    gemini_voice = Column(String(100))  # gemini tts voice override (NULL = env)
    edge_rate = Column(String(20))      # edge-tts rate e.g. "-5%" (NULL = EDGE_RATE env)
    edge_pitch = Column(String(20))     # edge-tts pitch e.g. "+2Hz" (NULL = EDGE_PITCH env)
    schedule = Column(JSON, default=lambda: [{"hour": 6, "minute": 15, "enabled": True}])
    timezone = Column(String(50), default="America/New_York")
    location = Column(String(200))  # current location (auto-detected), used for weather
    home_location = Column(String(200))  # home location (manual), used for local news
    tier_names = Column(JSON)  # custom tier names, e.g. {"0": "Headlines", "1": "Markets"}
    story_pause_ms = Column(Integer, default=1000)  # silence between stories in ms (0-3000)
    show_gen_time = Column(Boolean, default=True)  # include "generated at X" in intro
    playback_speed = Column(Float, default=1.0)  # preferred playback speed
    color_theme = Column(String(50), default="dark-github")
    text_size = Column(String(10), default="small")  # small, medium, large
    is_admin = Column(Boolean, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    topic_weights = relationship("TopicWeight", back_populates="user", cascade="all, delete-orphan")
    stories = relationship("Story", back_populates="user", cascade="all, delete-orphan")
    episodes = relationship("Episode", back_populates="user", cascade="all, delete-orphan")


TOPIC_CATEGORIES = {
    "news": "News",
    "business": "Business & Finance",
    "tech": "Technology",
    "industry": "Industry & Media",
    "energy": "Energy & Sustainability",
    "health": "Health & Body",
    "family": "Family & Life",
    "nature": "Nature & Outdoors",
}

TOPIC_CATEGORY_DEFAULTS = {
    "world_news": "news", "us_news": "news", "local_news": "news",
    "finance": "business", "real_estate": "business", "travel_points": "business",
    "personal_finance_fire": "business",
    "technology": "tech", "ai_technology": "tech", "homelab": "tech",
    "cybersecurity": "tech", "wearables": "tech", "gaming": "tech",
    "education_edtech": "tech",
    "music_tech": "industry", "health_tech": "industry",
    "creator_economy": "industry",
    "solar_energy": "energy", "electric_vehicles": "energy",
    "climate_environment": "energy",
    "longevity_health": "health", "glp1_weight_loss": "health",
    "muscle_building": "health", "running_weightlifting": "health",
    "beauty_aesthetics": "health", "sex_sexuality": "family",
    "sports": "news", "entertainment": "news",
    "relationships": "family", "fertility": "family",
    "surrogacy": "family", "parenting_family": "family",
    "animal_nature": "nature", "outdoor_activities": "nature",
    "food_cooking": "nature", "space_astronomy": "nature",
    "science_discovery": "nature",
}

CATEGORY_ORDER = ["news", "business", "tech", "industry", "energy", "health", "family", "nature"]


class Topic(Base):
    __tablename__ = "topics"

    id = Column(Integer, primary_key=True)
    key = Column(String(100), unique=True, nullable=False)
    label = Column(String(200), nullable=False)
    category = Column(String(50))  # parent category key from TOPIC_CATEGORIES
    sort_order = Column(Integer, default=100)
    allow_reviews = Column(Boolean, default=False)  # True = product reviews/recommendations pass content filters
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

class Source(Base):
    __tablename__ = "sources"

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    source_type = Column(String(50), nullable=False)  # rss, hackernews, web_search
    url = Column(String(500))
    topic = Column(String(100), nullable=False)
    config = Column(JSON, default=dict)
    enabled = Column(Boolean, default=True)
    consecutive_failures = Column(Integer, default=0)
    # A feed can return HTTP 200 with ZERO items, or with headline-only entries,
    # forever. That raises no exception, so consecutive_failures stays 0 and the
    # source looks healthy while contributing nothing. Measured 2026-09-02:
    # 147 of 271 enabled sources produced no stories in two days, and a sample
    # showed ~2/3 of those return zero items when fetched by hand.
    consecutive_empty = Column(Integer, default=0)
    last_yield = Column(Integer)        # items returned by the most recent fetch
    # The publication date of the newest entry the feed OFFERED on the last
    # fetch, whatever the 72h ingestion window then did with it. A source that
    # produces no stories is ambiguous without this - `consecutive_empty` and
    # the zero-yield check both see the same zero whether the blog posted last
    # week or stopped in 2024. Measured across the 31 zero-yield sources in
    # subscribed topics, ALL returned HTTP 200 with a valid feed; the only thing
    # separating a quiet publisher from an abandoned one was this date.
    newest_entry_at = Column(DateTime, nullable=True)
    # When the current empty streak BEGAN. consecutive_empty counts fetches, and
    # the shared enrichment loop fetches every 30 min - "0 items for 10 runs"
    # fired after 5 hours instead of the ~5 days it was calibrated on (19 alerts
    # overnight). The alert is therefore time-based: this is the clock it reads.
    empty_since = Column(DateTime, nullable=True)
    disabled_reason = Column(Text)  # why this source was disabled (e.g. "10 consecutive timeouts")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


DEFAULT_TIERS = [
    {"id": 0, "name": "News"},
    {"id": 1, "name": "Business"},
    {"id": 2, "name": "Tech"},
    {"id": 3, "name": "Health & Wellness"},
    {"id": 4, "name": "Active & Outdoors"},
    {"id": 5, "name": "Other"},
]

TOPIC_TIER_DEFAULTS = {
    # Tier numbers match CATEGORY_ORDER indices
    "world_news": 0, "us_news": 0, "local_news": 0,
    "finance": 1, "real_estate": 1, "travel_points": 1,
    "personal_finance_fire": 1,
    "technology": 2, "ai_technology": 2, "homelab": 2,
    "cybersecurity": 2, "wearables": 2, "gaming": 2, "education_edtech": 2,
    "music_tech": 3, "health_tech": 3, "creator_economy": 3,
    "solar_energy": 4, "electric_vehicles": 4, "climate_environment": 4,
    "longevity_health": 5, "glp1_weight_loss": 5, "muscle_building": 5,
    "running_weightlifting": 5, "beauty_aesthetics": 5,
    "sex_sexuality": 6,
    "sports": 0, "entertainment": 0,
    "relationships": 6, "fertility": 6, "surrogacy": 6, "parenting_family": 6,
    "outdoor_activities": 7, "animal_nature": 7,
    "space_astronomy": 7, "food_cooking": 7,
    "science_discovery": 7,
}

TOPIC_ALLOW_REVIEWS = frozenset({
    "beauty_aesthetics", "food_cooking", "travel_points", "wearables",
    "homelab", "gaming", "outdoor_activities", "personal_finance_fire",
})


class TopicWeight(Base):
    __tablename__ = "topic_weights"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    topic = Column(String(100), nullable=False)
    weight = Column(Float, default=1.0)  # 0.0 to 2.0, 1.0 = normal
    max_deep_dive_minutes = Column(Integer, default=5)
    tier = Column(Integer, default=5)  # tier group (0=first in episode, higher=later)
    tier_position = Column(Integer, default=0)  # order within tier

    user = relationship("User", back_populates="topic_weights")


class Story(Base):
    __tablename__ = "stories"
    __table_args__ = (
        Index("ix_stories_episode_date_topic", "episode_date", "topic"),
        Index("ix_stories_episode_date_score", "episode_date", "relevance_score"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)  # legacy, being phased out
    source_id = Column(Integer, ForeignKey("sources.id"))
    title = Column(String(500), nullable=False)
    url = Column(String(500))
    summary = Column(Text)
    content = Column(Text)
    topic = Column(String(100), nullable=False)
    relevance_score = Column(Float, default=0.0)  # legacy per-user score
    entities = Column(JSON)
    clean_summary = Column(Text)
    # The article body we FETCHED, zlib+base64. Kept because a prompt's input is
    # not reproducible otherwise: re-fetching weeks later hits paywalls, edits
    # and rotation, so an A/B cannot replay what the model actually saw. This is
    # the same defect class as the freshness capture storing only the prior and
    # not the coverage block - the example must record the decision-maker's view.
    # Also avoids re-fetching the same URL on a re-run.
    article_text = Column(Text)
    article_fetched_at = Column(DateTime)
    article_attempts = Column(Integer, default=0)
    duplicate_of = Column(Integer)
    secondary_topic = Column(String(100))  # secondary topic for dual-topic stories
    related_to = Column(Integer)  # cross-day: story ID from previous episode covering same event
    # Whether `related_to` is actually the same THREAD. Measured over 179 real
    # linked pairs reweighted to the production mix, 58.8% of them are a
    # SEPARATE story that merely shares a company, a country or a subject area -
    # so the raw link cannot be trusted by anything that asks "was this already
    # covered". NULL means not yet asked. See pipeline/prior_gate.py.
    related_verified = Column(Boolean)
    # Generic community-engagement count, whatever the source calls it - Hacker
    # News points today. Stored so a threshold can be MEASURED against outcomes
    # rather than guessed: `hn_score` was collected by the fetcher since the
    # beginning and referenced nowhere, so there was no way to ask whether votes
    # predict anything. NULL means the source supplies no such number.
    popularity = Column(Integer)
    # Whether geo_filter demoted this story. The filter only subtracts from
    # relevance_score and left no trace, so its firing rate lived in container
    # logs and vanished with rotation: on 2026-09-14 the rate looked like it had
    # climbed from 13-26% to 43-48% and there was no way to reconstruct the
    # series to check. A marked story makes the rate a query.
    geo_demoted = Column(Boolean)
    blotter_demoted = Column(Boolean)
    force_separate = Column(Boolean, default=False)  # user override: don't group this story
    base_score = Column(Float, default=0.0)  # universal relevance (not personalized)
    # The raw LLM score, before the stock-pick demotion and source-consensus
    # boost. Those passes used to multiply base_score in place, so every
    # re-score compounded them; recomputing from this value is idempotent.
    # NULL for rows scored before the column existed - post-passes skip them.
    llm_score = Column(Float)
    cluster_id = Column(Integer)  # shared cluster ID from dedup (stories with same cluster_id cover same event)
    cluster_best = Column(Boolean, default=False)  # True if this is the chosen representative for its cluster
    status = Column(SAEnum(StoryStatus), default=StoryStatus.PENDING)
    fetched_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    # When the SOURCE published it, as distinct from when we fetched it. The
    # feed gave us this all along and it was thrown away, so a story surfaced by
    # the 5-day backfill was narrated as if it had happened today - listeners
    # flagged exactly that ("No date mentioned, but I think this was a week
    # ago"). NULL for feeds that publish no date.
    published_at = Column(DateTime, nullable=True)
    # Google News gives us a /rss/articles/CBMi... stub, not the publisher's
    # link. Resolving is a network round trip, so the answer is kept once a
    # listener asks for it (or the segment writer resolves it) rather than
    # resolved again on every render.
    resolved_url = Column(String(1000), nullable=True)
    episode_date = Column(String(10))

    user = relationship("User", back_populates="stories")
    source = relationship("Source")
    user_scores = relationship("UserStoryScore", back_populates="story", cascade="all, delete-orphan")


class UserStoryScore(Base):
    __tablename__ = "user_story_scores"
    __table_args__ = (
        Index("ix_user_story_scores_user_story", "user_id", "story_id"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False)
    relevance_score = Column(Float, default=0.0)  # personalized score (base * weight + prefs)
    # Why this listener did not hear this story. The only previous record of an
    # exclusion was the story's absence, which made "why is this not in my
    # episode" unanswerable - and made the reverse question, why something WAS
    # included, equally opaque.
    exclusion_reason = Column(String(40), nullable=True)
    # There are TWO runs per listener per day and this table is keyed
    # (user_id, story_id) with no episode dimension, so the afternoon run
    # overwrote the morning's verdict: on 2026-09-06, 20 of the 42 stories
    # EP378 actually narrated were stamped "excluded" by the EP380 run, and the
    # funnel view read as though half the episode had been dropped. The latest
    # reason stays in exclusion_reason (existing consumers rely on it); the
    # per-run verdict is kept here, keyed "<date>#<sequence>".
    exclusion_history = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    story = relationship("Story", back_populates="user_scores")


class Episode(Base):
    __tablename__ = "episodes"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    date = Column(String(10), nullable=False)  # YYYY-MM-DD
    sequence = Column(Integer, default=0)  # 0=first of day, 1=second, etc.
    title = Column(String(300), nullable=False)
    script = Column(Text)
    chapters = Column(JSON)  # [{title, start_time_ms, topic}]
    audio_path = Column(String(500))
    duration_seconds = Column(Integer)
    status = Column(SAEnum(EpisodeStatus), default=EpisodeStatus.DRAFT)
    spotify_episode_id = Column(String(200))
    spotify_url = Column(String(500))
    error_message = Column(Text)
    used_story_ids = Column(JSON)
    pipeline_timing = Column(JSON)  # {"started": iso, "fetch": s, "score": s, "script": s, "tts": s, "upload": s, "total": s}
    web_play_position_ms = Column(Integer, default=0)  # web player position for sync
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    user = relationship("User", back_populates="episodes")
    ratings = relationship("ChapterRating", back_populates="episode", cascade="all, delete-orphan")


class ChapterRating(Base):
    __tablename__ = "chapter_ratings"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    episode_id = Column(Integer, ForeignKey("episodes.id"), nullable=False)
    chapter_index = Column(Integer, nullable=False)
    rating = Column(Integer, nullable=False)  # -1 or +1
    topic = Column(String(100))
    source_names = Column(JSON)  # sources that contributed to this chapter
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    episode = relationship("Episode", back_populates="ratings")


class UserPreference(Base):
    __tablename__ = "user_preferences"
    __table_args__ = (
        # UNIQUE, not just an index. Several paths (ratings, _implicit_upsert,
        # the skip endpoint) each query-then-insert on this key, so two
        # overlapping sessions both saw no row and both inserted - producing
        # duplicate preference rows for the same (user, dimension, key) that
        # silently split a listener's signal in two.
        Index("ix_user_preferences_lookup", "user_id", "dimension", "key",
              unique=True),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    dimension = Column(String(50), nullable=False)  # "source", "topic", "subtopic"
    key = Column(String(200), nullable=False)
    topic = Column(String(100))  # optional: scope preference to a topic
    score = Column(Float, default=0.0)  # accumulated preference signal (net)
    count = Column(Integer, default=0)  # number of ratings contributing
    # Running sum of |delta|. Signal magnitudes differ by ~50x on purpose (an
    # explicit thumbs is 0.05, a listen 0.001), so a plain mean lets cheap
    # implicit volume dilute expensive explicit evidence: one thumbs-up plus 20
    # listens used to rank BELOW a bare thumbs-up. Carrying the mass separately
    # gives direction (score/mass, in [-1,1]) and confidence (saturating in
    # mass) as independent quantities.
    mass = Column(Float, default=0.0)
    # How many of those signals were explicit (a rating or a flag). A
    # deliberate thumbs-down should apply immediately rather than waiting for a
    # second event to clear the noise gate.
    explicit_count = Column(Integer, default=0)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


def compress_text(text):
    """zlib+base64 for storing fetched article bodies in a Text column.

    Article text is ~5KB of prose per story and compresses about 3:1. Storing it
    raw would be ~6MB/day; compressed it is ~2MB/day, which is nothing next to
    never being able to reproduce what a prompt actually saw.
    """
    import base64
    import zlib
    if not text:
        return None
    return base64.b64encode(zlib.compress(text.encode("utf-8"), 6)).decode("ascii")


def decompress_text(blob):
    import base64
    import zlib
    if not blob:
        return ""
    try:
        return zlib.decompress(base64.b64decode(blob)).decode("utf-8")
    except Exception:
        # Older rows may hold plain text; return it rather than losing it.
        return blob if isinstance(blob, str) else ""


class StoryEvent(Base):
    """An IMPLICIT interaction with one story: listened through, or skipped.

    Kept separate from StoryFeedback, which records deliberate acts (a rating,
    a flag) and is what backfill_label reads. Mixing implicit events into that
    table would quietly change what "a label" means - the exact confusion that
    made the relevance pool circular.

    Before this existed, a skip adjusted preference scores and left NO record of
    which story was skipped. The most abundant negative signal we have was
    unauditable and unlabelable: you could see that "Al Jazeera" had drifted
    negative but never which stories caused it, and none of it could become
    training data.
    """
    __tablename__ = "story_events"
    __table_args__ = (
        Index("ix_story_events_lookup", "user_id", "story_id", "kind"),
        Index("ix_story_events_date", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False)
    episode_id = Column(Integer, ForeignKey("episodes.id"))
    session_id = Column(Integer, ForeignKey("listen_sessions.id"))  # set for feed plays
    source = Column(String(20), default="episode")  # episode | feed
    kind = Column(String(20), nullable=False)      # listened | skipped
    reason = Column(String(20))                    # button | bailout | jumped
    weight = Column(Float, default=1.0)            # 0.5 for a held "jumped"
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    story = relationship("Story")


class StoryAudioFile(Base):
    """A synthesized MP3 of one story in one voice, independent of any episode.

    Episode slicing (pipeline/story_audio.py Stage 1) only covers stories that
    shipped in an episode, in that listener's voice. The continuous feed needs
    audio for unheard stories before anyone asks, so each story is synthesized
    once per voice and cached here. `prompt_version` keys the row to the
    StorySegment text that produced it: a new segment version means the cached
    audio no longer matches the text.
    """
    __tablename__ = "story_audio_files"
    __table_args__ = (
        Index("ix_story_audio_lookup", "story_id", "voice", "prompt_version"),
    )

    id = Column(Integer, primary_key=True)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False, index=True)
    voice = Column(String(100), nullable=False)
    prompt_version = Column(String(30), nullable=False)
    path = Column(String(500), nullable=False)
    duration_ms = Column(Integer)
    source = Column(String(20), default="pre_synth")  # pre_synth | on_demand | episode_slice
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    story = relationship("Story")


class ListenSession(Base):
    """One continuous-feed listening session for one user.

    A session is NOT a frozen queue: the queue is re-derived at each item
    delivery so a story that arrived a minute ago can outrank one queued an
    hour ago. The session records what was already served (never re-served in
    the same session) and what happened to it.
    """
    __tablename__ = "listen_sessions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    status = Column(String(20), default="open")  # open | closed
    queue_meta = Column(JSON)  # pool size, derivation params at open time
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    last_active_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class SessionItem(Base):
    """One story served inside a listen session.

    `served`/`in_progress`/`listened`/`skipped` are terminal-ish states; the
    interesting one is `unplayed`: the item was delivered but the session
    closed before it played, so it returns to eligibility next session. The
    state transition happens on session expiry, not eagerly - an item still
    "served" in a dead session is treated as unplayed by the queue.
    """
    __tablename__ = "session_items"
    __table_args__ = (
        Index("ix_session_items_lookup", "session_id", "story_id"),
    )

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("listen_sessions.id"), nullable=False, index=True)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False)
    state = Column(String(20), default="served")  # served | in_progress | listened | skipped
    position_ms = Column(Integer, default=0)
    skip_reason = Column(String(20))
    served_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    story = relationship("Story")


class StoryFeedback(Base):
    __tablename__ = "story_feedback"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False)
    episode_id = Column(Integer, ForeignKey("episodes.id"))
    rating = Column(Integer)  # +1 or -1 (thumbs up/down), null if only flagged
    flagged = Column(Boolean, default=False)
    # Comma-joined when a story carries several issues: "dupe,wrong_topic".
    # Readers must split on ',' - a plain ==/IN match misses multi-flags.
    flag_category = Column(String(50))  # "dupe", "not_local", "wrong_topic", ...
    flag_note = Column(Text)
    # Flags accumulate and nothing ever cleared them: 203 were open at once,
    # which buries the ones still needing a decision. Reviewing is not agreeing -
    # `reviewed_note` records what was done, including "checked, not a defect".
    reviewed = Column(Boolean, default=False)
    reviewed_note = Column(Text)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    story = relationship("Story")


class SystemMetric(Base):
    __tablename__ = "system_metrics"

    id = Column(Integer, primary_key=True)
    ts = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    cpu_percent = Column(Float)
    ram_used_gb = Column(Float)
    ram_total_gb = Column(Float)
    disk_used_gb = Column(Float)
    disk_total_gb = Column(Float)
    gpu_percent = Column(Float)
    gpu_mem_used_gb = Column(Float)
    gpu_mem_total_gb = Column(Float)
    llm_tok_per_sec = Column(Float)


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True)
    level = Column(String(20), default="warning")  # info, warning, error
    category = Column(String(50), nullable=False)  # fetch_error, auth_error, scoring_error, pipeline_error
    source_id = Column(Integer, ForeignKey("sources.id"))
    title = Column(String(300), nullable=False)
    detail = Column(Text)
    resolved = Column(Boolean, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class ScheduledRun(Base):
    __tablename__ = "scheduled_runs"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    scheduled_for = Column(String(20), nullable=False)  # "2026-07-04 05:30"
    episode_date = Column(String(10), nullable=False)
    status = Column(String(20), default="pending")  # pending, running, completed, failed, skipped
    started_at = Column(DateTime)
    finished_at = Column(DateTime)
    error_message = Column(Text)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class EntityAlias(Base):
    __tablename__ = "entity_aliases"

    id = Column(Integer, primary_key=True)
    variant = Column(String(200), nullable=False, unique=True)
    canonical = Column(String(200), nullable=False)
    source = Column(String(20), default="manual")  # static, manual, llm
    status = Column(String(20), default="active")  # active, pending (pending = needs review)
    case_sensitive = Column(Boolean, default=False)  # True = only match when input case matches variant
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class Entity(Base):
    __tablename__ = "entities"
    __table_args__ = (
        Index("ix_entities_type", "entity_type"),
        Index("ix_entities_mention_count", "mention_count"),
        Index("ix_entities_last_seen", "last_seen"),
    )

    id = Column(Integer, primary_key=True)
    canonical = Column(String(200), unique=True, nullable=False)  # lowercase resolved name
    display_name = Column(String(200), nullable=False)  # original-case display form
    entity_type = Column(String(20))  # person, organization, place, event, product, other
    description = Column(Text)  # brief description (LLM-generated or manual)
    first_seen = Column(String(10))  # episode_date when first encountered
    mention_count = Column(Integer, default=0)
    last_seen = Column(String(10))  # most recent episode_date
    parent_id = Column(Integer, ForeignKey("entities.id"), nullable=True)
    home_topic = Column(String(100), nullable=True)
    relationship_type = Column(String(20), nullable=True)  # related, subsidiary, alias, etc.
    watched = Column(Boolean, default=False)  # True = never miss news about this entity
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    parent = relationship("Entity", remote_side=[id], backref="children")


class EntityRelationship(Base):
    __tablename__ = "entity_relationships"

    id = Column(Integer, primary_key=True)
    source_entity_id = Column(Integer, ForeignKey("entities.id"), nullable=False)
    target_entity_id = Column(Integer, ForeignKey("entities.id"), nullable=False)
    relationship_type = Column(String(30), nullable=False)
    strength = Column(Float, default=1.0)
    source = Column(String(20), default="manual")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class LLMExample(Base):
    __tablename__ = "llm_examples"
    __table_args__ = (
        Index("ix_llm_examples_prompt_key", "prompt_key"),
        Index("ix_llm_examples_label", "prompt_key", "label"),
        Index("ix_llm_examples_date", "prompt_key", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    prompt_key = Column(String(50), nullable=False)
    input_text = Column(Text, nullable=False)
    input_hash = Column(String(64))
    output_text = Column(Text, nullable=False)
    system_prompt = Column(Text)
    label = Column(String(20))
    label_source = Column(String(20))
    episode_date = Column(String(10))
    story_ids = Column(JSON)
    user_id = Column(Integer)
    metadata_json = Column(JSON)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class LLMExampleSliceLabel(Base):
    """Per-story labels on a logged LLM call.

    llm_examples.label is example-level, but production calls are batched: a
    relevance call judges ~100 stories at once and returns exclude_indices
    over the whole list. A user flag on ONE story in the batch says nothing
    about the other 99, so it could never attach - story-level feedback
    stopped writing labels entirely after 2026-08-26. The slice is the
    honest unit: story_ids[j] is excluded iff j appears in the logged
    exclude_indices, so each story's verdict is independently checkable.

    `label` keeps the same convention as LLMExample.label: for binary-verdict
    prompts it means "was production's verdict for THIS story right"
    ('good' = right, 'bad' = wrong); for detector prompts it is the class.
    `label_source` uses the same names as example labels so the reviewed /
    unreviewed split (REVIEWED_CORRECTNESS_SOURCES) applies unchanged.
    """
    __tablename__ = "llm_example_slice_labels"
    __table_args__ = (
        Index("ix_slice_labels_example", "example_id"),
        Index("ix_slice_labels_story", "story_id", "prompt_key"),
        UniqueConstraint("example_id", "story_id", "prompt_key",
                         name="uq_slice_label"),
    )

    id = Column(Integer, primary_key=True)
    example_id = Column(Integer, nullable=False)
    prompt_key = Column(String(50), nullable=False)
    story_id = Column(Integer, nullable=False)
    label = Column(String(20), nullable=False)
    label_source = Column(String(40), nullable=False)
    detail = Column(String(200))
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class DomainCredential(Base):
    """A subscriber session for ONE domain, used by the shared fetch path.

    Deliberately keyed on DOMAIN, not on Source and not on User:

    - Not per Source. Twenty-odd NYT feeds all resolve to nytimes.com; a
      credential per source row would be twenty copies to rotate and revoke.
    - Not per User. Stories are shared (`user_id = 0`) and `article_cache`
      fetches each URL ONCE for everybody. A per-listener credential would
      either refetch the same article per listener or make the stored body
      depend on whose turn ran first.

    `cookies` is the raw Cookie header value. It is a bearer credential for a
    real person's paid account, so: it is sent ONLY to a host matching
    `domain`, never logged, never returned by the API (the route reports
    presence and age, not content), and the row is deleted outright on removal.

    `daily_cap` protects the ACCOUNT rather than us. A subscriber does not open
    300 articles a day, and a burst that looks like scraping is what gets a
    person's login flagged.
    """

    __tablename__ = "domain_credentials"

    id = Column(Integer, primary_key=True)
    domain = Column(String(200), unique=True, nullable=False)
    cookies = Column(Text, nullable=False)
    label = Column(String(200))
    added_by_user_id = Column(Integer)
    enabled = Column(Boolean, default=True)
    daily_cap = Column(Integer, default=120)
    used_today = Column(Integer, default=0)
    used_date = Column(String(10))
    last_ok_at = Column(DateTime)
    last_failed_at = Column(DateTime)
    consecutive_failures = Column(Integer, default=0)
    status = Column(String(30), default="untested")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class PromptConfig(Base):
    __tablename__ = "prompt_configs"

    id = Column(Integer, primary_key=True)
    prompt_key = Column(String(50), unique=True, nullable=False)
    display_name = Column(String(200), nullable=False)
    description = Column(Text)
    optimized_prompt = Column(Text)
    optimized_system = Column(Text)
    optimized_few_shots = Column(JSON)
    optimized_at = Column(DateTime)
    optimization_log = Column(JSON)
    enabled = Column(Boolean, default=False)
    ab_test_pct = Column(Integer, default=0)
    accuracy_baseline = Column(Float)
    accuracy_optimized = Column(Float)
    previous_prompt = Column(Text)
    previous_few_shots = Column(JSON)
    previous_accuracy = Column(Float)
    auto_enabled = Column(Boolean, default=False)
    auto_enabled_at = Column(DateTime)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class OptimizationRun(Base):
    __tablename__ = "optimization_runs"

    id = Column(Integer, primary_key=True)
    prompt_key = Column(String(50), nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    optimizer = Column(String(50))
    num_examples = Column(Integer)
    metric_before = Column(Float)
    metric_after = Column(Float)
    # Scores on the HELD-OUT split, which neither training nor MIPROv2's
    # candidate selection ever sees. metric_after is measured on the valset the
    # optimizer selected against, so it is optimistically biased by
    # construction; these two are the honest estimate.
    holdout_before = Column(Float)
    holdout_after = Column(Float)
    optimized_prompt = Column(Text)
    optimized_system = Column(Text)
    optimized_few_shots = Column(JSON)
    duration_seconds = Column(Integer)
    error_message = Column(Text)
    trigger_source = Column(String(50))
    auto_approved = Column(Boolean)
    gate_reason = Column(Text)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class LLMSpend(Base):
    """One row per external (paid) LLM call.

    The Anthropic Admin usage API needs an org-scoped admin key we may not have,
    and it only reports org-wide totals anyway. This ledger is the authoritative
    record of what *this app* spent, broken down by what asked for it.
    """
    __tablename__ = "llm_spend"

    id = Column(Integer, primary_key=True)
    provider = Column(String(30), nullable=False, default="anthropic")
    model = Column(String(80), nullable=False)
    source = Column(String(40), nullable=False, index=True)  # optimizer | judge | judge_spot_check
    prompt_key = Column(String(50), index=True)
    run_id = Column(Integer, index=True)
    calls = Column(Integer, default=1)
    input_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    cache_creation_tokens = Column(Integer, default=0)
    cache_read_tokens = Column(Integer, default=0)
    cached_calls = Column(Integer, default=0)  # served from DSPy local cache, cost 0
    cost_usd = Column(Float, default=0.0)
    # WHERE the call ran. This table began as an Anthropic-only ledger, so every
    # row in it was implicitly api.anthropic.com. Local inference is free but not
    # costless - it is the pipeline's critical path - and with three endpoints in
    # play (the server's llama.cpp, the M5, Anthropic) "which machine is busy,
    # doing what, and why" had no answer anywhere in the app.
    endpoint = Column(String(120))
    # Summed wall clock across `calls`, so mean latency is derivable without a
    # row per call. The pipeline makes thousands a day.
    duration_ms = Column(Integer, default=0)
    errors = Column(Integer, default=0)
    # True for rows reconstructed after the fact (see scripts/backfill_spend.py).
    # Dates and run attribution are real; dollar amounts are apportioned.
    estimated = Column(Boolean, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class StorySegment(Base):
    """One narration paragraph per story, written once and reused by every user.

    Roughly half of all stories go to both listeners, and the two renderings were
    materially identical prose - same facts, same order, differing only in
    synonyms. Writing them separately cost twice the LLM time and produced two
    chances to hallucinate; on 2026-08-29 one copy invented a biographical
    detail for a language activist by borrowing it from an unrelated story in
    the same chapter.

    Length is not targeted. It follows what the source supports, so a thin story
    yields a short segment instead of being padded to a quota. Personalisation
    happens at selection time: whether a story is included depends on the
    listener's topic interest and the chapter's remaining budget, never on how
    the story is written.
    """
    __tablename__ = "story_segments"

    id = Column(Integer, primary_key=True)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False, index=True)
    prompt_version = Column(String(20), nullable=False, index=True)
    text = Column(Text, nullable=False)
    word_count = Column(Integer, default=0)
    judge_score = Column(Integer, nullable=True)   # 1-5, set by the local judge
    judge_notes = Column(Text, nullable=True)
    reuse_count = Column(Integer, default=0)       # how many episodes used it
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (UniqueConstraint("story_id", "prompt_version", name="uq_segment_story_version"),)


class FreshnessVerdict(Base):
    """One freshness judgement on a story under a specific coverage context.

    The freshness stage is the largest cut in the funnel and runs per listener,
    but the verdict for a story only depends on the coverage items related to
    it. Two listeners who heard the same thread get the same evidence, so their
    verdicts share: key is (story_id, signature of the related coverage +
    days_covered + prior link + prompt variant). A story whose evidence changes
    - new coverage, thread aging a day - gets a different key and is rejudged.
    """
    __tablename__ = "freshness_verdicts"

    id = Column(Integer, primary_key=True)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False, index=True)
    cov_sig = Column(String(40), nullable=False)
    verdict = Column(String(10), nullable=False)  # fresh | stale
    prompt_variant = Column(String(20))
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)

    __table_args__ = (
        UniqueConstraint("story_id", "cov_sig", name="uq_freshness_story_sig"),
        Index("ix_freshness_sig", "cov_sig"),
    )


class DedupPair(Base):
    """Two stories judged to cover the same event by LLM dedup.

    Same-event is a property of the stories, not the listener - once a pair is
    judged it is true for everyone. Runs later the same day replay the stored
    components and only send undecided stories to the LLM, so the second
    listener's run doesn't re-ask the same question over a near-identical pool.
    """
    __tablename__ = "dedup_pairs"

    id = Column(Integer, primary_key=True)
    episode_date = Column(String(10), nullable=False, index=True)
    story_a = Column(Integer, ForeignKey("stories.id"), nullable=False)
    story_b = Column(Integer, ForeignKey("stories.id"), nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("episode_date", "story_a", "story_b", name="uq_dedup_pair"),
        Index("ix_dedup_pair_b", "episode_date", "story_b"),
    )


class DedupBatch(Base):
    """One batch of stories sent to the dedup LLM, remembered as judged.

    A pair of stories counts as judged iff they co-occurred in at least one
    recorded batch - pairs the model grouped land in DedupPair, every other
    pair is implicitly not-same-event. Storing member lists (not pair rows)
    keeps this compact: a pair is judged when the member->batches index of the
    two stories intersects. A batch containing a story judged in a DIFFERENT
    grouping still has unjudged pairs, so it is re-sent; the verdict semantics
    match what actually happened (the model only compares co-batch members).
    """
    __tablename__ = "dedup_batches"

    id = Column(Integer, primary_key=True)
    episode_date = Column(String(10), nullable=False, index=True)
    member_ids = Column(Text, nullable=False)  # JSON list of story ids
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class RelevanceVerdict(Base):
    """Per-listener relevance-filter verdict for one story.

    The filter asks "should this story be excluded from a personal daily
    podcast" - a property of (listener preferences, story, prompt variant),
    mostly independent of which batchmates it was shown with. Caching lets a
    background tick pre-judge the pool so a run only pays for stories scored
    since the last tick.

    context_sig hashes everything else the prompt embeds - downvoted
    preferences, subscribed topics, home location, prompt variant - so a
    preference change or a new prompt arm yields a new key and a rejudgment
    instead of a stale replay.
    """
    __tablename__ = "relevance_verdicts"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False, index=True)
    context_sig = Column(String(40), nullable=False)
    prompt_variant = Column(String(20))
    excluded = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("user_id", "story_id", "context_sig",
                         name="uq_relevance_verdict"),
    )


class GeoVerdict(Base):
    """Per-listener foreign-domestic judgment for one story.

    Same shape as RelevanceVerdict: the flag is per-user because the prompt
    carries that listener's subscribed topics as context; context_sig hashes
    the topic list so a subscription change rejudges.
    """
    __tablename__ = "geo_verdicts"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False, index=True)
    context_sig = Column(String(40), nullable=False)
    flagged = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("user_id", "story_id", "context_sig",
                         name="uq_geo_verdict"),
    )


class BlotterVerdict(Base):
    """Routine-incident judgment for a local_news story.

    Story-keyed, unlike GeoVerdict: the blotter judgment carries no
    per-listener context, so a verdict serves both listeners and the feed.
    """
    __tablename__ = "blotter_verdicts"

    id = Column(Integer, primary_key=True)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=False, index=True)
    flagged = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


PROMPT_CONFIGS = [
    ("scorer", "Scoring & Enrichment", "Scores stories 0-1, extracts entities, writes summaries, suggests topic reclassification"),
    ("freshness", "Freshness Check", "Marks stories as FRESH or STALE based on previous episode coverage"),
    ("relevance", "Relevance Filter", "Excludes low-relevance stories (foreign domestic, celebrity RE, product listings)"),
    # Retired 2026-08-30: chapters are assembled from per-story segments, so this
    # prompt only runs as a fallback when segment generation fails for an entire
    # topic. Its 395 examples predate segments and describe an output shape
    # nothing produces now, which is why preflight reports it at 0.86 trivial.
    # Kept in the table for history; no longer offered for optimisation.
    ("chapter", "Chapter Writing (retired fallback)", "Fallback only - chapters are assembled from segments. Not tuned."),
    ("dedup", "Duplicate Detection", "Groups stories covering the same event into clusters"),
    ("segment", "Story Segment Writing", "Writes the shared per-story narration paragraph; length follows the source, no word target"),
]


def init_db():
    Base.metadata.create_all(engine)
    from sqlalchemy import inspect, text
    insp = inspect(engine)

    def _add_col(table, col, col_type, default=None):
        cols = [c["name"] for c in insp.get_columns(table)]
        if col not in cols:
            default_clause = f" DEFAULT {default}" if default is not None else ""
            with engine.connect() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}{default_clause}"))
                conn.commit()

    _add_col("users", "voice", "VARCHAR(100)", "'en-US-GuyNeural'")
    _add_col("users", "edge_voice", "VARCHAR(100)", "NULL")
    _add_col("users", "gemini_voice", "VARCHAR(100)", "NULL")
    _add_col("users", "edge_rate", "VARCHAR(20)", "NULL")
    _add_col("users", "edge_pitch", "VARCHAR(20)", "NULL")
    _add_col("users", "schedule", "TEXT", "NULL")
    _add_col("users", "timezone", "VARCHAR(50)", "'America/New_York'")
    _add_col("users", "location", "VARCHAR(200)", "NULL")
    _add_col("episodes", "sequence", "INTEGER", "0")
    _add_col("episodes", "used_story_ids", "TEXT", "NULL")
    _add_col("episodes", "pipeline_timing", "TEXT", "NULL")
    _add_col("stories", "entities", "TEXT", "NULL")
    _add_col("stories", "clean_summary", "TEXT", "NULL")
    _add_col("stories", "article_text", "TEXT", "NULL")
    _add_col("stories", "article_fetched_at", "DATETIME", "NULL")
    _add_col("stories", "article_attempts", "INTEGER", "0")
    _add_col("user_story_scores", "exclusion_reason", "VARCHAR(40)", "NULL")
    _add_col("user_story_scores", "exclusion_history", "JSON", "NULL")
    _add_col("story_feedback", "reviewed", "BOOLEAN", "0")
    _add_col("story_feedback", "reviewed_note", "TEXT", "NULL")
    _add_col("stories", "duplicate_of", "INTEGER", "NULL")
    _add_col("stories", "base_score", "REAL", "0.0")
    _add_col("stories", "llm_score", "REAL", "NULL")
    _add_col("stories", "cluster_id", "INTEGER", "NULL")
    _add_col("stories", "cluster_best", "BOOLEAN", "0")
    _add_col("topic_weights", "tier", "INTEGER", "5")
    _add_col("topic_weights", "tier_position", "INTEGER", "0")
    _add_col("users", "tier_names", "TEXT", "NULL")
    _add_col("sources", "consecutive_failures", "INTEGER", "0")
    _add_col("sources", "newest_entry_at", "DATETIME", "NULL")
    _add_col("sources", "empty_since", "DATETIME", "NULL")
    _add_col("sources", "disabled_reason", "TEXT", "NULL")
    _add_col("topics", "category", "VARCHAR(50)", "NULL")
    _add_col("topics", "allow_reviews", "BOOLEAN", "0")
    _add_col("stories", "secondary_topic", "VARCHAR(100)", "NULL")
    _add_col("stories", "related_to", "INTEGER", "NULL")
    _add_col("stories", "related_verified", "BOOLEAN", "NULL")
    _add_col("stories", "popularity", "INTEGER", "NULL")
    _add_col("stories", "geo_demoted", "BOOLEAN", "NULL")
    _add_col("stories", "blotter_demoted", "BOOLEAN", "NULL")
    _add_col("llm_spend", "endpoint", "VARCHAR(120)", "NULL")
    _add_col("llm_spend", "duration_ms", "INTEGER", "0")
    _add_col("llm_spend", "errors", "INTEGER", "0")
    _add_col("stories", "force_separate", "BOOLEAN", "0")
    _add_col("stories", "published_at", "DATETIME", "NULL")
    _add_col("stories", "resolved_url", "VARCHAR(1000)", "NULL")
    _add_col("users", "home_location", "VARCHAR(200)", "NULL")
    _add_col("entity_aliases", "status", "VARCHAR(20)", "'active'")
    _add_col("entity_aliases", "case_sensitive", "BOOLEAN", "0")
    # Ensure entities table exists (handles first-time creation)
    if "entities" not in insp.get_table_names():
        Entity.__table__.create(engine)
    _add_col("entities", "parent_id", "INTEGER", "NULL")
    _add_col("entities", "home_topic", "VARCHAR(100)", "NULL")
    _add_col("entities", "relationship_type", "VARCHAR(20)", "NULL")
    _add_col("entities", "watched", "BOOLEAN", "0")
    _add_col("story_events", "session_id", "INTEGER", "NULL")
    _add_col("story_events", "source", "VARCHAR(20)", "'episode'")
    _add_col("users", "story_pause_ms", "INTEGER", "1000")
    _add_col("users", "show_gen_time", "BOOLEAN", "1")
    _add_col("system_metrics", "llm_tok_per_sec", "REAL", "NULL")
    _add_col("episodes", "web_play_position_ms", "INTEGER", "0")
    _add_col("users", "playback_speed", "REAL", "1.0")
    _add_col("users", "color_theme", "VARCHAR(50)", "'dark-github'")
    _add_col("users", "text_size", "VARCHAR(10)", "'small'")
    _add_col("users", "is_admin", "BOOLEAN", "0")
    # First user is admin by default
    with engine.connect() as conn:
        has_admin = conn.execute(text("SELECT 1 FROM users WHERE is_admin = 1 LIMIT 1")).fetchone()
        if not has_admin:
            conn.execute(text("UPDATE users SET is_admin = 1 WHERE id = (SELECT MIN(id) FROM users)"))
            conn.commit()
    _add_col("prompt_configs", "previous_prompt", "TEXT", "NULL")
    _add_col("prompt_configs", "previous_few_shots", "TEXT", "NULL")
    _add_col("prompt_configs", "previous_accuracy", "REAL", "NULL")
    _add_col("prompt_configs", "auto_enabled", "BOOLEAN", "0")
    _add_col("prompt_configs", "auto_enabled_at", "DATETIME", "NULL")
    _add_col("optimization_runs", "trigger_source", "VARCHAR(50)", "NULL")
    _add_col("optimization_runs", "auto_approved", "BOOLEAN", "NULL")
    _add_col("optimization_runs", "gate_reason", "TEXT", "NULL")
    # Ensure entity_relationships table exists
    if "entity_relationships" not in insp.get_table_names():
        EntityRelationship.__table__.create(engine)
    # Ensure DSPy/prompt optimization tables exist
    for table_cls in (LLMExample, PromptConfig, OptimizationRun):
        if table_cls.__tablename__ not in insp.get_table_names():
            table_cls.__table__.create(engine)
    # Seed prompt configs
    session_tmp = Session()
    try:
        existing = {pc.prompt_key for pc in session_tmp.query(PromptConfig).all()}
        for key, name, desc in PROMPT_CONFIGS:
            if key not in existing:
                session_tmp.add(PromptConfig(prompt_key=key, display_name=name, description=desc))
        session_tmp.commit()
    finally:
        session_tmp.close()
    _seed_topics()
    _seed_entity_aliases()
    _seed_bootstrap_entities()
    _backfill_tiers()


def _backfill_tiers():
    session = Session()
    try:
        weights = session.query(TopicWeight).filter(
            TopicWeight.tier == 5,
            TopicWeight.topic.in_([k for k, v in TOPIC_TIER_DEFAULTS.items() if v != 5]),
        ).all()
        if not weights:
            return
        by_user = {}
        for tw in weights:
            if tw.user_id not in by_user:
                by_user[tw.user_id] = []
            by_user[tw.user_id].append(tw)
        for user_id, user_weights in by_user.items():
            tier_counts = {}
            for tw in user_weights:
                default_tier = TOPIC_TIER_DEFAULTS.get(tw.topic, 5)
                tw.tier = default_tier
                tier_counts[default_tier] = tier_counts.get(default_tier, 0)
                tw.tier_position = tier_counts[default_tier]
                tier_counts[default_tier] += 1
        session.commit()
    finally:
        session.close()


def _seed_bootstrap_entities():
    """Create Entity records from bootstrap JSON so entity enrichment works on fresh installs."""
    import json as _json
    bootstrap_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sources", "entity_bootstrap.json")
    if not os.path.exists(bootstrap_path):
        return
    try:
        with open(bootstrap_path) as f:
            data = _json.load(f)
    except Exception:
        return

    session = Session()
    try:
        existing = {e.canonical for e in session.query(Entity).all()}
        added = 0

        # The bootstrap file contradicted itself: names listed in
        # blocked_entities also appear in relationships and concept_home_topics,
        # and the seeder honoured only the latter. That is how topic labels like
        # "solar energy", "real estate" and "venture capital" became entities
        # with mention_count 3 despite being blocked - the enrichment path
        # (register_entities_from_story) checks the blocklist, so nothing else
        # could have created them.
        from pipeline.entities import _get_blocked_entities
        blocked = _get_blocked_entities()

        # Seed from relationships (these are the most important entities)
        from pipeline.entities import resolve_entity as _resolve_ent
        type_map = {"subsidiary": "organization", "division": "organization",
                    "product": "product", "brand": "product", "related": None}
        for rel in data.get("relationships", []):
            for name in [rel["child"], rel["parent"]]:
                canonical = _resolve_ent(name)
                if canonical in blocked:
                    continue
                if canonical not in existing:
                    etype = type_map.get(rel["type"]) if name == rel["child"] else None
                    session.add(Entity(
                        canonical=canonical,
                        display_name=name.replace("_", " ").title() if name == name.lower() else name,
                        entity_type=etype,
                        mention_count=3,
                    ))
                    existing.add(canonical)
                    added += 1

        # Seed concept home_topics
        from pipeline.entities import resolve_entity as _resolve
        for concept, home in data.get("concept_home_topics", {}).items():
            if concept.startswith("_"):
                continue
            canonical = _resolve(concept)
            if canonical in blocked:
                continue
            if canonical not in existing:
                session.add(Entity(
                    canonical=canonical, display_name=concept,
                    entity_type="concept", home_topic=home, mention_count=3,
                ))
                existing.add(canonical)
                added += 1
            else:
                ent = session.query(Entity).filter_by(canonical=canonical).first()
                if ent and not ent.home_topic:
                    ent.home_topic = home

        if added:
            session.commit()
    except Exception:
        session.rollback()
    finally:
        session.close()


def _seed_entity_aliases():
    import json as _json
    config_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config", "entity_aliases.json")
    if not os.path.exists(config_path):
        return
    with open(config_path) as f:
        entries = _json.load(f)
    session = Session()
    try:
        existing = {a.variant: a for a in session.query(EntityAlias).all()}
        added = 0
        for entry in entries:
            variant = entry["variant"].lower().strip()
            if variant not in existing:
                a = EntityAlias(
                    variant=variant,
                    canonical=entry["canonical"].lower().strip(),
                    source="static",
                    case_sensitive=entry.get("case_sensitive", False),
                )
                session.add(a)
                # Track in-pass additions too: a duplicated variant in the
                # file must not crash a fresh bootstrap on the UNIQUE
                # constraint - first entry wins.
                existing[variant] = a
                added += 1
            elif existing[variant].source == "static":
                a = existing[variant]
                if a.canonical != entry["canonical"].lower().strip() or a.case_sensitive != entry.get("case_sensitive", False):
                    a.canonical = entry["canonical"].lower().strip()
                    a.case_sensitive = entry.get("case_sensitive", False)
        if added:
            session.commit()
        else:
            session.commit()
    finally:
        session.close()


def _seed_topics():
    from config import TOPICS, TOPIC_LABELS
    session = Session()
    try:
        existing_topics = {t.key: t for t in session.query(Topic).all()}
        for i, key in enumerate(TOPICS):
            if key not in existing_topics:
                session.add(Topic(key=key, label=TOPIC_LABELS.get(key, key),
                    category=TOPIC_CATEGORY_DEFAULTS.get(key), sort_order=i * 10,
                    allow_reviews=key in TOPIC_ALLOW_REVIEWS))
            else:
                t = existing_topics[key]
                if not t.category:
                    t.category = TOPIC_CATEGORY_DEFAULTS.get(key)
                if not t.allow_reviews and key in TOPIC_ALLOW_REVIEWS:
                    t.allow_reviews = True
        session.commit()
    finally:
        session.close()


def get_readonly_session():
    """A session for DIAGNOSTICS. Never holds a write lock.

    Ad-hoc scripts run against the live database compete with the app for
    SQLite's single writer. On 2026-09-02 a burst of diagnostic scripts
    coincided with /api/preference failing on "database is locked" while a
    listener was actively rating stories - a real user write lost to my own
    debugging. Read-only sessions cannot take the write lock, so a diagnostic
    can never do that again.

    Use this in anything under scripts/ or any throwaway probe. Reach for
    get_session() only when the intent really is to modify data.
    """
    session = get_session()

    def _refuse(*a, **kw):
        raise RuntimeError(
            "read-only session: this is a diagnostic connection and must not "
            "write. Use get_session() explicitly if a write is intended.")

    # flush() is NOT blocked: SQLAlchemy autoflushes before every query, so
    # refusing it breaks reading, which is the one thing this session is for.
    # Nothing can be pending anyway once add/delete are refused, and autoflush
    # is disabled so an empty flush never opens a write transaction.
    session.autoflush = False
    session.flush = lambda *a, **kw: None
    session.commit = _refuse
    session.add = _refuse
    session.add_all = _refuse
    session.delete = _refuse
    return session


def get_session():
    return Session()


def is_lock_error(exc):
    """True when a DB failure is SQLite contention rather than a real error."""
    return "database is locked" in str(exc).lower()


def run_with_lock_retry(fn, attempts=4, base_delay=1.0, log_label=None):
    """Run a short DB write, retrying through writer contention.

    SQLite WAL serializes writers, so any write raced by a slow commit can
    surface "database is locked" even at a 30s busy_timeout (a snapshot taken
    before another writer commits can fail fast on a stale read view).
    Best-effort writers - llm_examples, metrics, segment cache, audio rows -
    were dropping rows during pipeline runs because they tried exactly once.
    Retrying on a fresh session turns those into delayed successes; a caller
    that cannot take a fresh session should fix its snapshot instead.
    """
    import time as _t
    last = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as e:
            last = e
            if not is_lock_error(e) or attempt == attempts - 1:
                raise
            try:
                from pipeline.progress import log
                log(f"[DB] {log_label or 'write'} hit a lock "
                    f"(attempt {attempt + 1}/{attempts}); retrying")
                if attempt >= 1:
                    _dump_thread_stacks(log)
            except Exception:
                pass
            _t.sleep(base_delay * (2 ** attempt))
    raise last


def _dump_thread_stacks(log):
    """Log every thread's stack tail when a write lock outlives a busy_timeout.

    A lock that survives the first 30s wait means a transaction is being held
    open across slow work; the holder's current frame names the culprit.
    """
    import os as _os
    import sys as _sys
    import threading as _th
    import traceback as _tb
    names = {t.ident: t.name for t in _th.enumerate()}
    for tid, frame in _sys._current_frames().items():
        stack = _tb.extract_stack(frame)
        tail = "; ".join(
            f"{_os.path.basename(f.filename)}:{f.lineno} {f.name}"
            for f in stack[-4:])
        log(f"[DB] lock held; thread {names.get(tid, tid)}: {tail}")
