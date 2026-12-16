"""Speak one line with the speech model in this checkout, with no network.

The preloaded-zip job unpacks Spasht-Portable-Speech-Windows.zip, points this
checkout's data/models at the unpacked ZIP's own model folder, and runs this.
So the model being loaded is the ZIP's, the code making the audio is the app's
own tts module, and HF_HUB_OFFLINE=1 turns a missing file into a failure
instead of a download.

It exits 0 only when real audio came out: at least one piece, more than half a
second of sound, and a file big enough to be audio and not just a header.  A
model that loads but produces nothing is the failure this exists for: his first
run said "The audio could not be generated: only 0-dimensional arrays can be
converted to Python scalars", and a check that only asked whether the folder
exists would have passed while Listen was broken.

    python tools/offline_speech_check.py C:\\tmp\\preloaded\\speech\\spoken.wav
"""

from __future__ import annotations

import sys
import wave
from pathlib import Path

# A script in tools/ starts with tools/ on sys.path, not the repository root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# A Hindi sentence, because Hindi is the reason this app exists and the model
# has to reach its Devanagari path, not only its Latin one.
SENTENCE = "नमस्ते। यह आवाज़ इसी कंप्यूटर पर बनी है।"
VOICE = "Meera"
LANGUAGE = "hi"

LEAST_SECONDS = 0.5
MOST_SECONDS = 60.0
LEAST_BYTES = 20000


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    out = Path(argv[0]) if argv else Path("spoken.wav")

    from pdf_to_accessible_docx import paths, tts

    paths.bootstrap()
    print("portable: %s" % paths.is_portable())
    print("data folder: %s" % paths.data_dir())
    print("model folder: %s" % tts.model_folder())
    if not tts.model_installed():
        print("the app does not see the speech model, so Listen would download it")
        return 2

    rendered = tts.Engine().render(SENTENCE, str(out), voice=VOICE, language=LANGUAGE)
    if rendered.cancelled:
        print("the run was cancelled")
        return 3

    with wave.open(str(out), "rb") as handle:
        frames = handle.getnframes()
        rate = handle.getframerate() or 1
    seconds = frames / float(rate)
    size = out.stat().st_size
    print("pieces: %d, frames: %d, rate: %d, seconds: %.2f, bytes: %d"
          % (rendered.pieces, frames, rate, seconds, size))

    if rendered.pieces < 1 or frames <= 0 or size < LEAST_BYTES:
        print("no real audio came out of the model")
        return 4
    if not LEAST_SECONDS <= seconds <= MOST_SECONDS:
        print("%.2f seconds is not a plausible length for that sentence" % seconds)
        return 5
    print("the model spoke the line with no network")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
