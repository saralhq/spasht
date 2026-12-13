"""The window: one frame, pages inside it, keyboard and screen reader first.

Everything here is built from standard wx controls, because a screen reader can
only read what the operating system can see: no custom-drawn controls, no
icon-only buttons, no multi-column grids, no mouse-only actions.

The frame owns what the pages share:

* the menu bar, rebuilt when the page changes: the page's own menu first, then
  Tools and Help, which never move;
* the status line at the bottom of the window, which every message goes to;
* the settings, the model registry, the speech engine and the play queue;
* the one place a job is started from, so a button and its menu item run the
  same code and cannot behave differently.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

import wx

from . import __version__, paths, reader, settings as settings_module, speech, tts, update, voices
from . import models as models_module
from .dialogs import AudioSourceDialog, CompletionDialog, ProgressWindow
from .pages import HomePage, TtsPage
from .pages_convert import ConvertPage, ModelsPage, ShortcutsPage, WhatsNewPage
from .settings_dialog import SettingsDialog

APP_NAME = "Spasht"

FEEDBACK_EMAIL = "kumawatabhishek755@gmail.com"
ISSUES_URL = "https://github.com/saralhq/spasht/issues"
SOURCE_URL = "https://github.com/saralhq/spasht"

PAGE_CLASSES = (HomePage, ConvertPage, TtsPage, ModelsPage, WhatsNewPage, ShortcutsPage)

ID_SETTINGS = wx.NewIdRef()
ID_MODELS = wx.NewIdRef()
ID_UPDATES = wx.NewIdRef()
ID_WHATS_NEW = wx.NewIdRef()
ID_ISSUES = wx.NewIdRef()
ID_EMAIL = wx.NewIdRef()
ID_SHORTCUTS = wx.NewIdRef()
ID_ABOUT = wx.NewIdRef()
ID_OPEN_OUTPUT = wx.NewIdRef()
ID_OPEN_MANY = wx.NewIdRef()
ID_GENERATE = wx.NewIdRef()
ID_SAVE = wx.NewIdRef()
ID_PLAY = wx.NewIdRef()
ID_OPEN_PDF = wx.NewIdRef()
ID_LISTEN = wx.NewIdRef()
ID_HOME_1 = wx.NewIdRef()
ID_HOME_2 = wx.NewIdRef()
ID_HOME_3 = wx.NewIdRef()


def screen_reader_running() -> bool:
    """True when Windows says a screen reader is running.

    The app never speaks over a screen reader: two voices at once is worse than
    silence.  On anything that is not Windows the answer is "assume yes", which
    means the app keeps quiet.
    """
    if os.name != "nt":
        return True
    try:
        import ctypes

        value = ctypes.c_int(0)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x0046, 0, ctypes.byref(value), 0)
        return bool(ok) and bool(value.value)
    except Exception:
        return True


class MainFrame(wx.Frame):
    def __init__(self, automate=None, screenshot=None):
        super().__init__(None, title=APP_NAME, size=(1040, 820))
        self.settings = settings_module.load_settings()
        self.registry = models_module.ModelRegistry()
        self.engine = tts.Engine()
        self.output_dir = Path(self.settings.get("output_dir")
                               or settings_module.default_output_dir())
        self.automated = bool(automate or screenshot)
        self._automate = automate or []
        self._screenshot = screenshot
        self.exit_code = 0
        self._busy_speaking = False
        self._settings_opener = None
        self._update_running = False
        # Set the moment the window is on its way out.  A timer or a startup
        # thread that fires after the window is gone is a crash at exit, not a
        # quiet no-op, so everything that speaks or writes checks this first.
        self._closing = False
        self._whats_new_timer = None

        root = wx.BoxSizer(wx.VERTICAL)
        self.pages: dict = {}
        self.current_page = None

        self.book = wx.Simplebook(self)
        root.Add(self.book, 1, wx.EXPAND)

        self.status_line = wx.StaticText(self, label="Ready")
        self.status_line.SetName("Status line")
        root.Add(self.status_line, 0, wx.ALL | wx.EXPAND, 8)

        self.SetSizer(root)
        self.player = tts.QueuePlayer(self, on_state=self._player_state)

        for page_class in PAGE_CLASSES:
            page = page_class(self.book, self)
            self.book.AddPage(page, page.name)
            self.pages[page.name] = page
            page.Bind(wx.EVT_CHAR_HOOK, page.on_char_hook)

        self._build_accelerators()
        self.show_page("Home")
        self._whats_new_timer = wx.CallLater(1200, self._show_whats_new_once)
        self.Bind(wx.EVT_CLOSE, self.on_close)

        threading.Thread(target=self._startup_checks, daemon=True).start()
        if self._automate:
            wx.CallLater(700, self._run_automation)
        elif self._screenshot:
            wx.CallLater(1500, self._capture_and_exit)

    # ---------------------------------------------------------------- pages
    def show_page(self, name: str) -> None:
        page = self.pages.get(name)
        if page is None:
            return
        if self.current_page is page:
            page.focus_first()
            return
        if self.current_page is not None:
            self.current_page.on_hide()
        self.current_page = page
        index = self.book.FindPage(page)
        if index != wx.NOT_FOUND:
            self.book.SetSelection(index)
        self.SetTitle(page.window_title)
        self._build_menu(page)
        self.status_line.SetLabel("")
        page.status.set_text("")
        if name == "Download Models":
            page.refresh()
        if name == "What's New":
            page.reload()
        self.Layout()
        page.focus_first()
        # The page says what it is once, here, and never again while the user
        # tabs around it.
        self._speak_status(page.opening_words())

    def refresh_menu(self) -> None:
        """Rebuild the menu bar for the current page's state."""
        if self.current_page is not None:
            self._build_menu(self.current_page)

    def go_home(self, page) -> None:
        if page is not self.pages["Home"]:
            self.show_page("Home")

    def open_text_in_tts(self, text: str, source: str = "") -> None:
        self.show_page("Text to voice")
        self.pages["Text to voice"].open_source_text(text, source)

    def handle_escape(self) -> bool:
        """True when the page stopped a job instead of leaving."""
        page = self.current_page
        if isinstance(page, TtsPage) and page.generating:
            page._cancel = True
            self.say("Stopping the audio.")
            return True
        if isinstance(page, ConvertPage) and page.busy:
            dialog = getattr(page, "_dialog", None)
            if dialog is not None:
                dialog._on_cancel()
            return True
        return False

    # ---------------------------------------------------------------- words
    def say(self, message: str, speak: bool = True) -> None:
        """Write the one line that says what just happened.

        The line is text, never a focus stop: a screen reader reads it as
        status, and nobody tabbing through a page lands in it.  So nothing is
        taken away from the user to show a message, and nothing has to be
        given back afterwards.
        """
        if self._closing:
            return
        self.status_line.SetLabel(message)
        self.status_line.Wrap(max(400, self.GetClientSize().width - 40))
        if self.current_page is not None:
            self.current_page.status.set_text(message)
        self.Layout()
        self._speak_status(message, speak=speak)

    def speak_progress(self, sentence: str) -> None:
        """One sentence from a progress window, under the app's speech rules.

        The window asks for its milestones here, so a job speaks only where
        progress.py allows it, and stays quiet when a screen reader is running
        or the setting is off.
        """
        self._speak_status(sentence)

    def _speak_status(self, message: str, speak: bool = True) -> None:
        """Say one line, through the reader when one is running, else our voice.

        This is the one place that decides, so a message cannot be lost between
        two channels.  A screen reader does not read a piece of text that
        quietly changes, so with a reader running the words go to it through
        NVDA's controller client; the app's own voice stays quiet.  With no
        reader running the app speaks with its own model, as before.  A machine
        with no NVDA client at all falls back to the app's own voice rather
        than saying nothing.
        """
        if not speak or self._closing or not message:
            return
        if not self.settings.get("speak_status", True):
            return
        if screen_reader_running():
            if speech.nvda_say(message):
                return
            if speech.nvda_client_available():
                # A reader is running and it is not NVDA: it reads the window
                # itself, so the app stays quiet rather than talking over it.
                return
        if self._busy_speaking:
            return
        if not tts.model_installed():
            return

        def work():
            self._busy_speaking = True
            path = None
            try:
                import tempfile

                folder = Path(tempfile.mkdtemp(prefix="spasht-status-"))
                path = folder / "status.wav"
                self.engine.render(message, path, voice=voices.DEFAULT_VOICE,
                                   language=self.settings.get("language") or "",
                                   speed=float(self.settings.get("speed", 1.0)),
                                   steps=int(self.settings.get("steps", 8)),
                                   piece_dir=folder)
                if os.name == "nt":
                    import winsound

                    winsound.PlaySound(str(path), winsound.SND_FILENAME)
            except Exception:
                pass
            finally:
                self._busy_speaking = False

        threading.Thread(target=work, name="speak-status", daemon=True).start()

    def _player_state(self, state: str) -> None:
        page = self.pages.get("Text to voice")
        if page is not None:
            page.player_state(state)

    # ----------------------------------------------------------------- menu
    def _build_menu(self, page) -> None:
        bar = wx.MenuBar()

        own = wx.Menu()
        for entry in page.menu_items():
            if entry[0] is None:
                own.AppendSeparator()
                continue
            label, help_text, handler = entry[0], entry[1], entry[2]
            enabled = entry[3] if len(entry) > 3 else True
            item = own.Append(wx.NewIdRef(), label, help_text)
            # A command that cannot run yet is disabled in the menu, the same as
            # its button, so the two never disagree about what is possible.
            item.Enable(bool(enabled))
            self.Bind(wx.EVT_MENU, lambda _event, run=handler: run(), item)
        bar.Append(own, page.menu_name)

        tools = wx.Menu()
        tools.Append(ID_SETTINGS, "&Settings...\tCtrl+,", "Change how the app works")
        tools.Append(ID_MODELS, "&Download Models\tCtrl+M",
                     "Download, delete or read about the models")
        bar.Append(tools, "&Tools")

        help_menu = wx.Menu()
        help_menu.Append(ID_UPDATES, "&Check for Updates", "Look for a newer version")
        help_menu.Append(ID_WHATS_NEW, "What's &New", "The notes for this version")
        feedback = wx.Menu()
        feedback.Append(ID_ISSUES, "Open &GitHub Issues", "Report a problem on the project page")
        feedback.Append(ID_EMAIL, "&Email feedback", "Write to the address in the README")
        help_menu.AppendSubMenu(feedback, "&Feedback")
        help_menu.AppendSeparator()
        help_menu.Append(ID_SHORTCUTS, "&Keyboard shortcuts\tF1", "Every shortcut in one list")
        help_menu.Append(ID_ABOUT, "&About Spasht", "Version, licences and where the source is")
        bar.Append(help_menu, "&Help")

        self.SetMenuBar(bar)

        self.Bind(wx.EVT_MENU, lambda _event: self.open_settings(), id=ID_SETTINGS)
        self.Bind(wx.EVT_MENU, lambda _event: self.show_page("Download Models"), id=ID_MODELS)
        self.Bind(wx.EVT_MENU, lambda _event: self.check_updates(), id=ID_UPDATES)
        self.Bind(wx.EVT_MENU, lambda _event: self.show_page("What's New"), id=ID_WHATS_NEW)
        self.Bind(wx.EVT_MENU, lambda _event: self._open_url(ISSUES_URL), id=ID_ISSUES)
        self.Bind(wx.EVT_MENU, lambda _event: self._email_feedback(), id=ID_EMAIL)
        self.Bind(wx.EVT_MENU, lambda _event: self.show_page("Keyboard shortcuts"),
                  id=ID_SHORTCUTS)
        self.Bind(wx.EVT_MENU, lambda _event: self.show_about(), id=ID_ABOUT)

    def _build_accelerators(self) -> None:
        """One table for the whole frame; each key asks the current page.

        The labels carry the same shortcuts, so what the user hears on a button
        is what the key does.
        """
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, wx.WXK_RETURN, ID_GENERATE),
            (wx.ACCEL_CTRL, ord("S"), ID_SAVE),
            (wx.ACCEL_CTRL, ord("P"), ID_PLAY),
            (wx.ACCEL_CTRL, ord("O"), ID_OPEN_PDF),
            (wx.ACCEL_CTRL, ord("L"), ID_LISTEN),
            (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("O"), ID_OPEN_MANY),
            (wx.ACCEL_NORMAL, wx.WXK_F1, ID_SHORTCUTS),
            (wx.ACCEL_ALT, ord("1"), ID_HOME_1),
            (wx.ACCEL_ALT, ord("2"), ID_HOME_2),
            (wx.ACCEL_ALT, ord("3"), ID_HOME_3),
        ]))
        self.Bind(wx.EVT_MENU, lambda _event: self._ask("generate"), id=ID_GENERATE)
        self.Bind(wx.EVT_MENU, lambda _event: self._ask("save"), id=ID_SAVE)
        self.Bind(wx.EVT_MENU, lambda _event: self._ask("play"), id=ID_PLAY)
        self.Bind(wx.EVT_MENU, lambda _event: self._ask("open"), id=ID_OPEN_PDF)
        self.Bind(wx.EVT_MENU, lambda _event: self._ask("listen"), id=ID_LISTEN)
        self.Bind(wx.EVT_MENU, lambda _event: self._ask("open many"), id=ID_OPEN_MANY)
        self.Bind(wx.EVT_MENU, lambda _event: self.show_page("Keyboard shortcuts"),
                  id=ID_SHORTCUTS)
        self.Bind(wx.EVT_MENU, lambda _event: self.show_page("Convert PDF"), id=ID_HOME_1)
        self.Bind(wx.EVT_MENU, lambda _event: self.show_page("Text to voice"), id=ID_HOME_2)
        self.Bind(wx.EVT_MENU, lambda _event: self.show_page("Download Models"), id=ID_HOME_3)

    def _ask(self, what: str) -> None:
        """Send a shortcut to the control on this page that owns it."""
        page = self.current_page
        if page is None:
            return
        table = {
            "generate": ("on_generate", "on_convert"),
            "save": ("on_save",),
            "play": ("on_play",),
            "open": ("on_open",),
            "open many": ("on_open",),
            "listen": ("on_listen",),
            "delete": ("on_delete",),
        }
        for name in table.get(what, ()):
            method = getattr(page, name, None)
            if method is None:
                continue
            if name == "on_open":
                method(what == "open many")
            else:
                method()
            return

    # -------------------------------------------------------------- settings
    def save_settings(self) -> None:
        settings_module.save_settings(self.settings)

    def open_settings(self) -> None:
        opener = wx.Window.FindFocus()
        try:
            languages = self.engine.languages()
        except Exception:
            languages = []
        dialog = SettingsDialog(self, self.settings, languages=languages,
                                on_commit=self._commit_settings)
        dialog.ShowModal()
        dialog.Destroy()
        if opener is not None:
            # Focus goes back to the control that opened the window, and the
            # app says nothing: the screen reader reads that control itself.
            try:
                opener.SetFocus()
            except Exception:
                pass

    def _commit_settings(self, draft: dict) -> None:
        settings_module.save_or_raise(draft)
        self.settings.update(draft)
        self.output_dir = Path(self.settings.get("output_dir")
                               or settings_module.default_output_dir())
        page = self.pages.get("Text to voice")
        if page is not None:
            page._fill_voice()
            page._refresh_names()

    # ---------------------------------------------------------------- models
    def download_model(self, key: str, then=None) -> None:
        """Fetch one model in a window of its own, then say it is ready.

        The window does not block the app: it is a frame, not a dialog, and the
        work reports to it until it ends.
        """
        model = self.registry.get(key)
        if model is None:
            return
        if not self.registry.begin_download(key):
            self.say("%s is already downloading." % model.title)
            return
        # Where focus goes when this is over: the row in the model list if the
        # list is the page in front, and otherwise the control that asked.
        opener = wx.Window.FindFocus()
        window = ProgressWindow(self, "Downloading %s" % model.title,
                                on_say=self.speak_progress)
        window.Show()
        failure = {}

        def work():
            try:
                model.download(
                    progress=lambda fraction, message, counts=None: wx.CallAfter(
                        window.update, message, fraction, counts),
                    cancel=lambda: window.cancelled)
            except Exception as exc:  # noqa: BLE001
                failure["error"] = "%s" % exc
                trace("download %s failed: %s" % (key, exc))
            wx.CallAfter(finished)

        def finished():
            self.registry.end_download(key, ok=not failure)
            models_page = self.pages.get("Download Models")
            if models_page is not None:
                models_page.refresh()
            if failure:
                sentence = ("The %s download did not finish, so it is not installed. %s"
                            % (model.title, failure.get("error", "")))
                window.fail(sentence, close=self.automated)
                self.say(sentence)
                self._focus_after_download(key, opener)
                # A download that failed must not run the continuation.  An
                # automated run asks for the model from inside the conversion,
                # so calling back into it would ask for the same model again and
                # retry for ever, with no window for anyone to see it.
                if then is not None and self.automated:
                    self.conversion_finished(False)
                return
            window.finish("%s is ready." % model.title, close=self.automated)
            self.model_ready(model, opener, window)
            if then is not None:
                try:
                    then()
                except Exception:
                    pass

        threading.Thread(target=work, name="download-%s" % key, daemon=True).start()

    def model_ready(self, model, opener=None, window=None) -> None:
        """Say a download finished, in a window, then go back to its row.

        A status line is easy to miss, and a download that ends with nothing on
        screen reads as a download that did not happen.  Close is the default,
        so Enter finishes the job, and focus then goes straight to the row of
        the model that just arrived.
        """
        sentence = "%s is ready." % model.title
        self.say(sentence)
        if not self.automated:
            try:
                folder = model.folder()
            except Exception:
                folder = None
            dialog = CompletionDialog(self, "Download finished", sentence,
                                      folder_path=folder)
            dialog.ShowModal()
            dialog.Destroy()
        if window is not None:
            window._destroy()
        self._focus_after_download(model.key, opener)

    def _focus_after_download(self, key: str, opener=None) -> None:
        """The model list's own row, or the control that asked for the download."""
        page = self.pages.get("Download Models")
        if page is not None and self.current_page is page:
            page.focus_model(key)
            return
        if opener is not None:
            try:
                opener.SetFocus()
                return
            except Exception:
                pass
        if self.current_page is not None:
            self.current_page.focus_first()

    # ---------------------------------------------------------------- output
    def open_output_folder(self) -> None:
        folder = self.output_dir
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(folder))  # noqa: S606
            else:
                wx.LaunchDefaultApplication(str(folder))
            self.say("Opened %s" % folder, speak=False)
        except Exception as exc:  # noqa: BLE001
            self.say("The output folder could not be opened: %s. It is %s"
                     % (exc, folder))

    # ------------------------------------------------------------- audio from
    def open_audio_source(self) -> None:
        """The question the Application menu asks: audio from what?"""
        opener = wx.Window.FindFocus()
        dialog = AudioSourceDialog(self)
        answer = dialog.ShowModal()
        choice = dialog.choice
        dialog.Destroy()
        if opener is not None:
            try:
                opener.SetFocus()
            except Exception:
                pass
        if answer != wx.ID_OK or not choice:
            return
        if choice == "text":
            self.show_page("Text to voice")
            return
        if choice == "pdf":
            self._open_pdf_for_audio()
            return
        self._open_document_for_audio(choice)

    def _open_document_for_audio(self, choice: str = "document") -> None:
        if choice == "textfile":
            wildcard = "Text files (*.txt;*.md)|*.txt;*.md|All files (*.*)|*.*"
            title = "Open a text file"
        else:
            wildcard = "Word documents (*.docx)|*.docx|All files (*.*)|*.*"
            title = "Open a document"
        with wx.FileDialog(self, title, wildcard=wildcard,
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = Path(dialog.GetPath())
        try:
            if path.suffix.lower() == ".docx":
                text = "\n\n".join(reader.document_lines(path))
            else:
                text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            self.say("The document could not be read: %s" % exc)
            return
        self.open_text_in_tts(text, path.name)

    def _open_pdf_for_audio(self) -> None:
        """A PDF is read by the same checked path a conversion uses.

        The text the user will hear is the text that came out of that reading,
        in front of them and editable, so what is spoken is what is written
        there and not something guessed from the file.
        """
        if not self.registry.installed("indra-ocr"):
            with wx.MessageDialog(
                    self, "Reading a PDF for audio needs the OCR model, which is "
                          "not installed. Open Download Models?", "Model not found",
                    wx.YES_NO | wx.ICON_QUESTION) as dialog:
                dialog.SetYesNoLabels("Download Model", "Not now")
                if dialog.ShowModal() == wx.ID_YES:
                    self.show_page("Download Models")
            return
        with wx.FileDialog(self, "Open a PDF", wildcard="PDF files (*.pdf)|*.pdf",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = Path(dialog.GetPath())
        self._read_pdf_text(path)

    def _read_pdf_text(self, path: Path) -> None:
        import tempfile

        from .core import ConvertOptions, convert_pdf

        folder = Path(tempfile.mkdtemp(prefix="spasht-read-"))
        target = folder / (path.stem + ".docx")
        window = ProgressWindow(self, "Reading %s" % path.name,
                                on_say=self.speak_progress)
        window.Show()
        outcome = {}

        def work():
            try:
                convert_pdf(path, target, ConvertOptions(
                    mode=self.settings.get("mode", "auto"),
                    dpi=int(self.settings.get("dpi", 200)),
                    threads=int(self.settings.get("threads", 1)),
                    keep_furniture=bool(self.settings.get("keep_furniture", False))))
                outcome["text"] = "\n\n".join(reader.document_lines(target))
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = "%s" % exc
            wx.CallAfter(done)

        def done():
            if "error" in outcome:
                window.fail(outcome["error"], close=True)
                self.say("The PDF could not be read: %s" % outcome["error"])
                return
            window.finish("Finished", close=True)
            self.open_text_in_tts(outcome.get("text", ""), path.name)

        threading.Thread(target=work, name="read-pdf", daemon=True).start()

    # ------------------------------------------------------------------ help
    def _open_url(self, url: str) -> None:
        try:
            wx.LaunchDefaultApplication(url)
            self.say("Opened %s" % url, speak=False)
        except Exception:
            self.say("The page could not be opened. The address is %s" % url)

    def _email_feedback(self) -> None:
        try:
            wx.LaunchDefaultApplication("mailto:%s" % FEEDBACK_EMAIL)
            self.say("Opened a new message to %s" % FEEDBACK_EMAIL, speak=False)
        except Exception:
            with wx.MessageDialog(
                    self, "The mail app could not be opened. The address is %s"
                          % FEEDBACK_EMAIL, "Email feedback",
                    wx.OK | wx.ICON_INFORMATION) as dialog:
                dialog.ShowModal()

    def show_about(self) -> None:
        if paths.is_portable():
            where = ("This is the portable copy: it keeps its settings and the models "
                     "in a data folder beside the program.\n\nSettings: %s"
                     % paths.data_dir())
        else:
            where = ("Your settings are kept in your own user folder, here: %s"
                     % paths.data_dir())
        text = (
            "%s %s\n\n"
            "Turns a PDF into a Word file a screen reader can read properly: real "
            "headings, real tables, real lists.\n\n"
            "Everything happens on this computer. There is no account and no upload. "
            "The app uses the internet only to download a model, or when you ask it "
            "to look for a new version.\n\n"
            "%s\n\n"
            "Speech is Supertonic 3. Reading is Indra OCR. This app's own code is MIT "
            "licensed; the model weights keep their own licences, listed in "
            "THIRD_PARTY.md in the source.\n\n"
            "Source: %s\nFeedback: %s"
            % (APP_NAME, __version__, where, SOURCE_URL, FEEDBACK_EMAIL))
        with wx.MessageDialog(self, text, "About %s" % APP_NAME,
                              wx.OK | wx.ICON_INFORMATION) as dialog:
            dialog.ShowModal()

    def check_updates(self, quiet: bool = False) -> None:
        """Ask the release page, then say one of three things.  Never silent."""
        if self._update_running:
            return
        self._update_running = True
        if not quiet:
            self.say("Checking for updates.")

        def work():
            result = update.check(__version__)
            wx.CallAfter(self._update_checked, result, quiet)

        threading.Thread(target=work, name="check-updates", daemon=True).start()

    def _update_checked(self, result, quiet: bool) -> None:
        self._update_running = False
        if result.status == "error":
            if not quiet:
                self.say("Could not check for updates. %s" % result.error)
            return
        if result.status == "latest":
            if not quiet:
                self.say("You have the latest version, %s." % __version__)
            return
        self.say("A new version is available: %s." % result.version)
        with wx.MessageDialog(
                self, "A new version of %s is available: %s. You have %s.\n\n%s"
                      % (APP_NAME, result.version, __version__,
                         "Download it now?" if not quiet else
                         "Download it now?"),
                "A new version is available",
                wx.YES_NO | wx.ICON_QUESTION) as dialog:
            dialog.SetYesNoLabels("Download now", "Not now")
            answer = dialog.ShowModal()
        if answer != wx.ID_YES:
            self.say("Nothing was downloaded.")
            return
        self._download_update(result)

    def _download_update(self, result) -> None:
        window = ProgressWindow(self, "Downloading the new version",
                                on_say=self.speak_progress)
        window.Show()
        outcome = {}

        def work():
            try:
                path, sentence = update.apply(
                    result, paths.is_portable(),
                    progress=lambda fraction, message: wx.CallAfter(
                        window.update, message, fraction),
                    cancel=lambda: window.cancelled)
                outcome["sentence"] = sentence
                outcome["path"] = path
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = "%s" % exc
            wx.CallAfter(done)

        def done():
            if "error" in outcome:
                window.fail(outcome["error"], close=True)
                self.say("The new version could not be downloaded: %s" % outcome["error"])
                return
            window.finish(outcome.get("sentence", "The new version was downloaded."),
                          close=True)
            self.say(outcome.get("sentence", "The new version was downloaded."),
                     speak=False)
            if paths.is_portable():
                self.open_output_folder_for(Path(outcome["path"]).parent)

        threading.Thread(target=work, name="download-update", daemon=True).start()

    def open_output_folder_for(self, folder: Path) -> None:
        try:
            if os.name == "nt":
                os.startfile(str(folder))  # noqa: S606
            else:
                wx.LaunchDefaultApplication(str(folder))
        except Exception as exc:  # noqa: BLE001
            self.say("The folder could not be opened: %s. It is %s" % (exc, folder))

    def _show_whats_new_once(self) -> None:
        """Open What's New once, the first time a new version runs.

        Only an installed copy does this: a portable copy updates when the user
        unzips the new archive, and a first run has nothing to be new against.
        The version whose notes have been seen is written down, so it opens once
        and not on every start.
        """
        if self._closing:
            return
        seen = str(self.settings.get("seen_version") or "")
        if seen == __version__:
            return
        self.settings["seen_version"] = __version__
        self.save_settings()
        if not seen or paths.is_portable():
            return
        self.show_page("What's New")

    # ------------------------------------------------------------- start up
    def _startup_checks(self) -> None:
        missing = [model.title for model in self.registry.all()
                   if not model.installed()]
        sentence = self._missing_sentence(missing) if missing else "Ready."
        # Through a guard: this runs on a thread that can outlive the window,
        # and a CallAfter onto a destroyed window ends the whole program.
        wx.CallAfter(self._say_unless_closing, sentence, False)
        if self.settings.get("check_updates", True) and not self.automated:
            self.check_updates(quiet=True)

    def _say_unless_closing(self, message: str, speak: bool = True) -> None:
        if not self._closing:
            self.say(message, speak=speak)

    @staticmethod
    def _missing_sentence(missing) -> str:
        """One line, both models named, no popup and nothing blocked."""
        if len(missing) == 1:
            return "%s is not installed. Open Download Models to install it." % missing[0]
        return ("%s are not installed. Open Download Models to install them."
                % " and ".join(missing))

    # ---------------------------------------------------------------- close
    def shutdown(self) -> None:
        """Put the window away and stop anything that would speak after it.

        Close calls this, and so do tests: a pending timer, a startup thread or
        a speaking thread left behind is a crash at interpreter exit.
        """
        self._closing = True
        try:
            if self._whats_new_timer is not None:
                self._whats_new_timer.Stop()
        except Exception:
            pass
        try:
            self.player.close()
        except Exception:
            pass
        try:
            self.engine.close()
        except Exception:
            pass
        try:
            self.Destroy()
        except Exception:
            pass

    def on_close(self, _event=None):
        busy = False
        page = self.pages.get("Convert PDF")
        if page is not None and page.busy:
            busy = True
        if busy:
            with wx.MessageDialog(
                    self, "A conversion is still running. Closing now stops it.",
                    "Still converting", wx.YES_NO | wx.ICON_QUESTION) as dialog:
                dialog.SetYesNoLabels("Stop and close", "Keep converting")
                if dialog.ShowModal() != wx.ID_YES:
                    return
        self.settings["output_dir"] = str(self.output_dir)
        self.save_settings()
        self.shutdown()

    # ------------------------------------------------------------ automation
    def conversion_finished(self, done) -> None:
        """Tell an automated run that the work is over, so it can end.

        Nobody is in front of the window in a test run, so leaving is the app's
        job; the exit code is what the runner reads.
        """
        if not self.automated:
            return
        trace("conversion finished: done=%s" % bool(done))
        self.exit_code = 0 if done else 3
        wx.CallLater(900, self._capture_and_exit)

    def _run_automation(self):
        trace("automated run: %d file(s)" % len(self._automate))
        self.show_page("Convert PDF")
        page = self.pages["Convert PDF"]
        page.files = [Path(item) for item in self._automate]
        page._set_state()
        self.say("Added %d file%s." % (len(page.files),
                                       "" if len(page.files) == 1 else "s"), speak=False)
        wx.CallLater(400, page.on_convert)

    def _capture_and_exit(self):
        if self._screenshot:
            try:
                capture_window(self, self._screenshot)
            except Exception as exc:  # noqa: BLE001
                print("screenshot failed: %s" % exc)
                self.exit_code = 4
        self.Close(True)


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


def trace(message):
    """Leave a line behind for a test, when PDF2AW_TRACE names a file.

    A windowed build has no console, so a print goes nowhere.  With the
    variable set, every step of an automated run is written down, and a run
    that stops halfway says which step it stopped in.  Without this, a silent
    failure looks exactly like a slow one.
    """
    path = os.environ.get("PDF2AW_TRACE")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("%s  %s\n" % (time.strftime("%H:%M:%S"), message))
    except Exception:
        pass


class App(wx.App):
    def OnInit(self):
        return True

    def OnExceptionInMainLoop(self):
        """Say what happened and keep the window open.

        Returning False tells wx to re-raise, which ends the program.  A user
        gets more from a window that is still there with a sentence in it.
        """
        problem = sys.exc_info()[1]
        try:
            frame = self.GetTopWindow()
            if frame is not None and hasattr(frame, "say"):
                frame.say("Something went wrong: %s. The app is still open, so you "
                          "can try again." % problem, speak=False)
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

        info = {
            "version": __version__,
            "wx": wx.version(),
            "speech_model": tts.MODEL_TITLE,
            "speech_installed": tts.model_installed(),
            "mp3": tts.can_write_mp3(),
            "models": {model.key: model.installed() for model in models_module.default_models()},
            "paths": paths.describe(),
        }
        try:
            import tempfile

            out = Path(tempfile.gettempdir()) / "pdf2aw-selftest.json"
            out.write_text(_json.dumps(info, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        if sys.stdout is not None:
            print(_json.dumps(info, ensure_ascii=False))
        return 3 if info["paths"]["data_dir_error"] else 0

    app = App(False)

    problem = paths.check_data_dir()
    if problem:
        if sys.stdout is not None:
            print(problem)
        with wx.MessageDialog(None, problem, "%s cannot start" % APP_NAME,
                              wx.OK | wx.ICON_ERROR) as dialog:
            dialog.ShowModal()
        return 1

    frame = MainFrame(automate=args.automate, screenshot=args.screenshot)
    frame.Show()
    app.MainLoop()
    if frame.automated:
        os._exit(frame.exit_code)
    return frame.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
