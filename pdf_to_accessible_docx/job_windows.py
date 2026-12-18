"""One job, one window: the shape Accessible YouTube Downloader Pro uses.

AYDP opens the link box as its own modeless window, leaves the main window open
and usable, hides the link box when the download starts, shows a separate
progress window, and when the work ends destroys the progress window, shows a
completion dialog, and brings the link box back with its field focused and
empty.  Convert PDF and Text to voice work the same way here:

* the page is its own window, opened from the main window;
* Convert or Generate hides that window and opens a progress window;
* the work runs on a daemon thread and reports back through wx.CallAfter;
* when it ends the progress window is destroyed, a modal completion dialog says
  what was made, and the window comes back with its field focused and cleared.

Two deliberate differences, both asked for: Escape asks before it discards, and
closing the main window while a job runs asks as well.  Backspace does nothing
anywhere in the app, so it is not handled here either.
"""

from __future__ import annotations

import wx

from .widgets import describe_controls

DISCARD_TITLE = "Discard this?"
DISCARD_SENTENCE = ("Do you really want to discard this? What you have typed or "
                    "chosen here will be lost.")


def confirm(parent, title, sentence, yes, no) -> bool:
    """One yes-or-no question, with both answers named for what they do."""
    with wx.MessageDialog(parent, sentence, title,
                          wx.YES_NO | wx.ICON_QUESTION) as dialog:
        dialog.SetYesNoLabels(yes, no)
        return dialog.ShowModal() == wx.ID_YES


class JobWindow(wx.Frame):
    """A page in a window of its own, for as long as one job takes.

    Not a dialog: the main window stays open behind it and stays usable, and
    this window can be left where it is.  While a job runs it is hidden, which
    is what AYDP does with its download box, so there is never a second copy of
    the input on screen.
    """

    def __init__(self, main, page_class, title, size=(860, 720)):
        super().__init__(main, title=title, size=size,
                         style=wx.DEFAULT_FRAME_STYLE)
        self.main = main
        self.running = False
        self._gone = False

        sizer = wx.BoxSizer(wx.VERTICAL)
        self.page = page_class(self, main)
        self.page.host = self
        sizer.Add(self.page, 1, wx.EXPAND)
        self.SetSizer(sizer)

        self._build_accelerators()
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        describe_controls(self)
        self.Centre()

    # ---------------------------------------------------------------- state
    def start_job(self) -> None:
        """The job is starting: this window goes away until it is over."""
        self.running = True
        self.Hide()

    def finish_job(self) -> None:
        """The job is over: the window comes back, and says so to the reader."""
        self.running = False
        if self._gone:
            return
        self.Show()
        self.Raise()

    def has_input(self) -> bool:
        try:
            return bool(self.page.has_input())
        except Exception:
            return False

    # ------------------------------------------------------------ the keys
    def _build_accelerators(self) -> None:
        """The page's own shortcuts, because a window has its own key table."""
        try:
            entries = self.page.shortcuts()
        except Exception:
            entries = []
        if not entries:
            return
        table = []
        for modifiers, key, handler in entries:
            identifier = wx.NewIdRef()
            table.append((modifiers, key, identifier))
            self.Bind(wx.EVT_MENU, lambda _event, run=handler: run(), id=identifier)
        self.SetAcceleratorTable(wx.AcceleratorTable(table))

    def _on_key(self, event) -> None:
        """Escape closes this window; it asks first when there is input.

        AYDP's box closes on Escape at once.  This one asks, which is the one
        difference he asked for: a typed text or a chosen PDF is work, and a
        stray Escape should not throw it away.
        """
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.ask_to_close()
            return
        event.Skip()

    def ask_to_close(self) -> bool:
        """Close, after asking when there is something to lose."""
        if self._gone or self.running:
            return False
        if self.has_input() and not confirm(self, DISCARD_TITLE, DISCARD_SENTENCE,
                                            "Discard", "Keep it"):
            return False
        self._destroy()
        return True

    def _on_close(self, event) -> None:
        """The window's own close button: the same question as Escape."""
        if self._gone:
            return
        if self.running:
            # A running job hides this window; it is not the thing to close.
            event.Veto()
            return
        if self.has_input() and not confirm(self, DISCARD_TITLE, DISCARD_SENTENCE,
                                            "Discard", "Keep it"):
            event.Veto()
            return
        self._destroy()

    def _destroy(self) -> None:
        if self._gone:
            return
        self._gone = True
        self.Destroy()
        # The main window keeps no reference to a window that is gone: the next
        # Alt+1 or Alt+2 makes a fresh one, the way AYDP makes a fresh box.
        try:
            self.main.job_window_closed(self)
        except Exception:
            pass

    def close_quietly(self) -> None:
        """Shut without a question: the main window is going away anyway."""
        self.running = False
        if self._gone:
            return
        self._gone = True
        try:
            self.Destroy()
        except Exception:
            pass
