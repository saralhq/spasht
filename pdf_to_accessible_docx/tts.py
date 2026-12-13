"""Speech: Supertonic 3, on this computer, in pieces, never in one gulp.

There is one engine and there is no fallback behind it.  The Windows speech
engine (SAPI) and Phonon are gone: everything the user hears comes from the
Supertonic model, which the app downloads once and keeps.

Two things about a whole textbook shape this module:

* The text is cut into small pieces and rendered one piece at a time.  One pass
  over a book would fill memory and pin the processor for minutes; pieces mean
  the first audio arrives in seconds, and cancelling stops within a piece
  rather than at the end of the book.
* The pieces are appended into one output file as they are made, so the whole
  book is never held in memory.  Each piece is also written as its own small
  WAV, because that is what the page plays while the rest is still being
  written: the play queue is filled as the pieces arrive.

The language's name is never written here.  It comes from the model's own
metadata (see languages.py), and the model's voice names are the internal
presets in voices.py, which are never shown to anyone.
"""

from __future__ import annotations

import re
import wave
from dataclasses import dataclass, field
from pathlib import Path

from . import languages as languages_module
from . import paths, voices

# The model this app ships with, and where it keeps it.
MODEL_NAME = "supertonic-3"
MODEL_FOLDER = "supertonic"
MODEL_TITLE = "Supertonic 3"

# How much text one piece holds.  Big enough that the model has a sentence to
# work with, small enough that a piece takes a second or two and cancelling is
# prompt.
MAX_PIECE_CHARS = 600

MODEL_MISSING_TEXT = "Model not found. Download %s to generate audio." % MODEL_TITLE


class SpeechError(RuntimeError):
    """A speech failure that already carries the sentence to show the user."""


def model_folder() -> Path:
    """The folder this app keeps the speech model in."""
    return paths.models_dir() / MODEL_FOLDER


def model_installed() -> bool:
    """True when every file the engine needs is really there.

    A half-downloaded model must never look installed, so this asks for the
    same files the engine asks for, not just for the folder.
    """
    folder = model_folder()
    try:
        from supertonic.loader import has_all_onnx_modules

        # The model folder, not its onnx folder: the library's own list of
        # files already begins with "onnx/", so handing it the onnx folder
        # makes it look for onnx/onnx/duration_predictor.onnx and a complete
        # model reads as missing.
        if not has_all_onnx_modules(folder):
            return False
        return (folder / "onnx" / "tts.json").exists() and any(
            (folder / "voice_styles").glob("*.json"))
    except Exception:
        return False


# --------------------------------------------------------------------------
# Cutting the text up


_SENTENCE_END = re.compile(r"(?<=[.!?।॥])\s+|\n+")


def pieces(text: str, limit: int = MAX_PIECE_CHARS) -> list[str]:
    """The text as pieces the engine can take one at a time.

    Sentences first, so a piece never starts in the middle of one; then any
    sentence still too long is broken at spaces.  Nothing is dropped, and the
    pieces joined back together are the text that was given.
    """
    text = (text or "").strip()
    if not text:
        return []
    found: list[str] = []
    for block in _SENTENCE_END.split(text):
        block = block.strip()
        if not block:
            continue
        while len(block) > limit:
            cut = block.rfind(" ", 0, limit)
            if cut <= 0:
                cut = limit
            found.append(block[:cut].strip())
            block = block[cut:].strip()
        if block:
            found.append(block)
    return found


def _one_number(value, default=0.0):
    """One number out of whatever the model returned.

    The model hands back numpy values, and a value that looks like a number can
    be an array holding one: converting that to a float raises "only
    0-dimensional arrays can be converted to Python scalars" and stops the run
    before a single word is written.
    """
    if getattr(value, "ndim", 0) > 0:
        try:
            return float(value.reshape(-1)[0])
        except Exception:  # noqa: BLE001  (empty, or not an array after all)
            return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _flat_samples(samples):
    """The samples as one flat list of floats, whatever shape they arrived in.

    supertonic returns a (1, samples) array: one channel, wrapped in an extra
    dimension.  Iterating that gives rows, and a row is an array, so every
    conversion of a sample to a float raised "only 0-dimensional arrays can be
    converted to Python scalars" before any audio was written.
    """
    if getattr(samples, "ndim", 1) > 1:
        samples = samples.reshape(-1)
    return [_one_number(value) for value in samples]


