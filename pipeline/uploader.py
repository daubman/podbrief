import json
import subprocess
import os
import tempfile
from models.db import get_session, Episode, User, EpisodeStatus
from config import SAVE_TO_SPOTIFY_BIN, DATA_DIR
from pipeline.progress import log


def _user_config_dir(user_id):
    d = os.path.join(DATA_DIR, "spotify-auth", str(user_id))
    os.makedirs(d, exist_ok=True)
    return d


def _run_cli(user_id, *args, json_output=True, timeout=300):
    env = os.environ.copy()
    env["XDG_CONFIG_HOME"] = _user_config_dir(user_id)
    cmd = [SAVE_TO_SPOTIFY_BIN] + list(args)
    if json_output:
        cmd.append("--json")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"save-to-spotify error: {detail}")
    if json_output and result.stdout.strip():
        parsed = json.loads(result.stdout)
        if isinstance(parsed, dict) and "error" in parsed:
            raise RuntimeError(f"save-to-spotify API error: {parsed['error']}")
        return parsed
    return result.stdout


def cli_available():
    try:
        result = subprocess.run(
            [SAVE_TO_SPOTIFY_BIN, "version"],
            capture_output=True, text=True, timeout=10,
        )
        return result.returncode == 0, result.stdout.strip()
    except FileNotFoundError:
        return False, "save-to-spotify not found"
    except Exception as e:
        return False, str(e)


def install_cli():
    result = subprocess.run(
        ["bash", "-c", "curl -fsSL https://saveto.spotify.com/install.sh | bash -s -- --dir /usr/local/bin --no-skills"],
        capture_output=True, text=True, timeout=120,
    )
    return result.returncode == 0, result.stdout + result.stderr


def auth_status(user_id):
    try:
        env = os.environ.copy()
        env["XDG_CONFIG_HOME"] = _user_config_dir(user_id)
        result = subprocess.run(
            [SAVE_TO_SPOTIFY_BIN, "auth", "status"],
            capture_output=True, text=True, timeout=10, env=env,
        )
        output = (result.stdout + result.stderr).strip()
        text = output.lower()
        is_authed = (
            ("token" in text or "logged in" in text or "scopes" in text)
            and "not authenticated" not in text
            and "run `save-to-spotify auth login` to get started" not in text
        )
        return {"authenticated": is_authed, "detail": output}
    except Exception as e:
        return {"authenticated": False, "detail": str(e)}


_active_auth_procs = {}


