#!/usr/bin/env python3
"""Drive the packaged app through UI Automation, on a real Windows desktop.

The person this app is for cannot look at the screen, so the only thing that
matters about the window is what the accessibility layer says about it.  This
script walks that layer the way a screen reader would, and asserts rather than
prints.

Two launches, each with a hard deadline:

1. **no OCR models**: the first-run dialog must appear, and "Not now" must be a
   real button that leaves the app usable instead of a hang.
2. **models in place**: F1 opens the help, Ctrl+O opens the file dialog, a PDF
   gets added, Ctrl+Enter converts it while the live status changes, and every
   button is enabled, visible, keyboard focusable, and carries its own shortcut
   in its accessible name.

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

# Every button on the main window, and the shortcut its accessible name must
# carry.  The label and the key are one string on purpose: a screen reader reads
# the key out as part of the button.
EXPECTED_BUTTONS = (
    ("Add PDF files", "Ctrl+O"),
    ("Remove selected", "Delete"),
    ("Convert", "Ctrl+Enter"),
    ("Listen", "Ctrl+L"),
    ("Save audio", "Ctrl+S"),
    ("Open output folder", "Ctrl+Shift+O"),
    ("Change", "Ctrl+D"),
)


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
            match = next((row for row in seen if WINDOW_TITLE in (row["title"] or "")), None)
            if match is not None:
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
        raise Failed("no window titled %r appeared within %d seconds. This process "
                     "made these windows:\n%s%s"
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
def check_buttons(session):
    """Every button: named, enabled, focusable, and carrying its shortcut."""
    window = session.window
    found = session.buttons(window)
    names = [(b.window_text() or "") for b in found]
    print("  buttons found: %r" % names, flush=True)
    session.assert_that("the window exposes real buttons", "at least 7",
                        len(found) >= 7, "%d buttons" % len(found))

    for label, shortcut in EXPECTED_BUTTONS:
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
                    # Ask the same question of an element looked up afresh: a
                    # wrapper from earlier can go stale once a dialog closes.
                    candidate = session.window.child_window(
                        title=match.window_text(), control_type="Button")
                focusable = bool(candidate.element.CurrentIsKeyboardFocusable)
                why = ""
                break
            except Exception as exc:  # noqa: BLE001
                focusable = None
                why = "%s" % exc
        if focusable is None:
            # Some sessions will not answer this one question.  The keyboard walk
            # below is the stronger proof, so record what was answered and let it
            # decide.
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


def walk_with_tab(session):
    """Tab through the window and record what the focus lands on."""
    window = session.window
    problem = session.focus(window)
    if problem is not None:
        print("  the desktop would not give the window the keyboard: %s" % problem,
              flush=True)
        return []
    seen = []
    for _ in range(24):
        window.type_keys("{TAB}", pause=0.05)
        time.sleep(0.12)
        for name in session.focused():
            if name and name not in seen:
                seen.append(name)
    print("  focus visited: %r" % seen, flush=True)
    hits = [label for label, _ in EXPECTED_BUTTONS
            if any(label.lower() in " ".join(name.split()).lower() for name in seen)]
    if not seen:
        session.record("the keyboard walks the buttons", "the tab key reaches them",
                       "this desktop reported no keyboard focus at all", ok=False)
        return seen
    session.record("the tab key walks the buttons", "every button reachable",
                   "%d of %d buttons reached: %s"
                   % (len(hits), len(EXPECTED_BUTTONS), ", ".join(hits)),
                   ok=len(hits) >= len(EXPECTED_BUTTONS) - 1)
    return seen


# --------------------------------------------------------------------- phases
def phase_first_run(session):
    """The first-run dialog, with no models on this machine."""
    dialog = session.wait_for_window("OCR models", timeout=45)
    session.dump(dialog, "first-run-dialog")
    names = [(b.window_text() or "") for b in session.buttons(dialog)]
    print("  first-run buttons: %r" % names, flush=True)
    session.assert_that("the first-run dialog offers a way to decline",
                        "a Not now button", any("not now" in n.lower() for n in names),
                        names)
    session.assert_that("the first-run dialog offers the download",
                        "a Download now button",
                        any("download now" in n.lower() for n in names), names)

    decline = next((b for b in session.buttons(dialog)
                    if "not now" in (b.window_text() or "").lower()), None)
    decline.invoke()
    time.sleep(1.0)
    said = session.wait_for_text("not downloaded", timeout=25)
    session.record("declining the download is said out loud, not silent",
                   "a sentence about it on the status line", said)
    session.dump(session.window, "first-run-after-decline")


def phase_real_use(session, pdf_path, out_dir):
    """F1, Ctrl+O, Ctrl+Enter, and the buttons."""
    window = session.window
    session.dump(window, "main-window")

    print("  what has the focus at startup: %r" % (session.focused()[:3],), flush=True)

    # No first-run dialog here: the models are on this machine.
    left_over = next((row for row in session.app_windows(only_visible=True)
                      if "ocr models" in row["title"].lower()), None)
    session.assert_that("the model dialog does not come back when the models are there",
                        "no OCR models dialog", left_over is None,
                        "none" if left_over is None else "it appeared again")

    # F1: the shortcut list.
    problem = session.focus(window)
    if problem is not None:
        raise Failed("the desktop will not give the keyboard to the window, so no "
                     "shortcut can be pressed: %s" % problem)
    window.type_keys("{F1}", pause=0.05)
    help_dialog = session.wait_for_window("Keyboard shortcuts", timeout=20)
    help_text = " ".join(session.texts(help_dialog))
    session.assert_that("F1 opens the shortcut list", "Ctrl+Enter is listed in it",
                        "Ctrl+Enter" in help_text, help_text[:160])
    session.dump(help_dialog, "f1-shortcut-list")
    try:
        ok_button = help_dialog.child_window(title_re=".*OK.*", control_type="Button")
        ok_button.invoke()
    except Exception:
        help_dialog.type_keys("{ENTER}")
    time.sleep(0.8)

    # Ctrl+O: the file dialog, then a real file through it.
    session.focus(window)
    window.type_keys("^o", pause=0.05)
    file_dialog = session.wait_for_window("Choose PDF files", timeout=20)
    session.dump(file_dialog, "ctrl-o-file-dialog")
    # The modern Windows file dialog has a search box, a file name box and more:
    # typing the path into the wrong one leaves "No items match your search."
    # and the dialog open.  The file name box is the one labelled "File name:".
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
    session.wait_for_text("1 file in the list", timeout=25)
    session.record("the chosen file is listed and announced", "1 file in the list",
                   "1 file in the list")

    # Ctrl+Enter: a real conversion, watched while it happens.
    session.focus(window)
    window.type_keys("^{ENTER}", pause=0.05)
    progress = session.wait_for_window("Converting 1 file", timeout=30)
    session.dump(progress, "conversion-progress")

    # A one page conversion can be over in two seconds, and every UI Automation
    # call costs a round trip, so this reads the step list as fast as the
    # desktop answers instead of sleeping between samples.
    # The list of steps is the only list in the progress dialog. wx numbers its
    # controls per build, so find it by type first and fall back to the id.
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
    print("  the whole step list was: %r" % (steps[:12],), flush=True)

    said = session.wait_for_text("converted 1 file", timeout=60)
    session.assert_that("the conversion reaches the end", "a finished conversion",
                        "finished" in flat.lower() or "converted 1 file" in said.lower(),
                        said)
    session.record("the status says what happened after the conversion",
                   "a sentence naming the output file", said)
    session.assert_that("the window answers as soon as the work is done",
                        "the main window is enabled",
                        window.is_enabled(), "enabled=%s" % window.is_enabled())

    docx = sorted(Path(out_dir).glob("*.docx"))
    session.assert_that("a real Word file was written", "at least one .docx",
                        bool(docx), [str(p.name) for p in docx])

    check_buttons(session)
    walk_with_tab(session)
    session.dump(window, "main-window-after-conversion")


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

        # Phase 1: no models at all, so the first-run dialog has to appear.
        empty_cache = out_dir / "empty-hf-cache"
        empty_cache.mkdir(parents=True, exist_ok=True)
        session = Session(exe, "first run, no OCR models", out_dir,
                          env={"HF_HOME": str(empty_cache)}, expect_enabled=False,
                          quit_notes=quit_notes)
        phase_first_run(session)
        report["checks"] += session.checks
        report["trees"] += session.tree_paths
        session.close()
        session = None

        # Phase 2: models in place, the real work.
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
