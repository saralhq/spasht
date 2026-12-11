#!/usr/bin/env python3
"""Entry point for the desktop app (and for PyInstaller)."""

import os
import sys

# A windowed build has no console, so Python starts with sys.stdout and
# sys.stderr set to None.  Anything that writes to them then dies with
# "'NoneType' object has no attribute 'write'" - which is exactly what stopped
# the OCR models downloading on first run: the downloader draws a progress bar,
# the bar writes to stderr, and the whole download failed.  Give them somewhere
# to go before any library is imported.
if sys.stdout is None or sys.stderr is None:
    _nowhere = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = _nowhere
    if sys.stderr is None:
        sys.stderr = _nowhere

# The app shows its own download progress in the window, so the library's
# progress bars have nothing to add, and each one starts a monitor thread.
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

from pdf_to_accessible_docx import paths

# Before anything can import huggingface_hub: a portable copy keeps its OCR
# models beside itself, and HF_HOME is read when that library is first imported.
paths.bootstrap()

from pdf_to_accessible_docx.gui import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
