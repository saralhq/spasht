"""The models the app can download, and the one place their state lives.

Two models, in this order everywhere: Indra OCR (reads pages) and Supertonic 3
(speaks).  Each one is either Not installed, Downloading, Installed, or
Deletion pending, and there is no fifth state.

The state lives here and nowhere else, so two screens cannot hold two opposite
decisions about the same model.  A job that needs a model takes a hold on it;
a delete asked for while a job holds it becomes Deletion pending, and the files
only go once the user has the result of that job.  A cancelled or unfinished
job keeps the model and says so.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import languages

# -- the four states, and the words the user hears -------------------------
NOT_INSTALLED = "Not installed"
DOWNLOADING = "Downloading"
INSTALLED = "Installed"
PENDING = "Deletion pending"

PENDING_TEXT = "Model will be deleted after the current job finishes."
KEPT_TEXT = "Model was kept. The job did not finish."
DELETE_FAILED_TEXT = "Could not delete model. Try again from Download Models."


def _directory_mb(path) -> float:
    """Megabytes really on disk for one model folder."""
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return round(total / 1e6, 1)


@dataclass
class Model:
    """One downloadable model.  Subclasses know where their files live."""

    key: str
    title: str
    expected_mb: int
    what: str
    licence: str = "Not listed"

    # ---------------------------------------------------------------- files
    def installed(self) -> bool:
        raise NotImplementedError

    def folder(self):
        raise NotImplementedError

    def size_mb(self) -> float:
        folder = self.folder()
        if not folder or not Path(folder).exists():
            return 0.0
        return _directory_mb(folder)

    def delete(self) -> None:
        """Remove this app's copy of the model, and nothing else."""
        folder = self.folder()
        if not folder:
            return
        target = Path(folder)
        if not target.exists():
            return
        shutil.rmtree(target)

    def download(self, progress=None, cancel=None) -> None:
        raise NotImplementedError

    def languages(self) -> list[languages.Language]:
        """The languages the model itself lists; empty when it lists none."""
        folder = self.folder()
        return languages.languages_from_dirs([folder] if folder else [])

    # ---------------------------------------------------------------- words
    def about(self) -> list[tuple[str, str]]:
        """The four things the About dialog says, as (label, text) pairs."""
        if self.installed():
            size = "%.0f megabytes" % self.size_mb()
        else:
            size = "%d megabytes when downloaded" % self.expected_mb
        found = self.languages()
        if found:
            names = ", ".join(language.label for language in found)
        else:
            names = "Not listed"
        return [
            ("What it is", self.what),
            ("Space it takes", size),
            ("Languages and jobs", names),
            ("Licence", self.licence),
        ]


class IndraModel(Model):
    """The OCR model, kept in the Hugging Face cache or beside a portable copy."""

    def __init__(self):
        super().__init__(
            key="indra-ocr",
            title="Indra OCR",
            expected_mb=89,
            what="Reads the pages of a PDF: the layout, the text and the tables.",
            licence="Code Apache-2.0. The model weights are on Hugging Face under a "
                    "modified OpenRAIL-M licence, free for personal use and for "
                    "companies under 5 million dollars.",
        )

    def installed(self) -> bool:
        from .engine import models_present

        return models_present()

    def folder(self):
        from .engine import local_model_dir, model_cache_dir

        return local_model_dir() or (model_cache_dir() if self.installed() else None)

    def delete(self) -> None:
        # A folder the user pointed at with INDRA_OCR_MODEL_DIR is theirs, not
        # ours: the app never deletes it.
        from .engine import local_model_dir

        if local_model_dir():
            raise OSError("This copy uses an OCR model folder you chose yourself, "
                          "so the app leaves it alone.")
        super().delete()

    def download(self, progress=None, cancel=None) -> None:
        from .engine import download_models

        download_models(progress=progress, cancel=cancel)


