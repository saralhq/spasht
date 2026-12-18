#!/usr/bin/env python3
"""The job windows: AYDP's flow, and the two differences he asked for.

Convert PDF and Text to voice are windows of their own, the way Accessible
YouTube Downloader Pro opens its download box: the main window stays open, the
input window hides while the work runs, a progress window takes its place, and
when the work ends the progress window goes, a completion dialog says what was
made, and the input window comes back with its field focused and cleared.

Two things are deliberately not AYDP: Escape asks before it discards, and the
main window asks before it closes while a job runs.  Backspace has no handler
anywhere.  All of that is pinned here.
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


def _frame(monkeypatch):
    data = tempfile.mkdtemp(prefix="spasht-jobs-")
    monkeypatch.setenv("APPDATA", data)
    os.makedirs(os.path.join(data, "Spasht"), exist_ok=True)
    with open(os.path.join(data, "Spasht", "settings.json"), "w", encoding="utf-8") as handle:
        handle.write('{"check_updates": false, "speak_status": false}')
    from pdf_to_accessible_docx.gui import MainFrame

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    return MainFrame()


# ------------------------------------------------------------------ windows
def test_each_job_opens_in_a_window_of_its_own(monkeypatch):
    """The input is a window, not a panel in the main window."""
    frame = _frame(monkeypatch)
    try:
        for name, attribute in (("Convert PDF", "convert_window"),
                                ("Text to voice", "speech_window")):
            window = getattr(frame, attribute)
            assert not window.IsShown(), "%s is on screen before it is asked for" % name
            frame.show_page(name)
            assert window.IsShown(), "%s did not open" % name
            assert frame.pages[name] is window.page
            assert window.page.GetParent() is window
            # The main window keeps its own pages: the job did not replace them.
            assert frame.current_page is frame.pages["Home"]
    finally:
        frame.shutdown()


def test_the_main_window_is_never_disabled_by_a_job(monkeypatch):
    frame = _frame(monkeypatch)
    try:
        frame.Show()
        frame.show_page("Text to voice")
        assert frame.speech_window.page.IsShown()
        assert frame.IsEnabled(), "the main window was disabled by a job window"
        assert not frame.IsModal()
    finally:
        frame.shutdown()


# -------------------------------------------------------------------- keys
def test_an_input_window_with_nothing_in_it_closes_without_a_question(monkeypatch):
    from pdf_to_accessible_docx import job_windows

    def asked(*_args, **_kwargs):
        raise AssertionError("an empty window must not ask anything")

    monkeypatch.setattr(job_windows, "confirm", asked)
    frame = _frame(monkeypatch)
    try:
        window = frame.speech_window
        frame.show_page("Text to voice")
        assert window.ask_to_close() is True
        assert frame.speech_window is None, "the closed window was not forgotten"
    finally:
        frame.shutdown()


def test_escape_asks_before_it_discards_a_typed_text(monkeypatch):
    from pdf_to_accessible_docx import job_windows

    answer = {"yes": False}
    monkeypatch.setattr(job_windows, "confirm",
                        lambda *_args, **_kwargs: answer["yes"])
    frame = _frame(monkeypatch)
    try:
        window = frame.speech_window
        frame.show_page("Text to voice")
        window.page.text.SetValue("a paragraph that is worth keeping")
        assert window.has_input()

        assert window.ask_to_close() is False, "Keep it closed the window anyway"
        assert frame.speech_window is window
        assert window.page.text.GetValue() == "a paragraph that is worth keeping"

        answer["yes"] = True
        assert window.ask_to_close() is True
        assert frame.speech_window is None
    finally:
        frame.shutdown()


def test_escape_asks_before_it_discards_a_chosen_pdf(monkeypatch):
    from pdf_to_accessible_docx import job_windows

    answer = {"yes": False}
    monkeypatch.setattr(job_windows, "confirm",
                        lambda *_args, **_kwargs: answer["yes"])
    frame = _frame(monkeypatch)
    try:
        window = frame.convert_window
        frame.show_page("Convert PDF")
        window.page.files = [Path("/tmp/a-book.pdf")]
        window.page._set_state()
        assert window.has_input()
        assert window.ask_to_close() is False
        assert window.page.files == [Path("/tmp/a-book.pdf")]
        answer["yes"] = True
        assert window.ask_to_close() is True
    finally:
        frame.shutdown()


def test_escape_on_a_running_job_asks_before_it_stops_it(monkeypatch):
    from pdf_to_accessible_docx import dialogs

    answer = {"yes": False}
    monkeypatch.setattr(dialogs, "confirm", lambda *_args, **_kwargs: answer["yes"])
    stopped = []
    frame = wx.Frame(None)
    window = dialogs.ProgressWindow(frame, "Converting 1 file",
                                    on_cancel=lambda: stopped.append(True))
    try:
        window.update("Read page 1 of 2", 0.5)
        assert window.ask_to_stop() is False, "a No must not stop the job"
        assert not window.cancelled and not stopped

        answer["yes"] = True
        assert window.ask_to_stop() is True
        assert window.cancelled and stopped
    finally:
        window.Destroy()
        frame.Destroy()
        wx.Yield()


def test_the_progress_window_never_moves_the_keyboard_itself():
    """No SetFocus in the progress window: a screen reader reads over the work.

    AYDP does not do it either; the window is shown and Windows puts the
    keyboard in it.  Setting focus in code is what makes NVDA talk over the app.
    """
    source = (ROOT / "pdf_to_accessible_docx" / "dialogs.py").read_text(encoding="utf-8")
    start = source.index("class ProgressWindow")
    end = source.index("class CompletionDialog")
    assert "SetFocus" not in source[start:end]


def test_nothing_in_the_app_answers_to_backspace():
    """Backspace is a delete key people press by mistake; it does nothing here."""
    offenders = []
    for path in sorted((ROOT / "pdf_to_accessible_docx").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), 1):
            if "WXK_BACK" in line:
                offenders.append("%s:%d" % (path.name, number))
    assert not offenders, offenders


# ------------------------------------------------------------ the return path
def test_a_conversion_that_worked_comes_back_with_an_empty_list(monkeypatch):
    frame = _frame(monkeypatch)
    try:
        frame.Show()
        frame.show_page("Convert PDF")
        page = frame.pages["Convert PDF"]
        page.files = [Path("/tmp/a-book.pdf")]
        page._set_state()
        page.reset_after_job(done=True)
        assert page.files == []
        assert wx.Window.FindFocus() is page.open_button
    finally:
        frame.shutdown()


def test_a_conversion_that_failed_keeps_its_pdfs(monkeypatch):
    frame = _frame(monkeypatch)
    try:
        frame.Show()
        frame.show_page("Convert PDF")
        page = frame.pages["Convert PDF"]
        page.files = [Path("/tmp/a-book.pdf")]
        page._set_state()
        page.reset_after_job(done=False)
        assert page.files == [Path("/tmp/a-book.pdf")]
        assert wx.Window.FindFocus() is page.convert_button
    finally:
        frame.shutdown()


def test_the_text_box_comes_back_empty_and_the_audio_stays(monkeypatch):
    """The same return as AYDP: an empty field, focused, ready for the next one.

    The audio that was made is kept: clearing the box must not count as the user
    editing it, or the file he just waited for would be thrown away with it.
    """
    frame = _frame(monkeypatch)
    try:
        frame.Show()
        frame.show_page("Text to voice")
        page = frame.pages["Text to voice"]
        page.text.SetValue("the text the audio was made from")
        page.audio_path = Path("/tmp/speech.wav")
        page.audio_key = page._key()

        page.reset_after_job()

        assert page.text.GetValue() == ""
        assert page.audio_path == Path("/tmp/speech.wav")
        assert page.audio_key is not None
        assert wx.Window.FindFocus() is page.text
    finally:
        frame.shutdown()


# ------------------------------------------------------------------- closing
def test_closing_the_main_window_names_the_job_that_is_running(monkeypatch):
    frame = _frame(monkeypatch)
    try:
        assert frame._running_job() == ""
        frame.pages["Convert PDF"].busy = True
        assert "conversion" in frame._running_job().lower()
        frame.pages["Convert PDF"].busy = False
        frame.pages["Text to voice"].generating = True
        assert "audio" in frame._running_job().lower()
    finally:
        frame.shutdown()


def test_the_shortcuts_page_lists_no_backspace_shortcut():
    from pdf_to_accessible_docx import shortcuts

    text = shortcuts.as_text().lower()
    assert "backspace" not in text
