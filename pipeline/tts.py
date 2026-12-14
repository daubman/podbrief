import json
import os
import re
import time as _time
import numpy as np
import soundfile as sf
from concurrent.futures import ThreadPoolExecutor, as_completed
from pydub import AudioSegment
from models.db import get_session, Episode, EpisodeStatus, User
from config import EPISODES_DIR
from pipeline import progress as prog
from pipeline.progress import log

VOICE = "af_heart"
VOICE_OPTIONS = {
    "af_heart": "Heart (female, warm, natural)",
    "af_bella": "Bella (female, clear)",
    "af_sarah": "Sarah (female, professional)",
    "af_nicole": "Nicole (female, conversational)",
    "am_adam": "Adam (male, natural)",
    "am_michael": "Michael (male, conversational)",
    "bf_emma": "Emma (British female)",
    "bm_george": "George (British male)",
}

TTS_WORKERS = int(os.environ.get("TTS_WORKERS", "4"))


# Respellings for names Kokoro gets wrong, verified by inspecting the phonemes
# it produces rather than by guessing. Each entry below was confirmed to be
# mispronounced, and the replacement confirmed to produce the right phonemes.
#
#   Los Angeles  -> lˈOz ˈAnʤəlz    ("lohz AN-juhlz")
#   Loss Angeliss -> lˈɔs ˈænʤɪlˌɪs  ("loss AN-juh-liss")   <- correct
#
# Only add entries you have checked the same way; a wrong respelling is worse
# than the original. Names already pronounced correctly (Reuters, Oaxaca,
# Nvidia, Versailles) are deliberately absent.
PRONUNCIATION_FIXES = {
    "Los Angeles": "Loss Angeliss",     # lˈOz ˈAnʤəlz -> lˈɔs ˈænʤɪlˌɪs
    "Kyiv": "Keev",                     # kˈijɪf ("kee-yiff") -> kˈiv
    "Xi Jinping": "Shee Jinping",       # zˌI ("zye") -> ʃˈi ("shee")
    "Houthis": "Hoothees",              # hˈWθI ("howthy") -> hˈuθi
    "Houthi": "Hoothee",
    "Xiaomi": "Shaowmee",               # zˌIəˈOmi ("zye-oh-mee") -> ʃˈAɑwmˈi
    "Szilard": "Zilard",                # ʃˈɪlɑɹd ("shil-ard") -> zˈɪlɑɹd
    "Zelenskyy": "Zelenskee",           # zˈɛlənskɪi -> zˈɛlənskˌi
    "Zelensky": "Zelenskee",
    # Country, not the adjective. \b keeps "Nigeria" and "Nigerian" out.
    "Niger": "Nee-zhair",               # nˈIʤəɹ ("NYE-jer") -> nˈiʒˈɛɹ
    # --- added 2026-08-31, each verified through misaki + the espeak fallback
    # that Kokoro actually uses (scripts/check_pronunciations.py) ---
    "Bloomberg": "Bloomburg",           # blˈumɜɹɡ ("BLOOM-erg", b dropped) -> blˈumbɜɹɡ
    "Amodei": "Am-oh-day",              # ˈæmOdˌI ("AM-oh-dye") -> æmˈOdˈA
    "Mangione": "Man-joh-nee",          # mæŋɡˈIəni ("man-GY-oh-nee") -> mˈænʤˈOnˈi
    "Turkiye": "Turkey-yeh",            # tˈɜɹkɪˌI ("TUR-kih-eye") -> tˈɜɹkijˌɛ
    "Supermicro": "Super-meecro",       # sˈupəɹmˌIkɹO ("super-MY-crow") -> sˈupəɹmˈikɹO
    "Volodymyr": "Volodeemeer",         # vˈɑlədˌɪməɹ ("VOL-uh-dim-er") -> vˌɑlOdɪmˈɪɹ
    "Mykolaiv": "Mikolayiv",            # mˈIkəlˌAv ("MY-kuh-lyve") -> mˈɪkəlˌAɪv
    "Newsom": "Newsum",                 # nˈuzɑm ("NOO-zahm") -> nˈuzʌm
    "Aarau": "Ah-row",                  # ˈɑɹɹW -> ˌɑɹˈO
}


