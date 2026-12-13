"""The Settings window: NVDA's own Settings, in this app's clothes.

How it behaves, and why:

* It is a modal dialog over the page that opened it.  The page behind it waits
  until the dialog closes, so there is no way to change something mid-job by
  accident.
* Focus lands on the Categories list.  Up and Down change the category at once,
  with focus staying on the list and the panel underneath following, because a
  settings window that needs Enter to show the next page is a settings window
  nobody can find their way around.
* Tab goes from the list through that category's settings, then Reset to
  defaults, then OK, Cancel, Apply and Status.  Only the chosen category's
  settings are in the tab order: OCR settings never offer a speech control.
* Every setting is one button whose whole name is one sentence: what it is,
  what it is set to now, and what changing it does.  One focus stop, one
  utterance, no tooltip and no separate label to go hunting for.
* The edits are made on a copy.  Nothing is written until OK or Apply, and
  Cancel or Escape throws the copy away.
"""

from __future__ import annotations

import wx

from . import settings as settings_module
from .widgets import describe_controls, escape_label


class SettingButton(wx.Button):
    """One setting, spoken as one sentence, edited with Enter or Space."""

    def __init__(self, parent, setting, value):
        self.setting = setting
        self.value = value
        super().__init__(parent, label=escape_label(setting.sentence(value)))
        self.SetName(setting.sentence(value))

    def set_value(self, value) -> None:
        self.value = value
        sentence = self.setting.sentence(value)
        self.SetLabel(escape_label(sentence))
        self.SetName(sentence)


