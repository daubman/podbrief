"""Per-story audio and text, independent of the episode that produced it.

Segments are already written once and shared by every listener. This module
gives the same treatment to the AUDIO: a story's narration is a first-class
artifact that can be played, linked and shared on its own, rather than only as
an offset into one listener's half-hour MP3.

Stage 1 (this module) derives story audio by slicing the episode MP3 using the
exact story->paragraph->sentence map the scriptwriter and TTS now emit. Nothing
is re-synthesised, so a slice is cheap and always matches what shipped.

The natural Stage 2 is to invert the dependency: synthesise each story once,
cache it, and build episodes by concatenating story audio with cached headers
and connectives. The API here (`story_span`, `story_audio_path`) is written so
that swap changes only this file.
"""
import json
import os
import subprocess

from config import DATA_DIR
from models.db import Episode, Story, StorySegment
from pipeline.progress import log

STORY_AUDIO_DIR = os.path.join(DATA_DIR, "story_audio")


def _chapter_span(chapter, sentences, story_index):
    """(start_ms, end_ms) of one story inside its chapter, or None.

    Mirrors the client exactly: paragraph counts come from the scriptwriter and
    the offset is derived from the stamped `para` indices, never from re-parsing
    the script - TTS preprocesses before splitting, so a rebuild can silently
    drop or keep the spoken header and shift every story by one.
    """
    counts = chapter.get("story_para_counts")
    ids = chapter.get("story_ids") or []
    if not isinstance(counts, list) or len(counts) != len(ids):
        return None
    if not sentences or not all(isinstance(s.get("para"), int) for s in sentences):
        return None

    offset = (max(s["para"] for s in sentences) + 1) - sum(counts)
    if offset not in (0, 1):
        return None

    cursor = offset
    for si, count in enumerate(counts):
        first, last = cursor, cursor + count - 1
        cursor += count
        if si != story_index:
            continue
        mine = [s for s in sentences if first <= s["para"] <= last]
        if not mine:
            return None
        return mine[0]["start_ms"], mine[-1]["end_ms"]
    return None


def story_span(session, story_id, user_id=None):
    """Find an episode containing this story and the story's span within it.

    Returns (episode, start_ms, end_ms) or None. Prefers the most recent
    episode that actually has audio and an exact map. With `user_id`, episodes
    belonging to that listener are tried first - a slice carries the voice it
    was rendered in, so the feed only wants this listener's own episodes.
    """
    episodes = (
        session.query(Episode)
        .filter(Episode.script.isnot(None), Episode.audio_path.isnot(None))
        .order_by(Episode.id.desc())
        .limit(60)
        .all()
    )
    if user_id is not None:
        episodes = ([e for e in episodes if e.user_id == user_id]
                    + [e for e in episodes if e.user_id != user_id])
    for ep in episodes:
        try:
            data = json.loads(ep.script)
        except Exception:
            continue
        chapters = data.get("chapters") or []
        sentences = data.get("sentence_timestamps") or []
        if not sentences:
            continue
        by_chapter = {}
        for s in sentences:
            by_chapter.setdefault(s.get("chapter"), []).append(s)
        for ci, ch in enumerate(chapters):
            ids = ch.get("story_ids") or []
            if story_id not in ids:
                continue
            span = _chapter_span(ch, by_chapter.get(ci) or [], ids.index(story_id))
            if span and ep.audio_path and os.path.exists(ep.audio_path):
                return ep, span[0], span[1]
    return None


def story_audio_path(session, story_id, force=False, user_id=None):
    """Path to a standalone MP3 of one story, slicing it out on first request.

    With `user_id` the slice is cached per-listener: it carries that user's
    episode voice, so the shared `{story_id}.mp3` name would hand the wrong
    voice to the other listener.
    """
    os.makedirs(STORY_AUDIO_DIR, exist_ok=True)
    name = (f"{story_id}.mp3" if user_id is None
            else f"{story_id}.u{user_id}.mp3")
    out = os.path.join(STORY_AUDIO_DIR, name)
    if os.path.exists(out) and not force:
        return out

    found = story_span(session, story_id, user_id=user_id)
    if not found:
        return None
    episode, start_ms, end_ms = found
    if end_ms <= start_ms:
        return None

    # A little air on each side so the first word is not clipped and the last
    # one does not end abruptly.
    lead, tail = 150, 350
    begin = max(0, start_ms - lead) / 1000.0
    duration = (end_ms + tail - max(0, start_ms - lead)) / 1000.0

    # Stream-copy rather than decode. pydub would pull the WHOLE episode into
    # memory - a 33 minute, 32MB MP3 - to hand back thirteen seconds of it, and
    # then re-encode. `-c copy` cuts on frame boundaries (~26ms), which is far
    # finer than the sentence boundaries these offsets already sit on.
    try:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y",
             "-ss", f"{begin:.3f}", "-i", episode.audio_path,
             "-t", f"{duration:.3f}", "-c", "copy", out],
            check=True, capture_output=True, timeout=60,
        )
        if os.path.getsize(out) > 0:
            return out
        os.remove(out)
    except FileNotFoundError:
        pass          # no ffmpeg on this host; fall through to pydub
    except Exception as e:
        log(f"[StoryAudio] ffmpeg slice failed for story {story_id}: {e}")

    try:
        from pydub import AudioSegment
        audio = AudioSegment.from_mp3(episode.audio_path)
        clip = audio[max(0, start_ms - lead):min(len(audio), end_ms + tail)]
        clip.export(out, format="mp3", bitrate="128k")
        return out
    except Exception as e:
        log(f"[StoryAudio] Failed to slice story {story_id}: {e}")
        return None


def story_card(session, story_id):
    """Everything needed to render a shared story on its own."""
    story = session.get(Story, story_id)
    if not story:
        return None
    segment = (
        session.query(StorySegment)
        .filter_by(story_id=story_id)
        .order_by(StorySegment.id.desc())
        .first()
    )
    found = story_span(session, story_id)
    episode = found[0] if found else None
    duration_ms = (found[2] - found[1]) if found else None
    return {
        "story_id": story.id,
        "title": story.title,
        "url": story.url,
        "topic": story.topic,
        "source": story.source.name if story.source else None,
        "published_at": story.published_at.isoformat() if story.published_at else None,
        "text": segment.text if segment else (story.clean_summary or story.summary or ""),
        "has_audio": bool(found),
        "duration_ms": duration_ms,
        "episode_id": episode.id if episode else None,
        "episode_date": str(episode.date) if episode else None,
        "episode_start_ms": found[1] if found else None,
    }
