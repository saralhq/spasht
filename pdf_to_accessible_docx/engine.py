"""The Indra OCR engine: models on disk, then pages out.

Two jobs live here:

* Model management.  The installer stays small because the models are not in
  it; they are fetched on demand (about 89 MB without the math models) and
  cached, and the app asks the user before fetching anything.
* A thin wrapper that streams pages, one at a time, so a 1 GB laptop can convert
  a long PDF without loading it all.  Indra is used with one worker and one
  thread, its own recommended default for small machines.
"""

from __future__ import annotations

import os
import re
import threading
import time
import weakref
from pathlib import Path

from .util import unwritable_chars

HF_REPO = "datalab-to/indra-ocr"
# Measured, not rounded: the 21 files this model set downloads add up to 89.1 MB.
MODEL_MB_APPROX = 89
# What a usable model folder must hold.  rec is rec_<script>.onnx, and order.onnx
# is optional to Indra but without it every page comes back empty, so a folder
# missing it is "models incomplete", not "this PDF has no text".
MODEL_FILES = ("det.onnx", "meta.json", "order.onnx")


class ModelError(RuntimeError):
    """The OCR models are missing and could not be downloaded."""


class ConversionCancelled(RuntimeError):
    """The user pressed Cancel."""


def hub_dir() -> Path:
    """The Hugging Face cache folder, wherever huggingface_hub really put it.

    Asking the library is the only way to be sure: it reads HF_HOME when it is
    imported, and its Windows default is not the same folder as its Linux one.
    A portable copy sets HF_HOME to its own data folder before this is used.
    """
    try:
        from huggingface_hub.constants import HF_HUB_CACHE

        return Path(HF_HUB_CACHE)
    except Exception:
        pass
    base = os.environ.get("HF_HOME")
    if base:
        return Path(base) / "hub"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "huggingface" / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def model_cache_dir() -> Path:
    return hub_dir() / ("models--" + HF_REPO.replace("/", "--"))


def _dir_size_mb(path: Path) -> float:
    """Megabytes really on disk for a finished model set.

    A Hugging Face cache holds every file twice over, once in blobs and once as
    a link in a snapshot folder, so walking the whole cache reported 178 MB for
    an 89 MB download and the completion message contradicted the prompt.

    This counts what has landed.  It is the wrong tool for a download in
    flight, and using it for one is what made the progress number freeze: see
    DownloadMeter below.
    """
    blobs = path / "blobs"
    root = blobs if blobs.is_dir() else path
    total = 0
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return round(total / 1e6, 1)


