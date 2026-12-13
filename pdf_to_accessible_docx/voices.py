"""The ten voice names, and the one place their presets are written down.

A voice name is a label.  It is never a language: one model speaks every
language it lists, and it takes whatever language the user chose.  Kabeer in
French is still Kabeer; only the language changes.

The name and the preset it points at are written once, here, and the rest of
the app reads this list.  That is why two screens cannot show two orders or two
spellings.

The preset ids are internal.  Nothing a user sees or hears ever contains one:
no menu, no status line, no message, no About.  There is a test for that.
"""

from __future__ import annotations

# The order is the order everywhere: Settings, the TTS page, any list.
# The first five point at the model's female presets, the next five at its male
# presets.  Which preset goes with which name is settled by listening; until
# then this pairing is the one the app ships.
VOICE_PRESETS = (
    ("Meera", "F1"),
    ("Aarti", "F2"),
    ("Nisha", "F3"),
    ("Kavya", "F4"),
    ("Zoya", "F5"),
    ("Kabeer", "M1"),
    ("Rohan", "M2"),
    ("Arjun", "M3"),
    ("Dev", "M4"),
    ("Ishaan", "M5"),
)

DEFAULT_VOICE = VOICE_PRESETS[0][0]


def voice_names() -> list[str]:
    """Every name, in the order the app shows them."""
    return [name for name, _preset in VOICE_PRESETS]


def choices() -> list[tuple[str, str]]:
    """(value, what the user hears) pairs for a list control."""
    return [(name, name) for name, _preset in VOICE_PRESETS]


def preset_for(name: str) -> str:
    """The internal preset id for a name, or the default name's preset.

    A name that is not in the list cannot reach the model: falling back to the
    default is better than handing the model an id it has never heard of.
    """
    for candidate, preset in VOICE_PRESETS:
        if candidate == name:
            return preset
    return VOICE_PRESETS[0][1]


def name_for(preset: str) -> str:
    """The name a preset is shown as."""
    for candidate, candidate_preset in VOICE_PRESETS:
        if candidate_preset == preset:
            return candidate
    return VOICE_PRESETS[0][0]


def is_known(name) -> bool:
    return any(candidate == name for candidate, _preset in VOICE_PRESETS)


def clean(value) -> str:
    """A saved voice name, or the default when the saved one is not ours.

    A settings file can be edited by hand, and the README invites that, so a
    wrong name must not stop the page from opening.
    """
    return value if is_known(value) else DEFAULT_VOICE
