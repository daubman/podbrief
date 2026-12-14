#!/usr/bin/env python3
"""Audit how Kokoro will pronounce the proper nouns in recent segments.

Run inside the container (scripts/ is not a mounted volume, so copy it in):
    scp scripts/check_pronunciations.py 192.0.2.10:/tmp/
    ssh 192.0.2.10 "docker cp /tmp/check_pronunciations.py podbrief-podbrief-1:/tmp/ \
        && docker exec podbrief-podbrief-1 python3 /tmp/check_pronunciations.py 40"

Prints the most frequent capitalised tokens with the phonemes Kokoro will
actually produce, so a wrong one can be spotted and added to
PRONUNCIATION_FIXES in pipeline/tts.py.

IMPORTANT: build the G2P with the espeak fallback, exactly as KPipeline does.
Without it every name outside misaki's lexicon comes back with a "?" marker and
the output looks catastrophically broken - "Spotify", "Putin" and "Brian" all
appear unpronounceable, which they are not. The fallback is what production
uses; anything else measures a system you do not ship.

Judging the output: espeak is usually right for English names. The failures are
non-English names, and English words where a consonant is swallowed - the real
one this found was "Bloomberg" -> blˈumɜɹɡ, dropping the b entirely.
"""
import re
import sys
from collections import Counter

sys.path.insert(0, "/app")

from misaki import en, espeak  # noqa: E402

from models.db import StorySegment, get_session  # noqa: E402
from pipeline.tts import PRONUNCIATION_FIXES, _preprocess_for_tts  # noqa: E402

LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else 80
MIN_FREQ = 3


def main():
    g2p = en.G2P(trf=False, british=False,
                 fallback=espeak.EspeakFallback(british=False))

    def phonemes(text):
        out = g2p(text)
        return out[0] if isinstance(out, tuple) else out

    session = get_session()
    try:
        rows = session.query(StorySegment).order_by(
            StorySegment.id.desc()).limit(3000).all()
    finally:
        session.close()

    counts = Counter()
    for row in rows:
        if not row.text:
            continue
        # Count what TTS will SEE, so existing fixes are already applied and do
        # not show up as problems again.
        for match in re.finditer(r"\b[A-Z][a-zA-Z'\-]{2,}\b", _preprocess_for_tts(row.text)):
            counts[match.group(0)] += 1

    substitutions = set()
    for value in PRONUNCIATION_FIXES.values():
        substitutions.update(value.split())

    print(f"segments scanned: {len(rows)}   distinct tokens: {len(counts)}")
    print(f"showing the {LIMIT} most frequent (freq >= {MIN_FREQ})\n")
    print(f"{'FREQ':>5}  {'TOKEN':22s} PHONEMES")
    print("-" * 72)
    shown = 0
    for token, count in counts.most_common():
        if count < MIN_FREQ or shown >= LIMIT:
            continue
        mark = " (respelling)" if token in substitutions else ""
        print(f"{count:5d}  {token:22s} {phonemes(token)}{mark}")
        shown += 1


if __name__ == "__main__":
    main()
