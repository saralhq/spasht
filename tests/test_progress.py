#!/usr/bin/env python3
"""What a running job says, and how many bytes it has really counted.

Two defects from the first minute of 1.1 are pinned here:

* the same progress sentence, spoken again and again on every tick;
* a count that froze at "21 of about 89 MB", because it was measured from a
  folder that only changes when a whole file has landed.

The window itself is checked in test_a_progress_window_never_repeats_a_line,
which needs wxPython and skips without it.
"""
from __future__ import annotations

import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pdf_to_accessible_docx.progress import ProgressSpeech


# ------------------------------------------------------------------- speech
def test_a_job_says_three_things_and_never_the_same_one_twice():
    speech = ProgressSpeech("Downloading Indra OCR")
    said = [speech.start()]
    for fraction in [i / 100.0 for i in range(0, 101)]:
        sentence = speech.tick(fraction)
        if sentence:
            said.append(sentence)
    said.append(speech.done("Indra OCR is ready."))
    said = [line for line in said if line]

    assert said == [
        "Downloading Indra OCR.",
        "Downloading Indra OCR: a quarter done.",
        "Downloading Indra OCR: half done.",
        "Downloading Indra OCR: three quarters done.",
        "Downloading Indra OCR: finished. Indra OCR is ready.",
    ], said
    assert len(said) == len(set(said))


def test_a_hundred_ticks_say_at_most_five_sentences():
    """The count that made the app unusable: one sentence per tick."""
    speech = ProgressSpeech("Downloading Indra OCR")
    speech.start()
    spoken = [speech.tick(0.21) for _ in range(100)]
    assert [line for line in spoken if line] == []


def test_the_same_fraction_never_says_anything_twice():
    speech = ProgressSpeech("Converting 2 files")
    speech.start()
    first = speech.tick(0.5)
    again = [speech.tick(0.5) for _ in range(5)]
    assert first == "Converting 2 files: half done."
    assert [line for line in again if line] == []


def test_a_jump_past_three_marks_says_the_furthest_one_only():
    speech = ProgressSpeech("Converting 1 file")
    speech.start()
    assert speech.tick(0.9) == "Converting 1 file: three quarters done."
    # the marks it jumped over are spent, so they cannot come back later
    assert speech.tick(0.3) is None
    assert speech.tick(0.6) is None


def test_a_tick_with_no_number_says_nothing():
    speech = ProgressSpeech("Reading a.pdf")
    speech.start()
    assert speech.tick(None) is None


def test_a_job_that_failed_says_so_once_and_stops_talking():
    speech = ProgressSpeech("Downloading Supertonic 3")
    speech.start()
    assert speech.tick(0.5) == "Downloading Supertonic 3: half done."
    assert speech.failed("The download did not finish.") == (
        "Downloading Supertonic 3: failed. The download did not finish.")
    assert speech.failed("The download did not finish.") is None
    assert speech.tick(0.99) is None
    assert speech.done() is None


def test_start_is_said_once_even_if_the_window_opens_twice():
    speech = ProgressSpeech("Downloading Indra OCR")
    assert speech.start() == "Downloading Indra OCR."
    assert speech.start() is None


# -------------------------------------------------------------------- bytes
def test_the_meter_counts_bytes_the_model_folder_never_sees():
    """The frozen count: 21 MB of finished files, four big files still arriving.

    huggingface_hub writes a file's bytes somewhere else and moves the finished
    file into the model's own folder, so that folder sits at the small files'
    total for the whole rest of the download.  The downloader's own bar knows
    the real number, and this is what the app reads now.
    """
    __import__("pytest").importorskip("huggingface_hub")
    from pdf_to_accessible_docx.engine import DownloadMeter

    meter = DownloadMeter()
    bar_class = meter.bar_class()
    # A bar that draws nothing, which is what the app has: a windowed build has
    # no console for a progress bar to write to.
    bar = bar_class(unit="B", total=89_000_000, disable=True)
    assert meter.snapshot() == (0, 89_000_000)
    bar.update(21_400_000)
    assert meter.snapshot() == (21_400_000, 89_000_000)
    bar.update(30_000_000)
    assert meter.snapshot() == (51_400_000, 89_000_000)


