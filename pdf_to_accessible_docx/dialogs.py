"""The two dialogs a job opens: progress, and About one model.

The progress dialog is a list of steps, not a bar to squint at: every step is a
line that can be read again with the arrow keys, and the same line is written
to the page's status line as it happens.  A blind user can go back over it; a
bar alone leaves nothing to go back to.
"""

from __future__ import annotations

import wx

from .widgets import FocusableLabel, big, escape_label


class ProgressDialog(wx.Dialog):
    """Progress the user can re-read: every step is an item in a list."""

    def __init__(self, parent, title, cancel_label="Cancel", on_cancel=None,
                 allow_close=True):
        super().__init__(parent, title=title, size=(660, 460),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.cancelled = False
        self.finished = False
        self._cancel_hook = on_cancel
        self._allow_close = allow_close

        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.heading = FocusableLabel(panel, label=escape_label(title))
        self.heading.SetName(title)
        self.heading.SetFont(big(self.heading, 13).GetFont())
        sizer.Add(self.heading, 0, wx.ALL | wx.EXPAND, 10)

        self.steps = wx.ListBox(panel, style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
        self.steps.SetName("Progress details")
        sizer.Add(FocusableLabel(panel, label="Progress details, newest at the bottom"),
                  0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        sizer.Add(self.steps, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        self.gauge = wx.Gauge(panel, range=100)
        self.gauge.SetName("Progress bar, the same as the newest step")
        sizer.Add(self.gauge, 0, wx.ALL | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        self.cancel_button = big(wx.Button(panel, id=wx.ID_CANCEL, label=cancel_label))
        self.cancel_button.SetName(cancel_label)
        self.close_button = big(wx.Button(panel, id=wx.ID_CLOSE, label="&Close"))
        self.close_button.SetName("Close")
        self.close_button.Hide()
        row.Add(self.cancel_button, 0, wx.RIGHT, 8)
        row.Add(self.close_button, 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)

        panel.SetSizer(sizer)
        self.Bind(wx.EVT_BUTTON, self._on_cancel, self.cancel_button)
        self.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_OK),
                  self.close_button)
        self.Bind(wx.EVT_CLOSE, self._on_cancel)
        self.steps.SetFocus()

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
        self.step("Cancelling...")

    def step(self, text, fraction=None):
        if not text:
            return
        self.steps.Append(text)
        self.steps.SetSelection(self.steps.GetCount() - 1)
        if fraction is not None:
            self.gauge.SetValue(max(0, min(100, int(round(fraction * 100)))))
        if wx.Window.FindFocus() not in (self.steps, self.cancel_button,
                                         self.close_button):
            self.steps.SetFocus()

    def finish(self, message=None, close=False):
        """The work is over: Cancel becomes Close, which is the only way out.

        close=True is for an automated run, where there is nobody to press
        Close: the window has to end itself or the run hangs on it.
        """
        self.finished = True
        if message:
            self.step(message)
        self.gauge.SetValue(100)
        self.cancel_button.Hide()
        self.close_button.Show()
        self.Layout()
        self.close_button.SetFocus()
        if close:
            self.EndModal(wx.ID_OK)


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
        self.close_button = wx.Button(self, id=wx.ID_OK, label="&Close")
        self.close_button.SetName("Close")
        row.Add(self.close_button, 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(sizer)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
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
            button = big(wx.Button(self, label=escape_label(label)))
            button.SetName(label.replace("&", ""))
            button.SetToolTip(help_text)
            button.Bind(wx.EVT_BUTTON, lambda _event, chosen=value: self._pick(chosen))
            sizer.Add(button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        self.cancel_button = big(wx.Button(self, id=wx.ID_CANCEL, label="&Cancel"))
        self.cancel_button.SetName("Cancel")
        sizer.Add(self.cancel_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        self.SetSizer(sizer)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)

    def _pick(self, value):
        self.choice = value
        self.EndModal(wx.ID_OK)

    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.choice = None
            self.EndModal(wx.ID_CANCEL)
        else:
            event.Skip()
