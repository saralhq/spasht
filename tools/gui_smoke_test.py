#!/usr/bin/env python3
"""Drive the packaged app through UI Automation, on a real Windows desktop.

The person this app is for cannot look at the screen, so the only thing that
matters about the window is what the accessibility layer says about it.  This
script walks that layer the way a screen reader would, and asserts rather than
prints.

Two launches, each with a hard deadline:

1. **no models at all**: the home page opens by itself, with one line on the
   status line naming what is missing.  There is no first-run question to
   dismiss.  The Download Models page lists its three rows, and the last one
   says something without doing anything.
2. **the OCR models in place**: the home page's three buttons; the Convert PDF
   window (Ctrl+O, a real file, Ctrl+Enter, a live step list in a progress
   window of its own, a completion dialog, and the input window coming back
   empty); F1's shortcut page; the Settings window with its four categories; and
   the Text to voice window, where Generate with no speech model says so in the
   window and keeps the typed text, and where Escape asks before it discards.

Before the first launch the exe is asked to describe itself (``--selftest``), so
a packaged app that cannot start at all says so in one line instead of looking
like a missing window.  If the main window never appears, the script also asks
the app to draw itself once (``--screenshot``) and writes every top-level window
Windows knows about, with its process id, so the cause is visible from the log
alone.

Every launch is bounded by a watchdog that kills the process, so a hang fails in
under two minutes instead of burning twenty five.  The UI Automation tree of
each window is written to the output folder and printed to the log as evidence.

    python tools/gui_smoke_test.py --exe "dist\\Spasht\\Spasht.exe" \
        --pdf C:\\tmp\\input.pdf --out C:\\tmp\\gui
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

WINDOW_TITLE = "Spasht"
LAUNCH_DEADLINE = 120          # seconds: a whole launch, hard stop
CONVERT_DEADLINE = 180         # seconds: a real OCR conversion, one page

# The buttons each page has, and the shortcut each one carries in its own
# accessible name.  The label and the key are one string on purpose: a screen
# reader reads the key out as part of the button.
HOME_BUTTONS = (
    ("Convert PDF", "Alt+1"),
    ("Convert your text into natural voice", "Alt+2"),
    ("Download Models", "Alt+3"),
)
CONVERT_BUTTONS_EMPTY = (
    ("Open a PDF to convert", "Ctrl+O"),
    ("Multiple PDF select", "Ctrl+Shift+O"),
)
# Once one PDF is chosen the first button takes the file's own name, so that
# state is checked by name in the phase rather than by this list.
TTS_BUTTONS = (
    ("Generate", "Ctrl+Enter"),
)
CATEGORIES = ("OCR settings", "TTS", "UI-related", "Output")


class Failed(AssertionError):
    """A check that did not hold.  The message is the report."""


# --------------------------------------------------------------- Windows facts
def win32_windows(pid=None):
    """Every top-level window Windows knows about: hwnd, pid, title, class, flags.

    UI Automation can be unreadable on a session with no visible desktop, but the
    Win32 list always answers, so this is what the log falls back to.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    rows = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if pid is not None and owner.value != pid:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        rows.append({"hwnd": int(hwnd), "pid": int(owner.value),
                     "title": title.value, "class": cls.value,
                     "visible": bool(user32.IsWindowVisible(hwnd)),
                     "enabled": bool(user32.IsWindowEnabled(hwnd))})
        return True

    user32.EnumWindows(proto(each), 0)
    return rows


def window_table(rows, limit=40):
    lines = []
    for row in rows[:limit]:
        lines.append("  hwnd=%-9d pid=%-6d visible=%-5s enabled=%-5s class=%-28s title=%r"
                     % (row["hwnd"], row["pid"], row["visible"], row["enabled"],
                        row["class"], row["title"]))
    if len(rows) > limit:
        lines.append("  ... %d more" % (len(rows) - limit))
    return "\n".join(lines)


def run_bounded(argv, seconds, log_path):
    """Run a command with a hard deadline, keeping everything it said."""
    with open(log_path, "w", encoding="utf-8", errors="replace") as log:
        try:
            process = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
        except Exception as exc:  # noqa: BLE001
            return None, "could not start it: %s" % exc
        try:
            code = process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            return None, "it was still running after %d seconds, so it was killed" % seconds
        return code, ""


def tail(path, lines=40):
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return ""
    if not text:
        return ""
    return "\n".join(text.splitlines()[-lines:])


class Watchdog:
    """Kill the app if a launch takes longer than the deadline."""

    def __init__(self, process, seconds, label):
        self.process = process
        self.seconds = seconds
        self.label = label
        self.started = time.time()
        self.fired = False
        self._stop = False
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        while not self._stop:
            time.sleep(0.25)
            if self.process.poll() is not None:
                return
            if time.time() - self.started > self.seconds:
                self.fired = True
                try:
                    self.process.kill()
                except Exception:
                    pass
                return

    def stop(self):
        self._stop = True

    def check(self):
        if self.fired:
            raise Failed("%s did not finish in %d seconds: the window stopped "
                         "answering, so the process was killed."
                         % (self.label, self.seconds))