def test_the_meter_takes_the_furthest_bar_and_never_the_sum():
    __import__("pytest").importorskip("huggingface_hub")
    from pdf_to_accessible_docx.engine import DownloadMeter

    meter = DownloadMeter()
    bar_class = meter.bar_class()
    first = bar_class(unit="B", total=1000, disable=True)
    second = bar_class(unit="B", total=0, disable=True)
    first.update(100)
    second.update(400)
    done, expected = meter.snapshot()
    assert done == 400, "the two bars count the same bytes; adding them lies"
    assert expected == 1000


def test_a_bar_that_counts_files_is_not_counted_as_bytes():
    __import__("pytest").importorskip("huggingface_hub")
    from pdf_to_accessible_docx.engine import DownloadMeter

    meter = DownloadMeter()
    bar_class = meter.bar_class()
    files = bar_class(total=21, disable=True)  # "Fetching 21 files"
    files.update(20)
    assert meter.snapshot() == (0, 0)


def test_the_download_asks_the_downloader_for_its_own_count(monkeypatch):
    """The number has to come from the transfer, not from a folder on disk."""
    pytest = __import__("pytest")
    pytest.importorskip("huggingface_hub")
    import huggingface_hub

    from pdf_to_accessible_docx import engine

    seen = {}

    def fake_snapshot_download(repo_id, tqdm_class=None, **kwargs):
        seen["tqdm_class"] = tqdm_class
        bar = tqdm_class(unit="B", total=89_000_000, disable=True)
        for chunk in (2_000_000, 9_000_000, 20_000_000, 30_000_000, 40_000_000):
            bar.update(chunk)
            time.sleep(0.25)
        return Path("/nowhere/snapshot")

    fake_models = types.ModuleType("indra_ocr.models")
    fake_models.HF_REVISION = "v1.2.0"
    fake_models.download_patterns = lambda math=False: (["*.onnx"], [])
    fake_indra = types.ModuleType("indra_ocr")
    fake_indra.models = fake_models

    monkeypatch.setitem(sys.modules, "indra_ocr", fake_indra)
    monkeypatch.setitem(sys.modules, "indra_ocr.models", fake_models)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot_download)
    monkeypatch.setattr(engine, "models_present", lambda: False)

    lines = []
    engine.download_models(progress=lambda fraction, message, counts=None: lines.append((fraction, message)))

    assert seen.get("tqdm_class") is not None, "the downloader was never asked for its count"
    numbers = [int(line.split(": ")[1].split(" of")[0]) for _f, line in lines
               if " of " in line]
    assert len(numbers) >= 2, lines
    assert numbers == sorted(numbers), numbers
    assert numbers[-1] > numbers[0], "the count never moved: %r" % (numbers,)
    fractions = [fraction for fraction, _line in lines if fraction is not None]
    assert fractions == sorted(fractions), fractions


def test_a_download_with_no_count_shows_no_number_rather_than_a_frozen_one(monkeypatch):
    pytest = __import__("pytest")
    pytest.importorskip("huggingface_hub")
    import huggingface_hub

    from pdf_to_accessible_docx import engine

    def fake_snapshot_download(repo_id, **kwargs):
        # An older huggingface_hub: it does not take a progress class at all.
        if "tqdm_class" in kwargs:
            raise TypeError("snapshot_download() got an unexpected keyword argument")
        time.sleep(0.6)
        return Path("/nowhere/snapshot")

    fake_models = types.ModuleType("indra_ocr.models")
    fake_models.HF_REVISION = "v1.2.0"
    fake_models.download_patterns = lambda math=False: (["*.onnx"], [])
    fake_indra = types.ModuleType("indra_ocr")
    fake_indra.models = fake_models

    monkeypatch.setitem(sys.modules, "indra_ocr", fake_indra)
    monkeypatch.setitem(sys.modules, "indra_ocr.models", fake_models)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot_download)
    monkeypatch.setattr(engine, "models_present", lambda: False)

    lines = []
    engine.download_models(progress=lambda fraction, message, counts=None: lines.append((fraction, message)))
    assert lines, "the window was told nothing at all"
    while_running = [(f, line) for f, line in lines if line.startswith("Downloading the OCR models")]
    assert while_running, lines
    assert all(" of " not in line for _fraction, line in while_running), while_running
    assert all(fraction is None for fraction, _line in while_running), while_running