_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
         "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
         "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
         "eighty", "ninety"]


def _spell_under_1000(n):
    if n < 20:
        return _ONES[n]
    if n < 100:
        rest = n % 10
        return _TENS[n // 10] + (f" {_ONES[rest]}" if rest else "")
    rest = n % 100
    return f"{_ONES[n // 100]} hundred" + (f" {_spell_under_1000(rest)}" if rest else "")


def _spell_integer(text):
    """"400,000" -> "four hundred thousand". Falls back to the input on anything
    unexpected, so a parsing surprise never corrupts the script."""
    try:
        n = int(text.replace(",", ""))
    except ValueError:
        return text
    if n >= 1_000_000_000:
        return text                      # already handled by the billion rules
    parts = []
    for scale, word in ((1_000_000, "million"), (1_000, "thousand")):
        if n >= scale:
            parts.append(f"{_spell_under_1000(n // scale)} {word}")
            n %= scale
    if n or not parts:
        parts.append(_spell_under_1000(n))
    return " ".join(parts)


# Roman numerals Kokoro reads letter by letter. "World War II" came out as
# "world war eye eye" in EP376 - the listener flagged it. Only expanded where the
# numeral is unambiguous: after "World War", and after a regnal/papal title.
# A bare "II" is left alone, because "Section II" is not "Section the Second"
# and "I" is far more often the pronoun.
_ROMAN_WORD = {"I": "One", "II": "Two", "III": "Three"}
_ROMAN_ORDINAL = {
    "I": "the First", "II": "the Second", "III": "the Third", "IV": "the Fourth",
    "V": "the Fifth", "VI": "the Sixth", "VII": "the Seventh", "VIII": "the Eighth",
    "IX": "the Ninth", "X": "the Tenth", "XI": "the Eleventh", "XII": "the Twelfth",
    "XIII": "the Thirteenth", "XIV": "the Fourteenth", "XV": "the Fifteenth",
    "XVI": "the Sixteenth", "XVII": "the Seventeenth", "XVIII": "the Eighteenth",
    "XIX": "the Nineteenth", "XX": "the Twentieth",
}
_REGNAL_TITLES = (r"Pope|King|Queen|Emperor|Empress|Tsar|Czar|Sultan|Prince|"
                  r"Princess|Duke|Elizabeth|Charles|Louis|Henry|George|William|"
                  r"Philip|Benedict|Francis|John Paul|Leo|Richard|Edward|James")


def _expand_roman_numerals(text):
    import re
    text = re.sub(r'\b(World War)\s+(I{1,3})\b',
                  lambda m: f"{m.group(1)} {_ROMAN_WORD[m.group(2)]}", text)
    text = re.sub(rf'\b({_REGNAL_TITLES})\s+([IVX]{{1,5}})\b',
                  lambda m: (f"{m.group(1)} {_ROMAN_ORDINAL[m.group(2)]}"
                             if m.group(2) in _ROMAN_ORDINAL else m.group(0)), text)
    return text


def _preprocess_for_tts(text, respell=True):
    import re
    text = _expand_roman_numerals(text)
    # respell=False for remote backends: the AI expansion and
    # PRONUNCIATION_FIXES below are tuned to Kokoro's espeak phonemes.
    # Neural voices read standard orthography correctly and would say the
    # respelled form literally ("Loss Angeliss").
    if respell:
        # Expand "AI" to "A.I." to prevent "eye" pronunciation
        text = re.sub(r'\bAI\b', 'A.I.', text)

    # "GLP-1" must be rewritten before the abbr_map turns GLP into "G.L.P." -
    # under the remote voice that came out as "G dot L P dash one" (flagged on
    # 2026-09-30). Spaced letters plus a word numeral read correctly on both
    # backends. Handles "GLP-1", "GLP 1", "GLP1" and plurals.
    text = re.sub(r'\bGLP[-\s]?1(s?)\b',
                  lambda m: 'G L P one' + ('s' if m.group(1) else ''), text)

    # Expand common abbreviations
    abbr_map = {
        'ECB': 'E.C.B.', 'FTC': 'F.T.C.', 'FDA': 'F.D.A.',
        'GLP': 'G.L.P.', 'IMF': 'I.M.F.', 'IPO': 'I.P.O.',
        'NMPA': 'N.M.P.A.', 'PCSK': 'P.C.S.K.',
        'USMCA': 'U.S.M.C.A.', 'NAFTA': 'NAFTA',
        'CMS': 'C.M.S.', 'HECMs': 'HECMs',
        'KPMG': 'K.P.M.G.', 'LLM': 'L.L.M.',
        'DEXA': 'DEXA', 'ABLE': 'ABLE',
        'FIRE': 'FIRE', 'ETF': 'E.T.F.',
        'FHA': 'F.H.A.', 'ICE': 'ICE',
        'SCOTUS': 'SCOTUS', 'NATO': 'NATO',
    }
    for abbr, expanded in abbr_map.items():
        # The remote neural voice reads the dotted forms literally ("F dot D
        # dot A"), as flagged on GLP-1. Spaced letters are unambiguous there;
        # Kokoro gets the dotted forms that espeak handles correctly.
        if not respell:
            expanded = expanded.replace('.', ' ').strip()
        text = re.sub(r'\b' + abbr + r'\b', expanded, text)

    # Pronunciation respellings. Longest first so "Houthis" is not left as
    # "Hoothees" + stray "s" by an earlier "Houthi" match.
    if respell:
        for term in sorted(PRONUNCIATION_FIXES, key=len, reverse=True):
            text = re.sub(r'\b' + re.escape(term) + r'\b',
                          PRONUNCIATION_FIXES[term], text)

    # Dollar amounts: $20 billion -> 20 billion dollars
    text = re.sub(r'\$(\d[\d,.]*)\s*(billion|million|trillion)', r'\1 \2 dollars', text)
    text = re.sub(r'\$(\d[\d,.]*)', r'\1 dollars', text)

    # Percentages: 17% -> 17 percent
    text = re.sub(r'(\d+\.?\d*)%', r'\1 percent', text)

    # Remove parenthetical stock tickers: (NasdaqGS:OMDA)
    text = re.sub(r'\((?:Nasdaq|NYSE|NasdaqGS)[^)]*\)', '', text)

    # Remove source/paywall prefixes
    text = re.sub(r'\bSTAT\+[:\s]*', '', text)
    text = re.sub(r'\bExclusive[:\s]*', '', text, flags=re.IGNORECASE)

    # Large numbers with commas: $10,000,000,000 -> 10 billion dollars
    text = re.sub(r'\$(\d{1,3}),000,000,000\b', r'\1 billion dollars', text)
    text = re.sub(r'\$(\d{1,3}),000,000\b', r'\1 million dollars', text)
    text = re.sub(r'(\d{1,3}),000,000,000\b', r'\1 billion', text)
    text = re.sub(r'(\d{1,3}),000,000\b', r'\1 million', text)

    # Comma-grouped thousands. The rules above only cover millions and billions,
    # so "400,000 students", "5,794 cases" and "2,000 robots" reached Kokoro with
    # their commas intact - 38 of 900 shipped segments carried one. The model is
    # asked to spell numbers out and mostly does; this is the deterministic
    # backstop for the rest, in the same spirit as _repair_source_names.
    text = re.sub(r'\b\d{1,3}(?:,\d{3})+\b', lambda m: _spell_integer(m.group(0)), text)

    # Web addresses. A listener cannot act on a spelled-out path, and Kokoro
    # renders "www.twitch.tv/settings/security" as a run of "dot" and "slash".
    # Keep the domain, which is the only part that carries meaning aloud.
    text = re.sub(r'\b(?:https?://)?(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)'
                  r'(?:/[^\s,;)]*)?', lambda m: m.group(1), text, flags=re.I)

    # Defanged indicators from security feeds: "213[.]139[.]77[.]109" would be
    # read out bracket by bracket. Restore the dots, then speak them.
    text = re.sub(r'\[\.\]', '.', text)
    text = re.sub(r'\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b',
                  r'\1 dot \2 dot \3 dot \4', text)
    text = re.sub(r'\[:\]', ':', text)

    # Remove square brackets around source names
    text = re.sub(r'\[([^\]]{2,40})\]', r'\1', text)

    # Remove RSS boilerplate
    text = re.sub(r'The post .{10,80} appeared first on .{5,40}\.?', '', text)

    # Remove URLs
    text = re.sub(r'https?://\S+', '', text)

    return text


import threading
import queue

_kokoro_pool = None
_kokoro_pool_lock = threading.Lock()


def _get_kokoro_pool(size=2):
    global _kokoro_pool
    if _kokoro_pool is None:
        with _kokoro_pool_lock:
            if _kokoro_pool is None:
                from kokoro import KPipeline
                _kokoro_pool = queue.Queue()
                for _ in range(size):
                    _kokoro_pool.put(KPipeline(lang_code="a"))
    return _kokoro_pool


# Written only by `assemble_chapter`, so matching it here cannot capture prose.
_TOPIC_HEADER_RE = re.compile(r"^(?:Now|And now|Next),?\s+in\b.{0,60}$", re.I)


def _is_topic_header(paragraph):
    """The spoken chapter opener, which must survive the length filter."""
    return bool(_TOPIC_HEADER_RE.match(paragraph.strip()))


def _generate_segment_kokoro(text, output_path, voice=VOICE, story_pause_ms=0):
    """Generate audio with sentence-level timestamps.

    Returns list of {text, start_ms, end_ms, phonemes} for each sentence.
    """
    text = _preprocess_for_tts(text)
    pool = _get_kokoro_pool()
    pipeline = pool.get()
    try:
        if story_pause_ms > 0:
            # The 30-character floor drops nav fragments left by chapter
            # assembly, but it was also eating the spoken topic header. Measured
            # 2026-09-04: 27 of 37 headers are 30 characters or shorter, so
            # "Now, in Technology." (19), "Now, in US News." (16) and
            # "Now, in Finance." (16) were never spoken - the listener heard one
            # story run straight into the next with no transition at all, which
            # is exactly what the listener reported. Only long labels like
            # "Now, in G.L.P.-1 & Weight Loss." (31 after expansion) survived.
            #
            # Keep a header regardless of length. It is unambiguous: chapter
            # assembly is the only thing that writes this opener.
            paragraphs = [p.strip() for p in re.split(r'\n', text)
                          if p.strip() and (len(p.strip()) > 30 or _is_topic_header(p.strip()))]
        else:
            paragraphs = [text]

        segment_audios = []
        sentence_timestamps = []
        current_ms = 0

        # The paragraph index is recorded per sentence because it is the only
        # EXACT link back to which story is being spoken. The UI used to rebuild
        # that link by fuzzy-matching sentence vocabulary against story titles,
        # which mis-assigned whole stories: a story stayed highlighted while the
        # next one played, and pressing play on one story jumped two stories up.
        for para_idx, para in enumerate(paragraphs):
            para_audio = []
            for graphemes, phonemes, audio in pipeline(para, voice=voice):
                duration_ms = int(len(audio) / 24000 * 1000)
                sentence_timestamps.append({
                    "text": graphemes,
                    "phonemes": phonemes,
                    "para": para_idx,
                    "start_ms": current_ms,
                    "end_ms": current_ms + duration_ms,
                })
                current_ms += duration_ms
                para_audio.append(audio)
            if para_audio:
                segment_audios.append(np.concatenate(para_audio))
                if story_pause_ms > 0:
                    current_ms += story_pause_ms

        if not segment_audios:
            raise RuntimeError("Kokoro generated no audio")

        if story_pause_ms > 0 and len(segment_audios) > 1:
            silence = np.zeros(int(24000 * story_pause_ms / 1000))
            parts = []
            for i, seg in enumerate(segment_audios):
                if i > 0:
                    parts.append(silence)
                parts.append(seg)
            combined = np.concatenate(parts)
        else:
            combined = np.concatenate(segment_audios)

        wav_path = output_path.replace(".mp3", ".wav")
        sf.write(wav_path, combined, 24000)

        audio_seg = AudioSegment.from_wav(wav_path)
        audio_seg.export(output_path, format="mp3", bitrate="128k")
        os.remove(wav_path)

        return sentence_timestamps
    finally:
        pool.put(pipeline)


# ---------------------------------------------------------------------------
# TTS providers
#
# Kokoro is local, free and offline - the floor every other provider falls
# back to. `edge` (edge-tts, Microsoft Edge neural voices) is free and better
# sounding but unofficial; `gemini` (Gemini API TTS) is paid (~$0.90/audio-hr
# standard) and needs GEMINI_API_KEY. TTS_BACKEND picks the primary; ANY remote
# failure falls back to Kokoro for that segment, so a broken endpoint can never
# cost an episode.
#
# Every provider returns the same contract as _generate_segment_kokoro: a list
# of {text, para, start_ms, end_ms} per sentence. The para index is the exact
# story link the slicer and the synced transcript both depend on.
# ---------------------------------------------------------------------------

TTS_BACKEND = os.getenv("TTS_BACKEND", "edge").lower()
EDGE_VOICE_DEFAULT = os.getenv("EDGE_VOICE", "en-US-AvaNeural")
EDGE_RATE = os.getenv("EDGE_RATE", "+0%")      # e.g. "-5%" slows delivery
EDGE_PITCH = os.getenv("EDGE_PITCH", "+0Hz")   # e.g. "-2Hz" lowers pitch
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_TTS_MODEL = os.getenv("GEMINI_TTS_MODEL", "gemini-2.5-flash-tts")
GEMINI_TTS_VOICE_DEFAULT = os.getenv("GEMINI_TTS_VOICE", "Kore")
GEMINI_TTS_STYLE = os.getenv(
    "GEMINI_TTS_STYLE",
    "Read this as a calm, clear news podcast narrator. Steady pace, no "
    "dramatization.")

# Edge outage circuit breaker. Measured 2026-10-12: Microsoft cut the old
# speech.platform.bing.com endpoint (edge-tts #490, still unfixed) and every
# segment paid a ~10s failed handshake before the Kokoro fallback - ~8-10min
# of dead time per run, and any future outage repeats it. After a failure,
# skip Edge for this cooldown, then probe again once; a working attempt
# clears the breaker, so an upstream fix restores the voice with no deploy.
_EDGE_COOLDOWN_S = 1800.0
_edge_down_until = 0.0


def _edge_available():
    return _time.time() >= _edge_down_until


def _remote_voice(user, backend):
    """Per-user override column first, then the env default."""
    if backend not in ("edge", "gemini"):
        return None
    col = getattr(user, f"{backend}_voice", None) if user else None
    return col or (GEMINI_TTS_VOICE_DEFAULT if backend == "gemini"
                   else EDGE_VOICE_DEFAULT)


def _edge_tuning(user):
    """Effective (rate, pitch): per-user column overrides, else env defaults."""
    rate = (getattr(user, "edge_rate", None) if user else None) or EDGE_RATE
    pitch = (getattr(user, "edge_pitch", None) if user else None) or EDGE_PITCH
    return rate, pitch


def _remote_voice_key(user, backend):
    """Cache-key form of the remote voice: the name plus tuning when it is
    non-default, so changing EDGE_RATE/EDGE_PITCH cannot serve stale audio."""
    voice = _remote_voice(user, backend)
    if not voice:
        return None
    if backend == "edge":
        rate, pitch = _edge_tuning(user)
        if rate != "+0%" or pitch != "+0Hz":
            return f"{voice}@{rate},{pitch}"
    return voice


async def _edge_synth_paragraph(text, voice, rate="+0%", pitch="+0Hz"):
    """One Communicate stream: MP3 bytes + SentenceBoundary timings (100ns).

    Bounded timeouts: a hung endpoint must not stall a chapter - the caller
    falls back to Kokoro on any exception."""
    import edge_tts
    chunks, bounds = [], []
    stream = edge_tts.Communicate(
        text, voice, rate=rate, pitch=pitch,
        connect_timeout=15, receive_timeout=60).stream()
    async for ch in stream:
        if ch["type"] == "audio":
            chunks.append(ch["data"])
        elif ch["type"] == "SentenceBoundary":
            bounds.append({"text": ch["text"],
                           "offset_ms": ch["offset"] / 1e4,
                           "dur_ms": ch["duration"] / 1e4})
    return b"".join(chunks), bounds


def _generate_segment_edge(text, output_path, voice, story_pause_ms=0,
                           rate=None, pitch=None):
    """Edge neural voices via edge-tts. One stream per paragraph so the para
    index survives, with SentenceBoundary events carrying exact timing."""
    import asyncio
    import io

    rate = rate or EDGE_RATE
    pitch = pitch or EDGE_PITCH
    text = _preprocess_for_tts(text, respell=False)
    if story_pause_ms > 0:
        paragraphs = [p.strip() for p in re.split(r'\n', text)
                      if p.strip() and (len(p.strip()) > 30
                                        or _is_topic_header(p.strip()))]
    else:
        paragraphs = [text]

    combined = AudioSegment.empty()
    timestamps = []
    current_ms = 0
    for para_idx, para in enumerate(paragraphs):
        audio_bytes, bounds = asyncio.run(
            _edge_synth_paragraph(para, voice, rate=rate, pitch=pitch))
        if not audio_bytes:
            raise RuntimeError("edge-tts returned no audio")
        seg = AudioSegment.from_mp3(io.BytesIO(audio_bytes))
        for b in bounds:
            timestamps.append({
                "text": b["text"], "para": para_idx,
                "start_ms": int(current_ms + b["offset_ms"]),
                "end_ms": int(current_ms + b["offset_ms"] + b["dur_ms"]),
            })
        combined += seg
        current_ms += len(seg)
        if story_pause_ms > 0 and para_idx < len(paragraphs) - 1:
            combined += AudioSegment.silent(duration=story_pause_ms)
            current_ms += story_pause_ms

    if len(combined) == 0:
        raise RuntimeError("edge-tts produced empty audio")
    combined.export(output_path, format="mp3", bitrate="128k")
    return timestamps


def _gemini_tts_pcm(text, voice):
    """One sentence of LINEAR16 PCM (24kHz mono) from the Gemini API."""
    import base64
    import requests
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{GEMINI_TTS_MODEL}:generateContent")
    payload = {
        "contents": [{"parts": [{"text": f"{GEMINI_TTS_STYLE}\n{text}"}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {
                "prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    r = requests.post(url, params={"key": GEMINI_API_KEY}, json=payload,
                      timeout=120)
    r.raise_for_status()
    part = r.json()["candidates"][0]["content"]["parts"][0]
    return base64.b64decode(part["inlineData"]["data"])


def _generate_segment_gemini(text, output_path, voice, story_pause_ms=0):
    """Gemini TTS, one call per sentence: exact timestamps, no drift, and a
    style prompt per call. Costs ~$0.90/audio-hour standard - the Batch API
    halves it but does not fit the feed's latency."""
    text = _preprocess_for_tts(text, respell=False)
    if story_pause_ms > 0:
        paragraphs = [p.strip() for p in re.split(r'\n', text)
                      if p.strip() and (len(p.strip()) > 30
                                        or _is_topic_header(p.strip()))]
    else:
        paragraphs = [text]

    combined = AudioSegment.empty()
    timestamps = []
    current_ms = 0
    for para_idx, para in enumerate(paragraphs):
        sentences = [s for s in re.split(r'(?<=[.!?])\s+', para) if s.strip()]
        for sent in sentences:
            pcm = _gemini_tts_pcm(sent, voice)
            seg = AudioSegment(data=pcm, sample_width=2,
                               frame_rate=24000, channels=1)
            timestamps.append({
                "text": sent, "para": para_idx,
                "start_ms": current_ms,
                "end_ms": current_ms + len(seg),
            })
            combined += seg
            current_ms += len(seg)
        if story_pause_ms > 0 and para_idx < len(paragraphs) - 1:
            combined += AudioSegment.silent(duration=story_pause_ms)
            current_ms += story_pause_ms

    if len(combined) == 0:
        raise RuntimeError("gemini tts produced empty audio")
    combined.export(output_path, format="mp3", bitrate="128k")
    return timestamps


def _generate_segment(text, output_path, voice=VOICE, story_pause_ms=0,
                      remote_voice=None, edge_rate=None, edge_pitch=None):
    """Dispatch on TTS_BACKEND; any remote failure falls back to Kokoro."""
    global _edge_down_until
    if TTS_BACKEND == "edge":
        if not _edge_available():
            return _generate_segment_kokoro(
                text, output_path, voice, story_pause_ms=story_pause_ms)
        try:
            return _generate_segment_edge(
                text, output_path, remote_voice or EDGE_VOICE_DEFAULT,
                story_pause_ms, rate=edge_rate, pitch=edge_pitch)
        except Exception as e:
            _edge_down_until = _time.time() + _EDGE_COOLDOWN_S
            log(f"[TTS] edge failed ({type(e).__name__}: {e}); "
                f"kokoro for {_EDGE_COOLDOWN_S / 60:.0f}min, then one probe")
    elif TTS_BACKEND == "gemini":
        if not GEMINI_API_KEY:
            log("[TTS] TTS_BACKEND=gemini but GEMINI_API_KEY unset; "
                "using kokoro")
        else:
            try:
                return _generate_segment_gemini(
                    text, output_path, remote_voice or GEMINI_TTS_VOICE_DEFAULT,
                    story_pause_ms)
            except Exception as e:
                log(f"[TTS] gemini failed ({type(e).__name__}: {e}); "
                    f"falling back to kokoro")
    elif TTS_BACKEND != "kokoro":
        log(f"[TTS] unknown TTS_BACKEND={TTS_BACKEND!r}; using kokoro")
    return _generate_segment_kokoro(text, output_path, voice,
                                    story_pause_ms=story_pause_ms)


def _generate_chapter(i, chapter, episode_dir, voice, story_pause_ms=0,
                      remote_voice=None, edge_rate=None, edge_pitch=None):
    mp3_path = os.path.join(episode_dir, f"chapter_{i:02d}.mp3")
    topic = chapter.get("topic", "")
    pause = story_pause_ms if topic not in ("intro", "signoff") else 0
    timestamps = _generate_segment(chapter["script"], mp3_path, voice,
                                   story_pause_ms=pause,
                                   remote_voice=remote_voice,
                                   edge_rate=edge_rate, edge_pitch=edge_pitch)
    return i, mp3_path, timestamps


def generate_audio(user_id, episode_date, voice=None):
    if voice is None:
        voice = VOICE

    session = get_session()
    try:
        episode = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.date == episode_date,
        ).order_by(Episode.id.desc()).first()

        if not episode or not episode.script:
            return None

        script_data = json.loads(episode.script) if isinstance(episode.script, str) else episode.script
        chapters = script_data.get("chapters", [])
        if not chapters:
            return None

        seq = getattr(episode, 'sequence', 0) or 0
        episode_dir = os.path.join(EPISODES_DIR, str(user_id), f"{episode_date}-{seq}")
        os.makedirs(episode_dir, exist_ok=True)

        total_chapters = len(chapters)
        completed = 0
        chapter_files = {}

        story_pause_ms = 1000
        remote_voice = None
        edge_rate = edge_pitch = None
        try:
            user = session.query(User).get(user_id)
            story_pause_ms = getattr(user, 'story_pause_ms', 1000) or 1000
            remote_voice = _remote_voice(user, TTS_BACKEND)
            edge_rate, edge_pitch = _edge_tuning(user)
        except Exception:
            pass

        prog.update(user_id, episode_date, "tts",
                    f"Generating audio: {total_chapters} chapters ({TTS_WORKERS} parallel)...", 0)

        chapter_timestamps = {}
        with ThreadPoolExecutor(max_workers=TTS_WORKERS) as executor:
            futures = {}
            for i, chapter in enumerate(chapters):
                future = executor.submit(_generate_chapter, i, chapter,
                                         episode_dir, voice, story_pause_ms,
                                         remote_voice=remote_voice,
                                         edge_rate=edge_rate,
                                         edge_pitch=edge_pitch)
                futures[future] = i

            for future in as_completed(futures):
                i = futures[future]
                try:
                    idx, mp3_path, timestamps = future.result()
                    chapter_files[idx] = mp3_path
                    chapter_timestamps[idx] = timestamps
                    completed += 1
                    pct = int((completed / total_chapters) * 100)
                    prog.update(user_id, episode_date, "tts",
                                f"Generated {completed}/{total_chapters} chapters", pct)
                except Exception as e:
                    print(f"TTS error on chapter {i}: {e}")
                    raise

        # Stitch in order with sentence timestamps
        combined = AudioSegment.empty()
        chapter_markers = []
        all_sentences = []
        current_ms = 0

        for i in range(total_chapters):
            mp3_path = chapter_files[i]
            segment = AudioSegment.from_mp3(mp3_path)

            if i > 0:
                pause = AudioSegment.silent(duration=1500)
                combined += pause
                current_ms += 1500

            chapter_markers.append({
                "title": chapters[i]["title"],
                "start_time_ms": current_ms,
                "topic": chapters[i].get("topic", ""),
            })

            # Adjust chapter-relative timestamps to episode-absolute
            for ts in chapter_timestamps.get(i, []):
                all_sentences.append({
                    "text": ts["text"],
                    "start_ms": current_ms + ts["start_ms"],
                    "end_ms": current_ms + ts["end_ms"],
                    "chapter": i,
                    "para": ts.get("para", 0),
                })

            combined += segment
            current_ms += len(segment)
            os.remove(mp3_path)

        final_path = os.path.join(episode_dir, "episode.mp3")
        combined.export(final_path, format="mp3", bitrate="128k")

        episode.audio_path = final_path
        episode.duration_seconds = int(len(combined) / 1000)
        episode.chapters = chapter_markers
        episode.status = EpisodeStatus.AUDIO_READY

        # Store sentence timestamps for synced playback
        script_data["sentence_timestamps"] = all_sentences
        episode.script = json.dumps(script_data)

        session.commit()

        prog.update(user_id, episode_date, "tts_done",
                    f"Audio ready: {episode.duration_seconds // 60}m {episode.duration_seconds % 60}s", 100)

        return final_path
    except Exception as e:
        episode.status = EpisodeStatus.FAILED
        episode.error_message = str(e)
        session.commit()
        raise
    finally:
        session.close()
