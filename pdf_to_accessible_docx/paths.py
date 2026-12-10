"""Where the app keeps its settings and its OCR models.

Two modes, chosen by a marker file that sits beside the exe:

* **portable** - a file named ``portable.flag`` is next to the exe.  Settings
  and the OCR models live in a ``data`` folder beside the exe, so the whole
  folder can be copied to a pen drive, plugged into another PC and run with the
  models already there, offline.
* **installed** - the default, and what the installer produces.  Settings live
  in ``%APPDATA%\\Spasht`` and the models in the normal Hugging Face cache under the user's profile, so uninstalling the app does not take
  the user's own models or settings with it.

The folder is always the folder the exe really sits in - ``sys.executable``
when frozen - never the current working directory.  A shortcut, the Start menu,
or a command prompt opened somewhere else can each start the app with a
different working directory, and the data folder must still be found.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

FLAG_NAME = "portable.flag"
APP_FOLDER = "Spasht"
LEGACY_SETTINGS_NAME = ".pdf-to-accessible-word.json"


def app_dir() -> Path:
    """The real folder the running program sits in."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # Running from source: the folder that holds app.py and the package.
    return Path(__file__).resolve().parent.parent


def is_portable() -> bool:
    """True when a portable.flag file sits beside the exe."""
    try:
        return (app_dir() / FLAG_NAME).is_file()
    except OSError:
        return False


def data_dir() -> Path:
    """Where settings and, in portable mode, the models are kept."""
    if is_portable():
        return app_dir() / "data"
    base = os.environ.get("APPDATA")
    if base:
        return Path(base) / APP_FOLDER
    return Path.home() / ".config" / APP_FOLDER


def settings_path() -> Path:
    return data_dir() / "settings.json"


def legacy_settings_path() -> Path:
    """Where 1.0.0 kept its settings, before the move to %APPDATA%."""
    return Path.home() / LEGACY_SETTINGS_NAME


def models_dir() -> Path:
    """The folder the OCR models live in, in portable mode only."""
    return data_dir() / "models"


def bootstrap() -> None:
    """Point Hugging Face at the portable data folder.

    Must run before anything imports huggingface_hub: it reads HF_HOME when it
    is imported, not when it is used.
    """
    if not is_portable():
        return
    try:
        models_dir().mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    os.environ["HF_HOME"] = str(models_dir())


def check_data_dir() -> str | None:
    """None when the data folder can be written to, else a sentence for the user."""
    root = data_dir()
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        if is_portable():
            return (
                "This copy of the app cannot write to its own folder, so it "
                "cannot keep its settings or the OCR models there.\n\n"
                "%s\n\n"
                "A portable copy keeps everything in a \"data\" folder next to "
                "the program, so that folder has to be writable. Move the whole "
                "app folder somewhere you can write to - your Documents folder, "
                "or a pen drive that is not write-protected - and start it "
                "again." % exc
            )
        return (
            "The app cannot write to its settings folder.\n\n"
            "%s\n\n"
            "It keeps its settings in %s. Check that the folder exists and that "
            "your account can write to it." % (exc, root)
        )
    return None


def describe() -> dict:
    """The resolved paths, for the self test and for bug reports."""
    return {
        "frozen": bool(getattr(sys, "frozen", False)),
        "app_dir": str(app_dir()),
        "portable": is_portable(),
        "data_dir": str(data_dir()),
        "settings_path": str(settings_path()),
        "models_dir": str(models_dir()) if is_portable() else "",
        "hf_home": os.environ.get("HF_HOME", ""),
        "data_dir_error": check_data_dir() or "",
    }
