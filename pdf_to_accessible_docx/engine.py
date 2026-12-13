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
import threading
import time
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
    """Megabytes really downloaded: the blobs, not the links that point at them.

    A Hugging Face cache holds every file twice over, once in blobs and once as
    a link in a snapshot folder, so walking the whole cache reported 178 MB for
    an 89 MB download and the completion message contradicted the prompt.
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


def download_models(progress=None, cancel=None) -> Path:
    """Fetch the OCR models, reporting megabytes as they land.

    progress(fraction_or_None, message) is called about once a second.
    cancel() returning True stops the download: the transfer runs in a thread
    that cannot be interrupted, so this waits for it to finish and says so.
    """
    if models_present():
        return local_model_dir() or _snapshot_path()

    cache = model_cache_dir()
    result, error = {}, []

    def work():
        try:
            import indra_ocr

            result["path"] = indra_ocr.model_dir(math=False)
        except Exception as exc:  # noqa: BLE001  (network, disk, access)
            error.append(exc)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    started = time.time()
    cancelled = False
    while thread.is_alive():
        if cancel and cancel() and not cancelled:
            # The transfer runs in a thread that cannot be interrupted, so this
            # waits for it instead of returning while megabytes are still
            # arriving: cancelling used to leave the download running while the
            # window said it had stopped.
            cancelled = True
            if progress:
                progress(None, "Cancelling. The download stops when the file it is "
                               "saving finishes, and this window stays until it does.")
        mb = _dir_size_mb(cache)
        if progress and not cancelled:
            frac = min(0.99, mb / float(MODEL_MB_APPROX)) if mb else None
            progress(frac, "Downloading the OCR models: %.0f of about %d MB" % (mb, MODEL_MB_APPROX))
        time.sleep(1.0)
    thread.join()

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


def broken_text_layer(text):
    """True when this text layer is a legacy font's broken character map.

    A layer full of characters a Hindi or English page cannot contain is not
    reading the page; it is reading the font's character map.
    """
    return unwritable_chars(text) >= BROKEN_LAYER_MIN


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
                    if broken_text_layer(self._layer_text(pdf_path, index)):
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
