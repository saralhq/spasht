#!/usr/bin/env python3
"""Check the speech path on Windows with the same code the app uses.

Writes one Hindi and one English sentence to WAV through
pdf_to_accessible_docx.tts.SapiSpeaker, then reports the voices Windows offers
and the size, duration and sample rate of each file.  Run it on Windows:

    python tools/speech_check.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pdf_to_accessible_docx import tts  # noqa: E402

SENTENCES = {
    "hindi": "\u092f\u0939 \u0930\u093f\u092a\u094b\u0930\u094d\u091f "
             "\u0917\u093e\u0902\u0935\u094b\u0902 \u092e\u0947\u0902 "
             "\u092a\u0940\u0928\u0947 \u0915\u0947 \u092a\u093e\u0928\u0940 "
             "\u0915\u0940 \u0938\u094d\u0925\u093f\u0924\u093f "
             "\u092a\u0930 \u0939\u0948\u0964",
    "english": "This report is about drinking water in the villages.",
}


def describe(path: Path) -> dict:
    with wave.open(str(path), "rb") as handle:
        frames = handle.getnframes()
        rate = handle.getframerate()
        return {
            "file": path.name,
            "bytes": path.stat().st_size,
            "seconds": round(frames / float(rate), 2),
            "sample_rate": rate,
            "channels": handle.getnchannels(),
        }


def main() -> int:
    speaker = tts.default_speaker()
    report = {"engine": speaker.description, "available": speaker.available,
              "voices": speaker.voices(), "clips": []}
    if not speaker.available:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 1

    out_dir = Path(tempfile.mkdtemp(prefix="speech-check-"))
    for name, sentence in SENTENCES.items():
        target = out_dir / ("%s.wav" % name)
        try:
            speaker.save_wav(sentence, target)
            report["clips"].append(describe(target))
        except Exception as exc:  # noqa: BLE001
            report["clips"].append({"file": name, "error": "%s: %s" % (type(exc).__name__, exc)})

    # Report, do not gate: a missing Hindi voice is information, not a build
    # failure, and the app tells the user the same thing.
    report["all_clips_ok"] = all("error" not in clip and clip.get("bytes", 0) > 5000
                                 for clip in report["clips"])
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
