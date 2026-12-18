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
    ("Escape", "Close the menu, and go back to the home page. In a job's own window it closes that window, and asks first when there is something to throw away."),
    ("Tab and Shift+Tab", "Move forward and back through the controls on a page."),
    ("Enter or Space", "Press the button or open the setting that has focus."),
    ("Alt+1", "Open the Convert PDF window."),
    ("Alt+2", "Open the Text to voice window."),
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


def plain_label(label: str) -> str:
    """The words of a label, with wx's mnemonic marker taken out.

    A screen reader reads a control's own text, ampersand and all, so a label
    that carries a marker is read out as "and": "&Convert PDF" is heard as
    "and Convert PDF".  Nothing the app shows may carry one.  A doubled "&&"
    is a literal ampersand and stays; a single "&" is a marker and goes.
    """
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


def button_caption(label: str) -> str:
    """What a button shows: its words, then its shortcut beside them.

    The shortcut is written out, not bound to a mnemonic: a mnemonic in a
    button's label is read aloud as "and", and it is the one thing a screen
    reader user cannot see past.
    """
    title, sep, shortcut = label.partition("\t")
    words = plain_label(title)
    return f"{words}  ({shortcut})" if sep and shortcut else words


def button_name(label: str) -> str:
    """What a button is called: its words alone, never the shortcut."""
    return plain_label(label)
