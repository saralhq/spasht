"""Every shortcut the app has, in one list.

The Keyboard shortcuts page is built from this list and the window's key table
is built to match it, so a shortcut cannot exist in one place and not the
other.  When a key changes, it changes here.
"""

from __future__ import annotations

# (keys, what it does)
SHORTCUTS = (
    ("Alt", "Open the menu bar. It opens on this page's own menu."),
    ("Left and Right", "Move between the three menus."),
    ("Down or Enter", "Open a menu."),
    ("Escape", "Close the menu, and go back one page."),
    ("Tab and Shift+Tab", "Move forward and back through the controls on a page."),
    ("Enter or Space", "Press the button or open the setting that has focus."),
    ("Alt+1", "Open the Convert PDF page."),
    ("Alt+2", "Open the Text to voice page."),
    ("Alt+3", "Open the Download Models page."),
    ("Ctrl+O", "Choose a PDF to convert."),
    ("Ctrl+Shift+O", "Choose several PDFs at once."),
    ("Delete", "Remove the chosen PDF, or clear the text and its audio."),
    ("Ctrl+Enter", "Convert the chosen PDFs, or generate the audio."),
    ("Ctrl+L", "Listen to the document that was just converted."),
    ("Ctrl+P", "Play or pause the generated audio."),
    ("Ctrl+S", "Save the generated audio as an MP3."),
    ("Ctrl+,", "Open Settings."),
    ("Ctrl+M", "Open the Download Models page."),
    ("Ctrl+Q", "Close the app."),
    ("F1", "This list."),
    ("Apps key or Shift+F10", "The menu for whatever has focus."),
)


def as_text() -> str:
    """The list as one line per shortcut, for a read-only page."""
    return "\n".join("%s  %s" % (keys, what) for keys, what in SHORTCUTS)


def button_caption(label: str) -> str:
    """Keep wx mnemonic markers, but separate a button shortcut visibly."""
    title, sep, shortcut = label.partition("\t")
    return f"{title}  ({shortcut})" if sep and shortcut else title


def button_name(label: str) -> str:
    """Read the label without wx's mnemonic markup or the shortcut suffix."""
    title = label.partition("\t")[0]
    result = []
    i = 0
    while i < len(title):
        char = title[i]
        if char == "&":
            if i + 1 < len(title) and title[i + 1] == "&":
                result.append("&")
                i += 2
                continue
        else:
            result.append(char)
        i += 1
    return "".join(result)