def _to_int16(samples):
    """Float samples in [-1, 1] to the 16-bit values a WAV file holds."""
    out = []
    for value in _flat_samples(samples):
        clipped = max(-1.0, min(1.0, value))
        out.append(int(round(clipped * 32767.0)))
    return out


@dataclass
class Rendered:
    """What one run produced."""

    path: Path
    pieces: int = 0
    seconds: float = 0.0
    cancelled: bool = False
    chunk_files: list = field(default_factory=list)


class Engine:
    """The Supertonic model, loaded once, and one piece rendered at a time."""

    def __init__(self, folder=None, threads=None):
        self.folder = Path(folder) if folder else model_folder()
        self.threads = threads
        self._tts = None
        self._styles: dict = {}

    # -- loading ------------------------------------------------------------
    def available(self) -> bool:
        return model_installed() if self.folder == model_folder() else self.folder.is_dir()

    def load(self):
        """Load the model on first use, not when the page opens.

        Loading takes a second and a few hundred megabytes; doing it when the
        page opens would make every visit to the page slow, whether or not the
        user asked for audio.
        """
        if self._tts is not None:
            return self._tts
        if not model_installed():
            raise SpeechError(MODEL_MISSING_TEXT)
        try:
            from supertonic import TTS
        except Exception as exc:  # noqa: BLE001
            raise SpeechError(
                "The speech engine is not installed, so audio cannot be made. "
                "Install the app again, or run it from source with the speech "
                "requirements. (%s)" % exc) from exc
        try:
            self._tts = TTS(model=MODEL_NAME, model_dir=self.folder,
                            auto_download=False,
                            intra_op_num_threads=self.threads)
        except Exception as exc:  # noqa: BLE001
            raise SpeechError("The speech model could not be loaded: %s" % exc) from exc
        return self._tts

    def close(self) -> None:
        self._tts = None
        self._styles.clear()

    # -- what it can say ----------------------------------------------------
    def languages(self):
        """The languages the model speaks, with the names it gives them.

        The list itself is the model's own code list, shipped with the app, so
        the picker has something in it even before the model is downloaded and
        is never an empty box.  Names are laid over it from the model folder's
        metadata where it has them; where it has none, the label is the code
        itself, which is data the model gave us rather than a name invented here.
        """
        base = languages_module.bundled_languages()
        named = languages_module.languages_from_dirs([self.folder, self.folder / "onnx"])
        if not named:
            try:
                from supertonic.config import SUPPORTED_LANGUAGES

                named = [languages_module.Language(code=code, name="")
                         for code in SUPPORTED_LANGUAGES]
            except Exception:
                named = []
        return languages_module.merge(base, named)

    def style(self, voice_name: str):
        """The model's voice style for one of our names, loaded once."""
        preset = voices.preset_for(voice_name)
        if preset not in self._styles:
            tts = self.load()
            try:
                self._styles[preset] = tts.get_voice_style(voice_name=preset)
            except Exception as exc:  # noqa: BLE001
                raise SpeechError("The voice could not be loaded: %s" % exc) from exc
        return self._styles[preset]

    # -- making audio -------------------------------------------------------
    def render(self, text, out_path, voice="", language="", speed=1.0, steps=8,
               piece_dir=None, on_piece=None, progress=None, cancel=None) -> Rendered:
        """Render text into one WAV file, one piece at a time.

        on_piece(path, index, total) is called as each piece is finished, so the
        page can start playing before the rest exists.  progress(fraction,
        message) reports roughly where the run is.  cancel() is asked between
        pieces, and a cancelled run leaves no file behind: half an audio file
        must never be playable.
        """
        tts = self.load()
        found = pieces(text)
        if not found:
            raise SpeechError("Enter text to generate audio.")
        style = self.style(voice)
        code = languages_module.clean(language, self.languages()) or (language or "")
        speed = _one_number(speed, 1.0) or 1.0
        steps = int(_one_number(steps, 8)) or 8

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        piece_dir = Path(piece_dir) if piece_dir else out_path.parent
        piece_dir.mkdir(parents=True, exist_ok=True)

        writer = None
        made: list = []
        started = 0.0
        try:
            for index, piece in enumerate(found, 1):
                if cancel and cancel():
                    raise _Cancelled()
                wav, duration = tts.synthesize(
                    piece, voice_style=style, total_steps=steps, speed=speed,
                    lang=code or None)
                rate = int(_one_number(getattr(tts, "sample_rate", 44100), 44100) or 44100)
                if writer is None:
                    handle = wave.open(str(out_path), "wb")
                    handle.setnchannels(1)
                    handle.setsampwidth(2)
                    handle.setframerate(rate)
                    writer = handle
                samples = _to_int16(wav)
                frames = bytearray()
                for value in samples:
                    frames += value.to_bytes(2, "little", signed=True)
                # writeframes, not writeframesraw: it keeps the length in the
                # header right, so the file can be played while it grows.
                writer.writeframes(bytes(frames))
                started += _one_number(duration, 0.0)

                one = piece_dir / ("piece-%04d.wav" % index)
                _write_wav(one, samples, rate)
                made.append(one)
                if on_piece is not None:
                    on_piece(one, index, len(found))
                if progress is not None:
                    progress(index / float(len(found)),
                             "Generating audio, part %d of %d" % (index, len(found)))
        except _Cancelled:
            if writer is not None:
                writer.close()
                writer = None
            _unlink(out_path)
            for path in made:
                _unlink(path)
            return Rendered(path=out_path, pieces=len(made), cancelled=True)
        except SpeechError:
            if writer is not None:
                writer.close()
            _unlink(out_path)
            for path in made:
                _unlink(path)
            raise
        except Exception as exc:  # noqa: BLE001
            if writer is not None:
                writer.close()
            _unlink(out_path)
            for path in made:
                _unlink(path)
            raise SpeechError("The audio could not be generated: %s" % exc) from exc
        finally:
            if writer is not None:
                writer.close()

        return Rendered(path=out_path, pieces=len(made), seconds=round(started, 1),
                        chunk_files=made)


