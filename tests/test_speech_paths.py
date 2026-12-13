#!/usr/bin/env python3
"""Where a message goes, and what a finished job shows.

Three decisions are pinned here: a message reaches the reader that is running
(a changed line of text is silent to a screen reader on its own), a machine
with no NVDA client still says it out loud, and a finished job ends in a window
with something to open rather than a line of text.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _settings(monkeypatch, **values):
    data = tempfile.mkdtemp(prefix="spasht-speech-")
    monkeypatch.setenv("APPDATA", data)
    os.makedirs(os.path.join(data, "Spasht"), exist_ok=True)
    written = {"check_updates": False, "speak_status": True, "output_dir": data}
    written.update(values)
    import json

    with open(os.path.join(data, "Spasht", "settings.json"), "w", encoding="utf-8") as handle:
        json.dump(written, handle)


# ------------------------------------------------------------------- speech
def test_a_message_goes_to_the_reader_when_one_is_running(monkeypatch):
    wx = pytest.importorskip("wx")
    _settings(monkeypatch)
    from pdf_to_accessible_docx import gui

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = gui.MainFrame()
    said = []
    monkeypatch.setattr(gui, "screen_reader_running", lambda: True)
    monkeypatch.setattr(gui.speech, "nvda_say", lambda text: said.append(text) or True)

    def no_own_voice():
        raise AssertionError("the app's own voice spoke over the reader")

    monkeypatch.setattr(gui.tts, "model_installed", no_own_voice)
    try:
        frame.say("This model is already downloaded.")
        assert said == ["This model is already downloaded."], said
    finally:
        frame.Destroy()


def test_with_no_nvda_client_the_apps_own_voice_still_says_it(monkeypatch):
    wx = pytest.importorskip("wx")
    _settings(monkeypatch)
    from pdf_to_accessible_docx import gui

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = gui.MainFrame()
    rendered = []
    monkeypatch.setattr(gui, "screen_reader_running", lambda: True)
    monkeypatch.setattr(gui.speech, "nvda_say", lambda text: False)
    monkeypatch.setattr(gui.speech, "nvda_client_available", lambda: False)
    monkeypatch.setattr(gui.tts, "model_installed", lambda: True)
    monkeypatch.setattr(frame.engine, "render", lambda *args, **kwargs: rendered.append(args))
    try:
        frame.say("Indra OCR is ready.")
        for _ in range(50):
            if rendered:
                break
            time.sleep(0.02)
        assert rendered, "the message was not said anywhere"
        assert rendered[0][0] == "Indra OCR is ready."
    finally:
        frame.Destroy()


def test_a_reader_that_is_not_nvda_is_not_talked_over(monkeypatch):
    wx = pytest.importorskip("wx")
    _settings(monkeypatch)
    from pdf_to_accessible_docx import gui

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = gui.MainFrame()
    monkeypatch.setattr(gui, "screen_reader_running", lambda: True)
    monkeypatch.setattr(gui.speech, "nvda_say", lambda text: False)
    monkeypatch.setattr(gui.speech, "nvda_client_available", lambda: True)
    monkeypatch.setattr(frame.engine, "render",
                        lambda *args, **kwargs: pytest.fail("spoke over another reader"))
    try:
        frame.say("Anything at all.")
    finally:
        frame.Destroy()


def test_the_speak_status_setting_still_silences_everything(monkeypatch):
    wx = pytest.importorskip("wx")
    _settings(monkeypatch, speak_status=False)
    from pdf_to_accessible_docx import gui

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = gui.MainFrame()
    monkeypatch.setattr(gui, "screen_reader_running", lambda: True)
    monkeypatch.setattr(gui.speech, "nvda_say",
                        lambda text: pytest.fail("spoke with the setting off"))
    try:
        frame.say("Anything at all.")
    finally:
        frame.Destroy()


# --------------------------------------------------------------- the window
def test_a_finished_job_offers_the_file_and_the_folder():
    wx = pytest.importorskip("wx")
    from pdf_to_accessible_docx.dialogs import CompletionDialog

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = wx.Frame(None)
    folder = Path(tempfile.mkdtemp(prefix="spasht-done-"))
    made = folder / "notes.docx"
    made.write_bytes(b"x")
    dialog = CompletionDialog(frame, "Conversion finished", "Converted 1 file.",
                              file_path=made, folder_path=folder)
    try:
        assert dialog.file_button.IsShown()
        assert dialog.folder_button.IsShown()
        assert dialog.close_button.GetId() == wx.ID_OK
        assert dialog.message.GetLabel() == "Converted 1 file."
    finally:
        dialog.Destroy()
        frame.Destroy()


def test_a_download_with_no_file_offers_only_the_folder():
    wx = pytest.importorskip("wx")
    from pdf_to_accessible_docx.dialogs import CompletionDialog

    _app = wx.GetApp() or wx.App(False)  # one App for the whole process
    frame = wx.Frame(None)
    dialog = CompletionDialog(frame, "Download finished", "Indra OCR is ready.",
                              folder_path=Path(tempfile.mkdtemp()))
    try:
        assert not dialog.file_button.IsShown()
        assert dialog.folder_button.IsShown()
    finally:
        dialog.Destroy()
        frame.Destroy()


# ------------------------------------------------------------ the download
def test_the_speech_model_fetches_its_own_files_with_the_meter(monkeypatch, tmp_path):
    pytest.importorskip("huggingface_hub")
    import huggingface_hub

    from pdf_to_accessible_docx import models

    seen = {}

    def fake_snapshot_download(repo_id, tqdm_class=None, revision=None,
                               local_dir=None, allow_patterns=None):
        seen.update(repo=repo_id, revision=revision, local_dir=local_dir,
                    allow=allow_patterns, tqdm_class=tqdm_class)
        root = Path(local_dir)
        for name in models.SupertonicModel.FILES:
            if name.endswith("*.json"):
                continue
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
        (root / "voice_styles").mkdir(parents=True, exist_ok=True)
        (root / "voice_styles" / "M1.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot_download)
    monkeypatch.setattr(models.SupertonicModel, "remote",
                        staticmethod(lambda: ("org/supertonic-3", "v1")))
    monkeypatch.setattr(models, "write_language_metadata", lambda folder: None)

    target = tmp_path / "supertonic"
    model = models.SupertonicModel()
    monkeypatch.setattr(model, "folder", lambda: target)
    monkeypatch.setattr(model, "installed", lambda: all(
        (target / name).exists() for name in models.SupertonicModel.FILES
        if not name.endswith("*.json")))

    lines = []
    model.download(progress=lambda fraction, message, counts=None: lines.append(message))

    assert seen["tqdm_class"] is not None, "the downloader was never asked to count"
    assert "onnx/vocoder.onnx" in seen["allow"]
    assert "voice_styles/*.json" in seen["allow"]
    assert seen["local_dir"].endswith(".supertonic.tmp"), seen["local_dir"]
    assert (target / "onnx" / "vocoder.onnx").exists()
    assert not Path(seen["local_dir"]).exists(), "the temporary folder was left behind"
    assert lines[-1].endswith("is ready"), lines


def test_a_failed_speech_download_leaves_nothing_behind(monkeypatch, tmp_path):
    pytest.importorskip("huggingface_hub")
    import huggingface_hub

    from pdf_to_accessible_docx import models

    def fake_snapshot_download(*args, **kwargs):
        root = Path(kwargs["local_dir"])
        (root / "onnx").mkdir(parents=True, exist_ok=True)
        (root / "onnx" / "tts.json").write_text("{}", encoding="utf-8")
        raise OSError("the connection dropped")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot_download)
    monkeypatch.setattr(models.SupertonicModel, "remote",
                        staticmethod(lambda: ("org/supertonic-3", "v1")))
    target = tmp_path / "supertonic"
    target.mkdir()
    (target / "old.txt").write_text("an old copy", encoding="utf-8")
    model = models.SupertonicModel()
    monkeypatch.setattr(model, "folder", lambda: target)
    with pytest.raises(OSError):
        model.download()
    assert not target.exists(), "a failed download left a folder that looks installed"
    assert not (tmp_path / ".supertonic.tmp").exists()
