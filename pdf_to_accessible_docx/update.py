"""Looking for a new version, and fetching one.

Two rules shape this file.

The comparison is made against release metadata from the project's own release
page, and only against the version number in it: a build is never replaced
because a string looked different.

There is one build and one flag.  The check, the question, the download and the
proof that the file arrived are the same for both; the only branch is the last
step.  An installed copy runs the new installer, which replaces the old one.  A
portable copy never tries to rewrite itself: it brings the new archive, puts it
where the user can reach it, and says where.  A half-applied update is exactly
the broken state the app must not create.

Nothing here runs unless the user said yes, except the quiet check at startup,
which says nothing at all unless there is a new version.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import paths

RELEASES_URL = "https://api.github.com/repos/saralhq/spasht/releases/latest"
USER_AGENT = "Spasht-update-check"


@dataclass
class Result:
    status: str                 # "newer" | "latest" | "error"
    version: str = ""
    notes: str = ""
    installer_url: str = ""
    archive_url: str = ""
    page_url: str = ""
    error: str = ""


def version_tuple(text: str) -> tuple:
    """1.2.3 to (1, 2, 3).  Anything unreadable sorts below everything else."""
    numbers = re.findall(r"\d+", text or "")
    if not numbers:
        return ()
    return tuple(int(number) for number in numbers[:4])


def is_newer(candidate: str, current: str) -> bool:
    return version_tuple(candidate) > version_tuple(current)


def check(current: str, opener=None, timeout: int = 15) -> Result:
    """Ask the release page what the newest version is.

    Every failure comes back as a sentence, never as an exception: an offline
    machine is a normal state for this app, not an error to show a traceback
    for.
    """
    opener = opener or urllib.request.urlopen
    try:
        request = urllib.request.Request(RELEASES_URL, headers={
            "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
        with opener(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001
        return Result(status="error", error="%s" % exc)

    tag = str(payload.get("tag_name") or payload.get("name") or "")
    version = tag.lstrip("vV")
    if not version:
        return Result(status="error", error="The release page did not name a version.")
    result = Result(status="latest", version=version,
                    notes=str(payload.get("body") or ""),
                    page_url=str(payload.get("html_url") or ""))
    for asset in payload.get("assets") or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if not url:
            continue
        if name.lower().endswith(".exe"):
            result.installer_url = url
        elif name.lower().endswith(".zip"):
            result.archive_url = url
    if is_newer(version, current):
        result.status = "newer"
    return result


def target_folder() -> Path:
    """Where a portable archive goes: the app's own folder, else Downloads.

    The fallback is silent on purpose.  A portable copy sitting in Program Files
    cannot write next to itself, and telling the user that their own folder
    refused them is noise: what they need is where the file went.
    """
    folder = paths.app_dir()
    try:
        probe = folder / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return folder
    except OSError:
        downloads = Path.home() / "Downloads"
        if downloads.exists():
            return downloads
        return Path.home()


def download(url: str, progress=None, cancel=None, timeout: int = 60) -> Path:
    """Bring the file down in blocks, saying where it is going.

    The archive is written under a temporary name and only takes its real name
    when it is whole, so a dropped connection cannot leave something that looks
    like a finished download.
    """
    folder = target_folder()
    folder.mkdir(parents=True, exist_ok=True)
    name = url.rsplit("/", 1)[-1] or "Spasht-update.zip"
    target = folder / name
    partial = folder / (name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response, \
            open(partial, "wb") as handle:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancel and cancel():
                handle.close()
                partial.unlink(missing_ok=True)
                raise InterruptedError("The download was cancelled.")
            block = response.read(256 * 1024)
            if not block:
                break
            handle.write(block)
            done += len(block)
            if progress and total:
                progress(min(0.99, done / float(total)),
                         "Downloading the new version, %d of %d megabytes"
                         % (done // 1048576, total // 1048576))
    if total and partial.stat().st_size != total:
        partial.unlink(missing_ok=True)
        raise IOError("The download stopped before the file was complete.")
    os.replace(str(partial), str(target))
    if progress:
        progress(1.0, "Downloaded %s" % target.name)
    return target


def apply(result: Result, portable: bool, progress=None, cancel=None):
    """The one step where installed and portable differ.

    Returns (path, sentence) for the user.  A portable copy only ever produces
    a file and a place; an installed copy hands the new installer to Windows
    and closes, because it is about to be replaced.
    """
    if portable:
        url = result.archive_url or result.installer_url
        if not url:
            raise IOError("This release has no archive to download.")
        path = download(url, progress=progress, cancel=cancel)
        return path, ("The new version is in %s. Nothing on this computer was "
                      "changed: open that folder and unzip it where you keep "
                      "Spasht." % path)
    url = result.installer_url or result.archive_url
    if not url:
        raise IOError("This release has no installer to download.")
    path = download(url, progress=progress, cancel=cancel)
    if path.suffix.lower() == ".exe" and os.name == "nt":
        os.startfile(str(path))  # noqa: S606
        return path, "The new installer is starting. Spasht will close while it runs."
    return path, "The new version is in %s." % path


def copy_beside(path: Path) -> Path:
    """Kept for the portable case where the archive must sit next to the app."""
    destination = paths.app_dir() / path.name
    try:
        shutil.copy2(path, destination)
    except OSError:
        return path
    return destination