class _Cancelled(Exception):
    """Internal: the user stopped the run."""


def _unlink(path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def _write_wav(path, samples, rate) -> None:
    """One piece as its own small WAV, for the play queue."""
    handle = wave.open(str(path), "wb")
    try:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(_one_number(rate, 44100)))
        frames = bytearray()
        for value in samples:
            frames += int(value).to_bytes(2, "little", signed=True)
        handle.writeframes(bytes(frames))
    finally:
        handle.close()


# --------------------------------------------------------------------------
# MP3


def can_write_mp3() -> bool:
    try:
        import lameenc  # noqa: F401

        return True
    except Exception:
        return False


def encode_mp3(wav_path, mp3_path, bit_rate: int = 128) -> Path:
    """Turn a finished WAV into an MP3, a block at a time.

    A book read aloud is about a gigabyte as a WAV, which is why this exists.
    The encoder is fed the file in blocks and writes as it goes, so a long book
    is never held in memory here either.
    """
    try:
        import lameenc
    except Exception as exc:  # noqa: BLE001
        raise SpeechError(
            "This copy of the app cannot write MP3 files, because its encoder "
            "is missing. The audio is still here as a WAV file.") from exc

    wav_path, mp3_path = Path(wav_path), Path(mp3_path)
    with wave.open(str(wav_path), "rb") as source:
        channels = source.getnchannels()
        width = source.getsampwidth()
        rate = source.getframerate()
        if width != 2:
            raise SpeechError("The audio is not in the format the MP3 encoder "
                              "expects, so it was left as a WAV file.")
        encoder = lameenc.Encoder()
        encoder.set_bit_rate(int(bit_rate))
        encoder.set_in_sample_rate(rate)
        encoder.set_channels(channels)
        encoder.set_quality(2)
        with open(mp3_path, "wb") as target:
            while True:
                block = source.readframes(rate)  # about a second at a time
                if not block:
                    break
                target.write(encoder.encode(block))
            target.write(encoder.flush())
    return mp3_path


