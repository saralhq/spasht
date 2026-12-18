"""Convert PDF, Download Models, and What's New.

Convert PDF never fails at a page.  A page is either read as text, kept as a
picture of itself, or known to be blank; there is no fourth answer and so there
is nothing here that reports one.  What this page can report is the three
things that are not about a page: the PDF would not open, the folder could not
be written to, or the user stopped it.
"""

from __future__ import annotations

import threading
from pathlib import Path

import wx

from . import models as models_module
from . import shortcuts as shortcuts_module
from . import paths, reader
from .core import ConversionError, ConvertOptions, convert_pdf
from .dialogs import AboutModelDialog, CompletionDialog, ProgressWindow
from .engine import ConversionCancelled
from .pages import Page
from .shortcuts import button_caption
from .widgets import (FocusableLabel, caption, escape_label, heading,
                      labelled_button)

CONVERT_HEADING = ("Convert PDF. Choose a PDF, then press Convert. "
                   "Menu bar: Convert PDF, Tools, Help.")
MODELS_HEADING = ("Download Models. Each model is downloaded once and then works "
                  "offline. Press Enter on a model to download it. "
                  "Menu bar: Application, Tools, Help.")
WHATS_NEW_HEADING = ("What's new. The notes for the version you are running. "
                     "Menu bar: Application, Tools, Help.")


def application_menu(page):
    """The Application menu on a page that has no list of its own.

    One list, used by the pages that share it, so the same menu cannot mean two
    different things on two pages.
    """
    return [
        ("&Convert PDF\tAlt+1", "Open the Convert PDF window",
         lambda: page.frame.show_page("Convert PDF")),
        ("Convert PDF and document and text into &audio\tAlt+2",
         "Make audio from a PDF, a document, a text file or typed text",
         lambda: page.frame.open_audio_source()),
        ("Open output &folder", "Open the folder documents are saved in",
         lambda: page.frame.open_output_folder()),
        (None, None, None),
        ("E&xit\tCtrl+Q", "Close the app", lambda: page.frame.Close()),
    ]


def megabytes_text(model) -> str:
    if model.installed():
        return "%d megabytes" % max(1, round(model.size_mb()))
    return "%d megabytes" % model.expected_mb


