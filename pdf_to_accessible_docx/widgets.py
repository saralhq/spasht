"""Small pieces every page is built from.

The rule behind all of them: a screen reader can only read what the operating
system can see, so every control is a standard wx control, every control has a
name, and anything that can be reached is reachable with Tab alone.
"""

from __future__ import annotations

import wx

from .shortcuts import button_caption, button_name


def escape_label(text) -> str:
    """An ampersand in a wx label marks a mnemonic; a sentence must not have one."""
    return str(text).replace("&", "&&")


class FocusableLabel(wx.StaticText):
    """A plain label that takes focus, so it is a real tab stop.

    Read-only headings and status lines are Tab stops on purpose: a user who
    missed what was said can go back to it and hear it again, without the app
    repeating itself over the top of everything else.
    """

    def AcceptsFocusFromKeyboard(self):
        return True


class StatusControl(wx.TextCtrl):
    """The last control on every page: the current line, readable again.

    Read-only, in the tab order, never speaking on its own.  When something
    changes the app writes the line here and the screen reader reads it; when
    the user comes back to it, they can read it once more.
    """

    def __init__(self, parent, name="Status"):
        super().__init__(parent, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_NO_VSCROLL
                         | wx.BORDER_SIMPLE, size=(-1, 60))
        self.SetName(name)

    def set_text(self, text: str) -> None:
        if self.GetValue() != text:
            self.SetValue(text)


def big(control, points=12, height=44):
    font = control.GetFont()
    font.SetPointSize(points)
    control.SetFont(font)
    control.SetMinSize((-1, height))
    return control


def heading(parent, text: str) -> FocusableLabel:
    """A page's first control: what this page is, and how to get around."""
    label = FocusableLabel(parent, label=escape_label(text))
    label.SetName(text)
    font = label.GetFont()
    font.SetPointSize(13)
    font.SetWeight(wx.FONTWEIGHT_BOLD)
    label.SetFont(font)
    label.Wrap(max(600, parent.GetClientSize().width - 60))
    return label


def labelled_button(parent, label: str, name: str = None):
    """A button whose shortcut is part of its own name, as the app's style has it."""
    button = big(wx.Button(parent, label=button_caption(label)))
    button.SetName(name or button_name(label))
    return button


def show_menu(window, items) -> None:
    """Show a context menu built from (label, handler[, enabled]) entries.

    A context menu sends the same command as the button and the menu bar, so
    there is nothing it can do that the keyboard already cannot; it is another
    way to reach the same work, never a different set of rules.
    """
    menu = wx.Menu()
    try:
        for entry in items:
            if entry is None or entry[0] is None:
                menu.AppendSeparator()
                continue
            label, handler = entry[0], entry[1]
            enabled = entry[2] if len(entry) > 2 else True
            item = menu.Append(wx.NewIdRef(), escape_label(label))
            item.Enable(bool(enabled))
            window.Bind(wx.EVT_MENU, lambda _event, run=handler: run(), item)
        window.PopupMenu(menu)
    finally:
        menu.Destroy()
