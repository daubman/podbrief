"""Generate a podcast RSS feed from local episodes.

This provides an alternative to Spotify upload - users can subscribe
to the generated feed URL in any podcast app (Apple Podcasts, Pocket
Casts, Overcast, etc.) to listen to their episodes.

The feed is served by Flask at /feed/<user_id>.xml
"""
import json
import os
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.dom.minidom import parseString
from models.db import get_session, Episode, User, EpisodeStatus


def generate_feed(user_id, base_url="http://localhost:5124"):
    """Generate a podcast RSS 2.0 feed for a user's episodes."""
    session = get_session()
    try:
        user = session.query(User).get(user_id)
        if not user:
            return None

        episodes = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.status.in_([EpisodeStatus.AUDIO_READY, EpisodeStatus.UPLOADED]),
            Episode.audio_path.isnot(None),
        ).order_by(Episode.created_at.desc()).limit(30).all()

        rss = Element("rss", version="2.0")
        rss.set("xmlns:itunes", "http://www.itunes.com/dtds/podcast-1.0.dtd")
        rss.set("xmlns:content", "http://purl.org/rss/1.0/modules/content/")

        channel = SubElement(rss, "channel")
        SubElement(channel, "title").text = user.show_name or f"{user.name}'s Daily Brief"
        SubElement(channel, "link").text = base_url
        SubElement(channel, "description").text = f"Personalized daily news briefing for {user.name}, powered by PodBrief"
        SubElement(channel, "language").text = "en-us"
        SubElement(channel, "generator").text = "PodBrief"

        itunes_author = SubElement(channel, "itunes:author")
        itunes_author.text = "PodBrief"
        itunes_explicit = SubElement(channel, "itunes:explicit")
        itunes_explicit.text = "false"
        itunes_category = SubElement(channel, "itunes:category")
        itunes_category.set("text", "News")

        for ep in episodes:
            if not ep.audio_path or not os.path.exists(ep.audio_path):
                continue

            item = SubElement(channel, "item")
            SubElement(item, "title").text = ep.title

            # Build description from chapters
            desc = f"Daily briefing for {ep.date}"
            if ep.chapters:
                chapters = ep.chapters if isinstance(ep.chapters, list) else json.loads(ep.chapters or "[]")
                chapter_names = [ch.get("title", "") for ch in chapters
                                if ch.get("topic") not in ("intro", "signoff")]
                if chapter_names:
                    desc += "\n\nChapters: " + ", ".join(chapter_names)
            SubElement(item, "description").text = desc

            # Audio enclosure
            file_size = os.path.getsize(ep.audio_path)
            audio_url = f"{base_url}/api/audio/{ep.id}"
            enclosure = SubElement(item, "enclosure")
            enclosure.set("url", audio_url)
            enclosure.set("length", str(file_size))
            enclosure.set("type", "audio/mpeg")

            # Dates
            if ep.created_at:
                pub_date = ep.created_at.strftime("%a, %d %b %Y %H:%M:%S +0000")
                SubElement(item, "pubDate").text = pub_date

            SubElement(item, "guid", isPermaLink="false").text = f"podbrief-{ep.id}"

            # Duration
            if ep.duration_seconds:
                mins = ep.duration_seconds // 60
                secs = ep.duration_seconds % 60
                itunes_dur = SubElement(item, "itunes:duration")
                itunes_dur.text = f"{mins}:{secs:02d}"

        xml_str = tostring(rss, encoding="unicode")
        pretty = parseString(xml_str).toprettyxml(indent="  ", encoding="utf-8")  # nosec B318
        return pretty

    finally:
        session.close()
