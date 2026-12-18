#!/usr/bin/env python3
"""Press Generate on the real Text to voice page, then look at the file.

The question is the user's own: after he picks a voice and presses Generate, is
an audio file really written?  Not "does the engine work" - the page itself,
driven the way a person drives it.  The app is started as a user starts it, the
page is opened with its own shortcut, the text is pasted into its box, the
voice is chosen in its list, and the Generate button is clicked.  What the page
says afterwards is written down word for word.

For three voices: the file exists, it is not empty, it decodes, it is about as
long as the sentence, it is not silence, and two voices do not produce the same
bytes.  Then the awkward cases: an empty box, Generate pressed twice, a saved
voice name the app does not know, and the window closed in the middle of a
generation.

    python audit/audit_speech_ui.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import wave
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
OUT = ROOT / "audit" / "out" / "speech-ui"
OUT.mkdir(parents=True, exist_ok=True)

TEXT = "\u092f\u0939 \u0930\u093f\u092a\u094b\u0930\u094d\u091f \u0917\u093e\u0902\u0935\u094b\u0902 \u092e\u0947\u0902 \u092a\u0940\u0928\u0947 \u0915\u0947 \u092a\u093e\u0928\u0940 \u0915\u0940 \u0938\u094d\u0925\u093f\u0924\u093f \u092a\u0930 \u0939\u0948\u0964"
LONG_TEXT = (
    "\u092a\u093e\u0928\u0940 \u091c\u0940\u0935\u0928 \u0915\u093e \u0906\u0927\u093e\u0930 \u0939\u0948\u0964 "
    "\u0917\u093e\u0902\u0935\u094b\u0902 \u092e\u0947\u0902 \u092a\u0940\u0928\u0947 \u0915\u093e \u092a\u093e\u0928\u0940 \u0905\u0915\u094d\u0938\u0930 \u0926\u0942\u0930 \u0938\u0947 \u0932\u093e\u0928\u093e \u092a\u0921\u093c\u0924\u093e \u0939\u0948\u0964 "
    "\u0938\u0930\u0915\u093e\u0930\u0940 \u0930\u093f\u092a\u094b\u0930\u094d\u091f \u0915\u0939\u0924\u0940 \u0939\u0948 \u0915\u093f \u0938\u093e\u0920 \u092a\u094d\u0930\u0924\u093f\u0936\u0924 \u0918\u0930\u094b\u0902 \u0915\u094b \u0926\u093f\u0928 \u092e\u0947\u0902 \u0915\u0947\u0935\u0932 \u090f\u0915 \u0918\u0902\u091f\u093e \u092a\u093e\u0928\u0940 \u092e\u093f\u0932\u0924\u093e \u0939\u0948\u0964 "
    "\u0936\u093f\u0915\u094d\u0937\u093e \u0914\u0930 \u0938\u094d\u0935\u093e\u0938\u094d\u0925\u094d\u092f \u092a\u0930 \u0916\u0930\u094d\u091a \u092c\u0922\u093c\u093e\u0928\u093e \u091c\u093c\u0930\u0942\u0930\u0940 \u0939\u0948\u0964 "
    "\u091c\u094d\u091e\u093e\u0928, \u0935\u093f\u091c\u094d\u091e\u093e\u0928 \u0914\u0930 \u0924\u0915\u0928\u0940\u0915 \u0924\u0940\u0928\u094b\u0902 \u0938\u093e\u0925 \u091a\u0932\u0924\u0947 \u0939\u0948\u0902\u0964 "
    "\u091c\u092c \u092c\u091a\u094d\u091a\u0947 \u0938\u094d\u0915\u0942\u0932 \u091b\u094b\u0921\u093c \u0926\u0947\u0924\u0947 \u0939\u0948\u0902 \u0924\u094b \u092a\u0930\u093f\u0935\u093e\u0930 \u0915\u0940 \u0938\u094d\u0925\u093f\u0924\u093f \u0914\u0930 \u0915\u0920\u093f\u0928 \u0939\u094b \u091c\u093e\u0924\u0940 \u0939\u0948\u0964")
VOICES = ("Meera", "Kabeer", "Nisha")
# The last one is the first one again: if the same voice twice gives the same
# bytes, then two voices giving different bytes proves the voice is what
# changed the sound, and not the model's own randomness.
SEQUENCE = ("Meera", "Kabeer", "Nisha", "Meera")


def say(message):
    print("  %s" % message, flush=True)


# ------------------------------------------------------------------ the file
def wav_facts(path):
    """Everything about a WAV that can be measured without listening to it."""
    facts = {"file": Path(path).name, "bytes": Path(path).stat().st_size}
    with wave.open(str(path), "rb") as handle:
        frames, rate = handle.getnframes(), handle.getframerate()
        channels, width = handle.getnchannels(), handle.getsampwidth()
        raw = handle.readframes(frames)
    facts.update({"rate": rate, "channels": channels, "width": width, "frames": frames,
                  "seconds": round(frames / float(rate or 1), 2)})
    if width == 2 and frames:
        samples = array("h")
        samples.frombytes(raw[: len(raw) // 2 * 2])
        if sys.byteorder == "big":
            samples.byteswap()
        peak = max(abs(value) for value in samples) / 32768.0
        total = sum(float(value) * value for value in samples) / float(len(samples))
        quiet = sum(1 for value in samples if abs(value) < 328) / float(len(samples))
        facts.update({"peak": round(peak, 4), "rms": round(total ** 0.5, 5),
                      "silent_fraction": round(quiet, 3),
                      "median_pitch_hz": median_pitch(samples, rate),
                      "sha256_first_2s": hashlib.sha256(
                          samples[: rate * 2].tobytes()).hexdigest()[:16]})
    facts["sha256_file"] = hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]
    return facts


def median_pitch(samples, rate):
    """The middle pitch of the voiced parts of a clip, in hertz.

    Byte differences prove nothing on their own: the model varies a little from
    run to run.  Pitch is the thing a listener hears as one voice being a man
    and another a woman, so it is the honest way to say two voices differ.
    """
    try:
        import numpy as np
    except Exception:
        return None
    data = np.asarray(samples, dtype=np.float32) / 32768.0
    frame = max(256, int(rate * 0.04))
    hop = max(128, int(rate * 0.02))
    lowest, highest = int(rate / 400.0), int(rate / 70.0)
    found = []
    for start in range(0, max(1, len(data) - frame), hop):
        chunk = data[start:start + frame]
        if float(np.sqrt(np.mean(chunk ** 2))) < 0.02:
            continue
        chunk = chunk - chunk.mean()
        corr = np.correlate(chunk, chunk, mode="full")[frame - 1:]
        if corr[0] <= 0:
            continue
        window = corr[lowest:highest]
        if window.size == 0:
            continue
        lag = int(np.argmax(window)) + lowest
        if corr[lag] / corr[0] > 0.3:
            found.append(rate / float(lag))
    if not found:
        return None
    return round(float(np.median(found)), 1)


def clip_verdict(facts, text):
    """Is this really audio for this sentence?"""
    problems = []
    if facts.get("bytes", 0) < 5000:
        problems.append("the file is only %s bytes" % facts.get("bytes"))
    if not facts.get("frames"):
        problems.append("it holds no audio frames")
    seconds = facts.get("seconds") or 0
    if seconds < 0.5:
        problems.append("it is %s seconds long" % seconds)
    per_second = len(text) / max(0.01, seconds)
    if seconds and not (0.5 <= per_second <= 30):
        problems.append("%.1f characters a second is not speech for this sentence" % per_second)
    if facts.get("rms", 1) < 0.002 or facts.get("peak", 1) < 0.02:
        problems.append("it is silence (rms %s, peak %s)" % (facts.get("rms"), facts.get("peak")))
    return {"ok": not problems, "problems": problems,
            "characters_per_second": round(per_second, 2)}


# ------------------------------------------------------------------- the app
class App:
    """One launch of the real app, driven through its own window."""

    def __init__(self, label, settings=None):
        from pywinauto import Desktop

        self.label = label
        self.dir = OUT / label
        self.dir.mkdir(parents=True, exist_ok=True)
        if settings is not None:
            write_settings(settings)
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PDF2AW_TRACE"] = str(self.dir / "trace.log")
        self.log_path = self.dir / "app.log"
        self.log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], cwd=str(ROOT),
                                     env=env, stdout=self.log, stderr=subprocess.STDOUT)
        say("%s: app started, pid %d" % (label, self.proc.pid))
        self.desktop = Desktop(backend="uia")
        self.window = self._connect()
        self.dismiss_extra_windows()

    # ---------------------------------------------------------------- window
    def _connect(self, timeout=180):
        from gui_smoke_test import win32_windows, WINDOW_TITLE

        deadline = time.time() + timeout
        seen = []
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("the app exited with code %s before a window appeared:%s"
                                   % (self.proc.returncode, self.tail()))
            try:
                seen = win32_windows(self.proc.pid)
            except Exception:
                seen = []
            row = next((item for item in seen if WINDOW_TITLE in (item["title"] or "")), None)
            if row is not None:
                say("%s: window %r (hwnd %d)" % (self.label, row["title"], row["hwnd"]))
                return self.desktop.window(handle=row["hwnd"])
            time.sleep(1.0)
        raise RuntimeError("no window within %ss; this process made: %s%s"
                           % (timeout, seen, self.tail()))

    def tail(self, lines=25):
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return ""
        return "\n--- what the app printed ---\n%s\n--- end ---" % \
            "\n".join(text.strip().splitlines()[-lines:])

    def windows(self):
        from gui_smoke_test import win32_windows

        try:
            return [row for row in win32_windows(self.proc.pid) if row["visible"]]
        except Exception:
            return []

    def dismiss_extra_windows(self):
        """Anything the app opened on its own is not part of this test."""
        main = self.window_title()
        for row in self.windows():
            if (row["title"] or "") == main:
                continue
            say("%s: closing %r, which the app opened by itself" % (self.label, row["title"]))
            try:
                self.desktop.window(handle=row["hwnd"]).type_keys("{ESC}", pause=0.05)
            except Exception as exc:  # noqa: BLE001
                say("could not close it: %s" % exc)
        time.sleep(0.8)

    def window_title(self):
        rows = [row for row in self.windows() if "Spasht" in (row["title"] or "")]
        return rows[0]["title"] if rows else ""

    def wait_title(self, needle, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            title = self.window_title()
            if needle.lower() in title.lower():
                return title
            time.sleep(0.4)
        raise RuntimeError("the window title never said %r; it says %r"
                           % (needle, self.window_title()))

    # -------------------------------------------------------------- controls
    def texts(self, window=None):
        target = window or self.window
        try:
            return [item.window_text() or "" for item in target.descendants(control_type="Text")]
        except Exception:
            return []

    def wait_text(self, needle, timeout=60, window=None):
        deadline = time.time() + timeout
        seen = []
        while time.time() < deadline:
            seen = self.texts(window)
            for text in seen:
                if needle.lower() in (text or "").lower():
                    return text
            time.sleep(0.4)
        raise RuntimeError("no text containing %r within %ss; the page says: %r"
                           % (needle, timeout, [text for text in seen if text][:12]))

    def buttons(self, window=None):
        target = window or self.window
        try:
            return list(target.descendants(control_type="Button"))
        except Exception:
            return []

    def button(self, name, window=None):
        for candidate in self.buttons(window):
            try:
                label = candidate.window_text() or ""
            except Exception:
                continue
            if label.strip().lower().startswith(name.lower()):
                return candidate
        return None

    def text_box(self):
        for attempt in (dict(title_re="Text to speak.*", control_type="Edit"),
                        dict(control_type="Edit", found_index=0),
                        dict(control_type="Document", found_index=0)):
            try:
                candidate = self.window.child_window(**attempt)
                if candidate.exists(timeout=2):
                    return candidate
            except Exception:
                continue
        raise RuntimeError("the Text to voice page has no text box")

    def box_text(self, box):
        try:
            value = box.get_value()
            if value:
                return value
        except Exception:
            pass
        try:
            return box.window_text() or ""
        except Exception:
            return ""

    def combos(self):
        try:
            return list(self.window.descendants(control_type="ComboBox"))
        except Exception:
            return []

    def combo_items(self, combo):
        items = []
        try:
            combo.expand()
            time.sleep(0.5)
            items = [item.window_text() or "" for item in
                     combo.children(control_type="ListItem")]
        except Exception as exc:  # noqa: BLE001
            say("could not read the list: %s" % exc)
        finally:
            try:
                combo.collapse()
            except Exception:
                pass
        return items

    def combo_value(self, combo):
        for attempt in ("selected_text", "get_value", "window_text"):
            try:
                value = getattr(combo, attempt)()
            except Exception:
                continue
            if value:
                return value
        try:
            legacy = combo.legacy_properties() or {}
            if legacy.get("Value"):
                return legacy["Value"]
        except Exception:
            pass
        return ""

    def settings_voice(self):
        """The voice the app itself wrote down when the list was changed.

        The window will not tell a reader what its combo box holds, but the app
        saves the chosen name the moment it changes, so this is the app's own
        record of what was picked.
        """
        from pdf_to_accessible_docx import paths

        try:
            data = json.loads(paths.settings_path().read_text(encoding="utf-8"))
            return data.get("voice", "")
        except Exception:
            return ""

    # ---------------------------------------------------------------- actions
    def open_tts(self):
        self.window.set_focus()
        self.window.type_keys("%2", pause=0.05)
        title = self.wait_title("Text to voice")
        self.wait_text("Type or paste text", timeout=30)
        say("%s: the Text to voice page is open (%r)" % (self.label, title))
        return title

    def set_clipboard(self, text):
        path = self.dir / "clipboard.txt"
        path.write_text(text, encoding="utf-8")
        script = ("Add-Type -AssemblyName System.Windows.Forms; "
                  "$t = [IO.File]::ReadAllText('%s'); "
                  "[Windows.Forms.Clipboard]::SetText($t)"
                  % str(path).replace("\\", "\\\\"))
        subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script],
                       check=True, capture_output=True, timeout=60)

    def set_text(self, text):
        box = self.text_box()
        box.click_input()
        try:
            self.set_clipboard(text)
            box.type_keys("^a^v", pause=0.05)
            time.sleep(0.7)
            if self.box_text(box).strip()[:12] == text.strip()[:12]:
                return "pasted"
        except Exception as exc:  # noqa: BLE001
            say("paste did not take: %s" % exc)
        try:
            box.type_keys("^a{DEL}", pause=0.05)
            box.type_keys(text, with_spaces=True, pause=0.01)
            time.sleep(0.6)
            if text.strip()[:12] in self.box_text(box):
                return "typed"
        except Exception as exc:  # noqa: BLE001
            say("typing did not take: %s" % exc)
        return "not set (%r in the box)" % self.box_text(box)[:60]

    def pick_voice(self, name):
        """Choose a voice, and check that the app really took it.

        The window will not say what its combo box holds, so the test is the
        app's own record: it saves the chosen name the moment the list changes.
        Two ways of choosing are tried, and neither is believed until the saved
        name says so.
        """
        from pdf_to_accessible_docx import voices

        combos = self.combos()
        if not combos:
            return {"voice": name, "error": "the page has no voice list"}
        combo = combos[0]
        before = self.combo_value(combo)
        order = voices.voice_names()
        position = order.index(name) if name in order else 0
        attempts = []
        for how in ("select", "keyboard", "select-again"):
            try:
                if how == "keyboard":
                    combo.click_input()
                    combo.type_keys("{HOME}", pause=0.05)
                    for _ in range(position):
                        combo.type_keys("{DOWN}", pause=0.05)
                else:
                    combo.select(name)
                time.sleep(1.0)
            except Exception as exc:  # noqa: BLE001
                attempts.append("%s failed: %s" % (how, exc))
                continue
            saved = self.settings_voice()
            attempts.append("%s -> the app saved %r" % (how, saved))
            if saved == name:
                return {"voice": name, "before": before, "after": self.combo_value(combos[0]),
                        "saved_by_the_app": saved, "chosen": True, "attempts": attempts}
        return {"voice": name, "before": before, "after": self.combo_value(combos[0]),
                "saved_by_the_app": self.settings_voice(), "chosen": False,
                "attempts": attempts}

    def press_play(self, timeout=12):
        """Press Play, and write down what the page says about the audio it holds."""
        candidate = self.button("Play") or self.button("Pause")
        if candidate is None:
            return "the page has no Play button"
        try:
            candidate.click_input()
        except Exception as exc:  # noqa: BLE001
            return "Play could not be pressed: %s" % exc
        deadline = time.time() + timeout
        seen = []
        while time.time() < deadline:
            seen = self.texts()
            for text in seen:
                low = (text or "").lower()
                if ("playing" in low or "cannot play audio" in low
                        or "nothing is playing" in low or low.startswith("paused")):
                    return text
            time.sleep(0.4)
        return "nothing was said after Play: %r" % [text for text in seen if text][-4:]

    def press_generate(self):
        candidate = self.button("Generate")
        if candidate is not None:
            try:
                candidate.click_input()
                return "clicked the Generate button"
            except Exception as exc:  # noqa: BLE001
                say("clicking Generate did not work: %s" % exc)
        self.window.set_focus()
        self.window.type_keys("^{ENTER}", pause=0.05)
        return "pressed Ctrl+Enter"

    def wait_for_audio(self, timeout=420):
        """Wait for this generation to finish, not for the last one's message.

        The status line still says "Audio ready" from the previous run, so the
        page has to say it is generating first.  Without that, every run after
        the first would look finished before it started.
        """
        deadline = time.time() + timeout
        generating = False
        seen = []
        while time.time() < deadline:
            seen = self.texts()
            for text in seen:
                low = (text or "").lower()
                if "generating audio" in low:
                    generating = True
                    continue
                if not generating:
                    continue
                if "audio ready" in low:
                    return {"ok": True, "status": text, "saw_generating": True}
                if ("could not be generated" in low or "audio not generated" in low
                        or "not found" in low or "was not written" in low
                        or "enter text" in low):
                    return {"ok": False, "status": text, "saw_generating": True}
            time.sleep(0.5)
        if not generating:
            return {"ok": False, "saw_generating": False,
                    "status": "the page never said it was generating; it says %r"
                              % [text for text in seen if text][-4:]}
        return {"ok": False, "saw_generating": True,
                "status": "nothing more was said within %ss; the page says %r"
                          % (timeout, [text for text in seen if text][-4:])}

    def find_wav(self, since):
        """The file the page just wrote: the newest speech.wav in its own temp folder."""
        newest = None
        for folder in Path(tempfile.gettempdir()).glob("spasht-tts-*"):
            for path in folder.glob("*.wav"):
                try:
                    stamp = path.stat().st_mtime
                except OSError:
                    continue
                if stamp < since - 5:
                    continue
                if newest is None or stamp > newest[1]:
                    newest = (path, stamp)
        return newest[0] if newest else None

    def wait_dialog(self, pattern, timeout=30):
        deadline = time.time() + timeout
        seen = []
        while time.time() < deadline:
            seen = self.windows()
            for row in seen:
                if re.search(pattern, row["title"] or "", re.I):
                    return row
            time.sleep(0.4)
        return None

    def close(self, timeout=30):
        started = time.time()
        try:
            self.window.close()
        except Exception as exc:  # noqa: BLE001
            say("closing the window did not work: %s" % exc)
            try:
                self.proc.terminate()
            except Exception:
                pass
        ended = None
        try:
            self.proc.wait(timeout=timeout)
            ended = round(time.time() - started, 1)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        try:
            self.log.close()
        except Exception:
            pass
        text = self.log_path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        trace = [line for line in lines if "Traceback" in line or "Error" in line][-6:]
        return {"seconds_to_exit": ended, "exit_code": self.proc.returncode,
                "traceback_in_log": "Traceback (most recent call last)" in text,
                "last_complaint": trace,
                "log_tail": lines[-12:]}


def write_settings(values):
    """A settings file with these values, so a run starts where it should."""
    from pdf_to_accessible_docx import paths

    path = paths.settings_path()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.update(values)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    say("settings written to %s: %r" % (path, values))


# ------------------------------------------------------------------ sessions
def session_voices(report):
    """Three voices, the empty box, and Generate pressed twice."""
    app = App("generate", settings={"check_updates": False, "voice": "Meera"})
    try:
        report["window_title"] = app.open_tts()
        combos = app.combos()
        report["voice_list"] = app.combo_items(combos[0]) if combos else []
        report["language_list"] = app.combo_items(combos[1]) if len(combos) > 1 else []
        report["voice_list_says"] = app.combo_value(combos[0]) if combos else ""
        say("voices offered: %r" % (report["voice_list"],))
        say("languages offered: %r" % (report["language_list"],))

        # The empty box: it must ask for text, not fail somewhere deeper.
        report["empty_text"] = {"typed": app.set_text("")}
        report["empty_text"]["pressed"] = app.press_generate()
        try:
            report["empty_text"]["status"] = app.wait_text("Enter text", timeout=25)
            report["empty_text"]["ok"] = True
        except Exception as exc:  # noqa: BLE001
            report["empty_text"]["status"] = str(exc)
            report["empty_text"]["ok"] = False

        clips = []
        for run, voice in enumerate(SEQUENCE, start=1):
            clip = {"run": run, "voice": voice}
            clip["picked"] = app.pick_voice(voice)
            clip["text_set"] = app.set_text(TEXT)
            started = time.time()
            clip["pressed"] = app.press_generate()
            outcome = app.wait_for_audio(timeout=420)
            clip["seconds_to_audio"] = round(time.time() - started, 1)
            clip["page_said"] = outcome["status"]
            clip["ok"] = outcome["ok"]
            wav = app.find_wav(started) if outcome["ok"] else None
            if outcome["ok"] and run == 1:
                clip["play_says"] = app.press_play()
            if wav is None:
                clip["error"] = "no .wav was written to the app's own temp folder"
            else:
                copy = OUT / "generate" / ("run%d-%s.wav" % (run, voice.lower()))
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(wav, copy)
                clip["source_path"] = str(wav)
                clip["wav"] = wav_facts(copy)
                clip["verdict"] = clip_verdict(clip["wav"], TEXT)
                clip["ok"] = outcome["ok"] and clip["verdict"]["ok"]
            say("run %d, %s (app saved %r): %s, %ss, %s"
                % (run, voice, (clip["picked"] or {}).get("saved_by_the_app"),
                   clip["page_said"], clip["seconds_to_audio"],
                   clip.get("wav", {}).get("seconds")))
            clips.append(clip)
        report["clips"] = clips

        # Is the same voice twice the same sound?  If it is, then two voices
        # making different sounds proves the voice is what changed.
        meera = [(clip.get("wav") or {}).get("sha256_first_2s") for clip in clips
                 if clip["voice"] == "Meera" and clip.get("wav")]
        report["same_voice_twice_is_identical"] = bool(len(meera) == 2 and meera[0] == meera[1])

        hashes = {}
        for clip in clips:
            value = (clip.get("wav") or {}).get("sha256_first_2s")
            if value and clip["run"] <= len(VOICES):
                hashes.setdefault(value, []).append(clip["voice"])
        report["voices_that_sound_identical"] = [names for names in hashes.values()
                                                 if len(names) > 1]
        report["voices_with_audio"] = sorted({clip["voice"] for clip in clips if clip.get("wav")})
        report["voices_saved_by_the_app"] = [(clip.get("picked") or {}).get("saved_by_the_app")
                                            for clip in clips]

        # Generate pressed twice: the second press is the save, not a new file.
        second = {}
        second["text_set"] = app.set_text(TEXT)
        second["voice"] = app.pick_voice(VOICES[0])
        second["first_press"] = app.press_generate()
        second["first_outcome"] = app.wait_for_audio(timeout=420)
        before = len(list(Path(tempfile.gettempdir()).glob("spasht-tts-*/speech.wav")))
        second["second_press"] = app.press_generate()
        dialog = app.wait_dialog(r"Save the audio", timeout=30)
        second["a_save_dialog_opened"] = bool(dialog)
        second["dialog_title"] = (dialog or {}).get("title", "")
        if dialog:
            try:
                app.desktop.window(handle=dialog["hwnd"]).type_keys("{ESC}", pause=0.05)
                second["cancelled"] = True
            except Exception as exc:  # noqa: BLE001
                second["cancelled"] = "could not cancel: %s" % exc
        time.sleep(1.0)
        second["page_still_says"] = [text for text in app.texts() if text][-3:]
        second["window_still_answers"] = bool(app.window.is_enabled())
        report["second_press"] = second
        say("second press: save dialog %s" % ("opened" if dialog else "did NOT open"))
    except Exception:
        report["session_error"] = traceback.format_exc()[-2000:]
    finally:
        report["generate_session_close"] = app.close()
    return report


def session_unknown_voice_and_close(report):
    """A saved voice the app does not know, then the window closed mid-generation."""
    section = {}
    app = App("unknown-voice-and-close",
              settings={"check_updates": False, "voice": "Someone Not In The List"})
    try:
        section["window_title"] = app.open_tts()
        combos = app.combos()
        section["voice_shown"] = app.combo_value(combos[0]) if combos else ""
        section["voice_shown_readable"] = bool(section["voice_shown"])
        section["settings_says"] = app.settings_voice()
        section["fell_back_to_a_real_voice"] = (
            any(name in section["voice_shown"] for name in VOICES)
            if section["voice_shown_readable"] else "the window will not say")
        section["text_set"] = app.set_text(TEXT)
        started = time.time()
        section["pressed"] = app.press_generate()
        outcome = app.wait_for_audio(timeout=420)
        section["page_said"] = outcome["status"]
        wav = app.find_wav(started) if outcome["ok"] else None
        if wav is not None:
            copy = OUT / "unknown-voice-and-close" / "unknown-voice.wav"
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wav, copy)
            section["wav"] = wav_facts(copy)
            section["verdict"] = clip_verdict(section["wav"], TEXT)
        else:
            section["error"] = "no .wav was written for an unknown saved voice"
        say("unknown voice: shown as %r, %s" % (section["voice_shown"], section["page_said"]))

        # Now close the window in the middle of a long generation.
        section["long_text_set"] = app.set_text(LONG_TEXT)
        section["long_press"] = app.press_generate()
        time.sleep(4.0)
        section["status_when_closed"] = [text for text in app.texts() if text][-3:]
        leftovers = sorted(str(path) for path in
                           Path(tempfile.gettempdir()).glob("spasht-tts-*/speech.wav"))
        section["wav_files_at_close"] = leftovers[-3:]
        section["close"] = app.close(timeout=40)
        section["temp_dirs_left"] = [str(path) for path in
                                     Path(tempfile.gettempdir()).glob("spasht-tts-*")][-3:]
        say("closed mid-generation: %r" % (section["close"],))
    except Exception:
        section["session_error"] = traceback.format_exc()[-2000:]
        try:
            section["close"] = app.close(timeout=40)
        except Exception:
            pass
    report["unknown_voice_and_close"] = section
    return report


def engine_only_checks(report):
    """The engine on its own, for the cases the window cannot reach."""
    out = {}
    try:
        from pdf_to_accessible_docx import tts

        engine = tts.Engine()
        try:
            target = OUT / "engine-no-voice.wav"
            result = engine.render(TEXT, str(target), voice="", language="hi")
            out["no_voice"] = {"pieces": getattr(result, "pieces", None),
                               "written": target.exists(),
                               "wav": wav_facts(target) if target.exists() else None}
        finally:
            engine.close()
    except Exception:
        out["no_voice"] = {"error": traceback.format_exc()[-800:]}
    report["engine_only"] = out
    return report


def model_state(report):
    from pdf_to_accessible_docx import models, paths

    paths.bootstrap()
    model = models.SupertonicModel()
    state = {"installed_before": model.installed()}
    if not model.installed():
        started = time.time()
        model.download()
        state["download_seconds"] = round(time.time() - started, 1)
    state["installed_after"] = model.installed()
    state["model_mb"] = model.size_mb()
    say("speech model: installed=%s, %s MB" % (state["installed_after"], state["model_mb"]))
    report["model"] = state
    return report


def summary(report):
    lines = ["## Does Generate really write an audio file?", ""]
    for clip in report.get("clips", []):
        wav = clip.get("wav") or {}
        lines.append("- **run %s, %s** (the app saved %r): %s, %ss to audio, %s bytes, %ss, "
                     "%s Hz, peak %s, chars/s %s -> %s"
                     % (clip.get("run"), clip["voice"],
                        (clip.get("picked") or {}).get("saved_by_the_app"),
                        "audio written" if wav else "NO FILE",
                        clip.get("seconds_to_audio"), wav.get("bytes"), wav.get("seconds"),
                        wav.get("rate"), wav.get("peak"),
                        (clip.get("verdict") or {}).get("characters_per_second"),
                        "OK" if clip.get("ok") else "PROBLEM: %s"
                        % "; ".join((clip.get("verdict") or {}).get("problems") or
                                    [clip.get("error", "failed")])))
    lines.append("- the same voice twice gives the same bytes: %s"
                 % report.get("same_voice_twice_is_identical"))
    lines.append("- voices that produced identical audio: %s"
                 % (report.get("voices_that_sound_identical") or "none"))
    pitches = {}
    for clip in report.get("clips", []):
        value = (clip.get("wav") or {}).get("median_pitch_hz")
        if value:
            pitches.setdefault(clip["voice"], []).append(value)
    lines.append("- pitch of each voice (Hz): %s" % (pitches or "could not be measured"))
    lines.append("- empty box: %s" % (report.get("empty_text") or {}).get("status"))
    second = report.get("second_press") or {}
    lines.append("- Generate pressed twice: %s (dialog %r)"
                 % ("a save dialog opened" if second.get("a_save_dialog_opened")
                    else "no save dialog", second.get("dialog_title")))
    unknown = report.get("unknown_voice_and_close") or {}
    lines.append("- a saved voice the app does not know: the page showed %r, and said %s"
                 % (unknown.get("voice_shown"), unknown.get("page_said")))
    lines.append("- window closed mid-generation: %s"
                 % (unknown.get("close") or {}))
    lines.append("- window closed normally: %s" % (report.get("generate_session_close") or {}))
    lines.append("- engine with no voice chosen: %s" % (report.get("engine_only") or {}))
    if report.get("session_error"):
        lines.append("- **the session itself failed**: %s" % report["session_error"].splitlines()[-1])
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=str(OUT / "report.json"))
    args = ap.parse_args()
    report = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "text": TEXT}
    model_state(report)
    session_voices(report)
    session_unknown_voice_and_close(report)
    engine_only_checks(report)
    text = summary(report)
    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n" + text, flush=True)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
