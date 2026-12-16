"""Where a language's name comes from: the model, never this file.

The rule the whole app is built on: a language name is never written by hand.
Not in a status line, not in a progress step, not in a list, not in a message,
not in What's New.  A name is read from the metadata the model ships, in the
script and the language the model gives it, and it is passed through unchanged.
The app never translates those names and never keeps a list of its own.

What this module does keep is the *code* (hi-IN, fr-FR) and where to look for
the metadata.  Comparing languages is done by code, never by name.

When the metadata cannot be read, the code itself is shown.  That is data the
model gave us, not a name we made up, so it does not break the rule; writing
a name from a table in this file would.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

# Files a model folder may carry its language list in.  The first one that has
# a language list wins.
METADATA_FILES = ("languages.json", "config.json", "model.json", "meta.json")

# The model's own language codes, copied from its configuration and shipped with
# the app.  Codes only: it exists so the language list is usable before the model
# is downloaded, and so the control is never an empty box.  A name still comes
# from the model's metadata or from the operating system, never from here.
BUNDLED_CODES = Path(__file__).resolve().parent / "data" / "languages.json"

# Keys the list may sit under, in the order we look.
LIST_KEYS = ("languages", "langs", "language", "supported_languages", "locales")

# Keys inside one entry.
CODE_KEYS = ("code", "iso", "locale", "id", "tag", "bcp47")
NAME_KEYS = ("name", "label", "native_name", "native", "display_name", "title")


@dataclass(frozen=True)
class Language:
    """One language the model offers: its code, and the name it gave itself."""

    code: str
    name: str

    @property
    def label(self) -> str:
        """What is shown and spoken: the model's name, else the code."""
        return self.name or self.code


def _entries(raw):
    """Pull (code, name) pairs out of whatever shape the metadata uses."""
    pairs = []
    if isinstance(raw, dict):
        for code, value in raw.items():
            if isinstance(value, str):
                pairs.append((str(code), value))
            elif isinstance(value, dict):
                name = next((value[k] for k in NAME_KEYS if isinstance(value.get(k), str)), "")
                pairs.append((str(code), name))
            else:
                pairs.append((str(code), ""))
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                pairs.append((item, ""))
            elif isinstance(item, dict):
                code = next((item[k] for k in CODE_KEYS if isinstance(item.get(k), str)), "")
                name = next((item[k] for k in NAME_KEYS if isinstance(item.get(k), str)), "")
                if code:
                    pairs.append((code, name))
    return pairs


def languages_from_file(path) -> list[Language]:
    """The languages one metadata file lists, in the model's own order."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, list):
        raw = data
    elif isinstance(data, dict):
        raw = None
        for key in LIST_KEYS:
            if key in data:
                raw = data[key]
                break
        if raw is None:
            # Some models keep the list one level down, under "model" or "tts".
            for value in data.values():
                if isinstance(value, dict):
                    for key in LIST_KEYS:
                        if key in value:
                            raw = value[key]
                            break
                if raw is not None:
                    break
    else:
        return []
    if raw is None:
        return []
    found, seen = [], set()
    for code, name in _entries(raw):
        code = code.strip()
        if not code or code.lower() in seen:
            continue
        seen.add(code.lower())
        found.append(Language(code=code, name=(name or "").strip()))
    return found


def languages_from_dirs(dirs) -> list[Language]:
    """The first folder that lists languages wins; its order is kept."""
    for folder in dirs:
        if not folder:
            continue
        folder = Path(folder)
        for name in METADATA_FILES:
            found = languages_from_file(folder / name)
            if found:
                return found
    return []


def bundled_languages() -> list[Language]:
    """The codes the model declares, shipped with the app, with no names."""
    return languages_from_file(BUNDLED_CODES)


def merge(base, extra) -> list[Language]:
    """The base list in its own order, with any names the other list supplies.

    A model that names a language wins over the bare code; a language the other
    list has and the base does not is added at the end rather than dropped.
    """
    named = {item.code.strip().lower(): item.name for item in extra or ()}
    result = [Language(code=item.code,
                       name=(item.name or named.get(item.code.strip().lower(), "")))
              for item in base or ()]
    known = {item.code.strip().lower() for item in result}
    for item in extra or ():
        if item.code.strip().lower() not in known:
            result.append(item)
            known.add(item.code.strip().lower())
    return result


def _matches(code: str, candidate: str) -> bool:
    """Compare by code: hi matches hi and hi-IN, never by a written name."""
    left, right = code.strip().lower().replace("_", "-"), candidate.strip().lower().replace("_", "-")
    if not left or not right:
        return False
    if left == right:
        return True
    return left.split("-")[0] == right.split("-")[0]


def name_for(code, languages) -> str:
    """The model's name for a language code, or "" when it does not list it."""
    if not code:
        return ""
    for language in languages or ():
        if _matches(code, language.code):
            return language.name
    return ""


def label_for(code, languages) -> str:
    """What to say for a language code: its model name, else the code itself."""
    if not code:
        return ""
    return name_for(code, languages) or code


def choices(languages) -> list[tuple[str, str]]:
    """(value, what the user hears) pairs for a language list control."""
    return [(language.code, language.label) for language in languages or ()]


def clean(code, languages) -> str:
    """A saved language code, kept only when the model still lists it."""
    for language in languages or ():
        if _matches(code or "", language.code):
            return language.code
    return ""


def system_name(code: str) -> str:
    """The operating system's own name for a language code, if it has one.

    The model ships language codes and no names, so a name has to come from
    somewhere that is not this file.  Windows already keeps a name for every
    language it knows, in the language the user runs Windows in, which is
    usually the one they want to read.  Nothing is translated here and nothing
    is written down: the name is asked for by code and passed through.

    An empty string means the system did not know the code, and the caller
    shows the code itself rather than inventing a name.
    """
    if not code or os.name != "nt":
        return ""
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        lcid = kernel32.LocaleNameToLCID(str(code).replace("-", "_"), 0)
        if not lcid:
            return ""
        buffer = ctypes.create_unicode_buffer(256)
        # LOCALE_SLOCALIZEDLANGUAGENAME: the name of the language, in the
        # language the system is running in.
        got = kernel32.GetLocaleInfoW(lcid, 0x00000002, buffer, 256)
        return buffer.value if got else ""
    except Exception:
        return ""
