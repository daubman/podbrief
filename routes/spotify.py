import json
import os
from datetime import datetime, timezone
from flask import Blueprint, jsonify, request
import config
from models.db import get_session, User, Episode

spotify_bp = Blueprint('spotify', __name__)

_listener_tokens = {}


def _get_listener_token_path(user_id):
    path = os.path.join(config.DATA_DIR, "spotify-listener", str(user_id))
    os.makedirs(path, exist_ok=True)
    return os.path.join(path, "token.json")


def _load_listener_token(user_id):
    path = _get_listener_token_path(user_id)
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return None


def _save_listener_token(user_id, token_data):
    path = _get_listener_token_path(user_id)
    with open(path, "w") as f:
        json.dump(token_data, f)
    _listener_tokens[user_id] = token_data


def _refresh_listener_token(user_id):
    token = _load_listener_token(user_id)
    if not token or not token.get("refresh_token"):
        return None
    expires_at = token.get("expires_at", 0)
    if isinstance(expires_at, str):
        try:
            expires_at = datetime.fromisoformat(expires_at.replace("Z", "+00:00")).timestamp()
        except Exception:
            expires_at = 0
    if expires_at > datetime.now(timezone.utc).timestamp() + 60:
        return token
    import httpx, base64
    creds = base64.b64encode(
        f"{config.SPOTIFY_CLIENT_ID}:{config.SPOTIFY_CLIENT_SECRET}".encode()
    ).decode()
    try:
        resp = httpx.post(
            "https://accounts.spotify.com/api/token",
            data={"grant_type": "refresh_token", "refresh_token": token["refresh_token"]},
            headers={"Authorization": f"Basic {creds}", "Content-Type": "application/x-www-form-urlencoded"},
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        new_token = resp.json()
        new_token["refresh_token"] = new_token.get("refresh_token", token["refresh_token"])
        new_token["expires_at"] = (datetime.now(timezone.utc).timestamp() + new_token.get("expires_in", 3600))
        _save_listener_token(user_id, new_token)
        return new_token
    except Exception:
        return None


@spotify_bp.route("/api/spotify/cli-status", methods=["GET"])
def spotify_cli_status():
    from pipeline.uploader import cli_available
    available, detail = cli_available()
    return jsonify({"available": available, "detail": detail})


@spotify_bp.route("/api/spotify/cli-install", methods=["POST"])
def spotify_cli_install():
    from pipeline.uploader import install_cli
    success, output = install_cli()
    return jsonify({"success": success, "output": output})


@spotify_bp.route("/api/spotify/auth-status/<int:user_id>", methods=["GET"])
def spotify_auth_status(user_id):
    from pipeline.uploader import auth_status
    return jsonify(auth_status(user_id))


@spotify_bp.route("/api/spotify/auth-start/<int:user_id>", methods=["POST"])
def spotify_auth_start(user_id):
    from pipeline.uploader import auth_start
    return jsonify(auth_start(user_id))


@spotify_bp.route("/api/spotify/auth-complete/<int:user_id>", methods=["POST"])
def spotify_auth_complete(user_id):
    data = request.json
    redirect_url = data.get("redirect_url", "")
    from pipeline.uploader import auth_complete
    return jsonify(auth_complete(user_id, redirect_url))


@spotify_bp.route("/api/spotify/auth-logout/<int:user_id>", methods=["POST"])
def spotify_auth_logout(user_id):
    from pipeline.uploader import auth_logout
    return jsonify(auth_logout(user_id))


@spotify_bp.route("/api/spotify/listener-auth-url/<int:user_id>", methods=["GET"])
def spotify_listener_auth_url(user_id):
    if not config.SPOTIFY_CLIENT_ID or not config.SPOTIFY_REDIRECT_URI:
        return jsonify({"error": "Spotify API credentials not configured"}), 400
    import urllib.parse
    params = {
        "client_id": config.SPOTIFY_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": config.SPOTIFY_REDIRECT_URI,
        "scope": "user-read-playback-position user-library-read user-read-currently-playing",
        "state": str(user_id),
        "show_dialog": "false",
    }
    url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(params)
    return jsonify({"url": url})


@spotify_bp.route("/api/spotify/listener-callback", methods=["GET"])
def spotify_listener_callback():
    code = request.args.get("code")
    state = request.args.get("state")
    error = request.args.get("error")
    if error:
        from markupsafe import escape
        return f"<html><body><h2>Auth failed: {escape(error)}</h2><p>You can close this tab.</p></body></html>"
    if not code or not state:
        return "<html><body><h2>Missing code or state</h2></body></html>", 400
    try:
        user_id = int(state)
    except (ValueError, TypeError):
        return "<html><body><h2>Invalid state parameter</h2></body></html>", 400
    import httpx, base64
    creds = base64.b64encode(
        f"{config.SPOTIFY_CLIENT_ID}:{config.SPOTIFY_CLIENT_SECRET}".encode()
    ).decode()
    resp = httpx.post(
        "https://accounts.spotify.com/api/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": config.SPOTIFY_REDIRECT_URI,
        },
        headers={"Authorization": f"Basic {creds}", "Content-Type": "application/x-www-form-urlencoded"},
        timeout=10,
    )
    if resp.status_code != 200:
        from markupsafe import escape
        return f"<html><body><h2>Token exchange failed</h2><pre>{escape(resp.text[:200])}</pre></body></html>", 502
    token = resp.json()
    token["expires_at"] = (datetime.now(timezone.utc).timestamp() + token.get("expires_in", 3600))
    _save_listener_token(user_id, token)
    return "<html><body><h2>Connected!</h2><p>Spotify listening data linked. You can close this tab.</p></body></html>"