class DownloadMeter:
    """How many bytes the downloader itself has counted, and out of how many.

    This replaces watching the model folder grow, which is what froze the
    number at "21 of about 89 MB".  The folder only changes when a whole file
    is finished: huggingface_hub streams a file into a temporary file, and with
    its Xet storage the bytes are written into a shared chunk store outside the
    model's own folder and the finished file appears in one step.  The small
    files land first, the four big ones (15 to 19 MB each) do not, so the folder
    sat at the 21.4 MB the small files add up to for the whole rest of the
    download, and every tick said the same sentence with the same number.

    The downloader counts every byte as it arrives, in its own progress bars,
    and those bars are quiet when the app has no console to draw them on.  So
    this wraps the bar class it is given: the counting happens whether or not
    anything is drawn.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._bars = {}

    def bar_class(self):
        """A tqdm class the downloader fills in as it goes."""
        from huggingface_hub.utils import tqdm as hub_tqdm

        meter = self

        class MeteredBar(hub_tqdm):
            def __init__(self, *args, **kwargs):
                # The unit is read from the arguments, not the object: a bar
                # that draws nothing never sets it.
                self._metered = kwargs.get("unit") == "B"
                initial = int(kwargs.get("initial") or 0)
                super().__init__(*args, **kwargs)
                if self._metered:
                    meter._add(self, initial)

            def update(self, n=1):
                if getattr(self, "_metered", False):
                    meter._count(self, n)
                super().update(n)

        return MeteredBar

    def _add(self, bar, initial: int) -> None:
        with self._lock:
            self._bars[id(bar)] = [weakref.ref(bar), max(0, initial)]

    def _count(self, bar, n) -> None:
        try:
            step = int(n or 0)
        except (TypeError, ValueError):
            return
        with self._lock:
            slot = self._bars.get(id(bar))
            if slot is not None:
                slot[1] += step

    def snapshot(self):
        """(bytes done, bytes expected).  Both 0 when nothing has been counted.

        The downloader runs several bars at once and adds to their totals as it
        queues each file, so the answer is the furthest any one bar has got,
        never the sum of them.
        """
        with self._lock:
            slots = list(self._bars.values())
        done = expected = 0
        for ref, counted in slots:
            bar = ref()
            if bar is None:
                continue
            done = max(done, counted)
            try:
                expected = max(expected, int(bar.total or 0))
            except (TypeError, ValueError):
                pass
        return done, expected


def folder_has_models(path) -> bool:
    """True when this folder holds a complete set of model files."""
    path = Path(path)
    if not all((path / name).exists() for name in MODEL_FILES):
        return False
    return any(child.suffix == ".onnx" and child.name.startswith("rec")
               for child in path.glob("rec*.onnx"))


def local_model_dir():
    """A user-supplied model folder, if one is configured and complete."""
    p = os.environ.get("INDRA_OCR_MODEL_DIR")
    if not p:
        return None
    path = Path(p).expanduser()
    return path if folder_has_models(path) else None


def models_present() -> bool:
    """True when a conversion can start without downloading anything."""
    if local_model_dir():
        return True
    try:
        from huggingface_hub import snapshot_download
        from indra_ocr.models import HF_REVISION, download_patterns

        allow, ignore = download_patterns(False)
        snap = Path(snapshot_download(HF_REPO, revision=HF_REVISION,
                                      local_files_only=True,
                                      allow_patterns=allow,
                                      ignore_patterns=ignore))
        return all((snap / f).exists() for f in MODEL_FILES)
    except Exception:
        return False


def _download_with_progress(meter) -> Path:
    """Fetch the model files, hearing the downloader count them.

    The file list, the pinned revision and the include and exclude patterns
    stay the model package's own, so nothing here can disagree with the files
    the reader later looks for.  Only the fetching moves into this module,
    because handing the downloader a progress class is the only way to hear a
    byte count from it.
    """
    from huggingface_hub import snapshot_download

    from indra_ocr.models import HF_REVISION, download_patterns

    allow, ignore = download_patterns(False)
    kwargs = dict(revision=HF_REVISION, allow_patterns=allow, ignore_patterns=ignore)
    try:
        return Path(snapshot_download(HF_REPO, tqdm_class=meter.bar_class(), **kwargs))
    except TypeError:
        # A huggingface_hub too old to take a progress class.  The download
        # still works, and the window says it has no number to show rather than
        # showing one that never moves.
        return Path(snapshot_download(HF_REPO, **kwargs))


class _Rate:
    """Bytes a second, from the meter, for the window's speed line."""

    def __init__(self):
        self._last = None
        self._last_time = None

    def update(self, done):
        now = time.time()
        speed = None
        if self._last is not None and self._last_time is not None and now > self._last_time:
            speed = max(0.0, (done - self._last) / (now - self._last_time))
        self._last, self._last_time = done, now
        return speed


def _download_line(meter, title, rate=None):
    """(fraction or None, the line, the numbers) from the meter."""
    done, expected = meter.snapshot()
    speed = rate.update(done) if rate is not None else None
    if not expected:
        return None, "Downloading %s." % title, None
    expected = max(expected, MODEL_MB_APPROX * 1000000)
    fraction = min(0.99, done / float(expected)) if done else 0.0
    return (fraction,
            "Downloading %s: %d of about %d MB" % (title, round(done / 1e6),
                                                   round(expected / 1e6)),
            (done, expected, speed))


CANCELLING = ("Cancelling. The download stops when the file it is saving finishes, "
              "and this window stays until it does.")


def _run_fetch(work, meter, progress, cancel, title):
    """Run one fetch in a thread, reporting the downloader's own bytes.

    progress(fraction_or_None, message, counts_or_None) is called about twice a
    second, with (bytes downloaded, bytes expected, bytes per second) whenever
    the downloader can count them.
    """
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    rate = _Rate()
    cancelled = False
    while thread.is_alive():
        if cancel and cancel() and not cancelled:
            # The transfer runs in a thread that cannot be interrupted, so this
            # waits for it instead of returning while megabytes are still
            # arriving: cancelling used to leave the download running while the
            # window said it had stopped.
            cancelled = True
            if progress:
                progress(None, CANCELLING, None)
        if progress and not cancelled:
            fraction, sentence, counts = _download_line(meter, title, rate)
            progress(fraction, sentence, counts)
        time.sleep(0.5)
    thread.join()
    return cancelled


