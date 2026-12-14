"""Tests for the TTS_BACKEND provider layer: dispatch, fallback, voice mapping.

The provider contract matters because `generate_audio` feeds sentence
timestamps into the synced transcript and `story_audio` slices per-story MP3s
off the `para` index. These tests pin that contract: every backend returns
{text, para, start_ms, end_ms} and ANY remote failure falls back to Kokoro.
"""
import io
import sys

import pytest
from pydub import AudioSegment

sys.path.insert(0, ".")
from pipeline import tts


def _silence_mp3(ms=800):
    buf = io.BytesIO()
    AudioSegment.silent(duration=ms).export(buf, format="mp3")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _edge_breaker_reset():
    """The Edge outage breaker is module state; leak between tests otherwise."""
    tts._edge_down_until = 0.0
    yield
    tts._edge_down_until = 0.0


@pytest.fixture
def fake_edge(monkeypatch):
    """Stand in _edge_synth_paragraph with a deterministic stream."""
    calls = []

    async def fake(text, voice, **kw):
        calls.append((text, voice, kw))
        bounds = [{"text": text, "offset_ms": 10.0, "dur_ms": 500.0}]
        return _silence_mp3(600), bounds

    monkeypatch.setattr(tts, "_edge_synth_paragraph", fake)
    return calls


def test_dispatch_kokoro(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "TTS_BACKEND", "kokoro")
    seen = {}
    monkeypatch.setattr(tts, "_generate_segment_kokoro",
                        lambda *a, **k: seen.setdefault("kokoro", True) or [])
    monkeypatch.setattr(tts, "_generate_segment_edge",
                        lambda *a, **k: pytest.fail("edge must not run"))
    tts._generate_segment("Hello.", str(tmp_path / "x.mp3"))
    assert seen.get("kokoro")


def test_dispatch_edge_success(monkeypatch, tmp_path, fake_edge):
    monkeypatch.setattr(tts, "TTS_BACKEND", "edge")
    monkeypatch.setattr(tts, "_generate_segment_kokoro",
                        lambda *a, **k: pytest.fail("fallback must not run"))
    out = str(tmp_path / "seg.mp3")
    ts = tts._generate_segment(
        "The first story paragraph is long enough to survive.\n"
        "The second story paragraph is long enough to survive.",
        out, story_pause_ms=1000, remote_voice="en-US-AndrewNeural")
    assert out.endswith(".mp3")
    assert fake_edge and all(v == "en-US-AndrewNeural" for _, v, _ in fake_edge)
    assert len(ts) == 2
    assert ts[0]["para"] == 0 and ts[1]["para"] == 1
    assert ts[1]["start_ms"] > ts[0]["end_ms"]


def test_edge_failure_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "TTS_BACKEND", "edge")

    def boom(*a, **k):
        raise RuntimeError("endpoint dead")

    monkeypatch.setattr(tts, "_generate_segment_edge", boom)
    seen = {}
    monkeypatch.setattr(tts, "_generate_segment_kokoro",
                        lambda *a, **k: seen.setdefault("kokoro", True) or [])
    tts._generate_segment("Hello.", str(tmp_path / "x.mp3"))
    assert seen.get("kokoro")


def test_edge_outage_breaker_skips_retry_until_cooldown(monkeypatch, tmp_path):
    """2026-10-12: the upstream 403 made every segment pay a ~10s failed
    handshake before falling back. After one failure the breaker must route
    straight to Kokoro, and let a single probe through after the cooldown."""
    monkeypatch.setattr(tts, "TTS_BACKEND", "edge")
    calls = {"edge": 0, "kokoro": 0}
    monkeypatch.setattr(tts, "_generate_segment_edge",
                        lambda *a, **k: (calls.__setitem__("edge", calls["edge"] + 1),
                                         (_ for _ in ()).throw(RuntimeError("403")))[1])
    monkeypatch.setattr(tts, "_generate_segment_kokoro",
                        lambda *a, **k: calls.__setitem__("kokoro", calls["kokoro"] + 1) or [])
    tts._generate_segment("One.", str(tmp_path / "a.mp3"))
    tts._generate_segment("Two.", str(tmp_path / "b.mp3"))
    assert calls == {"edge": 1, "kokoro": 2}
    tts._edge_down_until = 0.0          # cooldown expired
    tts._generate_segment("Three.", str(tmp_path / "c.mp3"))
    assert calls["edge"] == 2           # the probe reached Edge again


def test_gemini_without_key_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "TTS_BACKEND", "gemini")
    monkeypatch.setattr(tts, "GEMINI_API_KEY", "")
    monkeypatch.setattr(tts, "_generate_segment_gemini",
                        lambda *a, **k: pytest.fail("gemini must not run"))
    seen = {}
    monkeypatch.setattr(tts, "_generate_segment_kokoro",
                        lambda *a, **k: seen.setdefault("kokoro", True) or [])
    tts._generate_segment("Hello.", str(tmp_path / "x.mp3"))
    assert seen.get("kokoro")