class ChoiceEditor(wx.Dialog):
    """Pick one value from a short list.  Enter picks, Escape cancels."""

    def __init__(self, parent, title, choices, current):
        super().__init__(parent, title=title, size=(560, 420),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.choices = list(choices)
        self.value = current
        sizer = wx.BoxSizer(wx.VERTICAL)
        heading = wx.StaticText(self, label=escape_label(title))
        heading.SetName(title)
        sizer.Add(heading, 0, wx.ALL | wx.EXPAND, 10)
        self.list = wx.ListBox(self, choices=[spoken for _value, spoken in self.choices],
                               style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
        self.list.SetName(title)
        for index, (value, _spoken) in enumerate(self.choices):
            if value == current:
                self.list.SetSelection(index)
                break
        if self.list.GetSelection() == wx.NOT_FOUND and self.choices:
            self.list.SetSelection(0)
        sizer.Add(self.list, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        self.ok = wx.Button(self, id=wx.ID_OK, label="OK")
        self.cancel = wx.Button(self, id=wx.ID_CANCEL, label="Cancel")
        row.Add(self.ok, 0, wx.RIGHT, 8)
        row.Add(self.cancel, 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(sizer)
        self.Bind(wx.EVT_LISTBOX_DCLICK, self._pick)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.list.SetFocus()

    def _on_key(self, event):
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._pick(None)
        elif event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
        else:
            event.Skip()

    def _pick(self, _event):
        index = self.list.GetSelection()
        if index == wx.NOT_FOUND:
            return
        self.value = self.choices[index][0]
        self.EndModal(wx.ID_OK)


class NumberEditor(wx.Dialog):
    """A number, with the limits the engine really takes."""

    def __init__(self, parent, setting, current):
        super().__init__(parent, title=setting.label, size=(420, 220),
                         style=wx.DEFAULT_DIALOG_STYLE)
        sizer = wx.BoxSizer(wx.VERTICAL)
        heading = wx.StaticText(self, label=escape_label(setting.label))
        heading.SetName(setting.label)
        sizer.Add(heading, 0, wx.ALL | wx.EXPAND, 10)
        self._setting = setting
        if setting.decimals:
            self.spin = wx.SpinCtrlDouble(self, min=setting.low, max=setting.high,
                                          initial=float(current or setting.default),
                                          inc=setting.step)
            self.spin.SetDigits(setting.decimals)
        else:
            self.spin = wx.SpinCtrl(self, min=int(setting.low), max=int(setting.high),
                                    initial=int(current or setting.default))
        self.spin.SetName(setting.label)
        sizer.Add(self.spin, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        row.Add(wx.Button(self, id=wx.ID_OK, label="OK"), 0, wx.RIGHT, 8)
        row.Add(wx.Button(self, id=wx.ID_CANCEL, label="Cancel"), 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(sizer)
        self.spin.SetFocus()

    def value(self):
        return self.spin.GetValue()


class SettingsDialog(wx.Dialog):
    """The whole Settings window."""

    def __init__(self, parent, current, languages=(), on_commit=None):
        super().__init__(parent, title="Spasht \u2014 Settings", size=(860, 660),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.draft = dict(current)
        self.languages = list(languages or ())
        self._on_commit = on_commit
        self._buttons: list[SettingButton] = []
        self._panel_controls: list = []
        self._closed_with = "cancel"

        root = wx.BoxSizer(wx.VERTICAL)

        self.heading = wx.StaticText(
            self, label="Settings. Choose a category, then Tab to its settings.")
        self.heading.SetName("Settings. Choose a category, then Tab to its settings.")
        root.Add(self.heading, 0, wx.ALL | wx.EXPAND, 10)

        root.Add(wx.StaticText(self, label=escape_label("Categories")), 0,
                 wx.LEFT | wx.RIGHT, 10)
        self.categories = wx.ListBox(self, choices=list(settings_module.CATEGORIES),
                                     style=wx.LB_SINGLE | wx.LB_NEEDED_SB,
                                     size=(-1, 110))
        self.categories.SetName("Categories")
        self.categories.SetSelection(0)
        root.Add(self.categories, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        self.panel = wx.Panel(self)
        self.panel_sizer = wx.BoxSizer(wx.VERTICAL)
        self.panel.SetSizer(self.panel_sizer)
        root.Add(self.panel, 1, wx.ALL | wx.EXPAND, 10)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.reset_button = wx.Button(self, label="Reset to defaults")
        self.reset_button.SetName("Reset to defaults")
        self.reset_button.SetHelpText("Put every setting in this category back to "
                                      "its default.")
        self.ok_button = wx.Button(self, id=wx.ID_OK, label="OK")
        self.ok_button.SetName("OK")
        self.ok_button.SetHelpText("Keep these settings and close.")
        self.cancel_button = wx.Button(self, id=wx.ID_CANCEL, label="Cancel")
        self.cancel_button.SetName("Cancel")
        self.cancel_button.SetHelpText("Close without keeping the changes. Escape.")
        self.apply_button = wx.Button(self, id=wx.ID_APPLY, label="Apply")
        self.apply_button.SetName("Apply")
        self.apply_button.SetHelpText("Keep these settings and leave the window open.")
        for button in (self.reset_button, self.ok_button, self.cancel_button,
                       self.apply_button):
            buttons.Add(button, 0, wx.RIGHT, 8)
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)

        self.status = wx.StaticText(self, label="")
        self.status.SetName("Status")
        root.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(root)

        self.categories.Bind(wx.EVT_LISTBOX, self._on_category)
        self.reset_button.Bind(wx.EVT_BUTTON, self._on_reset)
        self.apply_button.Bind(wx.EVT_BUTTON, self._on_apply)
        self.ok_button.Bind(wx.EVT_BUTTON, self._on_ok)
        self.cancel_button.Bind(wx.EVT_BUTTON, self._on_cancel)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.Bind(wx.EVT_CLOSE, lambda _event: self._on_cancel(None))

        self._build_category(settings_module.CATEGORIES[0])
        describe_controls(self)
        self.categories.SetFocus()

    # ------------------------------------------------------------------ words
    def say(self, message: str) -> None:
        self.status.SetLabel(message)
        self.status.Wrap(max(400, self.GetClientSize().width - 40))
        self.Layout()

    # ------------------------------------------------------------- categories
    def category(self) -> str:
        index = self.categories.GetSelection()
        if index == wx.NOT_FOUND:
            return settings_module.CATEGORIES[0]
        return settings_module.CATEGORIES[index]

    def _on_category(self, _event=None):
        self._build_category(self.category())

    def _build_category(self, category):
        """Show this category's settings, and only this category's settings."""
        self.panel.Freeze()
        try:
            for control in self._panel_controls:
                control.Destroy()
            self._panel_controls = []
            self._buttons = []
            self.panel_sizer.Clear(True)

            for setting in settings_module.for_category(category):
                if setting.key == "language":
                    setting = settings_module.with_choices(
                        setting, settings_module.language_choices(self.languages))
                    if not setting.choices:
                        # The list comes from the model.  With no model there is
                        # no list, and a made-up one would be a lie.
                        button = wx.Button(self.panel, label=escape_label(
                            "Language. Not listed until the voice model is installed."))
                        button.SetName("Language. Not listed until the voice model "
                                       "is installed.")
                        button.Enable(False)
                        self.panel_sizer.Add(button, 0, wx.BOTTOM | wx.EXPAND, 8)
                        self._panel_controls.append(button)
                        continue
                button = SettingButton(self.panel, setting, self.draft.get(
                    setting.key, setting.default))
                button.Bind(wx.EVT_BUTTON, self._on_edit)
                self.panel_sizer.Add(button, 0, wx.BOTTOM | wx.EXPAND, 8)
                self._panel_controls.append(button)
                self._buttons.append(button)
        finally:
            self.panel.Layout()
            self.panel.Thaw()
        self._order_tab_stops()

    def _order_tab_stops(self):
        """The new settings go between the category list and Reset to defaults.

        Controls created later would otherwise land after Apply in the tab
        order, which reads as a window that jumps about.
        """
        previous = self.categories
        for button in self._buttons:
            try:
                button.MoveAfterInTabOrder(previous)
            except Exception:
                pass
            previous = button
        try:
            self.reset_button.MoveAfterInTabOrder(previous)
            self.ok_button.MoveAfterInTabOrder(self.reset_button)
            self.cancel_button.MoveAfterInTabOrder(self.ok_button)
            self.apply_button.MoveAfterInTabOrder(self.cancel_button)
            self.status.MoveAfterInTabOrder(self.apply_button)
        except Exception:
            pass

    # ---------------------------------------------------------------- editing
    def _on_edit(self, event):
        button = event.GetEventObject()
        if not isinstance(button, SettingButton):
            return
        setting = button.setting
        value = button.value
        if setting.kind == "flag":
            # Two states: one press is the edit, and the new value is read back
            # as part of the button's own name.  A dialog for On and Off would
            # be a second window to close for no information gained.
            button.set_value(not value)
            self.draft[setting.key] = button.value
            self.say(button.setting.sentence(button.value))
            button.SetFocus()
            return
        if setting.kind == "folder":
            with wx.DirDialog(self, setting.label,
                              defaultPath=str(value or setting.default),
                              style=wx.DD_DEFAULT_STYLE) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    button.SetFocus()
                    return
                chosen = dialog.GetPath()
            button.set_value(chosen)
            self.draft[setting.key] = chosen
            self.say(setting.sentence(chosen))
            button.SetFocus()
            return
        if setting.kind == "number":
            editor = NumberEditor(self, setting, value)
            answer = editor.ShowModal()
            new_value = editor.value()
            editor.Destroy()
            if answer == wx.ID_OK:
                new_value = setting.valid(new_value)
                button.set_value(new_value)
                self.draft[setting.key] = new_value
                self.say(setting.sentence(new_value))
            button.SetFocus()
            return
        # A choice
        editor = ChoiceEditor(self, setting.label, setting.choices, value)
        answer = editor.ShowModal()
        chosen = editor.value
        editor.Destroy()
        if answer == wx.ID_OK:
            button.set_value(chosen)
            self.draft[setting.key] = chosen
            self.say(setting.sentence(chosen))
        button.SetFocus()

    def _on_reset(self, _event=None):
        """Only this category goes back to its defaults."""
        category = self.category()
        for setting in settings_module.for_category(category):
            default = setting.default
            if setting.key == "output_dir":
                default = str(settings_module.default_output_dir())
            self.draft[setting.key] = default
        self._build_category(category)
        self.say("%s reset to defaults." % category)
        self.reset_button.SetFocus()

    # ----------------------------------------------------------------- saving
    def _commit(self) -> bool:
        if self._on_commit is None:
            return True
        try:
            self._on_commit(dict(self.draft))
        except Exception as exc:  # noqa: BLE001
            # Stay open and say what could not be written: half a save that
            # closes quietly is how a user loses a setting they just chose.
            self.say("The settings could not be saved: %s" % exc)
            return False
        return True

    def _on_apply(self, _event=None):
        if self._commit():
            self.say("Settings saved.")
            self.apply_button.SetFocus()

    def _on_ok(self, _event=None):
        if self._commit():
            self._closed_with = "ok"
            self.EndModal(wx.ID_OK)

    def _on_cancel(self, _event=None):
        self._closed_with = "cancel"
        self.EndModal(wx.ID_CANCEL)

    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self._on_cancel()
        else:
            event.Skip()

    # ------------------------------------------------------------------ result
    def outcome(self) -> str:
        return self._closed_with