def fetch_files(repo, revision, local_dir, allow_patterns, title,
                progress=None, cancel=None) -> Path:
    """Fetch one model's files into local_dir, counting the bytes as they land.

    The file list and the pinned revision stay the model package's own, so
    nothing here can disagree with the files its loader later looks for.  What
    changes is who does the fetching: the downloader is handed a progress class
    of ours, which is the only way to hear a byte count from it, and the window
    gets a real number instead of a guess.
    """
    from huggingface_hub import snapshot_download

    target = Path(local_dir)
    meter = DownloadMeter()
    failure = []

    def work():
        try:
            kwargs = dict(revision=revision, local_dir=str(target),
                          allow_patterns=list(allow_patterns))
            try:
                snapshot_download(repo, tqdm_class=meter.bar_class(), **kwargs)
            except TypeError:
                # An older huggingface_hub takes no progress class.  The
                # download still works, and the window says it has no number to
                # show rather than showing one that never moves.
                snapshot_download(repo, **kwargs)
        except Exception as exc:  # noqa: BLE001  (network, disk, access)
            failure.append(exc)

    _run_fetch(work, meter, progress, cancel, title)
    if failure:
        raise failure[0]
    return target


def download_models(progress=None, cancel=None) -> Path:
    """Fetch the OCR models, reporting the megabytes the downloader counts.

    progress(fraction_or_None, message) is called about twice a second.  The
    number in the message is the downloader's own byte count, so it moves while
    a file is arriving and not only when one has finished.

    cancel() returning True stops the download: the transfer runs in a thread
    that cannot be interrupted, so this waits for it to finish and says so.
    """
    if models_present():
        return local_model_dir() or _snapshot_path()

    cache = model_cache_dir()
    meter = DownloadMeter()
    result, error = {}, []

    def work():
        try:
            result["path"] = _download_with_progress(meter)
        except Exception as exc:  # noqa: BLE001  (network, disk, access)
            error.append(exc)

    started = time.time()
    cancelled = _run_fetch(work, meter, progress, cancel, "the OCR models")

    if cancelled:
        # The transfer is not interruptible, so cancelling waits for it: by the
        # time we get here the models may well be complete on disk.  Asking the
        # user to fetch 89 MB they already have would be its own small lie.
        if models_present():
            if progress:
                progress(1.0, "The download finished before it could be stopped, so "
                              "the OCR models are ready.")
            return Path(result["path"]) if result.get("path") else _snapshot_path()
        raise ConversionCancelled("The download was cancelled before it finished.")
    if error:
        exc = error[0]
        failure = ModelError("The OCR models could not be downloaded. Check the "
                             "internet connection and try again.")
        failure.detail = "%s: %s" % (type(exc).__name__,
                                     str(exc).strip().splitlines()[0][:200])
        raise failure from exc
    if progress:
        progress(1.0, "OCR models ready (%.1f MB in %.0f seconds)"
                 % (_dir_size_mb(cache), time.time() - started))
    return Path(result["path"])


def _snapshot_path() -> Path:
    from huggingface_hub import snapshot_download
    from indra_ocr.models import HF_REVISION, download_patterns

    allow, ignore = download_patterns(False)
    return Path(snapshot_download(HF_REPO, revision=HF_REVISION,
                                  local_files_only=True,
                                  allow_patterns=allow,
                                  ignore_patterns=ignore))


BROKEN_LAYER_MIN = 2

# A legacy Devanagari font is one of these, or a subset of one.  The visible page
# is Hindi and the text layer is ASCII, so nothing in the characters says so; the
# font name does.
LEGACY_FONT_NAMES = ("kruti", "devlys", "dev lys", "chanakya", "aakruti",
                     "akruti", "shree-dev", "shreedev", "walkman", "agra",
                     "krishna", "sanskrit99", "richa", "shivaji")

_DEVANAGARI = re.compile("[\u0900-\u097f]")
_ASCII_WORD = re.compile(r"[A-Za-z]{4,}")
_VOWELS = set("aeiouyAEIOUY")
# Characters a Kruti Dev layer puts inside words and English never does.
_KRUTI_MARKS = set("{}[];<>|\\")


def _legacy_font(fonts):
    for name in fonts or ():
        low = name.lower()
        if any(tag in low for tag in LEGACY_FONT_NAMES):
            return True
    return False