def auth_start(user_id):
    if user_id in _active_auth_procs:
        try:
            _active_auth_procs[user_id].kill()
        except Exception:
            pass
        del _active_auth_procs[user_id]

    env = os.environ.copy()
    env["XDG_CONFIG_HOME"] = _user_config_dir(user_id)
    proc = subprocess.Popen(
        [SAVE_TO_SPOTIFY_BIN, "auth", "login", "--no-browser"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, env=env,
    )
    import threading

    output_lines = []

    def _read_output():
        for line in proc.stdout:
            output_lines.append(line.rstrip("\n"))

    reader = threading.Thread(target=_read_output, daemon=True)
    reader.start()
    reader.join(timeout=10)

    auth_url = None
    for line in output_lines:
        stripped = line.strip()
        if stripped.startswith("https://"):
            auth_url = stripped
            break

    _active_auth_procs[user_id] = proc

    return {
        "auth_url": auth_url,
        "output": "\n".join(output_lines),
    }


def auth_complete(user_id, redirect_url):
    proc = _active_auth_procs.pop(user_id, None)
    if proc and proc.poll() is None:
        try:
            proc.stdin.write(redirect_url + "\n")
            proc.stdin.flush()
            proc.wait(timeout=30)
        except Exception:
            proc.kill()
    else:
        env = os.environ.copy()
        env["XDG_CONFIG_HOME"] = _user_config_dir(user_id)
        subprocess.run(
            [SAVE_TO_SPOTIFY_BIN, "auth", "login", "--no-browser"],
            input=redirect_url + "\n",
            capture_output=True, text=True, timeout=30, env=env,
        )

    status = auth_status(user_id)
    return {
        "success": status["authenticated"],
        "status": status,
    }


def auth_logout(user_id):
    try:
        _run_cli(user_id, "auth", "logout", json_output=False)
        return {"success": True}
    except Exception as e:
        return {"success": False, "error": str(e)}


def ensure_show(user_id):
    session = get_session()
    try:
        user = session.query(User).get(user_id)
        if user.spotify_show_id:
            return user.spotify_show_id

        result = _run_cli(user_id, "shows", "create", "--title", user.show_name)
        show_id = result.get("id") or result.get("uri")
        user.spotify_show_id = show_id
        session.commit()
        return show_id
    finally:
        session.close()


def _cleanup_old_episodes(session, user_id, max_age_days=10):
    """Delete episodes older than max_age_days from Spotify to stay under API limits."""
    from datetime import datetime, timedelta
    cutoff = (datetime.now() - timedelta(days=max_age_days)).strftime("%Y-%m-%d")
    old_eps = session.query(Episode).filter(
        Episode.user_id == user_id,
        Episode.spotify_episode_id.isnot(None),
        Episode.date < cutoff,
    ).all()
    if not old_eps:
        return
    deleted = 0
    for ep in old_eps:
        try:
            _run_cli(user_id, "episodes", "delete", ep.spotify_episode_id)
            ep.spotify_episode_id = None
            deleted += 1
        except Exception as e:
            print(f"Failed to delete old episode {ep.id} from Spotify: {e}")
    if deleted:
        session.commit()
        log(f"[Cleanup] Deleted {deleted} episodes older than {max_age_days} days from Spotify")


def upload_episode(user_id, episode_date):
    session = get_session()
    try:
        episode = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.date == episode_date,
        ).order_by(Episode.id.desc()).first()

        if not episode or not episode.audio_path or not os.path.exists(episode.audio_path):
            return None

        if episode.spotify_episode_id:
            print(f"Episode already uploaded: {episode.spotify_episode_id}")
            return episode.spotify_episode_id

        show_id = ensure_show(user_id)

        # Auto-cleanup: delete episodes older than 10 days from Spotify to stay under limits
        _cleanup_old_episodes(session, user_id, max_age_days=10)

        user = session.query(User).get(user_id)
        user_name = user.name if user else "Listener"

        # Build descriptive title with date
        from datetime import datetime
        try:
            dt = datetime.strptime(episode_date, "%Y-%m-%d")
            date_str = dt.strftime("%B %d, %Y")
        except ValueError:
            date_str = episode_date

        from datetime import datetime as _dt_title
        try:
            from zoneinfo import ZoneInfo as _ZI_title
            user_tz = getattr(user, 'timezone', None) or "America/New_York"
            local_now = _dt_title.now(_ZI_title(user_tz))
            time_str = local_now.strftime("%-I:%M%p").lower()
            time_label = f" (Episode generated {time_str})"
        except Exception:
            time_label = ""

        title = f"{user_name}'s Daily Brief - {date_str}{time_label}"

        # Build description from chapter list
        script_data = json.loads(episode.script) if episode.script else None
        chapter_names = []
        if script_data and "chapters" in script_data:
            for ch in script_data["chapters"]:
                words = len(ch.get("script", "").split())
                mins = round(words / 150, 1)
                chapter_names.append(f"{ch['title']} (~{mins} min)")

        summary = f"Your personalized daily briefing for {date_str}."
        if chapter_names:
            summary += "\n\nChapters:\n" + "\n".join(f"- {c}" for c in chapter_names)

        upload_args = [
            "upload", episode.audio_path,
            "--title", title,
            "--show-id", show_id,
            "--summary", summary,
        ]

        import time as _time
        for attempt in range(3):
            try:
                result = _run_cli(user_id, *upload_args)
                break
            except RuntimeError as e:
                if "503" in str(e) and attempt < 2:
                    log(f"[Upload] Spotify 503, retrying in {30 * (attempt + 1)}s...")
                    _time.sleep(30 * (attempt + 1))
                else:
                    raise
        episode_id = result.get("episode_uri") or result.get("id") or result.get("episode_id")

        # Save episode ID immediately before waiting
        episode.spotify_episode_id = episode_id
        session.commit()

        try:
            _run_cli(user_id, "episodes", "status", episode_id, "--wait", "10m", timeout=660)
        except Exception as e:
            print(f"Wait for READY timed out (episode uploaded OK): {e}")

        if episode.chapters:
            chapters = episode.chapters if isinstance(episode.chapters, list) else json.loads(episode.chapters)
            if len(chapters) >= 2:
                # Get source URLs for link items
                from models.db import Story
                stories_by_topic = {}
                ep_stories = session.query(Story).filter(
                    Story.user_id == user_id,
                    Story.episode_date == episode_date,
                ).order_by(Story.relevance_score.desc()).all()
                for s in ep_stories:
                    if s.topic not in stories_by_topic:
                        stories_by_topic[s.topic] = []
                    if s.url and len(stories_by_topic[s.topic]) < 3:
                        stories_by_topic[s.topic].append(s)

                timeline_items = []
                for i, ch in enumerate(chapters):
                    timeline_items.append({
                        "chapter": {
                            "title": ch["title"],
                            "start_time_ms": ch["start_time_ms"],
                        }
                    })

                    # Add source links within each chapter's time window
                    topic = ch.get("topic", "")
                    if topic in ("brief", "signoff") or topic not in stories_by_topic:
                        continue
                    next_start = chapters[i + 1]["start_time_ms"] if i + 1 < len(chapters) else ch["start_time_ms"] + 300000
                    chapter_duration = next_start - ch["start_time_ms"]
                    link_duration = min(30000, chapter_duration // 4)
                    link_start = ch["start_time_ms"] + 5000

                    for j, story in enumerate(stories_by_topic[topic][:2]):
                        offset = link_start + j * (link_duration + 2000)
                        if offset + link_duration < next_start - 2000:
                            timeline_items.append({
                                "link": {
                                    "start_time_ms": offset,
                                    "duration_ms": link_duration,
                                    "url": story.url,
                                }
                            })

                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".json", delete=False
                ) as f:
                    json.dump({"items": timeline_items}, f)
                    timeline_path = f.name

                try:
                    _run_cli(
                        user_id,
                        "timeline", "set",
                        "--episode-id", episode_id,
                        "--from-file", timeline_path,
                    )
                except Exception as e:
                    print(f"Timeline with links failed: {e}, retrying chapters only...")
                    timeline_items = [item for item in timeline_items if "chapter" in item]
                    with open(timeline_path, "w") as f:
                        json.dump({"items": timeline_items}, f)
                    _run_cli(
                        user_id,
                        "timeline", "set",
                        "--episode-id", episode_id,
                        "--from-file", timeline_path,
                    )
                finally:
                    os.unlink(timeline_path)

        episode.spotify_episode_id = episode_id
        episode.status = EpisodeStatus.UPLOADED
        session.commit()

        return episode_id
    except Exception as e:
        episode.error_message = f"Upload error: {e}"
        if episode.audio_path:
            episode.status = EpisodeStatus.AUDIO_READY
        session.commit()
        raise
    finally:
        session.close()