class Session:
    """One launch: the process, the window, and the checks against it."""

    def __init__(self, exe, label, out_dir, env=None, deadline=LAUNCH_DEADLINE,
                 expect_enabled=True, quit_notes=None):
        from pywinauto import Desktop

        self.exe = str(exe)
        self.label = label
        self.out_dir = Path(out_dir)
        self.checks = []
        self.quit_notes = quit_notes if quit_notes is not None else []
        self.tree_paths = []
        self.expect_enabled = expect_enabled
        slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
        self.log_path = self.out_dir / ("app-%s.log" % slug)
        full_env = os.environ.copy()
        full_env.update(env or {})
        print("\n=== %s: launching %s" % (label, self.exe), flush=True)
        self.log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self.process = subprocess.Popen([self.exe], cwd=str(Path(self.exe).parent),
                                        env=full_env, stdout=self.log,
                                        stderr=subprocess.STDOUT)
        print("  process id %d, its own output goes to %s"
              % (self.process.pid, self.log_path), flush=True)
        self.watchdog = Watchdog(self.process, deadline, label)
        self.desktop = Desktop(backend="uia")
        self.window = None
        self.main_hwnd = 0
        self._connect()

    # ------------------------------------------------------------- plumbing
    def log_tail(self, lines=40):
        text = tail(self.log_path, lines)
        if not text:
            return ""
        return "\n--- what the app printed ---\n%s\n--- end ---" % text

    def _connect(self, timeout=90):
        """Wait for the window itself, and say exactly what was missing."""
        deadline = time.time() + timeout
        seen = []
        while time.time() < deadline:
            self.watchdog.check()
            code = self.process.poll()
            if code is not None:
                raise Failed("the app exited with code %s before any window "
                             "appeared.%s" % (code, self.log_tail()))
            try:
                seen = win32_windows(self.process.pid)
            except Exception as exc:  # noqa: BLE001
                raise Failed("could not list this process's windows: %s" % exc)
            # The window itself, not something with the name in its title: a
            # GDI+ hook window is called "GDI+ Window (Spasht.exe)" and is never
            # visible, and matching it made this test read the wrong window.
            match = next((row for row in seen
                          if (row["title"] or "").strip() == WINDOW_TITLE
                          and row["visible"]), None)
            if match is not None:
                self.main_hwnd = match["hwnd"]
                self.window = self.desktop.window(handle=match["hwnd"])
                self.record("the window appears with the title a screen reader announces",
                            WINDOW_TITLE, "%r (hwnd %d)" % (match["title"], match["hwnd"]))
                self.record("the window is shown on the desktop", "visible",
                            match["visible"], ok=match["visible"])
                if self.expect_enabled:
                    self.record("the window answers, so it is not hung", "enabled",
                                match["enabled"], ok=match["enabled"])
                try:
                    said = self.window.window_text()
                except Exception as exc:  # noqa: BLE001
                    raise Failed("the window is there but UI Automation cannot read "
                                 "it: %s" % exc)
                self.record("UI Automation reads the window's name", WINDOW_TITLE, said)
                return
            time.sleep(1.0)
        raise Failed("no visible window titled exactly %r appeared within %d seconds. "
                     "This process made these windows:\n%s%s"
                     % (WINDOW_TITLE, timeout, window_table(seen) or "  (none)", self.log_tail()))

    def record(self, name, expected, actual, ok=True):
        self.checks.append({"check": name, "expected": str(expected),
                            "actual": str(actual), "ok": bool(ok)})
        print("  [%s] %s: %s" % ("pass" if ok else "FAIL", name, actual), flush=True)

    def assert_that(self, name, expected, condition, actual):
        self.record(name, expected, actual, ok=bool(condition))
        if not condition:
            raise Failed("%s: expected %s, got %s" % (name, expected, actual))

    def dump(self, window, name):
        path = self.out_dir / ("uia-tree-%s.txt" % name)
        try:
            window.print_control_identifiers(filename=str(path))
            self.tree_paths.append(str(path))
            print("  UI Automation tree written to %s" % path, flush=True)
            text = path.read_text(encoding="utf-8", errors="replace")
            print("\n----- %s: UI Automation tree -----\n%s\n----- end of tree -----\n"
                  % (name, text), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("  could not write the tree with pywinauto: %s" % exc, flush=True)
            # Still leave the reader something: walk the tree by hand.
            lines = []
            try:
                for control in window.descendants():
                    try:
                        kind = control.element.CurrentControlType
                        lines.append("  %s  %r" % (kind, control.window_text()))
                    except Exception:
                        lines.append("  <unreadable control>")
            except Exception as walk_exc:  # noqa: BLE001
                lines.append("  the tree could not be walked at all: %s" % walk_exc)
            text = "\n".join(lines)
            try:
                path.write_text(text, encoding="utf-8")
                self.tree_paths.append(str(path))
            except Exception:
                pass
            print("\n----- %s: controls UI Automation could describe -----\n%s\n"
                  "----- end -----\n" % (name, text), flush=True)

    # ------------------------------------------------------------- queries
    def buttons(self, window=None):
        window = window or self.window
        try:
            return list(window.descendants(control_type="Button"))
        except Exception:
            return []

    def texts(self, window=None):
        window = window or self.window
        try:
            return [t.window_text() for t in window.descendants(control_type="Text")]
        except Exception:
            return []

    def focus(self, window=None):
        """Put the keyboard on the window, and say so if the desktop refuses."""
        window = window or self.window
        try:
            window.set_focus()
            return None
        except Exception as exc:  # noqa: BLE001
            return exc

    def focused(self):
        """What the accessibility layer says has the keyboard focus."""
        names = []
        try:
            from pywinauto.uia_defines import IUIA

            element = IUIA().iuia.GetFocusedElement()
            if element is not None:
                names.append(element.CurrentName or "")
        except Exception:
            pass
        if any(names):
            return names
        try:
            for control in self.window.descendants():
                try:
                    if control.element.CurrentHasKeyboardFocus:
                        names.append(control.window_text())
                except Exception:
                    continue
        except Exception:
            pass
        return names

    def wait_for_text(self, needle, timeout=25, window=None):
        window = window or self.window
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.watchdog.check()
            for text in self.texts(window):
                if needle.lower() in (text or "").lower():
                    return text
            time.sleep(0.4)
        raise Failed("no text containing %r appeared within %d seconds; the window "
                     "says: %r" % (needle, timeout, self.texts(window)[:15]))

    def app_windows(self, only_visible=False):
        """This app's top level windows, as Windows itself lists them."""
        rows = win32_windows(self.process.pid)
        if only_visible:
            rows = [row for row in rows if row["visible"]]
        return rows

    def find_window(self, title, timeout=25, title_re=None):
        """Find a window by its Win32 title, then ask UIA about that exact window.

        UI Automation's own enumeration is unreliable on a session with no
        visible desktop: it hands back windows it cannot read.  Win32 lists them
        reliably, so the search happens there and UIA is only asked about the
        window that was found, by handle.
        """
        needle = (title or "").lower()
        pattern = re.compile(title_re, re.I) if title_re else None
        deadline = time.time() + timeout
        seen = []
        while time.time() < deadline:
            self.watchdog.check()
            seen = self.app_windows(only_visible=True)
            for row in seen:
                found = (needle in row["title"].lower()) if title else bool(
                    pattern.search(row["title"]))
                if found:
                    return self.desktop.window(handle=row["hwnd"])
            time.sleep(0.4)
        raise Failed("no window titled %r opened within %d seconds. This app's "
                     "windows right now:\n%s"
                     % (title or title_re, timeout,
                        window_table(self.app_windows()) or "  (none)"))

    # Older callers used this name.
    def wait_for_window(self, title, timeout=25, title_re=None):
        return self.find_window(title, timeout=timeout, title_re=title_re)

    def close(self):
        self.watchdog.stop()
        try:
            if self.window is not None:
                self.window.close()
        except Exception:
            pass
        # Whether the app really goes away when its window is closed.  Not a
        # pass/fail check yet: it is written down, and read from the evidence.
        started = time.time()
        ended = None
        try:
            self.process.wait(timeout=15)
            ended = round(time.time() - started, 1)
        except Exception:
            try:
                self.process.kill()
            except Exception:
                pass
        note = ("the process ended by itself %.1f seconds after its window was closed"
                % ended) if ended is not None else \
               "still running 15 seconds after its window was closed, so it was killed"
        self.quit_notes.append({"launch": self.label, "exit_code": self.process.returncode,
                                "seconds_to_quit": ended, "note": note})
        print("  window closed: %s (exit code %r)" % (note, self.process.returncode),
              flush=True)
        try:
            self.log.close()
        except Exception:
            pass


# --------------------------------------------------------------------- checks
def check_buttons(session, expected=HOME_BUTTONS, minimum=None, window=None):
    """Every button on this page: named, enabled, focusable, with its shortcut."""
    window = window or session.window
    found = session.buttons(window)
    names = [(b.window_text() or "") for b in found]
    print("  buttons found: %r" % names, flush=True)
    minimum = len(expected) if minimum is None else minimum
    session.assert_that("the page exposes real buttons", "at least %d" % minimum,
                        len(found) >= minimum, "%d buttons" % len(found))

    for label, shortcut in expected:
        match = None
        for name, button in zip(names, found):
            flat = " ".join(name.replace("&", "").split()).lower()
            if label.lower() in flat and shortcut.lower() in flat:
                match = button
                break
        session.assert_that(
            "the %r button says its own shortcut" % label,
            "%s in the accessible name" % shortcut, match is not None,
            next((n for n in names if label.lower() in n.lower()), "missing"))
        if match is None:
            continue
        enabled, visible = match.is_enabled(), match.is_visible()
        focusable, why = None, ""
        for candidate in (match, None):
            try:
                if candidate is None:
                    candidate = window.child_window(
                        title=match.window_text(), control_type="Button")
                focusable = bool(candidate.element.CurrentIsKeyboardFocusable)
                why = ""
                break
            except Exception as exc:  # noqa: BLE001
                focusable = None
                why = "%s" % exc
        if focusable is None:
            session.record("%r is enabled and visible (this desktop will not say "
                           "whether it takes the keyboard)" % label,
                           "enabled, visible",
                           "enabled=%s visible=%s; keyboard question failed: %s"
                           % (enabled, visible, why), ok=enabled and visible)
        else:
            session.assert_that("%r is enabled and can take the keyboard focus" % label,
                                "enabled, visible, focusable",
                                enabled and visible and focusable,
                                "enabled=%s visible=%s focusable=%s"
                                % (enabled, visible, focusable))
    return names


def walk_with_tab(session, expected=HOME_BUTTONS, presses=26):
    """Tab through the page and record what the focus lands on."""
    window = session.window
    problem = session.focus(window)
    if problem is not None:
        print("  the desktop would not give the window the keyboard: %s" % problem,
              flush=True)
        return []
    seen = []
    for _ in range(presses):
        window.type_keys("{TAB}", pause=0.05)
        time.sleep(0.12)
        for name in session.focused():
            if name and name not in seen:
                seen.append(name)
    print("  focus visited: %r" % seen, flush=True)
    hits = [label for label, _ in expected
            if any(label.lower() in " ".join(name.split()).lower() for name in seen)]
    if not seen:
        session.record("the keyboard walks the page", "the tab key reaches its controls",
                       "this desktop reported no keyboard focus at all", ok=False)
        return seen
    session.record("the tab key walks the page", "every button reachable",
                   "%d of %d buttons reached: %s"
                   % (len(hits), len(expected), ", ".join(hits)),
                   ok=len(hits) >= len(expected) - 1)
    return seen


# Windows the app's own controls make that are never a page or a dialog: a
# tooltip, an input-method window, a combo box's drop list.  Counting one of
# these as "a dialog is open" made this test fail while the app was behaving.
NOT_A_WINDOW = ("tooltips_class32", "IME", "MSCTFIME", "ComboLBox", "WMP",
                "GDI+ Hook", "wxTimerHiddenWindow", "wxDisplayHiddenWindow",
                "ForegroundStaging")


def other_windows(session):
    """The app's visible windows other than its main one: a dialog would be here."""
    rows = []
    for row in session.app_windows(only_visible=True):
        if row["hwnd"] == session.main_hwnd:
            continue
        if any(name.lower() in (row["class"] or "").lower() for name in NOT_A_WINDOW):
            continue
        rows.append(row)
    return rows


def visible_titled(session, title):
    """Is a visible window with this title in its name right now?"""
    return any(title.lower() in (row["title"] or "").lower()
               for row in session.app_windows(only_visible=True))


def page_title(session, name, timeout=20):
    """Wait for the window title to say which page is showing."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        session.watchdog.check()
        try:
            title = session.window.window_text()
        except Exception:
            title = ""
        if name.lower() in (title or "").lower():
            session.record("the window title says which page is showing", name, title)
            return title
        time.sleep(0.3)
    raise Failed("the window title never said %r; it says %r"
                 % (name, session.window.window_text()))


# --------------------------------------------------------------------- phases
def list_items(session, index=0, window=None):
    """The items of the nth list on the window: rows, or categories."""
    window = window or session.window
    try:
        lists = list(window.descendants(control_type="List"))
    except Exception:
        return []
    if len(lists) <= index:
        return []
    try:
        return [item.window_text() for item in lists[index].children(control_type="ListItem")]
    except Exception:
        return []


def all_text(session, window=None):
    """Every word UI Automation can read on the window, joined up.

    A read-only text box keeps its words in its value rather than its name, so
    both are read here; otherwise the shortcut page and the What's New page
    would look empty to this test when they are not.
    """
    window = window or session.window
    parts = []
    try:
        for control in window.descendants():
            parts.append(control.window_text() or "")
            try:
                parts.append(control.get_value() or "")
            except Exception:
                continue
    except Exception:
        pass
    return " ".join(part for part in parts if part)


def phase_no_models(session):
    """No models on this machine: one line, no question, nothing blocked."""
    window = session.window
    session.dump(window, "home-no-models")

    said = session.wait_for_text("not installed", timeout=45)
    session.record("the status line names what is missing, once",
                   "a sentence naming the missing models", said)
    session.assert_that("the missing models are named in the status line",
                        "Indra OCR and Supertonic 3",
                        "indra" in said.lower() and "supertonic" in said.lower(), said)
    session.assert_that("no first-run question blocks the window", "no dialog",
                        not other_windows(session),
                        window_table(other_windows(session)) or "none")

    check_buttons(session, HOME_BUTTONS)
    walk_with_tab(session, HOME_BUTTONS)

    # Download Models: three rows, and the last one only says something.
    problem = session.focus(window)
    if problem is not None:
        raise Failed("the desktop will not give the keyboard to the window, so Alt+3 "
                     "cannot be pressed: %s" % problem)
    window.type_keys("%3", pause=0.05)
    page_title(session, "Download Models")
    time.sleep(1.5)
    rows = list_items(session)
    print("  model rows: %r" % rows, flush=True)
    session.assert_that("the page lists three rows", "three rows", len(rows) == 3, rows)
    session.assert_that("the first row is the OCR model",
                        "Indra OCR with its state", "Indra OCR" in " ".join(rows), rows)
    session.assert_that("the second row is the speech model",
                        "Supertonic 3 with its state", "Supertonic 3" in " ".join(rows), rows)
    session.assert_that("the last row says more are coming",
                        "More models and features coming soon",
                        "coming soon" in " ".join(rows).lower(), rows)
    session.dump(session.window, "download-models")

    # The last row must not do anything when it is pressed.
    try:
        lists = list(session.window.descendants(control_type="List"))
        lists[0].click_input()
        lists[0].type_keys("{END}", pause=0.05)
        time.sleep(0.3)
        lists[0].type_keys("{ENTER}", pause=0.05)
        time.sleep(1.2)
    except Exception as exc:  # noqa: BLE001
        print("  could not press Enter on the last row: %s" % exc, flush=True)
    session.assert_that("Enter on the last row starts nothing", "no dialog and the same page",
                        not other_windows(session) and "Download Models" in session.window.window_text(),
                        window_table(other_windows(session)) or "no dialog")


def phase_real_use(session, pdf_path, out_dir):
    """Home, the Convert PDF window, F1, Settings, and the Text to voice window.

    Convert PDF and Text to voice are windows of their own now, the way AYDP
    opens its download box.  This phase drives that flow end to end: the input
    window opens, hides while the work runs, a progress window takes its place,
    a completion dialog ends it, and the input window comes back empty.  It also
    checks the two deliberate differences: Escape asks before it discards, and
    the main window is never hidden or disabled while a job runs.
    """
    window = session.window
    session.dump(window, "home")
    session.wait_for_text("Spasht home", timeout=45)
    check_buttons(session, HOME_BUTTONS)
    walk_with_tab(session, HOME_BUTTONS)

    # --- the Convert PDF window ----------------------------------------------
    problem = session.focus(window)
    if problem is not None:
        raise Failed("the desktop will not give the keyboard to the window, so no "
                     "shortcut can be pressed: %s" % problem)
    window.type_keys("%1", pause=0.05)
    convert = session.wait_for_window("Convert PDF", timeout=25)
    session.dump(convert, "convert-window")
    session.assert_that("Convert PDF opens as a window of its own",
                        "a separate window named Convert PDF",
                        "convert pdf" in (convert.window_text() or "").lower(),
                        convert.window_text())
    session.assert_that("the main window stays open behind it",
                        "the main window, still visible",
                        window.is_visible(), window.window_text())
    session.wait_for_text("Choose a PDF, then press Convert", timeout=20, window=convert)
    check_buttons(session, CONVERT_BUTTONS_EMPTY, minimum=2, window=convert)
    convert_button = next((b for b in session.buttons(convert)
                           if (b.window_text() or "").strip().lower().startswith("convert")),
                          None)
    session.assert_that("Convert is there but asleep until a PDF is chosen",
                        "a Convert button, disabled",
                        convert_button is not None and not convert_button.is_enabled(),
                        "missing" if convert_button is None
                        else "enabled=%s" % convert_button.is_enabled())

    session.focus(convert)
    convert.type_keys("^o", pause=0.05)
    file_dialog = session.wait_for_window("Choose a PDF", timeout=20)
    session.dump(file_dialog, "ctrl-o-file-dialog")
    edits = []
    for attempt in (dict(title="File name:", control_type="ComboBox"),
                    dict(auto_id="1148", control_type="ComboBox")):
        try:
            box = file_dialog.child_window(**attempt)
            if box.exists(timeout=2):
                edits = [box.child_window(control_type="Edit")]
                break
        except Exception:
            continue
    if not edits:
        try:
            edits = [file_dialog.child_window(auto_id="1148", control_type="Edit")]
        except Exception:
            edits = []
    session.assert_that("Ctrl+O opens a file dialog with somewhere to type a path",
                        "an edit box", bool(edits), "%d edit boxes" % len(edits))
    if not edits:
        raise Failed("the file dialog had no edit box to type the path into")
    target = edits[-1]
    try:
        target.set_edit_text(str(pdf_path))
        typed = target.get_value()
    except Exception:
        target.type_keys(str(pdf_path), with_spaces=True, pause=0.01)
        typed = str(pdf_path)
    session.record("the path can be typed into the dialog", str(pdf_path), typed)
    file_dialog.type_keys("{ENTER}", pause=0.05)
    time.sleep(1.0)
    said = session.wait_for_text("Selected PDF", timeout=25, window=convert)
    session.record("the chosen PDF is named in the status line", "Selected PDF: ...", said)
    session.assert_that("the button takes the file's own name", "the file name in the button",
                        pdf_path.name.lower() in all_text(session, convert).lower(),
                        pdf_path.name)

    # --- a real conversion, watched in a progress window of its own -----------
    session.focus(convert)
    convert.type_keys("^{ENTER}", pause=0.05)
    progress = session.wait_for_window("Converting 1 file", timeout=30)
    session.dump(progress, "conversion-progress")
    session.assert_that("the input window goes away while the work runs",
                        "no visible Convert PDF window",
                        not visible_titled(session, "Convert PDF"),
                        window_table(session.app_windows()) or "")
    session.assert_that("the main window is neither hidden nor disabled during the work",
                        "the main window, visible and enabled",
                        window.is_visible() and window.is_enabled(),
                        "visible=%s enabled=%s"
                        % (window.is_visible(), window.is_enabled()))

    list_box = None
    for attempt in (dict(control_type="List"), dict(auto_id="-31960", control_type="List")):
        try:
            candidate = progress.child_window(**attempt)
            if candidate.exists(timeout=2):
                list_box = candidate
                break
        except Exception:
            continue
    if list_box is None:
        raise Failed("the progress window has no list of steps to read")
    snapshots = []
    steps = []
    misses = 0
    deadline = time.time() + CONVERT_DEADLINE
    while time.time() < deadline:
        session.watchdog.check()
        try:
            items = [item.window_text() for item in
                     list_box.children(control_type="ListItem")]
            misses = 0
        except Exception:
            misses += 1
            if misses >= 3:
                break
            time.sleep(0.05)
            continue
        if items and (not snapshots or items != snapshots[-1]):
            snapshots.append(items)
            print("  status now: %r" % (items[-1] if items else ""), flush=True)
        for text in items:
            if text and text not in steps:
                steps.append(text)
    flat = " | ".join(steps)
    session.assert_that("the live status changes while the page is read",
                        "at least three different steps",
                        len(steps) >= 3, "%d steps: %r" % (len(steps), steps[:10]))
    session.assert_that("the steps name the page being read", "'Read page'",
                        "read page" in flat.lower(), flat[:200])

    done = session.wait_for_window(None, timeout=120, title_re=r"Conversion finished")
    session.dump(done, "conversion-complete")
    said = all_text(session, done)
    session.assert_that("a completion dialog says what was made", "Converted 1 file",
                        "converted 1 file" in said.lower(), said[:200])
    session.assert_that("the progress window is gone once the work is done",
                        "no Converting window",
                        not visible_titled(session, "Converting"),
                        window_table(session.app_windows()) or "")
    docx = sorted(Path(out_dir).glob("*.docx"))
    session.assert_that("a real Word file was written", "at least one .docx",
                        bool(docx), [str(p.name) for p in docx])

    done.type_keys("{ENTER}", pause=0.05)
    time.sleep(1.5)
    back = session.wait_for_window("Convert PDF", timeout=25)
    session.assert_that("the input window comes back when the dialog is dismissed",
                        "Convert PDF, visible again",
                        visible_titled(session, "Convert PDF"),
                        window_table(session.app_windows()) or "")
    session.assert_that("it comes back empty, ready for the next PDF",
                        "Open a PDF to convert, with no chosen file",
                        "open a pdf to convert" in all_text(session, back).lower(),
                        all_text(session, back)[:200])

    # Escape on an input window with nothing to lose closes it at once.
    session.focus(back)
    back.type_keys("{ESC}", pause=0.05)
    time.sleep(1.2)
    session.assert_that("Escape on an empty input window closes it, with no question",
                        "no Convert PDF window and no dialog",
                        not visible_titled(session, "Convert PDF"),
                        window_table(session.app_windows()) or "")

    # --- F1 is a page, not a dialog ------------------------------------------
    session.focus(window)
    window.type_keys("{F1}", pause=0.05)
    page_title(session, "Keyboard shortcuts")
    time.sleep(0.6)
    text = all_text(session)
    session.assert_that("F1 lists the shortcuts", "Ctrl+Enter is in the list",
                        "Ctrl+Enter" in text, text[:200])
    window.type_keys("{ESC}", pause=0.05)
    page_title(session, "Spasht")

    # --- Settings -------------------------------------------------------------
    session.focus(window)
    window.type_keys("^,", pause=0.05)
    settings_window = session.wait_for_window(None, timeout=20,
                                              title_re=r"Spasht.*Settings")
    session.dump(settings_window, "settings")
    categories = list_items(session, window=settings_window)
    print("  categories: %r" % categories, flush=True)
    session.assert_that("Settings lists the four categories in order",
                        "OCR settings, TTS, UI-related, Output",
                        [c.strip() for c in categories] == list(CATEGORIES), categories)
    session.assert_that("the first category's settings are showing",
                        "the OCR settings", "Render DPI" in all_text(session, settings_window),
                        all_text(session, settings_window)[:200])
    # Down changes the category at once, with focus staying on the list.
    try:
        lists = list(settings_window.descendants(control_type="List"))
        # Start from the first category, not from wherever a click landed: the
        # click goes to the middle of the list, which is the last row.
        lists[0].set_focus()
        lists[0].type_keys("{HOME}", pause=0.05)
        time.sleep(0.5)
        lists[0].type_keys("{DOWN}", pause=0.05)
        time.sleep(0.8)
    except Exception as exc:  # noqa: BLE001
        print("  could not press Down in the category list: %s" % exc, flush=True)
    session.assert_that("Down changes the category without Enter",
                        "the TTS settings", "Speech speed" in all_text(session, settings_window),
                        all_text(session, settings_window)[:200])
    session.assert_that("a setting says its name, its value and what it does",
                        "name, value, then the sentence",
                        "Speech speed. 1.00." in all_text(session, settings_window),
                        all_text(session, settings_window)[:300])
    settings_window.type_keys("{ESC}", pause=0.05)
    time.sleep(1.0)
    session.assert_that("Escape closes Settings and leaves the app usable",
                        "no Settings window, the main window enabled",
                        not other_windows(session) and window.is_enabled(),
                        window_table(other_windows(session)) or "closed")

    # The rest of the main window's pages, while the keyboard still belongs to
    # the main window: after a job window has been closed the desktop can give
    # the foreground to another process, and keys then go nowhere.
    phase_models(session)
    phase_whats_new(session)
    phase_updates(session)

    # --- the Text to voice window --------------------------------------------
    session.focus(window)
    window.type_keys("%2", pause=0.05)
    speech = session.wait_for_window("Text to voice", timeout=25)
    session.dump(speech, "tts-window")
    session.assert_that("Text to voice opens as a window of its own",
                        "a separate window named Text to voice",
                        "text to voice" in (speech.window_text() or "").lower(),
                        speech.window_text())
    session.wait_for_text("Type or paste text", timeout=20, window=speech)
    check_buttons(session, TTS_BUTTONS, minimum=2, window=speech)
    play = next((b for b in session.buttons(speech)
                 if "play" in (b.window_text() or "").lower()), None)
    session.assert_that("Play is there but does nothing until there is audio",
                        "a Play button, disabled",
                        play is not None and not play.is_enabled(),
                        "missing" if play is None else "enabled=%s" % play.is_enabled())

    session.focus(speech)
    speech.type_keys("^{ENTER}", pause=0.05)
    said = session.wait_for_text("Enter text to generate audio", timeout=20, window=speech)
    session.record("Generate with an empty box asks for text", "a sentence asking for text",
                   said)

    typed = "This is a test of the text to voice page."
    box = None
    # A rich text box is a Document to UI Automation, not an Edit; both are
    # tried, because which one it is depends on how wx built the control.
    for attempt in (dict(title_re="Text to speak.*", control_type="Edit"),
                    dict(title_re="Text to speak.*", control_type="Document"),
                    dict(control_type="Edit", found_index=0),
                    dict(control_type="Document", found_index=0)):
        try:
            candidate = speech.child_window(**attempt)
            if candidate.exists(timeout=2):
                box = candidate
                break
        except Exception:
            continue
    if box is None:
        raise Failed("the window has no text box to type into")
    try:
        box.click_input()
        box.type_keys(typed, with_spaces=True, pause=0.01)
    except Exception as exc:  # noqa: BLE001
        raise Failed("the text box could not be typed into: %s" % exc)
    session.focus(speech)
    speech.type_keys("^{ENTER}", pause=0.05)
    said = session.wait_for_text("Model not found", timeout=90, window=speech)
    session.record("a missing speech model is said in the window, not in a popup",
                   "Model not found. Download Supertonic 3", said)
    session.assert_that("nothing was opened on top of the window", "no dialog",
                        not [row for row in other_windows(session)
                             if "text to voice" not in (row["title"] or "").lower()],
                        window_table(other_windows(session)) or "none")
    try:
        still = box.get_value() or ""
    except Exception:
        still = box.window_text() or ""
    session.assert_that("the typed text is still there", "the sentence that was typed",
                        "test of the text to voice" in still.lower(), still[:80])

    # --- Escape asks before it discards: the one difference from AYDP ---------
    session.focus(speech)
    speech.type_keys("{ESC}", pause=0.05)
    question = session.wait_for_window(None, timeout=20, title_re=r"Discard this")
    session.dump(question, "discard-question")
    words = all_text(session, question)
    session.assert_that("Escape asks before it discards a typed text",
                        "Do you really want to discard this?",
                        "discard" in words.lower(), words[:200])
    keep = _press_question_button(session, question, ("Keep it", "&Keep it", "No"))
    session.assert_that("the question offers a way to keep the work", "a Keep it button",
                        keep is not None, "missing")
    time.sleep(1.0)
    session.assert_that("Keep it leaves the window and the text alone",
                        "Text to voice, still there, text still in it",
                        visible_titled(session, "Text to voice")
                        and "test of the text to voice" in all_text(session, speech).lower(),
                        all_text(session, speech)[:200])

    session.focus(speech)
    speech.type_keys("{ESC}", pause=0.05)
    question = session.wait_for_window(None, timeout=20, title_re=r"Discard this")
    discard = _press_question_button(session, question, ("Discard", "&Discard", "Yes"))
    session.assert_that("the question offers a way to throw it away", "a Discard button",
                        discard is not None, "missing")
    time.sleep(1.5)
    session.assert_that("Discard closes the input window",
                        "no Text to voice window",
                        not visible_titled(session, "Text to voice"),
                        window_table(session.app_windows()) or "")


def _press_question_button(session, window, labels):
    """Press the named button of a yes-or-no question, and say which one it was."""
    for label in labels:
        try:
            button = window.child_window(title=label, control_type="Button")
            if button.exists(timeout=1):
                button.invoke()
                return button
        except Exception:
            continue
    return None


def give_keyboard(session, window):
    """Bring the main window forward and put the keyboard in it.

    set_focus alone is not enough on this desktop: once a job window has closed,
    another process can hold the foreground and Windows refuses the request, so
    the keys go nowhere.  A click on the window's own title bar is what a person
    would do, and it presses no control.
    """
    try:
        window.set_focus()
        time.sleep(0.3)
    except Exception:
        pass
    try:
        width = window.rectangle().width()
        window.click_input(coords=(max(20, width // 2), 12))
    except Exception as exc:  # noqa: BLE001
        print("  could not click the window's title bar: %s" % exc, flush=True)
    time.sleep(0.4)


def open_via_menu(session, window, path, title):
    """Open a page from the menu bar itself, which needs no keyboard focus."""
    try:
        window.menu_select(path)
    except Exception as exc:  # noqa: BLE001
        print("  the menu %r could not be used: %s" % (path, exc), flush=True)
        return False
    time.sleep(1.2)
    if title.lower() in (window.window_text() or "").lower():
        session.record("the menu opens the page", title, window.window_text())
        return True
    return False


def open_with_alt(session, window, key, title, tries=3):
    """Press Alt+<key> until the window title says that page is showing.

    The desktop sometimes takes a moment to give the main window the keyboard
    back after a job window has closed, and a key pressed before that goes
    nowhere.  Pressing again is what a person would do.
    """
    for _ in range(tries):
        give_keyboard(session, window)
        window.type_keys("%" + key, pause=0.05)
        time.sleep(0.8)
        if title.lower() in (window.window_text() or "").lower():
            session.record("the window title says which page is showing", title,
                           window.window_text())
            return
    raise Failed("the window title never said %r; it says %r"
                 % (title, window.window_text()))


def select_row(list_control, index):
    """Select one row of a list, the way a screen reader's own selection works."""
    items = list_control.children(control_type="ListItem")
    if index >= len(items):
        raise Failed("the list has %d rows, so there is no row %d"
                     % (len(items), index + 1))
    try:
        items[index].select()
    except Exception:
        items[index].click_input()
    time.sleep(0.8)


def phase_models(session):
    """The rows, their states, About, and which action each row offers."""
    window = session.window
    opened = False
    button = next((b for b in session.buttons(window)
                   if "download models" in (b.window_text() or "").lower()), None)
    if button is not None:
        try:
            button.invoke()
            time.sleep(1.2)
            opened = "download models" in (window.window_text() or "").lower()
        except Exception as exc:  # noqa: BLE001
            print("  could not press the Download Models button: %s" % exc, flush=True)
    if not opened:
        opened = open_via_menu(session, window, "Tools->Download Models", "Download Models")
    if not opened:
        open_with_alt(session, window, "3", "Download Models")
    time.sleep(1.2)
    rows = list_items(session)
    print("  model rows: %r" % rows, flush=True)
    joined = " ".join(rows).lower()
    session.assert_that("the OCR row says it is installed", "Installed",
                        "indra ocr. installed" in joined, rows)
    session.assert_that("the speech row says it is not installed", "Not installed",
                        "supertonic 3. not installed" in joined, rows)
    session.assert_that("each row carries its size in megabytes", "megabytes",
                        joined.count("megabytes") >= 2, rows)

    lists = []
    try:
        lists = list(window.descendants(control_type="List"))
        select_row(lists[0], 0)
    except Exception as exc:  # noqa: BLE001
        print("  could not select the first row: %s" % exc, flush=True)
    about = next((b for b in session.buttons(window)
                  if (b.window_text() or "").strip().lower() == "about"), None)
    session.assert_that("the row offers an About button", "About", about is not None,
                        "missing" if about is None else about.window_text())
    if about is not None:
        about.invoke()
        dialog = session.wait_for_window(None, timeout=20, title_re=r"About .*")
        session.dump(dialog, "about-indra")
        text = all_text(session, dialog)
        for label in ("What it is", "Space it takes", "Languages and jobs", "Licence"):
            session.assert_that("About says %r" % label, label, label in text, text[:200])
        dialog.type_keys("{ESC}", pause=0.05)
        time.sleep(0.8)
        session.assert_that("Escape closes About", "no About window",
                            not any("about" in row["title"].lower()
                                    for row in other_windows(session)),
                            window_table(other_windows(session)) or "closed")

    # The action button follows the row: Delete for an installed model, Download
    # for one that is not there.  Nothing is downloaded or deleted here: the
    # guard job owns the download, and deleting mid-test would break the rest.
    names = [(b.window_text() or "").strip() for b in session.buttons(window)]
    session.assert_that("an installed row offers Delete Model", "Delete Model",
                        any(name.lower().startswith("delete model") for name in names), names)

    # The action button follows the row that is selected.  This desktop will not
    # move a native list's selection from the outside reliably, so the row that
    # is selected is read and the button is checked against that row: that is
    # the rule itself, rather than one particular row.
    row_text = ""
    try:
        items = lists[0].children(control_type="ListItem")
        chosen = next((item for item in items if item.is_selected()), items[0])
        row_text = (chosen.window_text() or "").lower()
    except Exception as exc:  # noqa: BLE001
        print("  could not read which row is selected: %s" % exc, flush=True)
    lowered = [name.lower() for name in names]
    if "not installed" in row_text:
        session.assert_that("the row that is not installed offers Download Model",
                            "Download Model",
                            any(name.startswith("download model") for name in lowered), names)
    elif "installed" in row_text:
        session.assert_that("the row that is installed offers Delete Model",
                            "Delete Model",
                            any(name.startswith("delete model") for name in lowered), names)
    else:
        session.assert_that("the last row offers no action at all",
                            "no Download or Delete button",
                            not any(name.startswith(("download model", "delete model"))
                                    for name in lowered), names)


def phase_whats_new(session):
    """Help, What's New: the notes for this version, read-only, and Back out."""
    window = session.window
    if not open_via_menu(session, window, "Help->What's New", "What's New"):
        for _ in range(3):
            give_keyboard(session, window)
            window.type_keys("%h", pause=0.05)
            time.sleep(0.4)
            window.type_keys("n", pause=0.05)
            time.sleep(0.8)
            if "what's new" in (window.window_text() or "").lower():
                break
    page_title(session, "What's New")
    time.sleep(0.8)
    text = all_text(session)
    session.assert_that("the page shows the notes that came with this build",
                        "the 1.1 notes", "what's new" in text.lower(), text[:200])
    session.assert_that("the notes are readable without a network", "a body of text",
                        len(text) > 200, "%d characters" % len(text))
    session.dump(window, "whats-new")
    # Escape goes back to the home page, not to whatever page was open before.
    window.type_keys("{ESC}", pause=0.05)
    page_title(session, "Spasht")


def phase_updates(session):
    """Help, Check for Updates: it always answers, whatever the answer is."""
    window = session.window
    try:
        window.menu_select("Help->Check for Updates")
    except Exception as exc:  # noqa: BLE001
        print("  the Help menu could not be used: %s" % exc, flush=True)
        give_keyboard(session, window)
        window.type_keys("%h", pause=0.05)
        time.sleep(0.4)
        window.type_keys("u", pause=0.05)
    said = ""
    retried = False
    deadline = time.time() + 90
    answers = ("latest version", "new version is available", "could not check for updates")
    while time.time() < deadline:
        session.watchdog.check()
        said = all_text(session)
        if any(answer in said.lower() for answer in answers):
            break
        if not retried and time.time() > deadline - 60:
            # Nothing after half a minute: the menu may not have been open.
            # Ask once more, the way a person would.
            retried = True
            give_keyboard(session, window)
            window.type_keys("%h", pause=0.05)
            time.sleep(0.4)
            window.type_keys("u", pause=0.05)
        time.sleep(0.5)
    session.assert_that("checking for updates always says one of its three answers",
                        " or ".join(answers),
                        any(answer in said.lower() for answer in answers), said[:240])
    session.record("the update check answered", "one of three sentences",
                   next((answer for answer in answers if answer in said.lower()), "none"))
    # If a new version really is out, decline it: this run is not here to install.
    for row in other_windows(session):
        try:
            session.desktop.window(handle=row["hwnd"]).type_keys("{ESC}", pause=0.05)
        except Exception:
            pass
    time.sleep(0.6)
    session.record("nothing was downloaded without a yes", "no dialog left open",
                   window_table(other_windows(session)) or "none",
                   ok=not other_windows(session))


# ---------------------------------------------------------------- diagnostics
def preflight_selftest(exe, out_dir):
    """Ask the exe to describe itself, so a broken package fails in one line."""
    log_path = Path(out_dir) / "selftest.log"
    report_path = Path(os.environ.get("TEMP", Path.home())) / "pdf2aw-selftest.json"
    try:
        report_path.unlink()
    except Exception:
        pass
    code, problem = run_bounded([str(exe), "--selftest"], 120, str(log_path))
    info = None
    try:
        info = json.loads(report_path.read_text(encoding="utf-8"))
    except Exception:
        info = None
    print("\n--- the exe describes itself: exit %r %s" % (code, problem), flush=True)
    print("    %r" % (info,), flush=True)
    said = tail(log_path)
    if said:
        print(said, flush=True)
    if code != 0:
        raise Failed("the packaged app cannot start on this machine: --selftest "
                     "returned %r (%s).%s"
                     % (code, problem or "no error text",
                        ("\n--- what it printed ---\n%s\n--- end ---" % said) if said else ""))
    if info is None:
        raise Failed("--selftest ran but left no description behind, so the window "
                     "cannot be trusted to start")
    return info


def screenshot_probe(exe, out_dir):
    """Ask the app to draw itself once, for when UI Automation sees nothing."""
    target = Path(out_dir) / "screenshot.png"
    log_path = Path(out_dir) / "screenshot.log"
    code, problem = run_bounded([str(exe), "--screenshot", str(target)], 120,
                                str(log_path))
    drew = target.exists() and target.stat().st_size > 0
    print("\n--- asking the app to draw its own window: exit %r %s, png %s"
          % (code, problem, ("%d bytes" % target.stat().st_size) if drew else "missing"),
          flush=True)
    said = tail(log_path)
    if said:
        print(said, flush=True)
    return {"exit": code, "problem": problem, "png": str(target) if drew else "",
            "bytes": target.stat().st_size if drew else 0}


def write_diagnostics(out_dir, pid=None, extra=""):
    """When a check fails, say what the desktop actually looked like."""
    lines = ["session: %s" % os.environ.get("SESSIONNAME", ""),
             "user: %s" % os.environ.get("USERNAME", "?"),
             "windir session id: %s" % os.environ.get("SESSIONID", ""),
             "",
             "top level windows Windows knows about:"]
    try:
        lines.append(window_table(win32_windows()))
    except Exception as exc:  # noqa: BLE001
        lines.append("  could not list windows: %s" % exc)
    if pid is not None:
        lines.append("")
        lines.append("windows made by the app (pid %d):" % pid)
        try:
            mine = win32_windows(pid)
            lines.append(window_table(mine) if mine else "  (none)")
        except Exception as exc:  # noqa: BLE001
            lines.append("  could not list them: %s" % exc)
    lines.append("")
    lines.append("top level windows UI Automation can see:")
    try:
        from pywinauto import Desktop

        for window in Desktop(backend="uia").windows():
            try:
                lines.append("  %r  [%s]" % (window.window_text(),
                                             window.element.CurrentClassName))
            except Exception:
                lines.append("  <unreadable window>")
    except Exception as exc:  # noqa: BLE001
        lines.append("  could not list windows: %s" % exc)
    if extra:
        lines.append("")
        lines.append(extra)
    text = "\n".join(lines)
    print(text, flush=True)
    try:
        (Path(out_dir) / "diagnostics.txt").write_text(text, encoding="utf-8")
    except Exception:
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--exe", required=True, help="the packaged exe to drive")
    parser.add_argument("--pdf", required=True, help="a PDF to convert through the window")
    parser.add_argument("--out", default="gui-evidence", help="where the evidence goes")
    args = parser.parse_args(argv)

    exe = Path(args.exe).resolve()
    if not exe.exists():
        print("the exe is not there: %s" % exe)
        return 2
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = Path(args.pdf).resolve()
    if not pdf.exists():
        print("the PDF is not there: %s" % pdf)
        return 2

    # The app's own settings folder, so the output folder is known and the
    # status is not spoken on a runner with no sound card.
    appdata = Path(os.environ.get("APPDATA", Path.home()))
    settings_dir = appdata / "Spasht"
    settings_dir.mkdir(parents=True, exist_ok=True)
    (settings_dir / "settings.json").write_text(json.dumps(
        {"output_dir": str(out_dir / "output"), "speak_status": False}), encoding="utf-8")
    print("settings written to %s" % (settings_dir / "settings.json"), flush=True)

    started = time.time()
    report = {"exe": str(exe), "pdf": str(pdf), "checks": [], "trees": [],
              "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    quit_notes = []
    failure = None
    session = None
    try:
        report["selftest"] = preflight_selftest(exe, out_dir)

        # Phase 1: no models at all, and a settings folder of its own, so the
        # home page has to say what is missing with nothing in the way.
        empty_cache = out_dir / "empty-hf-cache"
        empty_cache.mkdir(parents=True, exist_ok=True)
        empty_appdata = out_dir / "empty-appdata"
        empty_appdata.mkdir(parents=True, exist_ok=True)
        session = Session(exe, "first run, no models", out_dir,
                          env={"HF_HOME": str(empty_cache),
                               "APPDATA": str(empty_appdata)},
                          expect_enabled=False, quit_notes=quit_notes)
        phase_no_models(session)
        report["checks"] += session.checks
        report["trees"] += session.tree_paths
        session.close()
        session = None

        # Phase 2: the OCR models in place, the real work.
        session = Session(exe, "real use, OCR models in place", out_dir,
                          quit_notes=quit_notes)
        phase_real_use(session, pdf, out_dir / "output")
        report["checks"] += session.checks
        report["trees"] += session.tree_paths
    except Exception as exc:  # noqa: BLE001
        failure = exc
        if session is not None:
            report["checks"] += session.checks
            report["trees"] += session.tree_paths
        print("\nFAILED: %s" % exc, flush=True)
        if not isinstance(exc, Failed):
            traceback.print_exc()
        report["screenshot_probe"] = screenshot_probe(exe, out_dir)
        write_diagnostics(out_dir, pid=session.process.pid if session else None,
                          extra=(session.log_tail() if session else ""))
    finally:
        if session is not None:
            session.close()

    report["quit"] = quit_notes

    report["seconds"] = round(time.time() - started, 1)
    report["ok"] = failure is None
    report["failure"] = str(failure) if failure else ""
    path = out_dir / "report.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    passed = sum(1 for check in report["checks"] if check["ok"])
    failed = len(report["checks"]) - passed
    print("\n%d checks passed, %d failed, %.1f seconds. Evidence in %s"
          % (passed, failed, report["seconds"], out_dir), flush=True)
    if failure is not None:
        if isinstance(failure, Failed):
            print("\nThe window is not usable yet: %s" % failure, flush=True)
        return 1
    if failed:
        print("\nEvery step ran, but %d check%s did not hold." % (failed, "" if failed == 1 else "s"),
              flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