# --------------------------------------------------------------------------
# Playing


class QueuePlayer:
    """Plays the pieces of a run in order, as they arrive.

    The page hands over each finished piece and the player takes them one at a
    time.  Pause holds the piece that is playing; Stop clears the queue, which
    is what makes cancelling prompt: the piece being spoken ends at once
    instead of the whole book finishing first.

    It is built on wx.media so that Pause is a real pause.  A machine without a
    usable audio backend says so in a sentence rather than failing silently.
    """

    def __init__(self, window, on_state=None):
        import wx.media

        self.window = window
        self.on_state = on_state or (lambda _state: None)
        self.queue: list = []
        self.playing = False
        self.paused = False
        self.finished_run = False
        self._current = None
        self._failed = False
        # Set while this class itself stops the control, so the STOP event it
        # fires is not mistaken for "this piece finished".
        self._stopping = False
        self.control = wx.media.MediaCtrl(window, style=wx.SIMPLE_BORDER)
        self.control.Hide()
        self.control.Bind(wx.media.EVT_MEDIA_FINISHED, self._on_finished)
        self.control.Bind(wx.media.EVT_MEDIA_LOADED, self._on_loaded)
        self.control.Bind(wx.media.EVT_MEDIA_STOP, self._on_finished)

    # -- what the page tells it --------------------------------------------
    def add(self, path) -> None:
        self.queue.append(Path(path))
        if not self.playing and not self.paused:
            self._next()

    def finish_run(self) -> None:
        """No more pieces are coming; stop when the queue empties."""
        self.finished_run = True

    @property
    def idle(self) -> bool:
        return not self.playing and not self.paused and not self.queue

    def failed(self) -> bool:
        return self._failed

    # -- what the user does -------------------------------------------------
    def play(self) -> None:
        if self.paused:
            self.control.Play()
            self.paused = False
            self.playing = True
            self.on_state("playing")
            return
        if not self.playing:
            self._next()

    def pause(self) -> None:
        if self.playing and not self.paused:
            self.control.Pause()
            self.paused = True
            self.playing = False
            self.on_state("paused")

    def stop(self) -> None:
        self.queue.clear()
        self.playing = False
        self.paused = False
        self.finished_run = False
        try:
            self.control.Stop()
        except Exception:
            pass
        self.on_state("stopped")

    def close(self) -> None:
        self.queue.clear()
        try:
            self.control.Stop()
            self.control.Destroy()
        except Exception:
            pass

    # -- internals ----------------------------------------------------------
    def _next(self) -> None:
        if not self.queue:
            self.playing = False
            self.paused = False
            self.on_state("idle" if self.finished_run else "waiting")
            return
        path = self.queue.pop(0)
        self._current = path
        try:
            # A control that has just finished a file will not play another one
            # until it is stopped: Load returns success, no audio arrives, and
            # the window looks like Play did nothing at all.
            self._stopping = True
            try:
                self.control.Stop()
            finally:
                self._stopping = False
            loaded = self.control.Load(str(path))
        except Exception:
            loaded = False
        if not loaded:
            # No usable audio backend: say so once, then keep taking pieces so
            # the run itself is not held up by a machine that cannot play.
            self._failed = True
            self.on_state("cannot play")
            self.playing = False
            return
        self.playing = True
        self.paused = False

    def _on_loaded(self, _event) -> None:
        try:
            self.control.Play()
        except Exception:
            self._failed = True
            self.on_state("cannot play")
        else:
            self.on_state("playing")

    def _on_finished(self, _event) -> None:
        if self.paused or self._stopping:
            return
        self.playing = False
        self._next()
