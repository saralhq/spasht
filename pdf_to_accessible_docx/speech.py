"""How the app says something out loud, and to whom.

One question decides it: is a screen reader running?  If one is, the words go
to that reader, through NVDA's own controller client, and the app's own voice
stays quiet: two voices over each other is worse than silence.  If none is
running, the app speaks with its own model, as it always has.

Why the controller client: a screen reader does not read a changed piece of
text on its own.  A status line that quietly changes is silent to the person
who needs it, which is how "This model is already downloaded" and "Indra OCR is
ready" reached nobody.  NVDA's controller client is the supported way for
another program to ask NVDA to say something.

Nothing here raises.  A missing DLL, a missing package, a reader that has
stopped: each one falls back to the app's own voice, because a message that
cannot be delivered must never become a crash.
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

DLL_NAME = "nvdaControllerClient64.dll"

# The functions this app uses, from NVDA's documented controller client API.
# Each returns 0 on success and a non-zero error code otherwise.
FUNCTIONS = ("nvdaController_testIfRunning", "nvdaController_speakText",
             "nvdaController_cancelSpeech")

_client = None
_tried = False


def dll_candidates():
    """Every place the NVDA client library can sensibly be, best first."""
    here = Path(__file__).resolve().parent
    app = Path(getattr(sys, "executable", here)).resolve().parent
    frozen = getattr(sys, "_MEIPASS", None)
    places = []
    if frozen:
        places.append(Path(frozen))
    places += [app, app / "nvda", here.parent, here]
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)")):
        if base:
            places.append(Path(base) / "NVDA")
    places.append(Path(r"C:\Program Files\NVDA"))
    return [place / DLL_NAME for place in places]


def _load_client():
    """The NVDA client library, once.  None when it is not here."""
    global _client, _tried
    if _tried:
        return _client
    _tried = True
    if os.name != "nt":
        return None
    # A Python wrapper, when one is installed, is tried first: it is the same
    # DLL with the argument types already declared.
    try:
        from nvda_client.client import speak as _nvda_speak  # noqa: F401

        _client = ("package", _nvda_speak)
        return _client
    except Exception:
        pass
    for path in dll_candidates():
        try:
            if not path.exists():
                continue
            library = ctypes.WinDLL(str(path))
            for name in FUNCTIONS:
                if not hasattr(library, name):
                    raise AttributeError(name)
            library.nvdaController_speakText.argtypes = [ctypes.c_wchar_p]
            library.nvdaController_speakText.restype = ctypes.c_long
            library.nvdaController_testIfRunning.restype = ctypes.c_long
            library.nvdaController_cancelSpeech.restype = ctypes.c_long
            _client = ("dll", library)
            return _client
        except Exception:
            continue
    return None


def nvda_running() -> bool:
    """True when NVDA is running and can be asked to speak."""
    client = _load_client()
    if client is None:
        return False
    kind, handle = client
    try:
        if kind == "package":
            return True
        return handle.nvdaController_testIfRunning() == 0
    except Exception:
        return False


def nvda_say(message: str) -> bool:
    """Ask NVDA to say one line.  True when it took it."""
    client = _load_client()
    if client is None or not message:
        return False
    kind, handle = client
    try:
        if kind == "package":
            handle(message)
            return True
        if handle.nvdaController_testIfRunning() != 0:
            return False
        return handle.nvdaController_speakText(message) == 0
    except Exception:
        return False


def nvda_stop() -> None:
    """Stop NVDA speaking what this app asked it to say."""
    client = _load_client()
    if client is None:
        return
    kind, handle = client
    try:
        if kind == "dll":
            handle.nvdaController_cancelSpeech()
    except Exception:
        pass


def nvda_client_available() -> bool:
    """True when this machine has an NVDA client library at all.

    False means no reader can be reached this way, so the app's own voice is
    the only way a message will be heard.
    """
    return _load_client() is not None


def describe_channels() -> str:
    """Where the words would go right now, for a bug report or the self test."""
    if nvda_running():
        return "NVDA"
    client = _load_client()
    return "the app's own voice" if client is not None else "nowhere (no reader, no client)"