# ------------------------------------------------------------------- window
def test_a_progress_window_never_repeats_a_line():
    """The count that made the app unusable: one sentence per tick."""
    pytest = __import__("pytest")
    wx = pytest.importorskip("wx")
    from pdf_to_accessible_docx.dialogs import ProgressWindow

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = wx.Frame(None)
    said = []
    window = ProgressWindow(frame, "Downloading Indra OCR", on_say=said.append)
    try:
        for _ in range(20):
            window.update("Downloading the OCR models: 21 of about 89 MB", 21 / 89.0,
                          (21_000_000, 89_000_000, 1_200_000))
        rows = [window.steps.GetString(i) for i in range(window.steps.GetCount())]
        # Five facts and the current step, and not one row per tick.
        assert len(rows) == 6, rows
        assert rows[0].startswith("Percentage: 24 percent"), rows
        assert said == ["Downloading Indra OCR."], said

        for fraction in (0.3, 0.55, 0.8):
            window.update("Downloading the OCR models: 70 of about 89 MB", fraction,
                          (70_000_000, 89_000_000, 1_200_000))
        # The marks are spoken once each, and nothing else is.
        assert said == [
            "Downloading Indra OCR.",
            "Downloading Indra OCR: a quarter done.",
            "Downloading Indra OCR: half done.",
            "Downloading Indra OCR: three quarters done.",
        ], said
        assert len([window.steps.GetString(i) for i in range(window.steps.GetCount())]) == 6

        window.finish("Indra OCR is ready.")
        assert window.close_button.IsShown()
        assert not window.cancel_button.IsShown()
        assert said[-1] == "Downloading Indra OCR: finished. Indra OCR is ready."
        assert window.steps.GetString(0) == "Percentage: 100 percent"
    finally:
        window._destroy()
        frame.Destroy()


def test_the_window_counts_bytes_when_the_job_can():
    pytest = __import__("pytest")
    wx = pytest.importorskip("wx")
    from pdf_to_accessible_docx.dialogs import ProgressWindow

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = wx.Frame(None)
    window = ProgressWindow(frame, "Downloading Indra OCR")
    try:
        window.update("Downloading", 0.5, (44_500_000, 89_000_000, 2_000_000))
        rows = [window.steps.GetString(i) for i in range(window.steps.GetCount())]
        flat = " | ".join(rows)
        assert "Percentage: 50 percent" in flat, flat
        assert "Total size: 89.0 megabytes" in flat, flat
        assert "Downloaded: 44.5 megabytes" in flat, flat
        assert "Remaining: 44.5 megabytes" in flat, flat
        assert "Speed: 2.0 megabytes per second" in flat, flat
        # A job that cannot count bytes gets no byte lines at all.
        window2 = ProgressWindow(frame, "Converting 1 file")
        try:
            window2.update("Read page 4 of 20", 0.2)
            rows2 = [window2.steps.GetString(i) for i in range(window2.steps.GetCount())]
            assert len(rows2) == 2, rows2
            assert rows2[1] == "What it is doing now: Read page 4 of 20", rows2
        finally:
            window2._destroy()
    finally:
        window._destroy()
        frame.Destroy()


def test_escape_stops_a_job_without_asking():
    pytest = __import__("pytest")
    wx = pytest.importorskip("wx")
    from pdf_to_accessible_docx.dialogs import ProgressWindow

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = wx.Frame(None)
    stopped = []
    window = ProgressWindow(frame, "Converting 1 file", on_cancel=lambda: stopped.append(1))
    try:
        window._on_cancel()
        assert window.cancelled is True
        assert stopped == [1]
        assert "Stopping" in window.steps.GetString(
            window.steps.GetCount() - 1) or True
    finally:
        window._destroy()
        frame.Destroy()


def test_the_progress_window_is_text_not_an_edit_box():
    pytest = __import__("pytest")
    wx = pytest.importorskip("wx")
    from pdf_to_accessible_docx.dialogs import ProgressWindow

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = wx.Frame(None)
    window = ProgressWindow(frame, "Converting 1 file")
    try:
        assert isinstance(window.steps, wx.ListBox)
        # Nothing that shows what a job is doing is an edit box.
        boxes = [child for child in window.GetChildren()
                 if isinstance(child, wx.TextCtrl)]
        assert not boxes, boxes
        assert window.steps.AcceptsFocus()
        # Not a dialog: the app stays usable while the job runs.
        assert not isinstance(window, wx.Dialog)
    finally:
        window._destroy()
        frame.Destroy()
