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


class StatusControl(wx.StaticText):
    """The line that says what just happened: text, and never a focus stop.

    A read-only edit box announced itself as "edit, read only, multi line,
    blank", took a Tab stop on every page, and put two stops between a dialog
    and the list the user wanted next.  A status line is text: the screen
    reader reads it as text, the user can reach it with the reading keys, and
    Tab never lands in it.
    """

    def __init__(self, parent, name="Status"):
        super().__init__(parent, label="", style=wx.ST_NO_AUTORESIZE | wx.BORDER_NONE)
        self.SetName(name)
        self.SetMinSize((-1, 34))

    def set_text(self, text: str) -> None:
        text = text or ""
        if self.GetLabel() != text:
            self.SetLabel(escape_label(text))
            self.Wrap(max(400, self.GetParent().GetClientSize().width - 40))
            self.GetParent().Layout()

    def AcceptsFocus(self):
        return False

    def AcceptsFocusFromKeyboard(self):
        return False


def big(control, points=12, height=44):
    font = control.GetFont()
    font.SetPointSize(points)
    control.SetFont(font)
    control.SetMinSize((-1, height))
    return control


def heading(parent, text: str) -> wx.StaticText:
    """What this page is, as text: never a Tab stop.

    A heading that takes focus has its description read every time the user
    tabs back up to the top, which is the whole page description again.  So the
    heading is plain text, out of the tab order; the description is spoken once
    when the page opens (MainFrame.show_page does that) and is still on the
    heading for anyone who reads the window with the reading keys.
    """
    label = wx.StaticText(parent, label=escape_label(text))
    label.SetName(short_name(text))
    label.SetHelpText(text)
    # Kept as data too: wxGTK has no help text, so the page reads it from here
    # to say what it is when it opens.
    label.description = text
    font = label.GetFont()
    font.SetPointSize(13)
    font.SetWeight(wx.FONTWEIGHT_BOLD)
    label.SetFont(font)
    label.Wrap(max(600, parent.GetClientSize().width - 60))
    return label


def labelled_button(parent, label: str, name: str = None, description: str = None):
    """A button whose shortcut is part of its own name, as the app's style has it."""
    button = big(wx.Button(parent, label=button_caption(label)))
    button.SetName(name or button_name(label))
    tell(button, description or button.GetName())
    return button


def tell(control, description: str) -> None:
    """Write a control's description where a screen reader will find it.

    SetHelpText is the Windows description and is what NVDA reads after the
    name; wxGTK has no help text at all, so the same words go in the tooltip,
    which every platform keeps and which a sighted user can also hover over.
    """
    if not description:
        return
    try:
        control.SetHelpText(description)
    except Exception:
        pass
    try:
        control.SetToolTip(description)
    except Exception:
        pass


def short_name(text: str) -> str:
    """The page's name: its first sentence, which is what the page is."""
    name = str(text).split(". ")[0].strip()
    return name[:-1] if name.endswith(".") else name


def caption(parent, text: str) -> wx.StaticText:
    """A visible label for the control under it, and never a Tab stop.

    The label is the control's name, read with the control; a label that takes
    focus says itself twice, once as the control and once on its own.
    """
    label = wx.StaticText(parent, label=escape_label(text))
    label.SetName(text)
    return label


def describe(control, description: str = None):
    """Give one control the description a screen reader reads after its name.

    The name says what the control is; the description says what to do with
    it.  A name alone leaves the user guessing at the one thing they cannot
    see.
    """
    tell(control, description or control.GetName())
    return control


def describe_controls(root) -> list:
    """Give every control in a window a description to read, and report the rest.

    Anything that still has no name comes back in the list, so a test can
    prove there are none rather than a person having to tab through the app.
    """
    missing = []
    for control in _children(root):
        if not isinstance(control, (wx.Control, wx.TextCtrl, wx.ListBox, wx.Gauge)):
            continue
        name = (control.GetName() or "").strip()
        if not name:
            missing.append(control)
            continue
        if not (control.GetHelpText() or "").strip():
            tell(control, name)
    return missing


def _children(window):
    for child in window.GetChildren():
        yield child
        for grandchild in _children(child):
            yield grandchild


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
            item = menu.Append(wx.NewIdRef(), button_caption(label))
            item.Enable(bool(enabled))
            window.Bind(wx.EVT_MENU, lambda _event, run=handler: run(), item)
        window.PopupMenu(menu)
    finally:
        menu.Destroy()
