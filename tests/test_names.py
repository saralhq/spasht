#!/usr/bin/env python3
"""Every control says what it is and what to do with it.

A control with no name is announced as "edit, multi line, blank": the user has
no idea what it is for.  So every page and every window is built here, and each
control that can take focus is asked for its name and its description.  Needs
wxPython; skips without it.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

wx = pytest.importorskip("wx")


def _walk(window):
    for child in window.GetChildren():
        yield child
        for grandchild in _walk(child):
            yield grandchild


def _named(control):
    name = (control.GetName() or "").strip()
    help_text = (control.GetHelpText() or "").strip()
    if not help_text:
        help_text = (control.GetToolTipText() or "").strip()
    return name, help_text


def _check(window, where, defects, only_shown=True):
    for control in _walk(window):
        if not isinstance(control, (wx.Control, wx.TextCtrl, wx.ListBox, wx.Gauge)):
            continue
        if only_shown and not control.IsShown():
            continue
        if not control.AcceptsFocus():
            continue
        name, help_text = _named(control)
        if not name:
            defects.append("%s: %s has no name" % (where, type(control).__name__))
        elif not help_text:
            defects.append("%s: %r has no description" % (where, name))


def test_every_control_on_every_page_has_a_name_and_a_description(monkeypatch):
    monkeypatch.setenv("APPDATA", tempfile.mkdtemp(prefix="spasht-names-"))
    from pdf_to_accessible_docx.gui import MainFrame

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = MainFrame()
    defects = []
    try:
        for name, page in frame.pages.items():
            frame.show_page(name)
            _check(page, name, defects)
        # The two pages that open in a window of their own are not on screen
        # here, so their controls are checked whether or not they are shown.
        for name in ("Convert PDF", "Text to voice"):
            _check(frame.job_window(name).page, name, defects, only_shown=False)
    finally:
        frame.shutdown()
    assert not defects, "\n".join(defects)


def test_every_control_in_every_window_has_a_name_and_a_description(monkeypatch):
    monkeypatch.setenv("APPDATA", tempfile.mkdtemp(prefix="spasht-names-"))
    from pdf_to_accessible_docx.dialogs import AboutModelDialog, AudioSourceDialog, ProgressWindow
    from pdf_to_accessible_docx.models import IndraModel
    from pdf_to_accessible_docx.settings_dialog import SettingsDialog

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = wx.Frame(None)
    defects = []
    windows = [
        ("Progress window", ProgressWindow(frame, "Converting 1 file")),
        ("About a model", AboutModelDialog(frame, IndraModel())),
        ("Make audio from what", AudioSourceDialog(frame)),
        ("Settings", SettingsDialog(frame, {}, languages=[])),
    ]
    try:
        for where, window in windows:
            _check(window, where, defects)
    finally:
        for _where, window in windows:
            window.Destroy()
        frame.Destroy()
        wx.Yield()
    assert not defects, "\n".join(defects)


def test_ok_after_a_download_leaves_focus_on_that_models_row(monkeypatch):
    """Nothing between the dialog and the list: the row is the next stop."""
    data = tempfile.mkdtemp(prefix="spasht-focus-")
    monkeypatch.setenv("APPDATA", data)
    os.makedirs(os.path.join(data, "Spasht"), exist_ok=True)
    with open(os.path.join(data, "Spasht", "settings.json"), "w", encoding="utf-8") as handle:
        handle.write('{"check_updates": false, "speak_status": false}')

    from pdf_to_accessible_docx.gui import MainFrame
    from pdf_to_accessible_docx.models import IndraModel

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = MainFrame()
    frame.automated = True  # nobody to press OK on a test runner
    try:
        frame.show_page("Download Models")
        page = frame.pages["Download Models"]
        frame.model_ready(IndraModel())
        assert wx.Window.FindFocus() is page.rows
        assert page.rows.GetSelection() == 0
    finally:
        frame.shutdown()


def test_the_text_to_voice_page_goes_text_then_voice_then_language_then_generate(monkeypatch):
    """The order on screen is the order the work happens in."""
    data = tempfile.mkdtemp(prefix="spasht-order-")
    monkeypatch.setenv("APPDATA", data)
    os.makedirs(os.path.join(data, "Spasht"), exist_ok=True)
    with open(os.path.join(data, "Spasht", "settings.json"), "w", encoding="utf-8") as handle:
        handle.write('{"check_updates": false, "speak_status": false}')

    from pdf_to_accessible_docx.gui import MainFrame

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = MainFrame()
    try:
        page = frame.job_window("Text to voice").page
        page.Layout()
        order = [page.text, page.voice, page.language, page.generate_button, page.play_button]
        heights = [control.GetPosition().y for control in order]
        assert heights == sorted(heights), heights
        # A label for a control is read with it, and is not a stop of its own.
        assert not page.text_label.AcceptsFocusFromKeyboard()
    finally:
        frame.shutdown()


def test_a_dropdown_is_announced_once_with_its_name(monkeypatch):
    data = tempfile.mkdtemp(prefix="spasht-combo-")
    monkeypatch.setenv("APPDATA", data)
    os.makedirs(os.path.join(data, "Spasht"), exist_ok=True)
    with open(os.path.join(data, "Spasht", "settings.json"), "w", encoding="utf-8") as handle:
        handle.write('{"check_updates": false, "speak_status": false}')

    from pdf_to_accessible_docx.gui import MainFrame

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = MainFrame()
    try:
        frame.show_page("Text to voice")
        page = frame.pages["Text to voice"]
        for combo in (page.voice, page.language):
            assert combo.GetName().startswith(("Voice", "Language")), combo.GetName()
        # Nothing focusable says the label a second time.
        stops = [child for child in page.GetChildren()
                 if child.AcceptsFocusFromKeyboard() and child.IsShown()]
        names = [child.GetName() for child in stops]
        assert names.count("Voice") == 0, names
        assert names.count("Language") == 0, names
    finally:
        frame.shutdown()


def test_no_page_has_a_back_button(monkeypatch):
    """Escape is the way back; a button for it is one control too many.

    The user already knows the way back, and the shortcut list says it once.
    """
    data = tempfile.mkdtemp(prefix="spasht-back-")
    monkeypatch.setenv("APPDATA", data)
    os.makedirs(os.path.join(data, "Spasht"), exist_ok=True)
    with open(os.path.join(data, "Spasht", "settings.json"), "w", encoding="utf-8") as handle:
        handle.write('{"check_updates": false, "speak_status": false}')

    from pdf_to_accessible_docx import shortcuts
    from pdf_to_accessible_docx.gui import MainFrame

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = MainFrame()
    found = []
    try:
        for name, page in frame.pages.items():
            for control in _walk(page):
                if isinstance(control, wx.Button) and (
                        (control.GetName() or "").strip().lower() == "back"
                        or "back" in (control.GetLabel() or "").strip().lower()):
                    found.append("%s: %r" % (name, control.GetLabel()))
    finally:
        frame.shutdown()
    assert not found, found
    assert "Escape" in shortcuts.as_text()
    assert "go back to the home page" in shortcuts.as_text().lower()


def test_a_page_heading_is_text_and_never_a_tab_stop(monkeypatch):
    """Tabbing back to the top must not read the whole page description again.

    The app speaks nothing of its own accord, so the description is only text
    on the heading: the reader reads it when the user asks for it.
    """
    data = tempfile.mkdtemp(prefix="spasht-heading-")
    monkeypatch.setenv("APPDATA", data)
    os.makedirs(os.path.join(data, "Spasht"), exist_ok=True)
    with open(os.path.join(data, "Spasht", "settings.json"), "w", encoding="utf-8") as handle:
        handle.write('{"check_updates": false, "speak_status": true}')

    from pdf_to_accessible_docx.gui import MainFrame

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = MainFrame()
    try:
        for name, page in frame.pages.items():
            assert isinstance(page.heading, wx.StaticText), name
            assert not page.heading.AcceptsFocusFromKeyboard(), name
            assert not page.heading.AcceptsFocus(), name
            # The description is still there to be read, on the heading.
            assert page.heading.GetLabel(), name
        # Home says how the menu bar is reached, in words on the page.
        home = frame.pages["Home"]
        assert "Press Alt for the menu bar" in home.help_line.GetLabel()
    finally:
        frame.shutdown()


def test_the_pages_own_menu_items_are_bound_to_their_ids(monkeypatch):
    """A menu item bound to its MenuItem object never fires; bind the id."""
    data = tempfile.mkdtemp(prefix="spasht-menu-")
    monkeypatch.setenv("APPDATA", data)
    os.makedirs(os.path.join(data, "Spasht"), exist_ok=True)
    with open(os.path.join(data, "Spasht", "settings.json"), "w", encoding="utf-8") as handle:
        handle.write('{"check_updates": false, "speak_status": false}')

    from pdf_to_accessible_docx.gui import MainFrame

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = MainFrame()
    # The first item on Home opens the Convert PDF window.  Showing a window is
    # the UI Automation run's job, so the opening is recorded here and no window
    # is put on screen in a headless test.
    opened = []
    frame.open_job_window = lambda window: opened.append(window)
    try:
        frame.show_page("Home")
        menu_bar = frame.GetMenuBar()
        own = menu_bar.GetMenu(0)
        first = own.FindItemByPosition(0)
        assert first is not None and first.GetItemLabelText()
        event = wx.CommandEvent(wx.EVT_MENU.typeId, first.GetId())
        frame.ProcessEvent(event)
        wx.Yield()
        assert opened, "the first menu item on Home did nothing"
        assert opened[0].GetTitle() == "Convert PDF", opened[0].GetTitle()
    finally:
        frame.shutdown()


def test_enter_on_a_model_row_starts_the_download(monkeypatch):
    """The key is caught before the list sees it, and it reaches the handler."""
    data = tempfile.mkdtemp(prefix="spasht-enter-")
    monkeypatch.setenv("APPDATA", data)
    os.makedirs(os.path.join(data, "Spasht"), exist_ok=True)
    with open(os.path.join(data, "Spasht", "settings.json"), "w", encoding="utf-8") as handle:
        handle.write('{"check_updates": false, "speak_status": false}')

    from pdf_to_accessible_docx.gui import MainFrame

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = MainFrame()
    asked = []
    try:
        frame.show_page("Download Models")
        page = frame.pages["Download Models"]
        monkeypatch.setattr(page, "on_download", lambda _event=None: asked.append(1))
        page.rows.SetSelection(0)
        page.rows.SetFocus()
        class Key:
            """The one thing the handler asks of a key event."""

            def GetKeyCode(self):
                return wx.WXK_RETURN

            def Skip(self):
                pass

        page.on_char_hook(Key())
        assert asked == [1], "Enter on the list never reached the handler"
    finally:
        frame.shutdown()