class SupertonicModel(Model):
    """The speech model: one model, 31 languages, ten voice presets.

    The download is about 398 MB, because this is the model author's own package
    and its full weights.  There is a smaller road that was considered and not
    taken: sherpa-onnx ships an int8 build of the same model
    (sherpa-onnx-supertonic-3-tts-int8, about 129 MB) and can drive it from
    Python.  That would mean a second inference dependency beside the one the
    OCR path already brings, so the full weights and one dependency won.  If
    the download ever matters more than the dependency count, that is the
    change to make, and it wants the same four ONNX graphs.
    """

    def __init__(self):
        super().__init__(
            key="supertonic-3",
            title="Supertonic 3",
            # The figure for what this app actually downloads, not for a
            # different build of the same model.  It is the sum of the four ONNX
            # graphs in the model's own file listing (duration predictor 3.7 MB,
            # text encoder 36.4 MB, vector estimator 256.5 MB, vocoder 101.4 MB)
            # plus its configuration and the ten voice styles, about 1.1 MB.
            # The int8 build of the same model is about 129 MB and is a
            # different dependency; the row must never quote that number for
            # this download, because a user told 129 who then watches 398
            # arriving stops believing every other number the app shows.
            expected_mb=398,
            what="Turns text into speech on this computer, in the language you choose.",
            licence="Code MIT. The voice weights are BigScience OpenRAIL-M, which "
                    "allows a paid closed-source app as long as the licence terms "
                    "travel with it.",
        )

    def folder(self):
        from . import tts

        return tts.model_folder()

    def installed(self) -> bool:
        from . import tts

        return tts.model_installed()

    # The files this model needs, as the package's own loader names them: the
    # config, the indexer, the four ONNX graphs and every voice style.  The
    # package's downloader fetches the whole repository; this fetches exactly
    # what the reader and the voices use.
    FILES = ("onnx/tts.json", "onnx/unicode_indexer.json", "onnx/duration_predictor.onnx",
             "onnx/text_encoder.onnx", "onnx/vector_estimator.onnx", "onnx/vocoder.onnx",
             "voice_styles/*.json")

    def download(self, progress=None, cancel=None) -> None:
        """Fetch the model into the app's own folder, and check it landed.

        The file list, the pinned revision and the temporary folder stay the
        model package's own, so nothing here can disagree with the files its
        loader later looks for.  The fetching itself is this app's, through the
        same byte meter the OCR download uses, because the package's downloader
        reports nothing: a 398 MB download with no number is the same defect as
        the frozen OCR count, one place further on.

        The files go into a temporary folder and move into place only when the
        whole set arrived, and this checks again afterwards: a half-downloaded
        model must never look installed, and a failed one leaves nothing behind.
        """
        from . import engine

        target = self.folder()
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.parent / (".%s.tmp" % target.name)
        shutil.rmtree(staging, ignore_errors=True)

        repo, revision = self.remote()
        try:
            engine.fetch_files(repo, revision, staging, self.FILES,
                               "the %s speech model" % self.title,
                               progress=progress, cancel=cancel)
            if target.exists():
                shutil.rmtree(target)
            shutil.move(str(staging), str(target))
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            shutil.rmtree(target, ignore_errors=True)
            raise
        if not self.installed():
            shutil.rmtree(target, ignore_errors=True)
            raise OSError("The download finished but the model files are not all "
                          "there, so nothing was installed.")
        write_language_metadata(target)
        if progress:
            progress(1.0, "%s is ready" % self.title, None)

    @staticmethod
    def remote():
        """(repository, pinned revision) from the model's own package."""
        from supertonic.config import DEFAULT_MODEL_REPO, get_model_revision

        revision = get_model_revision("supertonic-3")
        try:
            from supertonic.config import get_model_repo

            return get_model_repo("supertonic-3"), revision
        except Exception:
            return DEFAULT_MODEL_REPO, revision