class ConvertPage(Page):
    """One PDF or many, one OCR model, one Convert."""

    name = "Convert PDF"
    window_title = "Spasht \u2014 Convert PDF"
    menu_name = "&Convert PDF"

    def build(self) -> None:
        self.files: list[Path] = []
        self.busy = False
        self.last_output: Path | None = None
        self._missing_label = None
        self._missing_button = None

        self.heading = heading(self, CONVERT_HEADING)
        self.sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 12)

        self.open_button = labelled_button(self, "&Open a PDF to convert\tCtrl+O",
                                           "Open a PDF to convert")
        self.multiple_button = labelled_button(self, "&Multiple PDF select\tCtrl+Shift+O",
                                               "Multiple PDF select")
        self.sizer.Add(self.open_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        self.sizer.Add(self.multiple_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.list_label = caption(self, "Chosen PDF files, in the order chosen")
        self.file_list = wx.ListBox(self, style=wx.LB_SINGLE | wx.LB_NEEDED_SB, size=(-1, 160))
        self.file_list.SetName("Chosen PDF files, in the order chosen")
        self.sizer.Add(self.list_label, 0, wx.LEFT, 12)
        self.sizer.Add(self.file_list, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.model_label = caption(self, "OCR model")
        self.model_choice = wx.ComboBox(self, style=wx.CB_READONLY, choices=["Indra"])
        self.model_choice.SetSelection(0)
        self.model_choice.SetName("OCR model. Indra. The OCR model used to read "
                                  "scanned pages.")
        self.sizer.Add(self.model_label, 0, wx.LEFT, 12)
        self.sizer.Add(self.model_choice, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.convert_button = labelled_button(self, "&Convert\tCtrl+Enter", "Convert")
        self.convert_button.Enable(False)
        self.sizer.Add(self.convert_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.missing_row = wx.BoxSizer(wx.HORIZONTAL)
        self.sizer.Add(self.missing_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.listen_button = labelled_button(self, "&Listen\tCtrl+L",
                                             "Listen. Opens the text of the converted "
                                             "document in Text to voice.")
        self.listen_button.Enable(False)
        self.sizer.Add(self.listen_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.sizer.Add(self.status, 0, wx.ALL | wx.EXPAND, 12)

        self.open_button.Bind(wx.EVT_BUTTON, lambda _event: self.on_open(False))
        self.multiple_button.Bind(wx.EVT_BUTTON, lambda _event: self.on_open(True))
        self.convert_button.Bind(wx.EVT_BUTTON, lambda _event: self.on_convert())
        self.listen_button.Bind(wx.EVT_BUTTON, lambda _event: self.on_listen())
        self.file_list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        self._set_state()

    # ------------------------------------------------------------------ files
    def on_open(self, multiple: bool, _event=None):
        style = wx.FD_OPEN | wx.FD_FILE_MUST_EXIST
        if multiple:
            style |= wx.FD_MULTIPLE
        wildcard = "PDF files (*.pdf)|*.pdf|All files (*.*)|*.*"
        with wx.FileDialog(self, "Choose PDF files" if multiple else "Choose a PDF",
                           wildcard=wildcard, style=style) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                (self.multiple_button if multiple else self.open_button).SetFocus()
                return
            chosen = [Path(item) for item in dialog.GetPaths()]
        if not chosen:
            return
        if multiple:
            for path in chosen:
                if path not in self.files:
                    self.files.append(path)
        else:
            self.files = [chosen[0]]
        self._set_state()
        if multiple:
            self.say("%d PDFs chosen." % len(self.files))
            self.file_list.SetFocus()
        else:
            self.say("Selected PDF: %s" % chosen[0].name)
            self.open_button.SetFocus()

    def _on_list_key(self, event):
        """Delete removes the chosen PDF; Backspace has no handler here."""
        if event.GetKeyCode() == wx.WXK_DELETE:
            self.on_delete()
        elif event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.on_convert()
        else:
            event.Skip()

    def on_delete(self, _event=None):
        if not self.files:
            self.say("No PDF is chosen.")
            return
        if len(self.files) == 1:
            removed = self.files.pop()
            self._set_state()
            self.say("Removed %s. No PDF is chosen now." % removed.name)
            self.open_button.SetFocus()
            return
        index = max(0, self.file_list.GetSelection())
        removed = self.files.pop(index)
        self._set_state()
        self.file_list.SetSelection(min(index, len(self.files) - 1))
        self.say("Removed %s. %d PDFs left." % (removed.name, len(self.files)))
        self.file_list.SetFocus()

    def _set_state(self) -> None:
        """Empty, one PDF, or several: the controls change, the page does not."""
        count = len(self.files)
        if count == 0:
            self.open_button.SetLabel(button_caption("&Open a PDF to convert\tCtrl+O"))
            self.open_button.SetName("Open a PDF to convert")
            self.open_button.Enable(True)
            self.multiple_button.Enable(True)
            self.list_label.Hide()
            self.file_list.Hide()
            self.file_list.Clear()
        elif count == 1:
            name = self.files[0].name
            self.open_button.SetLabel(button_caption("Selected PDF: %s\tCtrl+O" % escape_label(name)))
            self.open_button.SetName("Selected PDF: %s" % name)
            self.open_button.Enable(True)
            self.multiple_button.Enable(False)
            self.list_label.Hide()
            self.file_list.Hide()
            self.file_list.Clear()
        else:
            self.open_button.Enable(False)
            self.multiple_button.Enable(True)
            self.file_list.Clear()
            for position, path in enumerate(self.files, 1):
                label = "%d of %d, %s" % (position, count, path.name)
                if any(other.name == path.name and other.parent != path.parent
                       for other in self.files):
                    label += ", in %s" % path.parent
                self.file_list.Append(label)
            self.list_label.Show()
            self.file_list.Show()
            self.file_list.SetSelection(0)
        self.convert_button.Enable(count > 0 and not self.busy)
        self.listen_button.Enable(self.last_output is not None and not self.busy)
        self.sizer.Layout()

    # ---------------------------------------------------------------- convert
    def on_convert(self, _event=None):
        if self.busy:
            return
        if not self.files:
            self.say("Choose a PDF first, with Open a PDF to convert.")
            self.open_button.SetFocus()
            return
        if not self.frame.registry.installed("indra-ocr"):
            if getattr(self.frame, "automated", False):
                # An automated run has nobody to press a button: fetch the model
                # and carry on, saying what is happening.  This is also the only
                # thing that proves the downloader works inside a packaged,
                # console-less build.
                self.say("The OCR model is missing. Downloading it for this "
                         "automated run.", speak=False)
                self.frame.download_model("indra-ocr", then=self.on_convert)
                return
            self._show_missing_model()
            return
        self.frame.registry.acquire("indra-ocr")
        self.busy = True
        self.convert_button.Enable(False)
        self.listen_button.Enable(False)
        targets = self._targets()
        # A window of its own for the work, the way AYDP shows a download: this
        # one goes away until it is over, and the main window stays open and
        # usable underneath.  _finished is what puts everything back.
        window = ProgressWindow(self.frame, "Converting %d file%s" % (
            len(targets), "" if len(targets) == 1 else "s"),
            on_cancel=self._mark_cancelled)
        self._dialog = window
        if self.host is not None:
            self.host.start_job()
        window.Show()
        threading.Thread(target=self._worker, args=(window, targets), daemon=True).start()

    def _targets(self):
        """One output file per PDF, and nothing already on disk is replaced."""
        from .util import unique_output_names

        folder = Path(self.frame.output_dir)
        return unique_output_names(self.files, folder)

    def _mark_cancelled(self):
        self.cancelled = True
        self.say("Stopping. The files already made are kept.")

    def _worker(self, dialog, targets):
        done, problems = [], []
        settings = dict(self.frame.settings)
        options = ConvertOptions(mode=settings.get("mode", "auto"),
                                 dpi=int(settings.get("dpi", 200)),
                                 threads=int(settings.get("threads", 1)),
                                 keep_furniture=bool(settings.get("keep_furniture", False)),
                                 lang="detect")
        total = len(targets)
        for index, (path, output, _reason) in enumerate(targets, 1):
            if dialog.cancelled:
                break
            wx.CallAfter(dialog.step, "File %d of %d: %s" % (index, total, path.name))

            def progress(fraction, message, index=index):
                overall = ((index - 1) + (fraction or 0.0)) / total
                wx.CallAfter(dialog.step, message, overall)

            try:
                result = convert_pdf(path, output, options, progress=progress,
                                     cancel=lambda: dialog.cancelled)
            except ConversionCancelled:
                break
            except ConversionError as exc:
                problems.append((path.name, str(exc)))
                wx.CallAfter(dialog.step, str(exc))
                continue
            except Exception as exc:  # noqa: BLE001
                problems.append((path.name, "The document could not be written: %s" % exc))
                wx.CallAfter(dialog.step, "The document could not be written.")
                continue
            done.append(result)
        wx.CallAfter(self._finished, dialog, done, problems)

    def _finished(self, dialog, done, problems):
        if done:
            self.last_output = done[-1].output_path
        held = self.frame.registry.release("indra-ocr", finished_ok=bool(done))
        parts = []
        if done:
            parts.append("Converted %d file%s. Saved to %s." % (
                len(done), "" if len(done) == 1 else "s", done[-1].output_path))
        if problems:
            for name, sentence in problems:
                parts.append("%s: %s" % (name, sentence))
        if not parts:
            parts.append("Nothing was converted.")
        if held:
            parts.append(held)
        message = " ".join(parts)
        from pdf_to_accessible_docx.gui import trace

        trace("converted %d, failed %d" % (len(done), len(problems)))
        automated = getattr(self.frame, "automated", False)
        # The progress window goes before the dialog appears, the same order
        # AYDP uses: the job is over, and there is nothing left to watch.
        try:
            dialog.finish(message, close=True)
        except Exception:
            pass
        self.say(message, speak=False)
        self.busy = False
        self._set_state()
        if self.last_output is not None:
            self.listen_button.Enable(True)
        if not automated:
            # What was made, then the two things worth doing with it.  Close is
            # the default, so Enter finishes the job.
            confirmation = CompletionDialog(
                self.host or self.frame, "Conversion finished", message,
                file_path=(done[-1].output_path if done else None),
                folder_path=Path(self.frame.output_dir))
            confirmation.ShowModal()
            confirmation.Destroy()
        self._dialog = None
        # The same return as AYDP's download box: the window comes back, and the
        # file it came from is gone, so the next PDF starts from an empty list.
        if self.host is not None:
            self.host.finish_job()
        self.reset_after_job(done=bool(done))
        self.frame.conversion_finished(done)

    def has_input(self) -> bool:
        """A chosen PDF would be lost if the window just closed."""
        return bool(self.files)

    def reset_after_job(self, done: bool = True) -> None:
        """An empty list and the keyboard on the button that fills it.

        A conversion that worked leaves nothing to convert again: the file is
        in the output folder, and Listen still opens it.  A conversion that
        failed keeps its PDFs, so the user can try again without choosing them.
        """
        if done:
            self.files = []
            self._set_state()
            self.open_button.SetFocus()
            return
        self.convert_button.SetFocus()

    def shortcuts(self):
        """This window's own key table: a window carries its own accelerators."""
        return [
            (wx.ACCEL_CTRL, ord("O"), lambda: self.on_open(False)),
            (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("O"), lambda: self.on_open(True)),
            (wx.ACCEL_CTRL, wx.WXK_RETURN, self.on_convert),
            (wx.ACCEL_CTRL, ord("L"), self.on_listen),
            (wx.ACCEL_NORMAL, wx.WXK_DELETE, self.on_delete),
        ]

    def on_listen(self, _event=None):
        if self.last_output is None or not Path(self.last_output).exists():
            self.say("Convert a PDF first, then Listen.")
            self.convert_button.SetFocus()
            return
        try:
            text = "\n\n".join(reader.document_lines(self.last_output))
        except Exception as exc:  # noqa: BLE001
            self.say("The Word file could not be read: %s" % exc)
            return
        self.frame.open_text_in_tts(text, Path(self.last_output).name)

    # ----------------------------------------------------------- model state
    def _show_missing_model(self):
        if self._missing_label is None:
            self._missing_label = FocusableLabel(
                self, label="Model not found. Download Indra OCR to convert.")
            self._missing_label.SetName("Model not found. Download Indra OCR to convert.")
            self._missing_button = labelled_button(self, "&Download Model", "Download Model")
            self._missing_button.Bind(
                wx.EVT_BUTTON,
                lambda _event: self.frame.download_model("indra-ocr",
                                                         then=self._model_ready))
            self.missing_row.Add(self._missing_label, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
            self.missing_row.Add(self._missing_button, 0)
            self.sizer.Layout()
            try:
                self._missing_label.MoveAfterInTabOrder(self.convert_button)
                self._missing_button.MoveAfterInTabOrder(self._missing_label)
                self.listen_button.MoveAfterInTabOrder(self._missing_button)
            except Exception:
                pass
        self.say("Model not found. Download Indra OCR to convert.")
        self._missing_label.SetFocus()

    def _model_ready(self):
        if self._missing_label is not None:
            self.missing_row.Clear()
            self._missing_label.Destroy()
            self._missing_button.Destroy()
            self._missing_label = None
            self._missing_button = None
            self.sizer.Layout()
        self.say("The OCR model is ready. Press Convert to start.")
        self.convert_button.SetFocus()

    # ------------------------------------------------------------------ page
    def focus_first(self):
        if self.files:
            self.open_button.SetFocus()
        else:
            self.open_button.SetFocus()

    def menu_items(self):
        items = [
            ("&Open a PDF to convert\tCtrl+O", "Choose one PDF",
             lambda: self.on_open(False)),
            ("&Multiple PDF select\tCtrl+Shift+O", "Choose several PDFs",
             lambda: self.on_open(True)),
            ("&Delete selected file\tDelete", "Remove the chosen PDF from the list",
             lambda: self.on_delete()),
            ("&Convert\tCtrl+Enter", "Convert every chosen PDF", lambda: self.on_convert()),
            ("&Listen\tCtrl+L", "Open the converted document in Text to voice",
             lambda: self.on_listen()),
            ("Open output &folder", "Open the folder documents are saved in",
             lambda: self.frame.open_output_folder()),
            (None, None, None),
            ("&Back to Home\tEscape", "Go back to the home page",
             lambda: self.frame.go_home(self)),
        ]
        return items


class ModelsPage(Page):
    """Three rows: the two models, and one that only says more are coming."""

    name = "Download Models"
    window_title = "Spasht \u2014 Download Models"
    menu_name = "&Application"

    def build(self) -> None:
        self.heading = heading(self, MODELS_HEADING)
        self.sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 12)

        self.rows = wx.ListBox(self, style=wx.LB_SINGLE | wx.LB_NEEDED_SB, size=(-1, 140))
        self.rows.SetName("Models")
        self.sizer.Add(self.rows, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.action_button = labelled_button(self, "&Download Model", "Download Model")
        self.about_button = labelled_button(self, "&About", "About")
        row.Add(self.action_button, 0, wx.RIGHT, 8)
        row.Add(self.about_button, 0)
        self.sizer.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        self.sizer.Add(self.status, 0, wx.ALL | wx.EXPAND, 12)
        self.sizer.AddStretchSpacer()

        self.rows.Bind(wx.EVT_LISTBOX, self._on_row)
        # Enter on a row: two paths, because a native list box does not report
        # it the same way on every platform.  The char hook runs first and
        # consumes the key, so the two can never both fire.
        self.rows.Bind(wx.EVT_KEY_DOWN, self._on_row_key)
        self.rows.Bind(wx.EVT_LISTBOX_DCLICK, lambda _event: self.on_download())
        self.action_button.Bind(wx.EVT_BUTTON, lambda _event: self.on_action())
        self.about_button.Bind(wx.EVT_BUTTON, lambda _event: self.on_about())
        self.refresh()

    # ------------------------------------------------------------------ rows
    def _model_rows(self):
        return self.frame.registry.all()

    def refresh(self) -> None:
        selection = max(0, self.rows.GetSelection())
        self.rows.Clear()
        for model in self._model_rows():
            self.rows.Append("%s. %s. %s." % (
                model.title, self.frame.registry.state(model.key), megabytes_text(model)))
        self.rows.Append("More models and features coming soon")
        self.rows.SetSelection(min(selection, self.rows.GetCount() - 1))
        self._on_row()

    def selected_model(self):
        index = self.rows.GetSelection()
        found = self._model_rows()
        if index == wx.NOT_FOUND or index >= len(found):
            return None
        return found[index]

    def _on_row(self, _event=None):
        model = self.selected_model()
        if model is None:
            # The last row says something; it does not do anything.
            self.action_button.Hide()
            self.about_button.Hide()
            self.sizer.Layout()
            return
        self.action_button.Show()
        self.about_button.Show()
        state = self.frame.registry.state(model.key)
        if state == models_module.NOT_INSTALLED:
            self.action_button.SetLabel(button_caption("&Download Model"))
            self.action_button.SetName("Download Model")
            self.action_button.Enable(True)
        else:
            self.action_button.SetLabel(button_caption("&Delete Model"))
            self.action_button.SetName("Delete Model")
            self.action_button.Enable(state == models_module.INSTALLED)
        self.sizer.Layout()

    # --------------------------------------------------------------- actions
    def _on_row_key(self, event):
        """Enter on a row, for the platforms that report it here."""
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.on_download()
        else:
            event.Skip()

    def on_char_hook(self, event) -> None:
        """Enter on this page does what the selected row is for.

        Caught before the list sees it, because a native list box does not
        report Enter through EVT_KEY_DOWN on every platform.  A button keeps
        its own Enter, so the one on the page still presses itself.
        """
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not isinstance(wx.Window.FindFocus(), wx.Button):
                self.on_download()
                return
        super().on_char_hook(event)

    def on_action(self, _event=None):
        """The row's own action: download a missing model, delete an installed one."""
        model = self.selected_model()
        if model is None:
            return
        if self.frame.registry.state(model.key) == models_module.NOT_INSTALLED:
            self.on_download()
        else:
            self.on_delete()

    def on_download(self, _event=None):
        """Start the download for the row in the list, or say why not."""
        model = self.selected_model()
        if model is None:
            return
        if self.frame.registry.state(model.key) != models_module.NOT_INSTALLED:
            # A status line is not announced by a screen reader, so the answer
            # is a window it reads by itself.
            sentence = "This model is already downloaded."
            self.say(sentence)
            with wx.MessageDialog(self, sentence, "Already downloaded",
                                  wx.OK | wx.ICON_INFORMATION) as dialog:
                dialog.ShowModal()
            self.rows.SetFocus()
            return
        self.frame.download_model(model.key, then=self.refresh)

    def on_delete(self, _event=None):
        """Delete the row in the list, or arrange it for when the job lets go."""
        model = self.selected_model()
        if model is None:
            return
        if self.frame.registry.state(model.key) == models_module.NOT_INSTALLED:
            self.say("This model is not downloaded yet.")
            self.rows.SetFocus()
            return
        outcome = self.frame.registry.request_delete(model.key)
        if outcome == "pending":
            self.say(models_module.PENDING_TEXT)
        elif outcome == "deleted":
            self.say("%s deleted. The room it used is free again." % model.title)
        elif outcome == "failed":
            self.say(models_module.DELETE_FAILED_TEXT)
        self.refresh()
        self.action_button.SetFocus()

    def focus_model(self, key) -> None:
        """Put focus on one model's row, and nothing between it and the user."""
        for index, model in enumerate(self._model_rows()):
            if model.key == key:
                self.rows.SetSelection(index)
                self.rows.EnsureVisible(index)
                break
        self.rows.SetFocus()

    def on_about(self, _event=None):
        model = self.selected_model()
        if model is None:
            return
        dialog = AboutModelDialog(self, model)
        dialog.ShowModal()
        dialog.Destroy()
        self.about_button.SetFocus()

    def focus_first(self):
        self.rows.SetSelection(0)
        self.rows.SetFocus()

    def menu_items(self):
        """This page's own menu first: the model in the list, then the app's."""
        return [
            ("&Download Model", "Download the model in the list",
             lambda: self.on_download()),
            ("&Delete Model", "Delete the model in the list",
             lambda: self.on_delete()),
            ("&About", "About the model in the list", lambda: self.on_about()),
            (None, None, None),
        ] + application_menu(self)


class WhatsNewPage(Page):
    """The release notes that came with this build, readable with no network."""

    name = "What's New"
    window_title = "Spasht \u2014 What's New"
    menu_name = "&Application"

    def build(self) -> None:
        self.heading = heading(self, WHATS_NEW_HEADING)
        self.sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 12)
        self.body = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
        self.body.SetName("What's new in this version")
        self.sizer.Add(self.body, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)
        self.sizer.Add(self.status, 0, wx.ALL | wx.EXPAND, 12)
        self.reload()

    def notes_path(self) -> Path:
        return paths.app_dir() / "whatsnew.md"

    def reload(self) -> None:
        path = self.notes_path()
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ("There are no notes for this version in this copy of the app. "
                    "The file the app reads is %s." % path)
        self.body.SetValue(text)

    def focus_first(self):
        self.body.SetFocus()

    def menu_items(self):
        return application_menu(self)


class ShortcutsPage(Page):
    """Every shortcut, one per line, read-only, built from the one list."""

    name = "Keyboard shortcuts"
    window_title = "Spasht \u2014 Keyboard shortcuts"
    menu_name = "&Application"

    def build(self) -> None:
        self.heading = heading(
            self, "Keyboard shortcuts. Every key the app answers to, one per line. "
                  "Menu bar: Application, Tools, Help.")
        self.sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 12)
        self.body = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
        self.body.SetName("Keyboard shortcuts, one per line")
        self.body.SetValue(shortcuts_module.as_text())
        self.sizer.Add(self.body, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)
        self.sizer.Add(self.status, 0, wx.ALL | wx.EXPAND, 12)

    def focus_first(self):
        self.body.SetFocus()

    def menu_items(self):
        return application_menu(self)
