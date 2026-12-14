"""Routes for the settings-page TTS panel: config, voice catalog, preview."""
import pytest
from flask import Flask

from routes.tts import tts_bp
from pipeline import tts


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(tts_bp)
    return app.test_client()


def test_config_reports_backend_and_defaults(client):
    j = client.get('/api/tts/config').get_json()
    assert j["backend"] in ("kokoro", "edge", "gemini")
    assert j["edge_voice"] and j["edge_rate"] and j["edge_pitch"]
    assert "gemini_configured" in j


def test_voices_fallback_when_edge_unreachable(monkeypatch, client):
    import asyncio
    def boom(*a, **k):
        raise RuntimeError("edge endpoint down")
    monkeypatch.setattr(asyncio, "run", boom)
    monkeypatch.setattr("routes.tts._VOICE_CACHE", {"at": 0.0, "data": None})
    r = client.get('/api/tts/voices')
    assert r.status_code == 200
    assert any(v["name"] == "en-US-AvaNeural" for v in r.get_json())


def test_preview_requires_text(client):
    assert client.post('/api/tts/preview', json={}).status_code == 400
    assert client.post('/api/tts/preview',
                       json={"text": "x" * 2000}).status_code == 400


def test_preview_edge_passes_tuning(monkeypatch, client):
    seen = {}

    def fake(text, out, voice, story_pause_ms=0, rate=None, pitch=None):
        seen.update(voice=voice, rate=rate, pitch=pitch)
        with open(out, "wb") as f:
            f.write(b"\xff\xfb" + b"0" * 64)
        return []

    monkeypatch.setattr(tts, "_generate_segment_edge", fake)
    r = client.post('/api/tts/preview', json={
        "text": "A short preview sentence.", "backend": "edge",
        "voice": "en-US-AndrewNeural", "rate": "-5%", "pitch": "+2Hz"})
    assert r.status_code == 200
    assert r.data[:2] == b"\xff\xfb"
    assert seen == {"voice": "en-US-AndrewNeural", "rate": "-5%",
                    "pitch": "+2Hz"}


def test_preview_remote_failure_is_error_not_fallback(monkeypatch, client):
    """Preview must NOT fall back to Kokoro - auditioning the wrong voice
    silently is worse than an error."""
    def boom(*a, **k):
        raise RuntimeError("edge down")
    monkeypatch.setattr(tts, "_generate_segment_edge", boom)
    r = client.post('/api/tts/preview',
                    json={"text": "hi there", "backend": "edge"})
    assert r.status_code == 502
    assert "edge down" in r.get_json()["error"]


def test_preview_gemini_without_key(monkeypatch, client):
    monkeypatch.setattr(tts, "GEMINI_API_KEY", "")
    r = client.post('/api/tts/preview',
                    json={"text": "hi there", "backend": "gemini"})
    assert r.status_code == 400


def test_apply_all_requires_admin(monkeypatch, client):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from models.db import Base, User
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    s.add(User(id=1, name="user1", show_name="Show", voice="af_heart",
               is_admin=True))
    s.add(User(id=2, name="user2", show_name="Show", voice="af_heart",
               is_admin=False))
    s.commit()
    import models.db as dbmod
    monkeypatch.setattr(dbmod, "get_session", lambda: s)

    # no admin header -> 403
    r = client.post('/api/tts/apply-all',
                    json={"edge_voice": "en-US-BrianNeural"})
    assert r.status_code == 403
    # non-admin header -> 403
    r = client.post('/api/tts/apply-all',
                    headers={"X-Admin-User-Id": "2"},
                    json={"edge_voice": "en-US-BrianNeural"})
    assert r.status_code == 403


def test_apply_all_fans_out_to_every_user(monkeypatch, client):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from models.db import Base, User
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    s.add(User(id=1, name="user1", show_name="Show", voice="af_heart",
               is_admin=True))
    s.add(User(id=2, name="user2", show_name="Show", voice="af_heart",
               is_admin=False))
    s.commit()
    import models.db as dbmod
    monkeypatch.setattr(dbmod, "get_session", lambda: s)
    # The route kicks a real render thread per user otherwise.
    import pipeline.feed as feedmod
    warm_calls = []
    monkeypatch.setattr(feedmod, "warm_queue_async",
                        lambda uid, force=False: warm_calls.append((uid, force)))

    r = client.post('/api/tts/apply-all',
                    headers={"X-Admin-User-Id": "1"},
                    json={"edge_voice": "en-US-BrianNeural",
                          "edge_rate": "-5%", "edge_pitch": "+10Hz",
                          "voice": "am_adam"})
    assert r.status_code == 200
    j = r.get_json()
    assert j["applied_to"] == 2
    for u in s.query(User).all():
        assert u.edge_voice == "en-US-BrianNeural"
        assert u.edge_rate == "-5%" and u.edge_pitch == "+10Hz"
        assert u.voice == "am_adam"
    # A voice change re-keys the audio cache - every listener's queue head
    # must warm under the new voice.
    assert {uid for uid, _ in warm_calls} == {1, 2}
    assert all(force for _, force in warm_calls)
