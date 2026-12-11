"""Settings on disk: where they live, and writing them without losing them.

Separate from the window so it can be tested without a display, and so the
write is atomic: a crash in the middle of saving must not cost the user their
chosen output folder.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import paths


def load_settings():
    """Settings from %APPDATA% (or ./data in a portable copy).

    1.0.0 kept a single file in the home folder; that file is still read when
    there is no newer one, so an upgrade does not lose the chosen output folder.
    """
    for path in (paths.settings_path(), paths.legacy_settings_path()):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        # The README tells people to edit this file, so a hand-made mistake must
        # not stop the app before it draws: anything that is not a mapping is
        # ignored, and the defaults are used.
        if isinstance(data, dict):
            return data
    return {}


def save_settings(data):
    """Write the settings atomically: a crash mid-write must not lose them."""
    try:
        target = paths.settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(str(temporary), str(target))
    except Exception:
        pass


def default_output_dir():
    documents = Path.home() / "Documents"
    if documents.exists():
        return documents / "PDF to Word"
    return Path.home() / "PDF to Word"
