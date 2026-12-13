"""Test-wide guard against the crash at interpreter exit.

wxPython does not survive its own teardown if a window, a timer or a thread is
still alive when Python shuts down: the run ends in a fatal error listing
extension modules instead of a test result, which costs a whole CI run.  On
Windows this happens easily, because every test that builds the real window
starts a startup thread and a 1.2 second timer.

So after every test: close anything still on screen, let wx process the
destruction, and leave nothing behind for the next test or for the interpreter.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def no_window_is_left_behind():
    yield
    try:
        import wx
    except Exception:  # wx not installed: nothing to clean up
        return
    app = wx.GetApp()
    if app is None:
        return
    for window in list(wx.GetTopLevelWindows()):
        try:
            window.Hide()
            window.Destroy()
        except Exception:
            pass
    try:
        wx.Yield()
    except Exception:
        pass
