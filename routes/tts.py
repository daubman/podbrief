"""TTS audition + config routes.

`GET  /api/tts/config`  - active backend, env defaults, which knobs are live.
`GET  /api/tts/voices`  - edge voice catalog (live, 1h cache, static fallback).
`POST /api/tts/preview` - {text, backend, voice, rate, pitch} -> mp3 bytes.

Preview calls the provider directly, NOT the dispatcher - a failed remote
call must surface as an error here, not silently fall back to Kokoro and
audition the wrong voice.
"""

import os
import tempfile
import time

from flask import Blueprint, Response, jsonify, request

from routes.helpers import commit_with_retry, require_admin

tts_bp = Blueprint('tts', __name__)

_VOICE_CACHE = {"at": 0.0, "data": None}
_VOICE_CACHE_TTL = 3600

# Fallback if the edge endpoint is unreachable - the auditioned set plus the
# Kokoro defaults, so the panel still renders.
_FALLBACK_VOICES = [
    {"name": "en-US-AvaNeural", "gender": "Female", "tags": "Conversational"},
    {"name": "en-US-AriaNeural", "gender": "Female", "tags": "News"},
    {"name": "en-US-JennyNeural", "gender": "Female", "tags": "Conversational"},
    {"name": "en-US-MichelleNeural", "gender": "Female", "tags": "News"},
    {"name": "en-US-EmmaNeural", "gender": "Female", "tags": "Conversational"},
    {"name": "en-US-AndrewNeural", "gender": "Male", "tags": "Warm"},
    {"name": "en-US-ChristopherNeural", "gender": "Male", "tags": "News"},
    {"name": "en-US-GuyNeural", "gender": "Male", "tags": "News"},
    {"name": "en-US-EricNeural", "gender": "Male", "tags": "News"},
    {"name": "en-US-SteffanNeural", "gender": "Male", "tags": "News"},
    {"name": "en-US-BrianNeural", "gender": "Male", "tags": "Casual"},
    {"name": "en-GB-SoniaNeural", "gender": "Female", "tags": "News"},
    {"name": "en-GB-RyanNeural", "gender": "Male", "tags": "News"},
    {"name": "en-AU-NatashaNeural", "gender": "Female", "tags": "Friendly"},
]

_PREVIEW_MAX_CHARS = 1200


@tts_bp.route("/api/tts/config", methods=["GET"])
def tts_config():
    from pipeline import tts
    return jsonify({
        "backend": tts.TTS_BACKEND,
        "backends": ["kokoro", "edge", "gemini"],
        "edge_voice": tts.EDGE_VOICE_DEFAULT,
        "edge_rate": tts.EDGE_RATE,
        "edge_pitch": tts.EDGE_PITCH,
        "gemini_voice": tts.GEMINI_TTS_VOICE_DEFAULT,
        "gemini_configured": bool(tts.GEMINI_API_KEY),
        "kokoro_voice": tts.VOICE,
    })


@tts_bp.route("/api/tts/voices", methods=["GET"])
def tts_voices():
    if _VOICE_CACHE["data"] and time.time() - _VOICE_CACHE["at"] < _VOICE_CACHE_TTL:
        return jsonify(_VOICE_CACHE["data"])
    try:
        import asyncio
        import edge_tts
        voices = asyncio.run(edge_tts.list_voices())
        data = [
            {"name": v["ShortName"],
             "gender": v.get("Gender", ""),
             "tags": ", ".join(v.get("VoiceTag", {}).get("ContentCategories", [])
                              + v.get("VoiceTag", {}).get("VoicePersonalities", []))}
            for v in voices
            if v.get("ShortName", "").startswith(("en-US", "en-GB", "en-AU"))
        ]
        data.sort(key=lambda v: v["name"])
        _VOICE_CACHE["at"] = time.time()
        _VOICE_CACHE["data"] = data
        return jsonify(data)
    except Exception:
        return jsonify(_VOICE_CACHE["data"] or _FALLBACK_VOICES)


@tts_bp.route("/api/tts/apply-all", methods=["POST"])
@require_admin
def tts_apply_all():
    """Admin: apply a tuned voice config to every listener.

    The panel tunes per-user edge voice/rate/pitch; "make this the default
    for everyone" was previously a per-user edit repeated by hand. Empty
    values clear the per-user override, returning that listener to the
    env default - so applying blanks is 'reset everyone to default'.
    """
    data = request.get_json(silent=True) or {}
    fields = {}
    for k, limit in (("edge_voice", 100), ("edge_rate", 20),
                     ("edge_pitch", 20), ("gemini_voice", 100),
                     ("voice", 100)):
        if k in data:
            fields[k] = str(data[k])[:limit] or None
    if not fields:
        return jsonify({"error": "no TTS fields provided"}), 400

    from models.db import get_session, User
    session = get_session()
    try:
        users = session.query(User).all()
        for u in users:
            for k, v in fields.items():
                setattr(u, k, v)
        commit_with_retry(session)
        names = ", ".join(u.name for u in users)
        # The voice change re-keys every listener's audio cache - warm each
        # queue head under the new voice so the next play is not a cold render.
        try:
            from pipeline import feed as feed_mod
            for u in users:
                feed_mod.warm_queue_async(u.id, force=True)
        except Exception:
            pass
        return jsonify({"ok": True, "applied_to": len(users),
                        "users": names, "fields": {k: v for k, v in fields.items()}})
    finally:
        session.close()


@tts_bp.route("/api/tts/preview", methods=["POST"])
def tts_preview():
    data = request.json or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"error": "text required"}), 400
    if len(text) > _PREVIEW_MAX_CHARS:
        return jsonify({"error": f"text capped at {_PREVIEW_MAX_CHARS} chars"}), 400

    backend = (data.get("backend") or "edge").lower()
    from pipeline import tts
    tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
    tmp.close()
    try:
        if backend == "edge":
            tts._generate_segment_edge(
                text, tmp.name,
                data.get("voice") or tts.EDGE_VOICE_DEFAULT,
                rate=data.get("rate") or tts.EDGE_RATE,
                pitch=data.get("pitch") or tts.EDGE_PITCH)
        elif backend == "kokoro":
            tts._generate_segment_kokoro(
                text, tmp.name, data.get("voice") or tts.VOICE)
        elif backend == "gemini":
            if not tts.GEMINI_API_KEY:
                return jsonify({"error": "GEMINI_API_KEY not configured"}), 400
            tts._generate_segment_gemini(
                text, tmp.name,
                data.get("voice") or tts.GEMINI_TTS_VOICE_DEFAULT)
        else:
            return jsonify({"error": f"unknown backend {backend!r}"}), 400

        with open(tmp.name, "rb") as f:
            audio = f.read()
        if not audio:
            return jsonify({"error": "provider returned no audio"}), 502
        return Response(audio, mimetype="audio/mpeg")
    except Exception as e:
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 502
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
