"""The pages of the one window: Home and Text to voice.

A page is not a window.  Moving between pages keeps the same window, the same
taskbar button and the same frame, so nothing is left behind and Alt+Tab never
has to be used to find something again.

Every page follows the same shape: a read-only heading that takes focus when
the page opens, the page's own controls in the order they are seen, then the
Status control, then Back where there is somewhere to go back to.
"""

from __future__ import annotations

import re
import tempfile
import threading
from pathlib import Path

import wx

from . import settings as settings_module
from . import tts, voices
from .dialogs import CompletionDialog, ProgressWindow
from .shortcuts import button_caption
from .widgets import (FocusableLabel, StatusControl, caption, describe_controls,
                      heading, labelled_button, show_menu)

HOME_HEADING = ("Spasht home. Menu bar: Application, Tools, Help. Press Alt for the "
                "menu bar. Press F1 for all shortcuts.")
HOME_HELP = ("Press Alt for the menu bar. Press F1 for all shortcuts. "
             "Tab moves through the buttons on this page.")
TTS_HEADING = ("Text to voice. Type or paste text, then press Generate. Speech is "
               "generated on this device. Your text and audio are not sent anywhere. "
               "Menu bar: Text to voice, Tools, Help.")


class Page(wx.Panel):
    """What every page has: a name, a heading, a status, and a way back."""

    name = ""
    window_title = "Spasht"
    menu_name = "&Application"

    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        # Set when this page lives in a window of its own (see job_windows.py).
        # A page in a window owns no key that closes it: the window does.
        self.host = None
        self.sizer = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(self.sizer)
        self.status = StatusControl(self)
        self.build()
        describe_controls(self)

    def opening_words(self) -> str:
        """What this page says about itself when it opens, and only then."""
        heading = getattr(self, "heading", None)
        if heading is None:
            return ""
        return getattr(heading, "description", "") or heading.GetHelpText() or ""

    # -- to be filled in by each page --------------------------------------
    def build(self) -> None:
        raise NotImplementedError

    def focus_first(self) -> None:
        raise NotImplementedError

    def menu_items(self):
        """(label, help, handler) for this page's own menu, in order."""
        return []

    def shortcuts(self):
        """(modifiers, key, handler) that work while this page is showing."""
        return []

    def on_hide(self) -> None:
        """Called when the page is left.  Nothing is said from here."""

    # -- helpers ------------------------------------------------------------
    def say(self, message: str, speak: bool = True) -> None:
        """The page's own line, then the window's: text, never a focus stop."""
        self.status.set_text(message)
        self.frame.say(message, speak=speak)

    def context_items(self):
        """What the Apps key offers here: this page's own commands."""
        return [entry for entry in self.menu_items() if entry[0] is not None]

    def context_items_for(self, control):
        """The menu for the control that has focus."""
        return self.context_items()

    def on_context_menu(self, event) -> None:
        control = event.GetEventObject()
        items = self.context_items_for(control)
        if not items:
            event.Skip()
            return
        show_menu(control, items)

    def on_char_hook(self, event) -> None:
        """Escape closes the window; Backspace does nothing, anywhere.

        A page inside a job window leaves Escape to that window, which asks
        before it throws anything away.  Backspace has no handler at all: a key
        that deletes a chosen PDF or a typed text when it is pressed by mistake
        is a key this app does not answer to.
        """
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            if self.host is not None:
                event.Skip()
                return
            self.frame.go_home(self)
            return
        event.Skip()