def test_gemini_failure_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "TTS_BACKEND", "gemini")
    monkeypatch.setattr(tts, "GEMINI_API_KEY", "k")

    def boom(*a, **k):
        raise RuntimeError("quota")

    monkeypatch.setattr(tts, "_generate_segment_gemini", boom)
    seen = {}
    monkeypatch.setattr(tts, "_generate_segment_kokoro",
                        lambda *a, **k: seen.setdefault("kokoro", True) or [])
    tts._generate_segment("Hello.", str(tmp_path / "x.mp3"))
    assert seen.get("kokoro")


def test_remote_voice_mapping(monkeypatch):
    class U:
        edge_voice = "en-GB-SoniaNeural"
        gemini_voice = None

    monkeypatch.setattr(tts, "EDGE_VOICE_DEFAULT", "en-US-AvaNeural")
    monkeypatch.setattr(tts, "GEMINI_TTS_VOICE_DEFAULT", "Kore")
    assert tts._remote_voice(U(), "edge") == "en-GB-SoniaNeural"
    assert tts._remote_voice(U(), "gemini") == "Kore"
    assert tts._remote_voice(None, "edge") == "en-US-AvaNeural"
    assert tts._remote_voice(None, "kokoro") is None


def test_remote_voice_key_includes_tuning(monkeypatch):
    """A rate/pitch change must not serve audio cached under the old key."""
    monkeypatch.setattr(tts, "EDGE_VOICE_DEFAULT", "en-US-AvaNeural")
    monkeypatch.setattr(tts, "EDGE_RATE", "+0%")
    monkeypatch.setattr(tts, "EDGE_PITCH", "+0Hz")
    assert tts._remote_voice_key(None, "edge") == "en-US-AvaNeural"
    monkeypatch.setattr(tts, "EDGE_RATE", "-5%")
    assert tts._remote_voice_key(None, "edge") == "en-US-AvaNeural@-5%,+0Hz"
    monkeypatch.setattr(tts, "EDGE_PITCH", "-2Hz")
    assert tts._remote_voice_key(None, "edge") == "en-US-AvaNeural@-5%,-2Hz"
    assert tts._remote_voice_key(None, "kokoro") is None


def test_remote_voice_key_per_user_tuning(monkeypatch):
    """A user's edge_rate/edge_pitch columns override the env default in the
    cache key, so their feed audio re-synthesizes when tuning changes."""
    class U:
        edge_voice = None
        gemini_voice = None
        edge_rate = "-5%"
        edge_pitch = None
    monkeypatch.setattr(tts, "EDGE_VOICE_DEFAULT", "en-US-AvaNeural")
    monkeypatch.setattr(tts, "EDGE_RATE", "+0%")
    monkeypatch.setattr(tts, "EDGE_PITCH", "+0Hz")
    assert tts._remote_voice_key(U(), "edge") == "en-US-AvaNeural@-5%,+0Hz"


def test_edge_rate_pitch_forwarded(monkeypatch, tmp_path, fake_edge):
    monkeypatch.setattr(tts, "TTS_BACKEND", "edge")
    monkeypatch.setattr(tts, "EDGE_RATE", "-8%")
    monkeypatch.setattr(tts, "EDGE_PITCH", "+1Hz")
    tts._generate_segment("A sentence that is long enough to be a paragraph.",
                          str(tmp_path / "seg.mp3"))
    assert fake_edge[0][2]["rate"] == "-8%"
    assert fake_edge[0][2]["pitch"] == "+1Hz"


def test_edge_timestamps_have_para(monkeypatch, tmp_path, fake_edge):
    """The para index is the exact story link - every sentence must carry it."""
    monkeypatch.setattr(tts, "TTS_BACKEND", "edge")
    ts = tts._generate_segment(
        "Para one sentence here is long enough to survive.\n"
        "Para two sentence here is long enough to survive too.",
        str(tmp_path / "seg.mp3"), story_pause_ms=500)
    assert all({"text", "para", "start_ms", "end_ms"} <= set(t) for t in ts)
    assert ts[0]["para"] == 0 and ts[-1]["para"] == 1
    assert all(t["end_ms"] > t["start_ms"] for t in ts)


def test_remote_backends_skip_kokoro_respellings():
    """PRONUNCIATION_FIXES are espeak-phoneme hacks; a neural voice would
    read 'Loss Angeliss' literally. Remote paths must not apply them."""
    kokoro = tts._preprocess_for_tts("Los Angeles elected an AI mayor.",
                                     respell=True)
    remote = tts._preprocess_for_tts("Los Angeles elected an AI mayor.",
                                     respell=False)
    assert "Loss Angeliss" in kokoro and "A.I." in kokoro
    assert "Los Angeles" in remote and " AI " in remote


def test_edge_empty_audio_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "TTS_BACKEND", "edge")

    async def empty(text, voice):
        return b"", []

    monkeypatch.setattr(tts, "_edge_synth_paragraph", empty)
    seen = {}
    monkeypatch.setattr(tts, "_generate_segment_kokoro",
                        lambda *a, **k: seen.setdefault("kokoro", True) or [])
    tts._generate_segment("Hello.", str(tmp_path / "x.mp3"))
    assert seen.get("kokoro")
