"""Settings: what they are, where they live, and how they are written.

One list of settings lives here, with the exact words each one says, because
three places read it: the Settings window, the text to voice page and the
conversion.  A name written twice is a name that ends up different in two
places.

Only settings the engine really honours are listed.  A control that does
nothing is worse than a missing one: it breaks trust in every other control on
the page.  That is why there is no HTML output, no "headings off" and no fixed
base file name here yet.

Separate from the window so it can be tested without a display, and so the
write is atomic: a crash in the middle of saving must not cost the user their
chosen output folder.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from . import languages as languages_module
from . import paths, voices

# The four categories, in the order they are always shown.
CATEGORIES = ("OCR settings", "TTS", "UI-related", "Output")


@dataclass(frozen=True)
class Setting:
    """One setting: its words, its value, and how it is edited."""

    key: str
    category: str
    label: str
    description: str
    kind: str                  # "choice" | "flag" | "number" | "folder"
    default: object
    choices: tuple = ()        # ((value, what is heard), ...)
    low: float = 0
    high: float = 0
    step: float = 1
    decimals: int = 0

    def value_text(self, value) -> str:
        """The value as it is spoken: a full path, On or Off, a number, a name."""
        if self.kind == "flag":
            return "On" if value else "Off"
        if self.kind == "folder":
            return str(value or "")
        if self.kind == "number":
            if self.decimals:
                return ("%." + str(self.decimals) + "f") % float(value)
            return str(int(value))
        for candidate, spoken in self.choices:
            if candidate == value:
                return spoken
        return str(value)

    def sentence(self, value) -> str:
        """Name, then the value, then what changing it does.  One utterance."""
        return "%s. %s. %s" % (self.label, self.value_text(value), self.description)

    def valid(self, value):
        """The value, or the default when a hand-edited file got it wrong."""
        try:
            if self.kind == "flag":
                return bool(value)
            if self.kind == "folder":
                return str(value) if value else self.default
            if self.kind == "number":
                number = float(value)
                if self.decimals:
                    return round(min(self.high, max(self.low, number)), 2)
                return int(min(self.high, max(self.low, number)))
            if self.choices and not any(candidate == value for candidate, _spoken in self.choices):
                return self.default
            return value
        except (TypeError, ValueError):
            return self.default


def _voice_choices():
    return tuple(voices.choices())


SETTINGS = (
    # -- OCR ---------------------------------------------------------------
    Setting(
        key="ocr_model", category="OCR settings", label="OCR model",
        description="The model that reads scanned pages.",
        kind="choice", default="indra-ocr", choices=(("indra-ocr", "Indra"),)),
    Setting(
        key="dpi", category="OCR settings", label="Render DPI",
        description="How finely a scanned page is drawn before it is read. "
                    "Higher is slower and sharper.",
        kind="number", default=200, low=72, high=600, step=50),
    Setting(
        key="mode", category="OCR settings", label="Reading mode",
        description="Whether the text layer is trusted or the page is read by OCR. "
                    "Auto decides page by page.",
        kind="choice", default="auto",
        choices=(("auto", "Auto"),
                 ("text", "Use the text layer when there is one"),
                 ("ocr", "Read every page with OCR"))),
    Setting(
        key="threads", category="OCR settings", label="CPU threads",
        description="How many processor threads a conversion may use. More is "
                    "faster on a strong machine, slower on a weak one.",
        kind="number", default=1, low=1, high=16, step=1),

    # -- TTS ---------------------------------------------------------------
    Setting(
        key="speed", category="TTS", label="Speech speed",
        description="How fast the voice reads. 1.0 is the model's normal speed.",
        kind="number", default=1.0, low=0.7, high=2.0, step=0.05, decimals=2),
    Setting(
        key="steps", category="TTS", label="Generation steps",
        description="How much work the model does per second of audio. More is "
                    "slower and slightly better.",
        kind="number", default=8, low=5, high=12, step=1),
    Setting(
        key="language", category="TTS", label="Language",
        description="The language the voice speaks. The list comes from the voice model.",
        kind="choice", default="", choices=()),
    Setting(
        key="voice", category="TTS", label="Default voice",
        description="The voice the text to voice page starts with.",
        kind="choice", default=voices.DEFAULT_VOICE, choices=_voice_choices()),

    # -- UI ----------------------------------------------------------------
    Setting(
        key="check_updates", category="UI-related", label="Check for updates at startup",
        description="Whether the app looks for a new version when it opens.",
        kind="flag", default=True),
    Setting(
        key="speak_status", category="UI-related",
        label="Speak status without a screen reader",
        description="Whether the app speaks short status messages itself. It never "
                    "speaks when a screen reader is running.",
        kind="flag", default=True),

    # -- Output ------------------------------------------------------------
    Setting(
        key="output_dir", category="Output", label="Output folder",
        description="Choose where converted documents are saved.",
        kind="folder", default=""),
    Setting(
        key="keep_furniture", category="Output", label="Keep page headers and footers",
        description="Whether running headers and footers are kept in the document.",
        kind="flag", default=False),
)


def definitions() -> tuple:
    return SETTINGS


def get(key) -> Setting | None:
    for setting in SETTINGS:
        if setting.key == key:
            return setting
    return None


def for_category(category) -> list[Setting]:
    """This category's settings, in the order they are tabbed through."""
    return [setting for setting in SETTINGS if setting.category == category]


