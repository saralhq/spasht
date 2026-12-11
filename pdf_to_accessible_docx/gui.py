"""The window: wxPython, keyboard first, screen reader first.

Everything here is built from standard wx controls, because a screen reader can
only read what the operating system can see: no custom-drawn controls, no
icon-only buttons, no multi-column grids, no mouse-only actions.

Three things do most of the work for a blind user:

* the first control on the window is a label that says how to drive the app, and
  it takes focus when the window opens, so the first thing the screen reader
  says is how to use it;
* every button carries its shortcut in its own label ("Convert<TAB>Ctrl+Enter"),
  so the key is read out as part of the button;
* every state change is written to the status line, added to the messages list
  and, when speech is on, spoken, so progress is heard and not only drawn.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

import wx

from . import paths, reader, tts
from .tts import speech_error
from .gui_helpers import bounded_answer, model_prompt, step_dialog
from .settings import default_output_dir, load_settings, save_settings
from .core import ConversionError, ConvertOptions, convert_pdf
from .engine import (MODEL_MB_APPROX, ConversionCancelled, ModelError,
                     download_models, hub_dir, models_present)
from .util import short_error, unique_output_names

APP_NAME = "Spasht"

INSTRUCTIONS = (
    "Press the alt key to reach the menu, or the tab key to move between the "
    "buttons. The list of chosen files comes after the buttons. "
    "\u0938\u0939\u093e\u092f\u0924\u093e \u0915\u0947 \u0932\u093f\u090f Alt "
    "\u0926\u092c\u093e\u090f\u0902, \u092c\u091f\u0928 \u0915\u0947 \u0932\u093f\u090f "
    "Tab \u0926\u092c\u093e\u090f\u0902\u0964"
)


class FocusableLabel(wx.StaticText):
    """A plain label that can take focus, so it is a real tab stop."""

    def AcceptsFocusFromKeyboard(self):
        return True


def big(control, points=12, height=46):
    font = control.GetFont()
    font.SetPointSize(points)
    control.SetFont(font)
    control.SetMinSize((-1, height))
    return control


def write_audio(speaker, text, target, report, seconds=None):
    """Write the audio file, and answer even if Windows speech blocks.

    The engine gives up on its own at tts.save_deadline(text), so this outer
    bound only covers an engine that never comes back at all.  It has to be
    longer than the inner deadline, or the user is told "still writing" while
    the engine is still inside its own time.
    """
    if seconds is None:
        seconds = tts.save_deadline(text) + 30

    def start(done):
        try:
            speaker.save_wav(text, target)
        except Exception as exc:  # noqa: BLE001
            done(speech_error(exc))
        else:
            done("Saved the audio to %s" % target)

    bounded_answer(start, report, seconds=seconds,
                   call_after=wx.CallAfter, call_later=wx.CallLater)


def trace(message):
    """Leave a line behind for a test, when PDF2AW_TRACE names a file.

    A windowed build has no console, so there is nowhere for a print to go.
    With the variable set, every step of an automated run is written down, and
    a run that stops halfway says which step it stopped in.
    """
    path = os.environ.get("PDF2AW_TRACE")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("%s  %s\n" % (time.strftime("%H:%M:%S"), message))
    except Exception:
        pass


class ProgressDialog(wx.Dialog):
    """Progress the user can re-read: every step is an item in a list."""

    def __init__(self, parent, title, cancel_label="Cancel", on_cancel=None):
        super().__init__(parent, title=title, size=(640, 420),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.cancelled = False
        self._cancel_hook = on_cancel
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        heading = FocusableLabel(panel, label=title)
        heading.SetName(title)
        heading.SetFont(big(heading, 14).GetFont())
        sizer.Add(heading, 0, wx.ALL | wx.EXPAND, 10)

        self.steps = wx.ListBox(panel, style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
        # A visible label, because wxMSW ignores SetName: without it a screen
        # reader announces the list as the dialog's title and nothing else.
        sizer.Add(FocusableLabel(panel, label="Progress steps, newest at the bottom"),
                  0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        sizer.Add(self.steps, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        self.gauge = wx.Gauge(panel, range=100)
        sizer.Add(FocusableLabel(panel, label="Progress bar, the same as the newest step"),
                  0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        sizer.Add(self.gauge, 0, wx.ALL | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        self.cancel_button = big(wx.Button(panel, id=wx.ID_CANCEL, label=cancel_label))
        self.cancel_button.SetName(cancel_label)
        row.Add(self.cancel_button, 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)

        panel.SetSizer(sizer)
        self.Bind(wx.EVT_BUTTON, self._on_cancel, self.cancel_button)
        self.Bind(wx.EVT_CLOSE, self._on_cancel)
        self.steps.SetFocus()

    def _on_cancel(self, _event=None):
        self.cancelled = True
        if self._cancel_hook is not None:
            # The window has its own idea of "cancelled", and the sentence at the
            # end depends on it: without this the user is told their PDF was
            # unreadable when they simply stopped it.
            try:
                self._cancel_hook()
            except Exception:
                pass
        self.step("Cancelling...")

    def step(self, text, fraction=None):
        if not text:
            return
        self.steps.Append(text)
        self.steps.SetSelection(self.steps.GetCount() - 1)
        if fraction is not None:
            self.gauge.SetValue(max(0, min(100, int(round(fraction * 100)))))
        if wx.Window.FindFocus() not in (self.steps, self.cancel_button):
            self.steps.SetFocus()


class ListenDialog(wx.Dialog):
    """Reads the converted document aloud, one paragraph at a time."""

    def __init__(self, parent, docx_path: Path, speaker: tts.Speaker):
        super().__init__(parent, title="Listen to %s" % docx_path.name,
                         size=(780, 560),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.docx_path = Path(docx_path)
        self.speaker = speaker
        self.lines = reader.document_lines(self.docx_path)
        self.index = 0
        self.playing = False
        self._timer = None

        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.status = FocusableLabel(panel, label="Ready. %d paragraphs." % len(self.lines))
        self.status.SetName("Speech status")
        sizer.Add(self.status, 0, wx.ALL | wx.EXPAND, 10)

        self.text = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
        self.text.SetName("Document text")
        self.text.SetValue("\n\n".join(self.lines))
        sizer.Add(self.text, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        # Wrap, so five large buttons never run off the edge of the dialog.
        row = wx.WrapSizer(wx.HORIZONTAL)
        self.play_button = big(wx.Button(panel, label="&Play\tCtrl+P"))
        self.play_button.SetName("Play")
        self.stop_button = big(wx.Button(panel, label="&Stop\tCtrl+."))
        self.stop_button.SetName("Stop")
        self.save_button = big(wx.Button(panel, label="Save &audio...\tCtrl+S"))
        self.save_button.SetName("Save audio")
        self.phonon_button = big(wx.Button(panel, label="&Phonon model folder...\tCtrl+Shift+P"))
        self.phonon_button.SetName("Choose a local Phonon model folder")
        self.close_button = big(wx.Button(panel, id=wx.ID_CANCEL, label="&Close\tEscape"))
        self.close_button.SetName("Close")
        for button in (self.play_button, self.stop_button, self.save_button,
                       self.phonon_button, self.close_button):
            row.Add(button, 0, wx.RIGHT, 8)
        sizer.Add(row, 0, wx.ALL, 10)
        panel.SetSizer(sizer)

        self.Bind(wx.EVT_BUTTON, self.on_play, self.play_button)
        self.Bind(wx.EVT_BUTTON, self.on_stop, self.stop_button)
        self.Bind(wx.EVT_BUTTON, self.on_save, self.save_button)
        self.Bind(wx.EVT_BUTTON, self.on_choose_phonon, self.phonon_button)
        self.Bind(wx.EVT_BUTTON, lambda e: self.Close(), self.close_button)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        # The label promises Escape, so Escape has to work: wx only maps it to a
        # wxID_CANCEL button by itself, and a promise in a label is not a key.
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.play_button.SetFocus()
        self._describe_engine()

    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.Close()
        else:
            event.Skip()

    def _describe_engine(self):
        if not self.speaker.available:
            self.status.SetLabel("No speech engine is available on this machine.")
            return
        if isinstance(self.speaker, tts.SapiSpeaker):
            hindi = self.speaker.select_hindi_voice()
            if hindi:
                self.status.SetLabel("Using %s, which speaks Hindi." % hindi)
                return
            # Never read Hindi in an English voice without saying so.
            self.status.SetLabel(tts.NO_HINDI_VOICE_TEXT)
            self.status.Wrap(700)
            self.phonon_button.SetFocus()
            return
        note = "Using %s." % self.speaker.description
        voices = self.speaker.voices()
        if voices:
            note += " Voices installed: %s." % ", ".join(voices[:6])
        self.status.SetLabel(note)

    def on_choose_phonon(self, _event=None):
        """Point the app at a local Phonon model folder (never downloads it)."""
        with wx.DirDialog(self, "Choose the Phonon model folder",
                          style=wx.DD_DEFAULT_STYLE) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            folder = dialog.GetPath()
        os.environ["PHONON_MODEL_DIR"] = folder
        try:
            speaker = tts.PhononSpeaker(folder)
        except Exception as exc:  # noqa: BLE001
            self.status.SetLabel(
                "Phonon could not start: %s. Install ptts and choose a folder "
                "that holds the Phonon model files." % exc)
            return
        self.speaker = speaker
        self.status.SetLabel("Using Phonon. Licence: %s" % speaker.licence)
        self.play_button.SetFocus()

    def _speak_current(self):
        if self.index >= len(self.lines):
            self.playing = False
            self.index = 0
            self.status.SetLabel("Finished reading, %d paragraphs. Press Play to "
                                 "hear it again from the start." % len(self.lines))
            self.play_button.SetFocus()
            return
        line = self.lines[self.index]
        start = self.text.GetValue().find(line)
        if start >= 0:
            self.text.SetSelection(start, start + len(line))
            self.text.ShowPosition(start)
        self.status.SetLabel("Reading paragraph %d of %d." % (self.index + 1, len(self.lines)))
        self.speaker.speak(line)
        # The engine speaks in the background; move on when it has had its time.
        self._timer = wx.CallLater(max(1500, int(len(line) * 95)), self._next)

    def _next(self):
        if not self.playing:
            return
        self.index += 1
        self._speak_current()

    def _stop_timer(self):
        """Cancel the pending "next paragraph" timer, or it fires anyway."""
        if self._timer is not None:
            try:
                self._timer.Cancel()
            except Exception:
                pass
            self._timer = None

    def on_play(self, _event=None):
        if self.playing:
            return
        if self.index >= len(self.lines):
            self.index = 0
        self.playing = True
        self._speak_current()

    def on_stop(self, _event=None):
        self.playing = False
        self._stop_timer()
        try:
            self.speaker.stop()
        except Exception:
            pass
        self.status.SetLabel("Stopped at paragraph %d of %d." % (self.index + 1, len(self.lines)))

    def on_save(self, _event=None):
        default = str(self.docx_path.with_suffix(".wav"))
        with wx.FileDialog(self, "Save the document as audio", defaultFile=default,
                           wildcard="WAV audio (*.wav)|*.wav",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            target = dialog.GetPath()
        self.status.SetLabel("Writing the audio file, please wait. This can take a "
                             "minute on a slow machine.")
        text = "\n".join(self.lines)
        write_audio(self.speaker, text, target, self.status.SetLabel)

    def on_close(self, _event=None):
        self.playing = False
        self._stop_timer()
        try:
            self.speaker.stop()
        except Exception:
            pass
        self.Destroy()


ID_ADD = wx.NewIdRef()
ID_REMOVE = wx.NewIdRef()
ID_START = wx.NewIdRef()
ID_STOP = wx.NewIdRef()
ID_MODELS = wx.NewIdRef()
ID_OUTDIR = wx.NewIdRef()
ID_OPENOUT = wx.NewIdRef()
ID_LISTEN = wx.NewIdRef()
ID_AUDIO = wx.NewIdRef()
ID_SPEAK = wx.NewIdRef()
ID_ENGINES = wx.NewIdRef()
ID_SHORTCUTS = wx.NewIdRef()
ID_ABOUT = wx.NewIdRef()


class MainFrame(wx.Frame):
    def __init__(self, automate=None, screenshot=None):
        super().__init__(None, title=APP_NAME, size=(1000, 780))
        self.settings = load_settings()
        self.files = []
        self.last_output = None
        # An automated run has nobody to listen, and the machine it runs on may
        # have no sound card at all.  A real speech engine there only adds a
        # device to fail on while the test is closing the window, so the test
        # gets a speaker that writes the line down and nothing else.
        self.automated = bool(automate or screenshot)
        self.speaker = tts.NullSpeaker() if self.automated else tts.default_speaker()
        self.exit_code = 0
        self.speak_status = bool(self.settings.get("speak_status", True))
        self.output_dir = Path(self.settings.get("output_dir") or default_output_dir())
        self._busy = False
        self._automate = automate or []
        self._screenshot = screenshot
        self._converted = []
        try:
            self.dpi = int(self.settings.get("dpi", 200) or 200)
        except (TypeError, ValueError):
            self.dpi = 200
        # detect: tag each paragraph by its own script, so an English page is not
        # read by a Hindi voice.  It is the default because the same user reads
        # both, and a wrong tag is heard, not seen.
        self.lang = self.settings.get("lang") or "detect"
        self.keep_furniture = bool(self.settings.get("keep_furniture", False))
        self._progress = None
        self._downloading = False
        self._stop_download = False
        self._cancelled = False

        panel = wx.Panel(self)
        self.panel = panel
        root = wx.BoxSizer(wx.VERTICAL)

        self.instructions = FocusableLabel(panel, label=INSTRUCTIONS)
        self.instructions.SetName("How to use this window")
        self.instructions.Wrap(940)
        root.Add(self.instructions, 0, wx.ALL | wx.EXPAND, 12)

        row1 = wx.BoxSizer(wx.HORIZONTAL)
        self.add_button = big(wx.Button(panel, label="&Add PDF files...\tCtrl+O"))
        self.add_button.SetName("Add PDF files")
        self.remove_button = big(wx.Button(panel, label="&Remove selected\tDelete"))
        self.remove_button.SetName("Remove selected file")
        self.convert_button = big(wx.Button(panel, label="&Convert\tCtrl+Enter"))
        self.convert_button.SetName("Convert")
        for button in (self.add_button, self.remove_button, self.convert_button):
            row1.Add(button, 1, wx.RIGHT, 8)
        root.Add(row1, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)

        row2 = wx.BoxSizer(wx.HORIZONTAL)
        self.listen_button = big(wx.Button(panel, label="&Listen\tCtrl+L"))
        self.listen_button.SetName("Listen to the converted document")
        self.audio_button = big(wx.Button(panel, label="Save &audio...\tCtrl+S"))
        self.audio_button.SetName("Save the document as audio")
        self.open_button = big(wx.Button(panel, label="Open output &folder\tCtrl+Shift+O"))
        self.open_button.SetName("Open output folder")
        for button in (self.listen_button, self.audio_button, self.open_button):
            row2.Add(button, 1, wx.RIGHT, 8)
        root.Add(row2, 0, wx.ALL | wx.EXPAND, 12)

        root.Add(FocusableLabel(panel, label="Chosen PDF files"), 0, wx.LEFT, 12)
        self.file_list = wx.ListBox(panel, style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
        self.file_list.SetName("Chosen PDF files, one per line")
        root.Add(self.file_list, 3, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)

        out_row = wx.BoxSizer(wx.HORIZONTAL)
        out_row.Add(FocusableLabel(panel, label="Output folder"), 0,
                    wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.output_box = wx.TextCtrl(panel, style=wx.TE_READONLY)
        self.output_box.SetName("Output folder path")
        self.output_box.SetValue(str(self.output_dir))
        out_row.Add(self.output_box, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.change_button = big(wx.Button(panel, label="Chan&ge...\tCtrl+D"), 11, 40)
        self.change_button.SetName("Change output folder")
        out_row.Add(self.change_button, 0)
        root.Add(out_row, 0, wx.ALL | wx.EXPAND, 12)

        self.keep_furniture_box = wx.CheckBox(
            panel, label="Keep page &headers and footers (subject, time allowed, "
                         "roll number)")
        self.keep_furniture_box.SetValue(self.keep_furniture)
        root.Add(self.keep_furniture_box, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        self.gauge = wx.Gauge(panel, range=100)
        root.Add(FocusableLabel(panel, label="Progress"), 0, wx.LEFT, 12)
        root.Add(self.gauge, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)

        self.status = FocusableLabel(panel, label="Ready. Add a PDF to begin.")
        self.status.SetName("Status")
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 12)

        root.Add(FocusableLabel(panel, label="Messages"), 0, wx.LEFT, 12)
        self.log = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
        self.log.SetName("Messages")
        root.Add(self.log, 2, wx.ALL | wx.EXPAND, 12)

        panel.SetSizer(root)
        self._build_menu()
        self._bind()
        self._build_accelerators()
        self.Maximize(True)
        self._update_buttons()
        wx.CallAfter(self.instructions.SetFocus)
        threading.Thread(target=self._check_models, daemon=True).start()
        if self._automate:
            wx.CallLater(700, self._run_automation)
        elif self._screenshot:
            wx.CallLater(1500, self._capture_and_exit)

    def _build_menu(self):
        bar = wx.MenuBar()

        file_menu = wx.Menu()
        file_menu.Append(ID_ADD, "&Add PDF files...\tCtrl+O", "Choose the PDFs to convert")
        file_menu.Append(ID_REMOVE, "&Remove selected\tDelete", "Remove the selected file")
        file_menu.AppendSeparator()
        file_menu.Append(wx.ID_EXIT, "E&xit\tCtrl+Q", "Close the app")
        bar.Append(file_menu, "&File")

        convert_menu = wx.Menu()
        convert_menu.Append(ID_START, "&Start conversion\tCtrl+Enter", "Convert every chosen PDF")
        convert_menu.Append(ID_STOP, "&Cancel\tEscape", "Stop the conversion")
        convert_menu.AppendSeparator()
        convert_menu.Append(ID_MODELS, "&Download OCR models...",
                            "Fetch the OCR models, about %d MB" % MODEL_MB_APPROX)
        self.lang_menu = wx.Menu()
        self.lang_items = {}
        for value, label in (("detect", "&Detect each paragraph"),
                             ("hi-IN", "&Hindi"), ("en-US", "&English")):
            item = self.lang_menu.AppendRadioItem(wx.NewIdRef(), label)
            self.lang_items[item.GetId()] = value
            self.Bind(wx.EVT_MENU, self.on_change_language, item)
            if value == self.lang:
                item.Check(True)
        convert_menu.AppendSubMenu(self.lang_menu, "Document &language",
                                   "What language the Word file is tagged with")
        convert_menu.AppendSeparator()
        convert_menu.Append(ID_OUTDIR, "Change output &folder...\tCtrl+D", "Where to save the .docx")
        convert_menu.Append(ID_OPENOUT, "Open output &folder\tCtrl+Shift+O", "Open the output folder")
        bar.Append(convert_menu, "&Convert")

        speech_menu = wx.Menu()
        speech_menu.Append(ID_LISTEN, "&Listen to the document\tCtrl+L", "Read it aloud")
        speech_menu.Append(ID_AUDIO, "Save &audio...\tCtrl+S", "Write the spoken document to a WAV")
        speech_menu.AppendSeparator()
        self.speak_item = speech_menu.AppendCheckItem(ID_SPEAK, "Read status &aloud",
                                                      "Speak every status change")
        self.speak_item.Check(self.speak_status)
        speech_menu.Append(ID_ENGINES, "Speech &engines...", "Which engine and voices are in use")
        bar.Append(speech_menu, "&Speech")

        help_menu = wx.Menu()
        help_menu.Append(ID_SHORTCUTS, "&Keyboard shortcuts\tF1", "Every shortcut in one list")
        help_menu.Append(ID_ABOUT, "&About", "What this app is, and its licences")
        bar.Append(help_menu, "&Help")

        self.SetMenuBar(bar)
        self.Bind(wx.EVT_MENU, self.on_add, id=ID_ADD)
        self.Bind(wx.EVT_MENU, self.on_remove, id=ID_REMOVE)
        self.Bind(wx.EVT_MENU, lambda e: self.Close(), id=wx.ID_EXIT)
        self.Bind(wx.EVT_MENU, self.on_convert, id=ID_START)
        self.Bind(wx.EVT_MENU, self.on_cancel, id=ID_STOP)
        self.Bind(wx.EVT_MENU, self.on_download_models, id=ID_MODELS)
        self.Bind(wx.EVT_MENU, self.on_change_output, id=ID_OUTDIR)
        self.Bind(wx.EVT_MENU, self.on_open_output, id=ID_OPENOUT)
        self.Bind(wx.EVT_MENU, self.on_listen, id=ID_LISTEN)
        self.Bind(wx.EVT_MENU, self.on_save_audio, id=ID_AUDIO)
        self.Bind(wx.EVT_MENU, self.on_toggle_speak, id=ID_SPEAK)
        self.Bind(wx.EVT_MENU, self.on_speech_engines, id=ID_ENGINES)
        self.Bind(wx.EVT_MENU, self.on_shortcuts, id=ID_SHORTCUTS)
        self.Bind(wx.EVT_MENU, self.on_about, id=ID_ABOUT)

    def _bind(self):
        self.add_button.Bind(wx.EVT_BUTTON, self.on_add)
        self.remove_button.Bind(wx.EVT_BUTTON, self.on_remove)
        self.convert_button.Bind(wx.EVT_BUTTON, self.on_convert)
        self.listen_button.Bind(wx.EVT_BUTTON, self.on_listen)
        self.audio_button.Bind(wx.EVT_BUTTON, self.on_save_audio)
        self.open_button.Bind(wx.EVT_BUTTON, self.on_open_output)
        self.change_button.Bind(wx.EVT_BUTTON, self.on_change_output)
        self.file_list.Bind(wx.EVT_LISTBOX_DCLICK, self.on_convert)
        self.file_list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        self.keep_furniture_box.Bind(wx.EVT_CHECKBOX, self.on_toggle_furniture)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self.on_close)

    def _build_accelerators(self):
        """The shortcuts are in the menu labels as well; these make sure they
        fire whatever control happens to have focus."""
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, ord("O"), ID_ADD),
            (wx.ACCEL_CTRL, wx.WXK_RETURN, ID_START),
            (wx.ACCEL_CTRL, ord("L"), ID_LISTEN),
            (wx.ACCEL_CTRL, ord("S"), ID_AUDIO),
            (wx.ACCEL_CTRL, ord("D"), ID_OUTDIR),
            (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("O"), ID_OPENOUT),
            (wx.ACCEL_NORMAL, wx.WXK_F1, ID_SHORTCUTS),
        ]))

    def _on_list_key(self, event):
        if event.GetKeyCode() in (wx.WXK_DELETE, wx.WXK_BACK):
            self.on_remove(None)
        elif event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.on_convert(None)
        else:
            event.Skip()

    def _on_char_hook(self, event):
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE and self._busy:
            self.on_cancel(None)
        elif code == wx.WXK_F5:
            self.on_convert(None)
        elif code == wx.WXK_F1:
            self.on_shortcuts(None)
        else:
            event.Skip()

    # ----------------------------------------------------------- announcing
    def say(self, message, speak=True, focus_status=False):
        self.status.SetLabel(message)
        # Long messages are exactly the error sentences, so the label has to wrap
        # or a partially sighted user sees the first few words and nothing else.
        self.status.Wrap(max(400, self.GetClientSize().width - 80))
        self.panel.Layout()
        self.log.AppendText(message + "\n")
        if focus_status:
            wx.CallAfter(self.status.SetFocus)
        if speak and self.speak_status:
            try:
                self.speaker.speak(message)
            except Exception:
                pass

    # ---------------------------------------------------------------- files
    def add_files(self, paths):
        added = 0
        for path in paths:
            p = Path(path)
            if p not in self.files:
                self.files.append(p)
                self.file_list.Append("%s  (%s)" % (p.name, p.parent.name))
                added += 1
        self._update_buttons()
        return added

    def on_add(self, _event=None):
        wildcard = "PDF files (*.pdf)|*.pdf|All files (*.*)|*.*"
        with wx.FileDialog(self, "Choose PDF files", wildcard=wildcard,
                           style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                self.instructions.SetFocus()
                return
            paths = dialog.GetPaths()
        self.add_files(paths)
        self.say("%d file%s in the list. %s selected." % (
            len(self.files), "" if len(self.files) == 1 else "s",
            self.files[-1].name if self.files else "none"))
        self.file_list.SetFocus()

    def on_remove(self, _event=None):
        index = self.file_list.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.files):
            self.say("No file is selected.", focus_status=True)
            return
        removed = self.files.pop(index)
        self.file_list.Delete(index)
        if self.files:
            self.file_list.SetSelection(min(index, len(self.files) - 1))
        self._update_buttons()
        self.say("Removed %s. %d file%s left." % (
            removed.name, len(self.files), "" if len(self.files) == 1 else "s"))

    def _update_buttons(self):
        ready = self.last_output is not None
        self.convert_button.Enable(bool(self.files) and not self._busy)
        self.remove_button.Enable(bool(self.files) and not self._busy)
        self.listen_button.Enable(ready and not self._busy)
        self.audio_button.Enable(ready and not self._busy)
        self.open_button.Enable(ready)
        self.change_button.Enable(not self._busy)

    # --------------------------------------------------------------- output
    def on_change_language(self, event=None):
        value = self.lang_items.get(event.GetId()) if event is not None else self.lang
        if not value:
            return
        self.lang = value
        self.settings["lang"] = value
        save_settings(self.settings)
        self.say("The Word file will be tagged %s." % {
            "detect": "by reading each paragraph: Hindi in Hindi, the rest in English",
            "hi-IN": "as Hindi",
            "en-US": "as English"}[value])

    def on_toggle_furniture(self, _event=None):
        self.keep_furniture = self.keep_furniture_box.IsChecked()
        self.settings["keep_furniture"] = self.keep_furniture
        save_settings(self.settings)
        self.say("Page headers and footers will be %s." % (
            "kept" if self.keep_furniture
            else "left out, and the result will say how many were left out"))

    def on_change_output(self, _event=None):
        with wx.DirDialog(self, "Choose the output folder", defaultPath=str(self.output_dir),
                          style=wx.DD_DEFAULT_STYLE) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            self.output_dir = Path(dialog.GetPath())
        self.output_box.SetValue(str(self.output_dir))
        self.settings["output_dir"] = str(self.output_dir)
        save_settings(self.settings)
        self.say("Output folder is %s" % self.output_dir)

    def on_open_output(self, _event=None):
        target = self.last_output.parent if self.last_output else self.output_dir
        try:
            target.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(target))  # noqa: S606
            else:
                wx.LaunchDefaultApplication(str(target))
            self.say("Opened %s" % target, speak=False)
        except Exception as exc:  # noqa: BLE001
            self.say("Could not open the folder: %s" % exc)

    # --------------------------------------------------------------- models
    def _check_models(self):
        """Runs on a worker thread at startup."""
        present = models_present()
        trace("app: models present: %s; HF_HOME: %r; data: %r" % (
            present, os.environ.get("HF_HOME", ""), str(paths.data_dir())))
        if present:
            wx.CallAfter(self.say, "The OCR models are ready. Add a PDF to begin.", False)
        elif self._automate or self._screenshot:
            # A test run must never sit on a modal dialog waiting for a click.
            wx.CallAfter(self.say, "The OCR models are missing; the model prompt "
                                   "is skipped in an automated run.", False)
        else:
            wx.CallAfter(self._offer_models)

    def _offer_models(self):
        message = model_prompt(MODEL_MB_APPROX)
        with wx.MessageDialog(self, message, "OCR models", wx.YES_NO | wx.ICON_QUESTION) as dialog:
            dialog.SetYesNoLabels("&Download now", "&Not now")
            answer = dialog.ShowModal()
        if answer == wx.ID_YES:
            self.on_download_models()
        else:
            self.say("Not downloaded. You can fetch the models later from the "
                     "Convert menu, Download OCR models.", focus_status=True)

    def on_download_models(self, _event=None):
        if models_present():
            self.say("The OCR models are already here. Nothing to download.", focus_status=True)
            return
        if self._downloading:
            self.say("The models are already downloading. Wait for that window, or "
                     "press Cancel in it.", focus_status=True)
            return
        self._downloading = True
        self._stop_download = False
        cancelled = {"yes": False}
        dialog = ProgressDialog(self, "Downloading the OCR models")
        self._download_error = None

        def work():
            try:
                download_models(progress=lambda fraction, message: wx.CallAfter(
                    step_dialog, dialog, message, fraction),
                    cancel=lambda: dialog.cancelled or self._stop_download)
            except ConversionCancelled:
                cancelled["yes"] = True
                wx.CallAfter(step_dialog, dialog, "Download cancelled.")
            except (ModelError, Exception) as exc:  # noqa: BLE001
                self._download_error = short_error(exc)
                wx.CallAfter(step_dialog, dialog, "Download failed.")
            finally:
                self._downloading = False
                wx.CallAfter(dialog.EndModal, wx.ID_OK)

        threading.Thread(target=work, daemon=True).start()
        dialog.ShowModal()
        dialog.Destroy()
        if self._download_error:
            self.say(self._download_error, focus_status=True)
        elif cancelled["yes"]:
            self.say("The download was cancelled before it finished. Start it again "
                     "from the Convert menu, Download OCR models.", focus_status=True)
        elif models_present():
            self.say("The OCR models are ready. Add a PDF, then press Convert.", focus_status=True)
        else:
            self.say("The models are still missing. Press Convert to try again.", focus_status=True)

    def _download_quietly(self, then):
        """Download the models without a dialog, for an automated run."""
        if self._downloading:
            wx.CallAfter(self.say, "The models are already downloading.", False)
            return
        self._downloading = True
        self._stop_download = False

        def work():
            try:
                download_models(progress=lambda fraction, message: wx.CallAfter(
                    self._quiet_progress, message, fraction),
                    cancel=lambda: self._stop_download)
            except Exception as exc:  # noqa: BLE001
                # A test run that cannot fetch its models has failed, even if
                # the window behaved: say so in the trace and in the exit code.
                trace("automation: the model download failed: %r" % (exc,))
                self.exit_code = 5
                wx.CallAfter(self.say, "The OCR models could not be downloaded: %s"
                             % short_error(exc), False)
                wx.CallAfter(self._capture_and_exit)
                return
            finally:
                self._downloading = False
            wx.CallAfter(self.say, "The OCR models are ready.", speak=False)
            wx.CallAfter(then)

        threading.Thread(target=work, daemon=True).start()

    def _quiet_progress(self, message, fraction):
        if message:
            self.status.SetLabel(message)
            self.status.Wrap(max(400, self.GetClientSize().width - 80))
            self.log.AppendText(message + "\n")
        if fraction is not None:
            self.gauge.SetValue(max(0, min(100, int(round(fraction * 100)))))

    # ------------------------------------------------------------ converting
    def on_convert(self, _event=None):
        if self._busy:
            return
        if not self.files:
            self.say("Add a PDF first. The Add PDF files button is the first button.", focus_status=True)
            return
        if not models_present():
            if self._automate or self._screenshot:
                # An automated run has nobody to click a dialog: fetch the models
                # and carry on, saying what is happening.
                trace("automation: the OCR models are missing, fetching them")
                self.say("The OCR models are missing. Downloading them for this "
                         "automated run.", speak=False)
                self._download_quietly(self.on_convert)
            else:
                self._offer_models()
            return
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            self.say("The output folder cannot be written to: %s. Choose another "
                     "folder with Change output folder, Ctrl+D." % self.output_dir,
                     focus_status=True)
            return
        except (FileExistsError, NotADirectoryError):
            self.say("%s is a file, not a folder, so the Word file cannot go there. "
                     "Choose another folder with Ctrl+D." % self.output_dir,
                     focus_status=True)
            return
        except OSError as exc:
            self.say("The output folder cannot be used: %s. Choose another one with "
                     "Change output folder, Ctrl+D." % (exc.strerror or exc),
                     focus_status=True)
            return

        # Two PDFs can share a name, and a previous run leaves its .docx behind:
        # every input gets its own name and nothing already on disk is replaced.
        targets = unique_output_names(self.files, self.output_dir)
        renamed = [(path, out, reason) for path, out, reason in targets if reason]
        if renamed:
            self.say("The Word file gets a different name, because %s: %s" % (
                renamed[0][2],
                "; ".join("%s becomes %s" % (path.name, out.name)
                          for path, out, _reason in renamed)))

        self._busy = True
        self._cancelled = False
        self._update_buttons()
        dialog = ProgressDialog(self, "Converting %d file%s" % (
            len(targets), "" if len(targets) == 1 else "s"),
            on_cancel=self._mark_cancelled)
        self._progress = dialog
        threading.Thread(target=self._convert_worker, args=(dialog, targets), daemon=True).start()
        dialog.ShowModal()
        dialog.Destroy()
        self._progress = None

    def _convert_worker(self, dialog, targets):
        done, failed = [], []
        options = ConvertOptions(lang=self.lang, dpi=self.dpi,
                                 keep_furniture=self.keep_furniture)
        total = len(targets)
        for index, (path, output, _renamed) in enumerate(targets, 1):
            if dialog.cancelled:
                break
            wx.CallAfter(step_dialog, dialog, "File %d of %d: %s" % (index, total, path.name))

            def progress(fraction, message, index=index):
                overall = ((index - 1) + (fraction or 0.0)) / total
                wx.CallAfter(step_dialog, dialog, message, overall)

            try:
                result = convert_pdf(path, output, options, progress=progress,
                                     cancel=lambda: dialog.cancelled)
            except ConversionCancelled:
                break
            except (ConversionError, Exception) as exc:  # noqa: BLE001
                failed.append((path.name, str(exc)))
                wx.CallAfter(step_dialog, dialog, "Failed: %s" % exc)
                continue
            done.append(result)
        wx.CallAfter(self._batch_done, dialog, done, failed)

    def _batch_done(self, dialog, done, failed):
        self._busy = False
        if done:
            self.last_output = done[-1].output_path
            self._converted = done
        self._update_buttons()
        if dialog is not None:
            # The user may have closed the window already, after cancelling.
            try:
                dialog.step("Finished")
                dialog.EndModal(wx.ID_OK)
            except Exception:
                pass

        parts = []
        if done:
            last = done[-1]
            parts.append("Converted %d file%s. The last one is %s. %s" % (
                len(done), "" if len(done) == 1 else "s",
                last.output_path.name, last.summary()))
        if failed:
            parts.append("%d file%s could not be converted: %s" % (
                len(failed), "" if len(failed) == 1 else "s",
                "; ".join(error if name in error else "%s: %s" % (name, error)
                          for name, error in failed)))
        if not parts:
            if self._cancelled:
                parts.append("Cancelled. Nothing was converted, and nothing was "
                             "written to the output folder.")
            else:
                parts.append("Nothing was converted. The PDF held no readable text; "
                             "check that it is the right file and try again.")
        self.say(" ".join(parts), focus_status=True)
        self.gauge.SetValue(100 if done and not failed else 0)
        trace("automation: converted %d, failed %d" % (len(done), len(failed)))
        if not done:
            # A test run that converted nothing has failed, even if the window
            # behaved; the exit code is what the runner reads.
            self.exit_code = 3
        if self._automate:
            wx.CallLater(900, self._capture_and_exit)

    def _mark_cancelled(self):
        """Remember that the user stopped this batch, and say what happens next."""
        self._cancelled = True
        self.say("Stopping after the page being read. This window closes by "
                 "itself in a few seconds even if the page is slow.")
        wx.CallLater(5000, self._close_progress_if_stuck, self._progress)

    def on_cancel(self, _event=None):
        if self._progress is not None:
            self._progress.cancelled = True
            # A slow page must never trap the user in a modal dialog.
            self._mark_cancelled()
        elif self._downloading:
            self._stop_download = True
            self.say("Stopping the model download.")

    def _close_progress_if_stuck(self, dialog):
        """Close the progress window even if the worker has not finished yet."""
        if dialog is None or dialog is not self._progress:
            return
        step_dialog(dialog, "Stopped. The page being read was finished in the "
                            "background.")
        try:
            dialog.EndModal(wx.ID_CANCEL)
        except Exception:
            pass

    # --------------------------------------------------------------- speech
    def on_toggle_speak(self, _event=None):
        self.speak_status = self.speak_item.IsChecked()
        self.settings["speak_status"] = self.speak_status
        save_settings(self.settings)
        self.say("Status announcements are %s." % ("on" if self.speak_status else "off"),
                 speak=False)

    def on_speech_engines(self, _event=None):
        with wx.MessageDialog(self, tts.describe(), "Speech engines",
                              wx.OK | wx.ICON_INFORMATION) as dialog:
            dialog.ShowModal()

    def _output_still_there(self, action):
        """The .docx can be moved, deleted or on a stick that was pulled out."""
        if not self.last_output:
            self.say("Convert a PDF first, then %s." % action, focus_status=True)
            return False
        if not self.last_output.exists():
            self.say("The Word file is not there any more: %s. Convert the PDF again "
                     "to make a new one, then %s." % (self.last_output, action),
                     focus_status=True)
            return False
        return True

    def on_listen(self, _event=None):
        if not self._output_still_there("press Listen"):
            return
        try:
            dialog = ListenDialog(self, self.last_output, self.speaker)
        except Exception as exc:  # noqa: BLE001
            self.say("The Word file could not be read: %s. Convert the PDF again to "
                     "make a new one." % short_error(exc), focus_status=True)
            return
        dialog.ShowModal()
        dialog.Destroy()

    def on_save_audio(self, _event=None):
        if not self._output_still_there("save the audio"):
            return
        default = str(self.last_output.with_suffix(".wav"))
        with wx.FileDialog(self, "Save the document as audio", defaultFile=default,
                           wildcard="WAV audio (*.wav)|*.wav",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            target = dialog.GetPath()
        self.say("Writing the audio file. This can take a minute on a slow machine.")
        text = "\n".join(reader.document_lines(self.last_output))
        write_audio(self.speaker, text, target,
                    lambda message: self.say(message, True, True))

    # ----------------------------------------------------------------- help
    def on_shortcuts(self, _event=None):
        text = (
            "Ctrl+O  add PDF files\n"
            "Delete  remove the selected file\n"
            "Ctrl+Enter  start the conversion\n"
            "Escape  cancel a conversion in progress\n"
            "Ctrl+L  listen to the converted document\n"
            "Ctrl+S  save the document as a WAV audio file\n"
            "Ctrl+D  change the output folder\n"
            "Ctrl+Shift+O  open the output folder\n"
            "F5  start the conversion\n"
            "F1  this list\n"
            "Alt  reach the menu bar, then arrow keys\n\n"
            "The chosen files are a single list: up and down arrows move, "
            "Enter converts, Delete removes.")
        with wx.MessageDialog(self, text, "Keyboard shortcuts", wx.OK | wx.ICON_INFORMATION) as dialog:
            dialog.ShowModal()

    def on_about(self, _event=None):
        if paths.is_portable():
            where = ("This is the portable copy: it keeps its settings and the OCR "
                     "models in a data folder beside the program, so the whole "
                     "folder can be moved to another computer.\n\nSettings: %s\n"
                     "OCR models: %s\n\n" % (paths.data_dir(), hub_dir()))
        else:
            where = ("Your settings are kept in your own user folder, here: %s\n"
                     "The OCR models are kept in the Hugging Face cache, here: %s\n\n"
                     % (paths.data_dir(), hub_dir()))
        text = (
            "%s\n\n"
            "Turns a PDF into a Word file that a screen reader can read properly: "
            "real headings, real tables, real lists.\n\n"
            "Everything happens on this computer. There is no account, no cloud "
            "and no upload. The only time the app uses the internet is when it "
            "downloads the OCR models, once.\n\n"
            "%s"
            "This app is free and open source. Source code:\n"
            "https://github.com/saralhq/spasht\n\n"
            "Reading is done by Indra OCR. The app is MIT licensed; the OCR "
            "models have their own licence, shown in THIRD_PARTY.md in the "
            "source." % (APP_NAME, where))
        with wx.MessageDialog(self, text, "About %s" % APP_NAME,
                              wx.OK | wx.ICON_INFORMATION) as dialog:
            dialog.ShowModal()

    # ---------------------------------------------------------------- close
    def on_close(self, _event=None):
        trace("on_close: entered")
        if self._busy:
            with wx.MessageDialog(
                    self, "A conversion is still running. Closing now stops it, and "
                          "the Word file it was writing may be incomplete.",
                    "Still converting", wx.YES_NO | wx.ICON_QUESTION) as dialog:
                dialog.SetYesNoLabels("&Stop and close", "&Keep converting")
                if dialog.ShowModal() != wx.ID_YES:
                    return
            if self._progress is not None:
                self._progress.cancelled = True
            # Give the worker a moment to stop cleanly, so a half-written .docx is
            # not left behind by a killed daemon thread.
            deadline = time.time() + 15
            while self._busy and time.time() < deadline:
                time.sleep(0.1)
        self.settings["output_dir"] = str(self.output_dir)
        self.settings["speak_status"] = self.speak_status
        save_settings(self.settings)
        trace("on_close: settings saved")
        try:
            self.speaker.stop()
        except Exception as exc:  # noqa: BLE001
            trace("on_close: the speech engine would not stop: %r" % (exc,))
        trace("on_close: speech stopped")
        try:
            self.speaker.close()
        except Exception:
            pass
        self.Destroy()
        trace("on_close: window destroyed")

    # ------------------------------------------------------------ automation
    def _run_automation(self):
        self.add_files(self._automate)
        self.say("Added %d file%s." % (len(self._automate),
                                       "" if len(self._automate) == 1 else "s"), speak=False)
        wx.CallLater(400, self.on_convert)

    def _capture_and_exit(self):
        trace("automation: capture and exit")
        if self._screenshot:
            try:
                capture_window(self, self._screenshot)
                print("screenshot written to %s" % self._screenshot)
                trace("automation: screenshot written")
            except Exception as exc:  # noqa: BLE001
                print("screenshot failed: %s" % exc)
                trace("automation: screenshot failed: %r" % (exc,))
                self.exit_code = 4
        trace("automation: closing the window")
        self.Close(True)
        trace("automation: Close returned")


def capture_window(window, path):
    """Save what is on screen for this window (works under a virtual display)."""
    position = window.GetScreenPosition()
    size = window.GetSize()
    screen = wx.ScreenDC()
    bitmap = wx.Bitmap(size.width, size.height)
    memory = wx.MemoryDC(bitmap)
    memory.Blit(0, 0, size.width, size.height, screen, position.x, position.y)
    memory.SelectObject(wx.NullBitmap)
    bitmap.SaveFile(str(path), wx.BITMAP_TYPE_PNG)


def stop_progress_monitor():
    """Stop the progress-bar monitor thread, which outlives the window.

    tqdm, which the model downloader brings in, starts a global monitor thread
    the first time a progress bar is made, even one that never draws anything.
    A windowed build has no console for it to write to, and it was still there
    after the window had gone, holding the process open.
    """
    try:
        for name in ("tqdm._monitor", "tqdm.monitor"):
            try:
                module = __import__(name, fromlist=["_monitor"])
            except Exception:
                continue
            running = getattr(module, "_monitor", None)
            if running is not None:
                running.exit()
                trace("app: stopped the progress monitor")
            return
    except Exception as exc:  # noqa: BLE001
        trace("app: the progress monitor would not stop: %r" % (exc,))


def dump_threads():
    """Write down every thread and where it is, for a run that will not end."""
    import traceback

    frames = sys._current_frames()
    for thread in threading.enumerate():
        trace("thread %s daemon=%s alive=%s" % (thread.name, thread.daemon, thread.is_alive()))
        frame = frames.get(thread.ident)
        if frame is None:
            continue
        for line in traceback.format_stack(frame)[-8:]:
            for part in line.strip().splitlines():
                trace("    " + part.strip())


class App(wx.App):
    """The app, with the trace on when PDF2AW_TRACE asks for one."""

    def OnInit(self):
        trace("app: started")
        return True

    def OnExceptionInMainLoop(self):
        """Say what happened and keep the window open.

        Returning False tells wx to re-raise, which ends the program: a missing
        output file used to close the app with no message at all.  A blind user
        gets more from a window that is still there with a sentence in it.
        """
        problem = sys.exc_info()[1]
        trace("app: exception in the main loop: %r" % (problem,))
        try:
            frame = self.GetTopWindow()
            if frame is not None and hasattr(frame, "say"):
                frame.say("Something went wrong: %s. The app is still open, so you "
                          "can try again." % short_error(problem), speak=False)
        except Exception:
            pass
        return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="%s" % APP_NAME)
    parser.add_argument("--screenshot", default=None,
                        help="write a PNG of the window and quit (for tests)")
    parser.add_argument("--automate", nargs="*", default=[],
                        help="convert these PDFs on start, then quit (for tests)")
    parser.add_argument("--selftest", action="store_true",
                        help="import everything, print versions, exit 0")
    args = parser.parse_args(argv)

    if args.selftest:
        import json as _json

        from . import __version__
        from .engine import models_present as _models_present

        info = {
            "version": __version__,
            "wx": wx.version(),
            "speech": tts.default_speaker().description,
            "models_present": _models_present(),
            "paths": paths.describe(),
        }
        # A windowed build has no stdout at all, so also leave a file behind
        # that a test can read.
        try:
            import tempfile

            out = Path(tempfile.gettempdir()) / "pdf2aw-selftest.json"
            out.write_text(_json.dumps(info, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        if sys.stdout is not None:
            print(_json.dumps(info, ensure_ascii=False))
        # A data folder that cannot be written to is a real failure, not a note.
        return 3 if info["paths"]["data_dir_error"] else 0

    app = App(False)

    problem = paths.check_data_dir()
    if problem:
        # A sentence the user can act on, never a traceback.
        if sys.stdout is not None:
            print(problem)
        with wx.MessageDialog(None, problem, "%s cannot start" % APP_NAME,
                              wx.OK | wx.ICON_ERROR) as dialog:
            dialog.ShowModal()
        return 1

    frame = MainFrame(automate=args.automate, screenshot=args.screenshot)
    frame.Show()
    app.MainLoop()
    trace("app: the main loop returned")
    stop_progress_monitor()
    if frame.automated:
        # A test run must always end.  Whoever started it is waiting on the exit
        # code, and there is nobody in front of the window to close it, so
        # leaving is this program's job.  First say what was still running, in
        # case something held the process up on the way out.
        dump_threads()
        trace("app: leaving with %d" % frame.exit_code)
        os._exit(frame.exit_code)
    return frame.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