class HomePage(Page):
    """Where the app opens: three buttons and a status line."""

    name = "Home"
    window_title = "Spasht"
    menu_name = "&Application"

    def build(self) -> None:
        self.heading = heading(self, HOME_HEADING)
        self.sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 12)

        self.convert_button = labelled_button(
            self, "&Convert PDF\tAlt+1", "Convert PDF. Opens the Convert PDF window.")
        self.voice_button = labelled_button(
            self, "Convert your &text into natural voice\tAlt+2",
            "Convert your text into natural voice. Opens the Text to voice window.")
        self.models_button = labelled_button(
            self, "&Download Models\tAlt+3",
            "Download Models. Opens the Download Models page.")
        for button in (self.convert_button, self.voice_button, self.models_button):
            self.sizer.Add(button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        # On the page, in words: this is how the menu bar is reached, and it
        # stays where the reader can find it.
        self.help_line = caption(self, HOME_HELP)
        self.help_line.Wrap(760)
        self.sizer.Add(self.help_line, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        self.convert_button.Bind(wx.EVT_BUTTON, lambda _e: self.frame.show_page("Convert PDF"))
        self.voice_button.Bind(wx.EVT_BUTTON, lambda _e: self.frame.show_page("Text to voice"))
        self.models_button.Bind(wx.EVT_BUTTON, lambda _e: self.frame.show_page("Download Models"))

        self.sizer.Add(self.status, 0, wx.ALL | wx.EXPAND, 12)
        self.sizer.AddStretchSpacer()

    def focus_first(self) -> None:
        # The heading is not a Tab stop any more, so the first real control
        # takes the focus when Home opens.
        self.convert_button.SetFocus()

    def menu_items(self):
        return [
            ("&Convert PDF\tAlt+1", "Open the Convert PDF window",
             lambda: self.frame.show_page("Convert PDF")),
            ("Convert PDF and document and text into &audio\tAlt+2",
             "Make audio from a PDF, a document, a text file or typed text",
             lambda: self.frame.open_audio_source()),
            ("Open output &folder", "Open the folder documents are saved in",
             lambda: self.frame.open_output_folder()),
            (None, None, None),
            ("E&xit\tCtrl+Q", "Close the app", lambda: self.frame.Close()),
        ]


class TtsPage(Page):
    """Text to voice: Generate, the text, the voice, the language, play, save."""

    name = "Text to voice"
    window_title = "Spasht \u2014 Text to voice"
    menu_name = "&Text to voice"

    def build(self) -> None:
        self.audio_path: Path | None = None
        self.audio_key = None
        self.generating = False
        self._cancel = False
        self._window = None
        self._temp_dir: Path | None = None
        self._saved_path: Path | None = None
        self._missing_label = None
        self._missing_button = None

        self.heading = heading(self, TTS_HEADING)
        self.sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 12)

        # The order is the order the work happens in: the text, what reads it,
        # then the button that makes the audio.
        self.text_label = caption(self, "Text to speak")
        self.sizer.Add(self.text_label, 0, wx.LEFT, 12)
        self.text = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_RICH2, size=(-1, 260))
        self.text.SetName("Text to speak. Multiline. Enter starts a new line. "
                          "Ctrl+Enter generates audio.")
        self.sizer.Add(self.text, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        # The voice, then the language it speaks.  Language sits next to the
        # voice so changing what the text sounds like is not a trip into
        # Settings and back.  Each label is the control's name, read with it.
        self.voice = wx.ComboBox(self, style=wx.CB_READONLY,
                                 choices=voices.voice_names())
        self.voice.SetName("Voice")
        self.sizer.Add(caption(self, "Voice"), 0, wx.LEFT, 12)
        self.sizer.Add(self.voice, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.language = wx.ComboBox(self, style=wx.CB_READONLY, choices=[])
        self.language.SetName("Language")
        self.sizer.Add(caption(self, "Language"), 0, wx.LEFT, 12)
        self.sizer.Add(self.language, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.generate_button = labelled_button(
            self, "&Generate\tCtrl+Enter",
            "Generate. Generates audio from your text. Ctrl+Enter.")
        self.sizer.Add(self.generate_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        # Play and Pause, one control, because they are one decision.
        self.play_button = labelled_button(self, "&Play\tCtrl+P",
                                           "Play. Plays the generated audio. Ctrl+P.")
        self.play_button.Enable(False)
        self.sizer.Add(self.play_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        # Where a missing model is reported: on this page, in focus, never as a
        # popup that takes the text away.
        self.missing_row = wx.BoxSizer(wx.HORIZONTAL)
        self.sizer.Add(self.missing_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.sizer.Add(self.status, 0, wx.ALL | wx.EXPAND, 12)

        self.generate_button.Bind(wx.EVT_BUTTON, lambda _event: self.on_generate())
        self.play_button.Bind(wx.EVT_BUTTON, lambda _event: self.on_play())
        self.voice.Bind(wx.EVT_COMBOBOX, self._on_voice)
        self.language.Bind(wx.EVT_COMBOBOX, self._on_language)
        self.text.Bind(wx.EVT_TEXT, self._on_text_changed)
        self.text.Bind(wx.EVT_CHAR_HOOK, self._on_text_key)
        self.text.Bind(wx.EVT_CONTEXT_MENU, self.on_context_menu)
        self.Bind(wx.EVT_CONTEXT_MENU, self.on_context_menu)

        self._fill_voice()
        self._fill_languages()
        self._refresh_names()

    # ------------------------------------------------------------ the model
    def _fill_languages(self) -> None:
        """The language list comes from the model, never from this file."""
        languages = []
        try:
            languages = self.frame.engine.languages()
        except Exception:
            languages = []
        self.languages = languages
        self.language.Clear()
        for language in languages:
            self.language.Append(language.label)
        chosen = settings_module.language_choices(languages)
        wanted = self.frame.settings.get("language") or ""
        index = 0
        for position, (code, _label) in enumerate(chosen):
            if code == wanted:
                index = position
                break
        if chosen:
            self.language.SetSelection(index)
            self.language.Enable(True)
        else:
            self.language.SetSelection(wx.NOT_FOUND)
            self.language.Enable(False)

    def _fill_voice(self) -> None:
        name = voices.clean(self.frame.settings.get("voice"))
        index = voices.voice_names().index(name) if name in voices.voice_names() else 0
        self.voice.SetSelection(index)

    def _refresh_names(self) -> None:
        """Each control's name says what it is, what it is set to, and what it does."""
        voice_name = self.voice.GetValue() or voices.DEFAULT_VOICE
        self.voice.SetName("Voice. %s. The voice that reads your text." % voice_name)
        if self.languages:
            label = self.language.GetValue()
            self.language.SetName("Language. %s. The language the voice speaks." % label)
        else:
            self.language.SetName("Language. Not listed until the voice model is installed.")

    def current_language_code(self) -> str:
        index = self.language.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.languages):
            return ""
        return self.languages[index].code

    def current_language_label(self) -> str:
        index = self.language.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.languages):
            return ""
        return self.languages[index].label

    # -------------------------------------------------------------- changing
    def _on_voice(self, _event=None):
        self.frame.settings["voice"] = self.voice.GetValue()
        self.frame.save_settings()
        self._refresh_names()
        self._audio_stale()

    def _on_language(self, _event=None):
        self.frame.settings["language"] = self.current_language_code()
        self.frame.save_settings()
        self._refresh_names()
        self._audio_stale()

    def _on_text_changed(self, _event=None):
        self._audio_stale()

    def _on_text_key(self, event):
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            if self.host is not None:
                # The window asks before it throws a typed text away.
                event.Skip()
                return
            # Out of the box, onto the first control.  Nothing typed is ever
            # lost, and Escape is still the way back to the home page.
            self.generate_button.SetFocus()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and event.ControlDown():
            # Ctrl+Enter has to generate from inside the box too: a multiline
            # box would otherwise take it as a new line and the promise in the
            # box's own name would be false.
            self.on_generate()
            return
        event.Skip()

    def _audio_stale(self) -> None:
        """The old audio no longer matches the text, so it is not offered.

        A stale recording that still plays is worse than no recording: it says
        the words the user has just changed.
        """
        if self.audio_path is None:
            return
        self.audio_path = None
        self.audio_key = None
        self.frame.player.stop()
        self._set_play_label("Play")
        self.play_button.Enable(False)
        self.frame.refresh_menu()

    # ------------------------------------------------------------- generate
    def _key(self):
        return (self.text.GetValue(), self.voice.GetValue(),
                self.current_language_code(),
                float(self.frame.settings.get("speed", 1.0)),
                int(self.frame.settings.get("steps", 8)))

    def on_generate(self, _event=None):
        if self.generating:
            return
        text = self.text.GetValue().strip()
        if not text:
            self.say("Enter text to generate audio.")
            self.text.SetFocus()
            return
        if not tts.model_installed():
            self._show_missing_model()
            return
        if self.audio_path is not None and self.audio_key == self._key():
            # The same text, voice and language: the audio already exists, so
            # the second press is the save.
            self.on_save()
            return
        self._start(text)

    def _show_missing_model(self) -> None:
        if self._missing_label is None:
            self._missing_label = FocusableLabel(self, label=tts.MODEL_MISSING_TEXT)
            self._missing_label.SetName(tts.MODEL_MISSING_TEXT)
            self._missing_button = labelled_button(self, "&Download Model",
                                                   "Download Model")
            self._missing_button.Bind(
                wx.EVT_BUTTON,
                lambda _event: self.frame.download_model(
                    "supertonic-3", then=self._model_ready))
            self.missing_row.Add(self._missing_label, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
            self.missing_row.Add(self._missing_button, 0)
            self.sizer.Layout()
            self._order_missing_controls()
        self.say(tts.MODEL_MISSING_TEXT)
        self._missing_label.SetFocus()

    def _order_missing_controls(self) -> None:
        """The message and its button belong just before Status, not after Back."""
        try:
            self._missing_label.MoveAfterInTabOrder(self.play_button)
            self._missing_button.MoveAfterInTabOrder(self._missing_label)
        except Exception:
            pass

    def _model_ready(self) -> None:
        if self._missing_label is not None:
            self._missing_label.SetLabel("")
            self._missing_label.SetName("")
            self.missing_row.Clear()
            self._missing_label.Destroy()
            self._missing_button.Destroy()
            self._missing_label = None
            self._missing_button = None
            self.sizer.Layout()
        self._fill_languages()
        self._refresh_names()
        self.say("The voice model is ready. Press Generate to make the audio.")
        self.generate_button.SetFocus()

    def _start(self, text: str) -> None:
        self.generating = True
        self._cancel = False
        self.generate_button.Enable(False)
        self.play_button.Enable(False)
        # Stop the old queue before its files are removed, or the player is left
        # holding paths that no longer exist.
        self.frame.player.stop()
        if self._temp_dir is not None:
            self._clean_temp()
        self.frame.registry.acquire("supertonic-3")
        self._temp_dir = Path(tempfile.mkdtemp(prefix="spasht-tts-"))
        out = self._temp_dir / "speech.wav"
        voice = self.voice.GetValue()
        code = self.current_language_code()
        speed = float(self.frame.settings.get("speed", 1.0))
        steps = int(self.frame.settings.get("steps", 8))
        label = self.current_language_label()

        # The job gets a window of its own, the way AYDP shows a download: this
        # box goes away, the progress window takes its place, and the main
        # window is left open and usable underneath.
        window = ProgressWindow(self.frame, "Making audio%s"
                                % (" in %s" % label if label else ""),
                                on_cancel=self._mark_cancelled)
        self._window = window
        if self.host is not None:
            self.host.start_job()
        window.Show()

        def on_piece(path, index, total):
            wx.CallAfter(self._piece_ready, path, index, total)

        def progress(fraction, message):
            wx.CallAfter(window.step, message)

        def work():
            try:
                result = self.frame.engine.render(
                    text, out, voice=voice, language=code, speed=speed, steps=steps,
                    piece_dir=self._temp_dir, on_piece=on_piece, progress=progress,
                    cancel=lambda: self._cancel)
            except tts.SpeechError as exc:
                wx.CallAfter(self._failed, str(exc))
                return
            except Exception as exc:  # noqa: BLE001
                wx.CallAfter(self._failed, "The audio could not be generated: %s" % exc)
                return
            finally:
                # Whatever happened, the page must not be left thinking a run
                # is still going: Generate would then do nothing for ever.
                wx.CallAfter(self._generation_ended)
            wx.CallAfter(self._done, result)

        threading.Thread(target=work, name="generate-audio", daemon=True).start()

    def _piece_ready(self, path, index, total):
        """Each finished piece joins the queue, so audio starts before the end."""
        self.frame.player.add(path)
        if index == 1:
            self._set_play_label("Pause")

    def _mark_cancelled(self) -> None:
        """The progress window's Stop, or its Escape once the question is yes."""
        self._cancel = True

    def _generation_ended(self) -> None:
        """The worker thread is gone.  Nothing may be left waiting for it."""
        if self.generating:
            self.generating = False
            self.generate_button.Enable(True)

    def _failed(self, message: str):
        self.generating = False
        held = self.frame.registry.release("supertonic-3", finished_ok=False)
        if held:
            message = "%s %s" % (message, held)
        self.generate_button.Enable(True)
        self.say(message)
        window = self._take_window()
        if window is not None:
            try:
                window.fail(message, close=True)
            except Exception:
                pass
        # Said in a window as well: a status line is silent to a screen reader,
        # and a failure the user never hears looks like nothing happening.
        if not getattr(self.frame, "automated", False):
            with wx.MessageDialog(self.host or self.frame, message,
                                  "Audio not generated",
                                  wx.OK | wx.ICON_ERROR) as dialog:
                dialog.ShowModal()
        self._return_to_input(clear=False)

    def _done(self, result):
        self.generating = False
        self.generate_button.Enable(True)
        self.frame.player.finish_run()
        automated = getattr(self.frame, "automated", False)
        window = self._take_window()
        if getattr(result, "cancelled", False):
            self.audio_path = None
            self.audio_key = None
            self.frame.player.stop()
            self._clean_temp()
            self._set_play_label("Play")
            held = self.frame.registry.release("supertonic-3", finished_ok=False)
            sentence = ("Stopped generating audio. The text is still here.%s"
                        % (" " + held if held else ""))
            self.say(sentence)
            if window is not None:
                try:
                    window.finish("Stopped. The text is still here.", close=True)
                except Exception:
                    pass
            self._return_to_input(clear=False)
            return
        if not getattr(result, "pieces", 0) or not Path(result.path).exists():
            # The run came back with nothing: say so instead of pretending.
            # The window goes back first, or _failed has nothing to close.
            self._window = window
            self._failed("The audio was not written. Nothing came out of the "
                         "speech engine, so there is no file to play.")
            return
        self.audio_path = Path(result.path)
        self.audio_key = self._key()
        # The user has their audio now, so a delete that was waiting can happen.
        held = self.frame.registry.release("supertonic-3", finished_ok=True)
        self.play_button.Enable(True)
        self._set_play_label("Pause" if self.frame.player.playing else "Play")
        self.frame.refresh_menu()
        sentence = ("Audio ready. Press Play to hear it, or Save to MP3 to keep it.%s"
                    % (" " + held if held else ""))
        self.say(sentence)
        if window is not None:
            # Gone before the dialog appears, the same order AYDP uses.
            try:
                window.finish("Audio ready.", close=True)
            except Exception:
                pass
        if not automated:
            # AYDP's completion dialog, with this job's own two answers: open
            # the audio, or open the folder it is in.
            dialog = CompletionDialog(
                self.host or self.frame, "Audio ready", sentence,
                file_path=self.audio_path,
                folder_path=Path(self.frame.output_dir))
            dialog.ShowModal()
            dialog.Destroy()
        self._return_to_input(clear=True)

    # ------------------------------------------------------- the job window
    def _take_window(self):
        window = getattr(self, "_window", None)
        self._window = None
        return window

    def _return_to_input(self, clear: bool) -> None:
        """The same return as AYDP's download box.

        The window comes back, the box the job came from takes the keyboard,
        and on success it is empty, ready for the next text.  The audio that
        was made is kept: Play and Save still work on it.
        """
        if self.host is not None:
            self.host.finish_job()
        if clear:
            self.reset_after_job()
        else:
            self.generate_button.SetFocus()

    def has_input(self) -> bool:
        """Something typed here would be lost if the window just closed."""
        return bool(self.text.GetValue().strip())

    def reset_after_job(self) -> None:
        """An empty box and the keyboard in it; the audio that was made stays.

        ChangeValue, not SetValue: the text changed by the app is not the user
        editing it, and it must not mark the audio that was just made as stale.
        """
        self.text.ChangeValue("")
        self.text.SetFocus()

    def shortcuts(self):
        """This window's own key table: a window carries its own accelerators."""
        return [
            (wx.ACCEL_CTRL, wx.WXK_RETURN, self.on_generate),
            (wx.ACCEL_CTRL, ord("P"), self.on_play),
            (wx.ACCEL_CTRL, ord("S"), self.on_save),
            (wx.ACCEL_NORMAL, wx.WXK_DELETE, self.on_delete),
        ]

    # ----------------------------------------------------------------- play
    def _set_play_label(self, word: str) -> None:
        if word == "Pause":
            self.play_button.SetLabel(button_caption("&Pause\tCtrl+P"))
            self.play_button.SetName("Pause. Pauses the audio. Ctrl+P.")
        else:
            self.play_button.SetLabel(button_caption("&Play\tCtrl+P"))
            self.play_button.SetName("Play. Plays the generated audio. Ctrl+P.")

    def on_play(self, _event=None):
        if self.audio_path is None:
            self.say("Press Generate first, then Play.")
            self.generate_button.SetFocus()
            return
        player = self.frame.player
        if player.playing:
            player.pause()
            self._set_play_label("Play")
            self.say("Paused.")
        elif player.paused:
            player.play()
            self._set_play_label("Pause")
            self.say("Playing.")
        else:
            # Replay the file that was written, not the pieces it was built
            # from: one file, one load, and it is the file the user was told
            # about.  The pieces live in a temporary folder that can be gone.
            if self.audio_path is not None and Path(self.audio_path).exists():
                player.stop()
                player.add(self.audio_path)
                player.finish_run()
                self._set_play_label("Pause")
                self.say("Playing.")
                wx.CallLater(900, self._report_if_silent)
                return
            self.say("There is no audio file to play. Press Generate first.")
            self.generate_button.SetFocus()

    def _report_if_silent(self) -> None:
        """Say why nothing is playing, instead of doing nothing at all."""
        player = self.frame.player
        if player.playing or player.paused:
            return
        self._set_play_label("Play")
        where = self.audio_path
        if player.failed():
            self.say("This computer cannot play audio here. The audio is saved at "
                     "%s, and your own player can open it." % where)
        else:
            self.say("Nothing is playing. The audio is saved at %s, and your own "
                     "player can open it." % where)

    def player_state(self, state: str) -> None:
        """The player telling the page what it is doing."""
        if state == "idle" and self.audio_path is not None:
            self._set_play_label("Play")
        elif state == "cannot play":
            self.say("This computer cannot play audio here. The audio is saved at %s, "
                     "and your own player can open it." % self.audio_path)

    # ----------------------------------------------------------------- save
    def on_save(self, _event=None):
        if self.audio_path is None or not Path(self.audio_path).exists():
            self.say("Press Generate first, then Generate again to save the audio.")
            self.generate_button.SetFocus()
            return
        if not tts.can_write_mp3():
            self.say("This copy of the app cannot write MP3 files.")
            return
        folder = Path(self.frame.output_dir)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            folder = Path.home()
        name = self._suggested_name()
        with wx.FileDialog(self, "Save the audio", defaultDir=str(folder),
                           defaultFile=name,
                           wildcard="MP3 audio (*.mp3)|*.mp3",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                self.generate_button.SetFocus()
                return
            target = Path(dialog.GetPath())
        if target.suffix.lower() != ".mp3":
            target = target.with_suffix(".mp3")
        self.say("Writing %s. This can take a minute for a long text." % target.name)
        source = Path(self.audio_path)

        def work():
            try:
                tts.encode_mp3(source, target)
            except tts.SpeechError as exc:
                wx.CallAfter(self._save_failed, str(exc))
                return
            except Exception as exc:  # noqa: BLE001
                wx.CallAfter(self._save_failed, "The MP3 could not be written: %s" % exc)
                return
            wx.CallAfter(self._saved, target)

        threading.Thread(target=work, name="encode-mp3", daemon=True).start()

    def _saved(self, target: Path) -> None:
        self._saved_path = target
        self.say("Saved to %s. Open output folder is in the Text to voice menu."
                 % target)
        self.generate_button.SetFocus()

    def _save_failed(self, message: str) -> None:
        self.say(message)
        self.generate_button.SetFocus()

    def _suggested_name(self) -> str:
        first = (self.text.GetValue().strip().splitlines() or ["Spasht audio"])[0]
        cleaned = re.sub(r'[\\/:*?"<>|]+', " ", first).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)[:60].strip() or "Spasht audio"
        return cleaned + ".mp3"

    def context_items_for(self, control):
        """Inside the text box: the usual editing actions, then the page's own.

        Cutting the text's own menu would take copy and paste away from a user
        who types here all day, so the standard actions are put back first and
        the app's two actions come after them.
        """
        if control is self.text:
            return [
                ("&Cut", self.text.Cut),
                ("&Copy", self.text.Copy),
                ("&Paste", self.text.Paste),
                ("Select &all", self.text.SelectAll),
                None,
                ("&Delete", self.on_delete, bool(self.text.GetValue().strip())),
                ("Save to &MP3", self.on_save, self.audio_path is not None),
            ]
        return self.context_items()

    # --------------------------------------------------------------- delete
    def on_delete(self, _event=None):
        self.frame.player.stop()
        self._cancel = True
        self.text.SetValue("")
        self.audio_path = None
        self.audio_key = None
        self._set_play_label("Play")
        self.play_button.Enable(False)
        self._clean_temp()
        self.frame.refresh_menu()
        self.say("Ready.")
        self.text.SetFocus()

    def _clean_temp(self) -> None:
        if self._temp_dir is None:
            return
        import shutil

        shutil.rmtree(self._temp_dir, ignore_errors=True)
        self._temp_dir = None

    # ------------------------------------------------------------- leaving
    def on_hide(self) -> None:
        self._cancel = True
        self.frame.player.stop()
        self._set_play_label("Play")

    def focus_first(self) -> None:
        self.text.SetFocus()

    def menu_items(self):
        return [
            ("&Generate\tCtrl+Enter", "Make audio from the text",
             lambda: self.on_generate()),
            ("Save to &MP3\tCtrl+S", "Save the audio that was just made",
             lambda: self.on_save(), self.audio_path is not None),
            ("&Delete\tDelete", "Clear the text and the audio that was made from it",
             lambda: self.on_delete(), bool(self.text.GetValue().strip())),
            ("Open output &folder\tCtrl+Shift+O", "Open the folder audio is saved in",
             lambda: self.frame.open_output_folder()),
            (None, None, None),
            ("&Back to Home\tEscape", "Go back to the home page",
             lambda: self.frame.go_home(self)),
        ]

    def open_source_text(self, text: str, source: str = "") -> None:
        """Show text from elsewhere, editable, with no audio and no autoplay."""
        self.frame.player.stop()
        self._cancel = True
        self.text.SetValue(text)
        self.audio_path = None
        self.audio_key = None
        self.play_button.Enable(False)
        self._set_play_label("Play")
        count = len(text.split())
        where = (" from %s" % source) if source else ""
        self.say("Text%s is in the box, %d words. Press Generate to hear it." %
                 (where, count))