def _odd_token(token):
    """Does this word look like a legacy font's spelling rather than a real word?"""
    if not token or token.startswith(("http", "www", "//")):
        return False
    if any(ch in _KRUTI_MARKS for ch in token):
        return True
    core = token.strip(".,;:!?'\"()[]{}<>")
    if any(ch in ":;" for ch in core) or "." in core:
        return True
    letters = [ch for ch in token if ch.isalpha()]
    return len(letters) >= 4 and not (_VOWELS & set(letters))


def _ascii_gibberish(text):
    """Is this ASCII text that no English page would ever say?

    A Kruti Dev layer reads "Hkkjr ljdkj" where the page says "भारत सरकार":
    the letters are Latin, the words are not English.  Two things give it away:
    the mapping puts punctuation inside words ("laj{k.k", "ifjp;"), and it
    writes long runs of consonants where English writes vowels.  One such word
    proves nothing, so this asks for a share of them.
    """
    if not text or _DEVANAGARI.search(text):
        return False
    tokens = [token for token in text.split() if any(ch.isalpha() for ch in token)]
    if len(tokens) < 3:
        return False
    odd = sum(1 for token in tokens if _odd_token(token))
    return odd >= 2 and odd >= 0.2 * len(tokens)


def broken_text_layer(text, fonts=()):
    """True when this text layer is a legacy font's broken character map.

    A layer full of characters a Hindi or English page cannot contain is not
    reading the page; it is reading the font's character map.  Characters are
    the first test, the font's own name the second, and the third is the shape
    of the text itself, because a Kruti Dev layer is all legal ASCII.
    """
    if unwritable_chars(text) >= BROKEN_LAYER_MIN:
        return True
    if _legacy_font(fonts):
        return True
    return _ascii_gibberish(text)


class IndraEngine:
    """Streams Indra pages for one or more PDFs."""

    def __init__(self, threads=1, mode="auto", dpi=200, math=False, furniture=False):
        self.threads = threads or 1
        self.mode = mode
        self.dpi = dpi
        self.math = math
        self.furniture = furniture
        self._conv = None
        self._docs = {}

    def _converter(self):
        if self._conv is None:
            import indra_ocr

            self._conv = indra_ocr.load(
                threads=self.threads,
                mode=self.mode,
                dpi=self.dpi,
                math=self.math,
                furniture=self.furniture,
            )
        return self._conv

    def iter_pages(self, pdf_path, max_pages=None, progress=None):
        """Yield (index, page).  Pages are released as soon as they are used.

        A page whose text layer is a legacy font's broken character map is read
        again from the picture alone, so the garbage the layer holds never
        reaches the document.
        """
        kwargs = {}
        if max_pages:
            kwargs["max_pages"] = max_pages
        for index, page in self._converter().convert(str(pdf_path), **kwargs):
            if getattr(page, "source", "") in ("text", "hybrid"):
                try:
                    layer = self._layer_text(pdf_path, index)
                    if broken_text_layer(layer, self._layer_fonts(pdf_path, index)):
                        reread = self._ocr_page(pdf_path, index)
                        if reread is not None:
                            page = reread
                except Exception:
                    pass
            yield index, page
            if progress:
                progress(index + 1)

    def _document(self, pdf_path):
        key = str(pdf_path)
        if self._docs.get(key) is None:
            import pypdfium2 as pdfium

            self._docs[key] = pdfium.PdfDocument(key)
        return self._docs[key]

    def _layer_text(self, pdf_path, index):
        """The PDF's own text for one page, as the layer holds it."""
        page = self._document(pdf_path)[index]
        textpage = page.get_textpage()
        return textpage.get_text_bounded()

    def _layer_fonts(self, pdf_path, index):
        """The font names this page's text layer is set in."""
        from .textlayer import pdf_page_fonts

        return pdf_page_fonts(pdf_path, index)

    def _ocr_page(self, pdf_path, index):
        """Read one page from its picture, ignoring the text layer entirely."""
        import tempfile
        from pathlib import Path

        from .images import _png, _rgb_rows

        page = self._document(pdf_path)[index]
        bitmap = page.render(scale=max(1.0, self.dpi / 72.0))
        width, height, rgb = _rgb_rows(bitmap)
        with tempfile.TemporaryDirectory(prefix="spasht-page-") as folder:
            image = Path(folder) / "page.png"
            image.write_bytes(_png(width, height, rgb))
            for _index, reread in self._converter().convert(str(image)):
                return reread
        return None

    def close(self):
        for doc in self._docs.values():
            try:
                doc.close()
            except Exception:
                pass
        self._docs = {}
