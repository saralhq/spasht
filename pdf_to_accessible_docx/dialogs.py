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

import wx

from .progress import ProgressSpeech
from .shortcuts import button_caption, button_name
from .widgets import FocusableLabel, big, describe_controls, escape_label


class ProgressWindow(wx.Dialog):
    """What a running job shows: the line it is on, real changes, and Cancel.

    Read from the top: the job's name, the line the job is on now, the list of
    what has really changed, a progress bar, then Cancel.  Focus opens on the
    list, so the newest change can be read again at once and Escape cancels
    from anywhere.
    """

    def __init__(self, parent, title, cancel_label="Cancel", on_cancel=None,
                 allow_close=True, on_say=None):
        super().__init__(parent, title=title, size=(680, 480),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.cancelled = False
        self.finished = False
        self._cancel_hook = on_cancel
        self._allow_close = allow_close
        self._on_say = on_say
        self._speech = ProgressSpeech(title)
        self._line = ""
        self._last_row = ""

        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.heading = wx.StaticText(panel, label=escape_label(title))
        self.heading.SetName(title)
        self.heading.SetFont(big(self.heading, 13).GetFont())
        sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 10)

        # The line the job is on now.  Text, not a box: a read-only edit box
        # announces itself as "edit, read only, multi line" and costs a Tab stop
        # for a line nobody has to type in.
        self.now = wx.StaticText(panel, label="", style=wx.ST_NO_AUTORESIZE)
        self.now.SetName("What this job is doing now")
        self.now.SetMinSize((-1, 46))
        sizer.Add(self.now, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.steps = wx.ListBox(panel, style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
        self.steps.SetName("What has changed so far, newest at the bottom")
        self.steps.SetHelpText("One line for each real change. The arrow keys read "
                               "them again; the newest is last.")
        sizer.Add(self.steps, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        self.gauge = wx.Gauge(panel, range=100)
        self.gauge.SetName("Progress bar")
        self.gauge.SetHelpText("How much of the job is done, the same as the newest line.")
        sizer.Add(self.gauge, 0, wx.ALL | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        self.cancel_button = big(wx.Button(
            panel, id=wx.ID_CANCEL, label=button_caption(cancel_label + "\tEscape")))
        self.cancel_button.SetName(cancel_label + "  Escape")
        self.cancel_button.SetHelpText("Stop this job. Escape.")
        self.close_button = big(wx.Button(panel, id=wx.ID_CLOSE, label="Close"))
        self.close_button.SetName("Close")
        self.close_button.SetHelpText("Close this window. Escape.")
        self.close_button.Hide()
        row.Add(self.cancel_button, 0, wx.RIGHT, 8)
        row.Add(self.close_button, 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)

        panel.SetSizer(sizer)
        self.Bind(wx.EVT_BUTTON, self._on_cancel, self.cancel_button)
        self.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_OK),
                  self.close_button)
        self.Bind(wx.EVT_CLOSE, self._on_cancel)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        describe_controls(self)
        self.steps.SetFocus()
        self.start()

    # ----------------------------------------------------------------- words
    def start(self) -> None:
        """Say the job has started, once, and keep the line in the list."""
        sentence = self._speech.start()
        if sentence:
            self._add_row(sentence)
        self._say(sentence)

    def update(self, text=None, fraction=None) -> None:
        """The line the job is on now, and the marks it has passed.

        Called as often as the job likes: the line is replaced, never appended,
        and nothing is said unless a mark was really reached.
        """
        if text:
            self._set_line(text)
        if fraction is not None and not self.cancelled:
            self.gauge.SetValue(max(0, min(100, int(round(fraction * 100)))))
        sentence = self._speech.tick(fraction)
        if sentence:
            self._add_row(sentence)
        self._say(sentence)

    def step(self, text, fraction=None) -> None:
        """A change worth keeping: one row in the list, and the line."""
        if not text:
            return
        self._add_row(text)
        self.update(text, fraction)

    def finish(self, message=None, close=False) -> None:
        """The work is over: the last line, the outcome, and Close.

        close=True is for an automated run, where there is nobody to press
        Close: the window has to end itself or the run hangs on it.
        """
        self.finished = True
        if message:
            self._set_line(message)
            self._add_row(message)
        self.gauge.SetValue(100)
        self._say(self._speech.done(message))
        self._end_buttons()
        if close:
            self.EndModal(wx.ID_OK)

    def fail(self, message=None, close=False) -> None:
        """The job stopped without a result: say so, and leave the reason up."""
        self.finished = True
        if message:
            self._set_line(message)
            self._add_row(message)
        self._say(self._speech.failed(message))
        self._end_buttons()
        if close:
            self.EndModal(wx.ID_OK)

    # ----------------------------------------------------------------- pieces
    def _set_line(self, text) -> None:
        if not text or text == self._line:
            return
        self._line = text
        self.now.SetLabel(escape_label(text))
        self.now.Wrap(max(400, self.GetClientSize().width - 60))
        self.Layout()

    def _add_row(self, text) -> None:
        """One row, and never the same row twice in a row."""
        if not text or text == self._last_row:
            return
        self._last_row = text
        self.steps.Append(text)
        self.steps.SetSelection(self.steps.GetCount() - 1)

    def _say(self, sentence) -> None:
        """One sentence, through the app's speech rules, if there is one."""
        if not sentence or self._on_say is None:
            return
        try:
            self._on_say(sentence)
        except Exception:
            pass

    def _end_buttons(self) -> None:
        self.cancel_button.Hide()
        self.close_button.Show()
        self.Layout()
        self.close_button.SetFocus()

    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self._on_cancel()
        else:
            event.Skip()

    def _on_cancel(self, _event=None):
        if self.finished:
            self.EndModal(wx.ID_OK)
            return
        if self.cancelled:
            return
        self.cancelled = True
        if self._cancel_hook is not None:
            try:
                self._cancel_hook()
            except Exception:
                pass
        self._set_line("Stopping. This window stays until the work has stopped.")
        # The work cannot always stop at once (a transfer finishes the file it
        # is saving), so the button stops being an action and the list becomes
        # the thing to read while the window waits.
        self.cancel_button.Disable()
        self.steps.SetFocus()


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
