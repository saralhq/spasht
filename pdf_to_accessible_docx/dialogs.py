"""The two windows a job opens: progress, and About one model.

A job that takes more than a moment opens its own window: the line it is on
now, a short list of what has really changed, and one Cancel button.  The main
window stays where it is underneath.  The window never takes focus away on its
own and never says the same sentence twice; what a job is allowed to say lives
in progress.py, so the window and the tests read the same rules.

Everything here is a standard wx control, because a screen reader can only read
what the operating system can see.  Nothing that shows what a job is doing is
an edit box: the line is text, and only the list and the buttons take Tab.
"""

from __future__ import annotations

import os
from pathlib import Path

import wx

from .job_windows import confirm
from .shortcuts import button_caption, button_name
from .widgets import FocusableLabel, big, describe_controls, escape_label


class ProgressWindow(wx.Frame):
    """A running job's own window: five lines, a gauge, and Stop.

    Not a dialog.  The app stays usable while a job runs, the window can be
    left where it is, and closing it is the user's decision.  Read from the
    top: the job's name, then one line per fact, a gauge, then Stop.  The lines
    are a list, so the arrow keys read any of them again; the window never
    moves the selection while a job runs, so nothing is announced over the
    work, and the only speech is the milestones in progress.py.
    """

    LINES = ("percentage", "total", "downloaded", "remaining", "speed", "step")

    def __init__(self, parent, title, cancel_label="Stop", on_cancel=None,
                 allow_close=True):
        super().__init__(parent, title=title, size=(680, 460),
                         style=wx.DEFAULT_FRAME_STYLE)
        self.cancelled = False
        self.finished = False
        self._gone = False
        self._cancel_hook = on_cancel
        self._allow_close = allow_close
        self._percent = 0
        self._values = {"total": None, "downloaded": None, "remaining": None,
                        "speed": None, "step": "Starting"}
        self._order = ()
        self._rows = {}

        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.heading = wx.StaticText(panel, label=escape_label(title))
        self.heading.SetName(title)
        self.heading.SetFont(big(self.heading, 13).GetFont())
        sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 10)

        self.steps = wx.ListBox(panel, style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
        self.steps.SetName("Progress, one line per fact")
        self.steps.SetHelpText("Arrow up and down read the lines again. The window "
                               "keeps them up to date as the job goes on.")
        sizer.Add(self.steps, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        self.gauge = wx.Gauge(panel, range=100)
        self.gauge.SetName("Progress bar")
        self.gauge.SetHelpText("How much of the job is done, the same as the percentage.")
        sizer.Add(self.gauge, 0, wx.ALL | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        self.cancel_button = big(wx.Button(
            panel, label=button_caption(cancel_label + "\tEscape")))
        self.cancel_button.SetName(cancel_label + "  Escape")
        self.cancel_button.SetHelpText("Stop this job. Escape.")
        self.close_button = big(wx.Button(panel, label="Close"))
        self.close_button.SetName("Close")
        self.close_button.SetHelpText("Close this window.")
        self.close_button.Hide()
        row.Add(self.cancel_button, 0, wx.RIGHT, 8)
        row.Add(self.close_button, 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)

        panel.SetSizer(sizer)
        self.cancel_button.Bind(wx.EVT_BUTTON, self._on_cancel)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _event: self._destroy())
        self.Bind(wx.EVT_CLOSE, self._on_close_request)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        describe_controls(self)
        self._ensure_rows(with_bytes=False)
        # No focus is set here on purpose.  A window that moves the keyboard by
        # itself makes a screen reader talk over the work, and AYDP does not do
        # it either: the window is shown, and Windows puts the keyboard in it.
        self.start()

    # ----------------------------------------------------------------- words
    def start(self) -> None:
        """The window is up; nothing is said about it.

        The app speaks nothing of its own accord.  Everything this window shows
        is text the reader can read.
        """

    def update(self, text=None, fraction=None, counts=None) -> None:
        """The current line, the numbers, and any milestone just passed.

        counts is (downloaded bytes, total bytes, bytes per second) when the
        job can count bytes, and None when it cannot; the byte lines only exist
        for a job that has them.
        """
        if self._gone:
            return
        if text:
            self._values["step"] = text
        if fraction is not None and not self.cancelled:
            self._percent = max(0, min(100, int(round(fraction * 100))))
            self.gauge.SetValue(self._percent)
        if counts:
            downloaded, total, speed = counts
            self._values["downloaded"] = downloaded
            self._values["total"] = total
            if downloaded is not None and total:
                self._values["remaining"] = max(0, total - downloaded)
            self._values["speed"] = speed
        self._ensure_rows(with_bytes=bool(counts))
        self._render()

    def step(self, text, fraction=None, counts=None) -> None:
        """A change worth keeping: the line, the numbers, and the milestones."""
        self.update(text, fraction, counts)

    def finish(self, message=None, close=False) -> None:
        """The work is over: the last line, the outcome, and Close.

        close=True is for a run nobody is watching, which has to put its own
        window away.
        """
        if self._gone:
            return
        self.finished = True
        if message:
            self._values["step"] = message
        self._percent = 100
        self.gauge.SetValue(100)
        self._render()
        self._end_buttons()
        if close:
            self._destroy()

    def fail(self, message=None, close=False) -> None:
        """The job stopped without a result: say so, and leave the reason up."""
        if self._gone:
            return
        self.finished = True
        if message:
            self._values["step"] = message
        self._render()
        self._end_buttons()
        if close:
            self._destroy()

    # ----------------------------------------------------------------- rows
    def _ensure_rows(self, with_bytes: bool) -> None:
        order = ["percentage"]
        if with_bytes:
            order += ["total", "downloaded", "remaining", "speed"]
        order += ["step"]
        if tuple(order) == self._order:
            return
        self._order = tuple(order)
        self.steps.Clear()
        self._rows = {}
        for key in order:
            self.steps.Append(self._text(key))
            self._rows[key] = self.steps.GetCount() - 1
        self.steps.SetSelection(0)

    def _text(self, key) -> str:
        if key == "percentage":
            return "Percentage: %d percent" % self._percent
        if key == "step":
            return "What it is doing now: %s" % (self._values["step"] or "Starting")
        value = self._values.get(key)
        if key == "speed":
            return "Speed: %s" % (megabytes(value) + " per second" if value else "not known yet")
        label = {"total": "Total size", "downloaded": "Downloaded",
                 "remaining": "Remaining"}[key]
        return "%s: %s" % (label, megabytes(value) if value is not None else "not known yet")

    def _render(self) -> None:
        for key, index in self._rows.items():
            text = self._text(key)
            if self.steps.GetString(index) != text:
                self.steps.SetString(index, text)

    def _end_buttons(self) -> None:
        self.cancel_button.Hide()
        self.close_button.Show()
        self.Layout()

    def _destroy(self) -> None:
        if self._gone:
            return
        self._gone = True
        self.Destroy()

    # ----------------------------------------------------------------- keys
    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.ask_to_stop()
        else:
            event.Skip()

    def ask_to_stop(self) -> bool:
        """Escape: ask before throwing the work away.

        AYDP's progress window stops the download the moment Escape is pressed.
        He asked for the question instead, because a stray Escape in the middle
        of a long book is the difference between a minute lost and an hour.
        """
        if self._gone:
            return False
        if self.finished:
            self._destroy()
            return True
        if self.cancelled:
            return False
        if not confirm(self, "Stop this job?",
                       "Do you really want to discard this? The job stops here, and "
                       "what it has done so far is kept.",
                       "Stop it", "Keep going"):
            return False
        self._on_cancel()
        return True

    def _on_cancel(self, _event=None) -> None:
        """Stop the job, with no question: the caller has already asked."""
        if self._gone:
            return
        if self.finished:
            self._destroy()
            return
        if self.cancelled:
            return
        self.cancelled = True
        if self._cancel_hook is not None:
            try:
                self._cancel_hook()
            except Exception:
                pass
        self._values["step"] = "Stopping. This window stays until the work has stopped."
        self._render()
        self.cancel_button.Disable()

    def _on_close_request(self, event=None) -> None:
        """Closing the window while a job runs asks first: the work would stop."""
        if self._gone:
            return
        if self.finished or self.cancelled:
            self._destroy()
            return
        if not self._allow_close:
            return
        with wx.MessageDialog(
                self, "This job is still running. Closing the window stops it.",
                "Still running", wx.YES_NO | wx.ICON_QUESTION) as dialog:
            dialog.SetYesNoLabels("Stop it and close", "Keep it running")
            if dialog.ShowModal() != wx.YES:
                return
        self._on_cancel()
        self._destroy()


def megabytes(value) -> str:
    """Bytes as something a person would say out loud."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "not known yet"
    if number >= 1_000_000_000:
        return "%.1f gigabytes" % (number / 1e9)
    if number >= 1_000_000:
        return "%.1f megabytes" % (number / 1e6)
    if number >= 1000:
        return "%.0f kilobytes" % (number / 1000)
    return "%.0f bytes" % number


class CompletionDialog(wx.Dialog):
    """What was made, and the three things worth doing with it.

    One sentence, then Open the file, Open the folder, Close.  Close is the
    default, so Enter finishes the job, and the buttons are only there when
    there is something to open.
    """

    def __init__(self, parent, title, message, file_path=None, folder_path=None):
        super().__init__(parent, title=title, size=(620, 240),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.file_path = Path(file_path) if file_path else None
        self.folder_path = Path(folder_path) if folder_path else None

        sizer = wx.BoxSizer(wx.VERTICAL)
        self.heading = wx.StaticText(self, label=escape_label(title))
        self.heading.SetName(title)
        self.heading.SetFont(big(self.heading, 13).GetFont())
        sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 10)

        self.message = wx.StaticText(self, label=escape_label(message))
        self.message.SetName(message)
        self.message.Wrap(560)
        sizer.Add(self.message, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.file_button = big(wx.Button(self, label="Open the file"))
        self.file_button.SetName("Open the file")
        self.file_button.SetHelpText("Open the file that was just made.")
        self.folder_button = big(wx.Button(self, label="Open the folder"))
        self.folder_button.SetName("Open the folder")
        self.folder_button.SetHelpText("Open the folder it was saved in.")
        self.close_button = big(wx.Button(self, id=wx.ID_OK, label="Close"))
        self.close_button.SetName("Close")
        self.close_button.SetHelpText("Close this window. Enter.")
        row.Add(self.file_button, 0, wx.RIGHT, 8)
        row.Add(self.folder_button, 0, wx.RIGHT, 8)
        row.Add(self.close_button, 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)

        self.SetSizer(sizer)
        if self.file_path is None:
            self.file_button.Hide()
        if self.folder_path is None:
            self.folder_button.Hide()
        self.file_button.Bind(wx.EVT_BUTTON, lambda _event: self._open(self.file_path))
        self.folder_button.Bind(wx.EVT_BUTTON, lambda _event: self._open(self.folder_path))
        self.close_button.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_OK))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.close_button.SetDefault()
        describe_controls(self)
        self.close_button.SetFocus()

    def _open(self, path) -> None:
        if path is None:
            return
        try:
            if os.name == "nt":
                os.startfile(str(path))  # noqa: S606
            else:
                wx.LaunchDefaultApplication(str(path))
        except Exception:
            pass

    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
        else:
            event.Skip()


class AboutModelDialog(wx.Dialog):
    """What one model is, how much room it takes, what it speaks, its licence."""

    def __init__(self, parent, model):
        super().__init__(parent, title="About %s" % model.title, size=(660, 480),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        sizer = wx.BoxSizer(wx.VERTICAL)
        heading = FocusableLabel(self, label="About %s" % model.title)
        heading.SetName("About %s" % model.title)
        heading.SetFont(big(heading, 13).GetFont())
        sizer.Add(heading, 0, wx.ALL | wx.EXPAND, 10)

        lines = []
        for label, text in model.about():
            lines.append("%s. %s" % (label, text))
        self.body = wx.TextCtrl(self, value="\n\n".join(lines),
                                style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
        self.body.SetName("About %s" % model.title)
        sizer.Add(self.body, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        self.close_button = wx.Button(self, id=wx.ID_OK, label="Close")
        self.close_button.SetName("Close")
        self.close_button.SetHelpText("Close this window. Escape.")
        self.close_button.SetHelpText("Close this window. Escape.")
        row.Add(self.close_button, 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(sizer)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        describe_controls(self)
        describe_controls(self)
        self.body.SetFocus()

    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
        else:
            event.Skip()


class AudioSourceDialog(wx.Dialog):
    """Make audio from what: typed text, a PDF, a document, or a text file.

    Four answers and Cancel, in that order, each one a plain button with the
    whole answer in its name.  Escape is Cancel, and the answer goes back to
    the page the question was asked from.
    """

    ANSWERS = (
        ("text", "&Type text", "Type or paste the text yourself"),
        ("pdf", "Open &PDF", "Read a PDF and use the text that comes out of it"),
        ("document", "Open &document", "Read a Word document and use its text"),
        ("textfile", "Open &text file", "Read a text or Markdown file"),
    )

    def __init__(self, parent):
        super().__init__(parent, title="Make audio from what?", size=(560, 360),
                         style=wx.DEFAULT_DIALOG_STYLE)
        self.choice = None
        sizer = wx.BoxSizer(wx.VERTICAL)
        heading = FocusableLabel(self, label="Make audio from what?")
        heading.SetName("Make audio from what?")
        heading.SetFont(big(heading, 13).GetFont())
        sizer.Add(heading, 0, wx.ALL | wx.EXPAND, 10)
        for value, label, help_text in self.ANSWERS:
            button = big(wx.Button(self, label=button_caption(label)))
            button.SetName(button_name(label))
            button.SetToolTip(help_text)
            button.Bind(wx.EVT_BUTTON, lambda _event, chosen=value: self._pick(chosen))
            sizer.Add(button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        self.cancel_button = big(wx.Button(self, id=wx.ID_CANCEL, label="Cancel"))
        self.cancel_button.SetName("Cancel")
        self.cancel_button.SetHelpText("Go back without making any audio. Escape.")
        sizer.Add(self.cancel_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        self.SetSizer(sizer)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        describe_controls(self)

    def _pick(self, value):
        self.choice = value
        self.EndModal(wx.ID_OK)

    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.choice = None
            self.EndModal(wx.ID_CANCEL)
        else:
            event.Skip()