def write_language_metadata(folder) -> None:
    """Write the model's language list where the rest of the app can read it.

    The model knows which language codes it speaks and says nothing about what
    they are called.  This asks the operating system for each code's name and
    writes the list into the model's own folder, so every screen reads one file
    and none of them carries a table of names written by hand.  A code the
    system does not know keeps an empty name, and the app shows the code.
    """
    try:
        from supertonic.config import SUPPORTED_LANGUAGES
    except Exception:
        return
    import json

    entries = [{"code": code, "name": languages.system_name(code)}
               for code in SUPPORTED_LANGUAGES]
    target = Path(folder) / "languages.json"
    try:
        target.write_text(json.dumps({"languages": entries}, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    except OSError:
        pass


def default_models() -> list[Model]:
    return [IndraModel(), SupertonicModel()]


@dataclass
class _Hold:
    count: int = 0
    wanted: bool = False
    job_finished_ok: bool = False


@dataclass
class ModelRegistry:
    """The state of every model, and the holds jobs take on them."""

    models: list[Model] = field(default_factory=default_models)
    _downloading: dict = field(default_factory=dict)
    _holds: dict = field(default_factory=dict)
    _message: str = ""

    # ------------------------------------------------------------------ list
    def all(self) -> list[Model]:
        return list(self.models)

    def get(self, key) -> Model | None:
        for model in self.models:
            if model.key == key:
                return model
        return None

    def titles(self) -> list[str]:
        return [model.title for model in self.models]

    # ----------------------------------------------------------------- state
    def state(self, key) -> str:
        if self._downloading.get(key):
            return DOWNLOADING
        model = self.get(key)
        if model is None:
            return NOT_INSTALLED
        if not model.installed():
            return NOT_INSTALLED
        if self._holds.setdefault(key, _Hold()).wanted:
            return PENDING
        return INSTALLED

    def installed(self, key) -> bool:
        return self.state(key) == INSTALLED

    def message(self) -> str:
        """The sentence that goes with the last state change, if any."""
        return self._message

    def take_message(self) -> str:
        message, self._message = self._message, ""
        return message

    # -------------------------------------------------------------- download
    def begin_download(self, key) -> bool:
        """True when this call started the download, False when one is running."""
        if self._downloading.get(key):
            return False
        self._downloading[key] = True
        return True

    def end_download(self, key, ok: bool) -> None:
        self._downloading[key] = False
        if not ok:
            self._message = ""

    # ----------------------------------------------------------------- holds
    def acquire(self, key) -> bool:
        """A job takes the model.  False when it is not installed."""
        if not self.get(key) or not self.get(key).installed():
            return False
        hold = self._holds.setdefault(key, _Hold())
        hold.count += 1
        return True

    def release(self, key, finished_ok: bool) -> str:
        """A job is done with the model.  Returns "", or the sentence to say.

        A delete asked for during the job happens now, and only if the job got
        as far as the user having their result.  Otherwise the model stays and
        the user is told, rather than losing something quietly.
        """
        hold = self._holds.setdefault(key, _Hold())
        hold.count = max(0, hold.count - 1)
        if not hold.wanted:
            return ""
        if hold.count > 0:
            return ""
        if not finished_ok:
            hold.wanted = False
            self._message = KEPT_TEXT
            return KEPT_TEXT
        try:
            self._delete_files(key)
        except OSError:
            hold.wanted = False
            self._message = DELETE_FAILED_TEXT
            return DELETE_FAILED_TEXT
        hold.wanted = False
        self._message = ""
        return ""

    # ----------------------------------------------------------------- delete
    def request_delete(self, key) -> str:
        """Delete a model now, or arrange it for the moment a job lets go.

        Returns one of "deleted", "pending", "not installed", "failed".
        """
        model = self.get(key)
        if model is None:
            return "not installed"
        hold = self._holds.setdefault(key, _Hold())
        if hold.count > 0:
            hold.wanted = True
            self._message = PENDING_TEXT
            return "pending"
        if not model.installed():
            return "not installed"
        try:
            self._delete_files(key)
        except OSError:
            self._message = DELETE_FAILED_TEXT
            return "failed"
        return "deleted"

    def _delete_files(self, key) -> None:
        model = self.get(key)
        if model is not None:
            model.delete()

    def cancel_pending(self, key) -> None:
        """Forget a pending delete, for a job that was abandoned."""
        hold = self._holds.setdefault(key, _Hold())
        hold.wanted = False
