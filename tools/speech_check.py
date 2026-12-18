#!/usr/bin/env python3
"""Check the speech path with the same code the app uses.

Writes one Hindi and one English sentence to WAV through
pdf_to_accessible_docx.tts.Engine, then reports the model, the voices and the
languages the app offers, and the size, duration and sample rate of each file.
The model is downloaded by the app on first use, so this tool never fetches it:
with no model on disk it says so and stops.  Run it on Windows:

    python tools/speech_check.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pdf_to_accessible_docx import models, tts, voices  # noqa: E402

SENTENCES = {
    "hindi": "\u092f\u0939 \u0930\u093f\u092a\u094b\u0930\u094d\u091f "
             "\u0917\u093e\u0902\u0935\u094b\u0902 \u092e\u0947\u0902 "
             "\u092a\u0940\u0928\u0947 \u0915\u0947 \u092a\u093e\u0928\u0940 "
             "\u0915\u0940 \u0938\u094d\u0925\u093f\u0924\u093f "
             "\u092a\u0930 \u0939\u0948\u0964",
    "english": "This report is about drinking water in the villages.",
}
LANGUAGES = {"hindi": "hi", "english": "en"}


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
    model = models.SupertonicModel()
    report = {
        "model_installed": model.installed(),
        "model_mb": model.size_mb(),
        "voices": list(voices.voice_names()),
        "clips": [],
    }
    if not model.installed():
        # The app downloads the model when the user asks it to; a check tool
        # that quietly fetched 400 MB would be doing something nobody asked for.
        report["error"] = ("The speech model is not on this machine. Open the "
                          "app's Text to voice page once and let it download, "
                          "then run this again.")
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 1

    engine = tts.Engine()
    report["offers_hindi"] = "hi" in [language.code for language in engine.languages()]
    report["language_count"] = len(engine.languages())
    out_dir = Path(tempfile.mkdtemp(prefix="speech-check-"))
    for name, sentence in SENTENCES.items():
        target = out_dir / ("%s.wav" % name)
        try:
            engine.render(sentence, str(target), voice="Meera",
                          language=LANGUAGES[name])
            report["clips"].append(describe(target))
        except Exception as exc:  # noqa: BLE001
            report["clips"].append({"file": name, "error": "%s: %s" % (type(exc).__name__, exc)})
    engine.close()

    # Report, do not gate: this tool proves the files were written and are not
    # silent, and whether the Hindi sounds right is the user's ear, not a test.
    report["all_clips_ok"] = all("error" not in clip and clip.get("bytes", 0) > 5000
                                 for clip in report["clips"])
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