@spotify_bp.route("/api/spotify/listener-status/<int:user_id>", methods=["GET"])
def spotify_listener_status(user_id):
    token = _refresh_listener_token(user_id)
    return jsonify({"connected": token is not None})


@spotify_bp.route("/api/spotify/play-state/<int:user_id>", methods=["GET"])
def spotify_play_state(user_id):
    """Fetch play state for all episodes of a user's show."""
    token = _refresh_listener_token(user_id)
    if not token:
        return jsonify({"error": "Listener not connected", "episodes": []}), 200

    session = get_session()
    try:
        user = session.get(User, user_id)
        if not user or not user.spotify_show_id:
            return jsonify({"error": "No show ID", "episodes": []}), 200

        show_id = user.spotify_show_id
        if show_id.startswith("spotify:show:"):
            show_id = show_id.split(":")[-1]

        import httpx
        headers = {"Authorization": f"Bearer {token['access_token']}"}
        episodes_data = []
        url = f"https://api.spotify.com/v1/shows/{show_id}/episodes?limit=50&market=US"

        while url:
            try:
                resp = httpx.get(url, headers=headers, timeout=15)
                if resp.status_code == 401:
                    token = _refresh_listener_token(user_id)
                    if not token:
                        break
                    headers = {"Authorization": f"Bearer {token['access_token']}"}
                    resp = httpx.get(url, headers=headers, timeout=15)
                if resp.status_code != 200:
                    break
                data = resp.json()
                for ep in data.get("items", []):
                    resume = ep.get("resume_point", {})
                    release = ep.get("release_date", "")
                    episodes_data.append({
                        "spotify_id": ep.get("id"),
                        "name": ep.get("name", ""),
                        "release_date": release,
                        "duration_ms": ep.get("duration_ms", 0),
                        "fully_played": resume.get("fully_played", False),
                        "resume_position_ms": resume.get("resume_position_ms", 0),
                    })
                url = data.get("next")
            except Exception:
                break

        # Match with our DB episodes
        db_episodes = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.spotify_episode_id.isnot(None),
        ).all()
        db_map = {}
        for ep in db_episodes:
            sid = ep.spotify_episode_id
            if sid and ":" in sid:
                sid = sid.split(":")[-1]
            db_map[sid] = {"id": ep.id, "date": ep.date, "title": ep.title}

        result = []
        for ep in episodes_data:
            db_info = db_map.get(ep["spotify_id"], {})
            progress = 0
            if ep["duration_ms"] > 0:
                progress = round(ep["resume_position_ms"] / ep["duration_ms"] * 100)
            status = "completed" if ep["fully_played"] else "in_progress" if progress > 5 else "unplayed"
            result.append({
                "spotify_id": ep["spotify_id"],
                "name": ep["name"],
                "release_date": ep["release_date"],
                "duration_ms": ep["duration_ms"],
                "fully_played": ep["fully_played"],
                "resume_position_ms": ep["resume_position_ms"],
                "progress_pct": progress,
                "status": status,
                "episode_id": db_info.get("id"),
                "episode_date": db_info.get("date"),
            })

        return jsonify({"episodes": result})
    finally:
        session.close()