def with_choices(setting: Setting, choices) -> Setting:
    """The same setting with a list that only exists at run time.

    The language list comes from the model, so it cannot be written down here;
    the window builds the real control from this copy.
    """
    if not choices:
        return setting
    return Setting(**{**setting.__dict__, "choices": tuple(choices)})


def defaults() -> dict:
    out = {setting.key: setting.default for setting in SETTINGS}
    out["output_dir"] = str(default_output_dir())
    out["language"] = ""
    return out


def downloads_dir() -> Path:
    """The user's Downloads folder, which is where the app saves by default."""
    downloads = Path.home() / "Downloads"
    if downloads.exists():
        return downloads
    return Path.home()


def default_output_dir() -> Path:
    """Downloads\\Spasht, made when the first file is written, not before."""
    return downloads_dir() / "Spasht"


def load_settings() -> dict:
    """Settings from %APPDATA% (or ./data in a portable copy), plus defaults.

    1.0.0 kept a single file in the home folder; that file is still read when
    there is no newer one, so an upgrade does not lose the chosen output folder.
    Every value is checked against its definition, so a hand-made mistake in
    the file cannot stop the app before it draws.
    """
    data = {}
    for path in (paths.settings_path(), paths.legacy_settings_path()):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(raw, dict):
            data = raw
            break
    return normalise(data)


def normalise(data: dict) -> dict:
    """Every setting present and valid, whatever the file said."""
    result = defaults()
    if not isinstance(data, dict):
        return result
    # Keys the app writes for itself, such as the version whose notes have been
    # shown, are kept as they are: they are not settings, and a load must not
    # throw them away.
    for key, value in data.items():
        if key not in result and isinstance(value, (str, int, float, bool)):
            result[key] = value
    for setting in SETTINGS:
        if setting.key in data:
            result[setting.key] = setting.valid(data[setting.key])
    # 1.0.0 called the voice and speed nothing at all; a stored output folder is
    # the one thing that must survive an upgrade, and it does.
    return result


def save_settings(data) -> None:
    """Write the settings atomically: a crash mid-write must not lose them."""
    try:
        target = paths.settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(str(temporary), str(target))
    except Exception:
        pass


def save_or_raise(data) -> None:
    """Write the settings, and let the window say what went wrong if it cannot."""
    target = paths.settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(str(temporary), str(target))


def language_choices(languages):
    """The language list as a setting's choices, straight from the model."""
    return languages_module.choices(languages)
