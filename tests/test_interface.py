#!/usr/bin/env python3
"""Tests for the 1.1 interface's decisions, without needing a window.

These are the cheap ones: the words a setting says, the order of the voices,
the state a model is in, and the rule that no language's name is written by
hand anywhere in the package.  They run in a second and download nothing.
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pdf_to_accessible_docx import languages, models, settings, shortcuts, tts, update, voices


def _tmp():
    return Path(tempfile.mkdtemp())


# ------------------------------------------------------------------- voices
def test_the_ten_voice_names_come_in_one_order():
    assert voices.voice_names() == [
        "Meera", "Aarti", "Nisha", "Kavya", "Zoya",
        "Kabeer", "Rohan", "Arjun", "Dev", "Ishaan"]


def test_a_voice_name_is_never_a_preset_code():
    """M1 and F1 are internal; nothing a user sees may contain one."""
    names = voices.voice_names()
    for name in names:
        assert not re.search(r"\b[MF]\d\b", name), name
    for name in names:
        sentence = settings.get("voice").sentence(name)
        assert not re.search(r"\b[MF]\d\b", sentence), sentence


def test_a_voice_name_is_a_label_and_not_a_language():
    """Every name is available in every language: nothing ties them together."""
    for language in ("en", "hi", "fr", "ja"):
        assert len(languages.choices([languages.Language(language, "Name")])) == 1
    for name in voices.voice_names():
        assert "language" not in name.lower()


def test_a_hand_edited_voice_name_falls_back_to_the_default():
    assert voices.clean("Somebody Else") == voices.DEFAULT_VOICE
    assert voices.clean("Kabeer") == "Kabeer"
    assert voices.preset_for("Kabeer") == "M1"


# ------------------------------------------------------------- the settings
def test_the_four_categories_are_always_in_this_order():
    assert settings.CATEGORIES == ("OCR settings", "TTS", "UI-related", "Output")


def test_every_setting_belongs_to_a_category_and_says_three_things():
    for setting in settings.definitions():
        assert setting.category in settings.CATEGORIES, setting.key
        sentence = setting.sentence(setting.default)
        assert sentence.startswith(setting.label + "."), sentence
        assert setting.description in sentence, sentence
        assert sentence.count(".") >= 3, sentence


def test_a_setting_says_its_name_its_value_then_what_it_does():
    folder = settings.get("output_dir")
    assert folder.sentence(r"C:\Users\Name\Downloads\Spasht") == (
        "Output folder. C:\\Users\\Name\\Downloads\\Spasht. "
        "Choose where converted documents are saved.")
    assert settings.get("check_updates").sentence(True).startswith(
        "Check for updates at startup. On.")


def test_the_default_output_folder_is_downloads_spasht():
    folder = settings.default_output_dir()
    assert folder.name == "Spasht"
    # Downloads when the machine has one; the home folder when it does not,
    # which is the same place Windows would use.
    assert folder.parent.name in ("Downloads", Path.home().name), folder


def test_a_broken_settings_file_cannot_stop_the_app():
    written = settings.normalise({"dpi": "not a number", "speed": 99,
                                  "voice": "Nobody", "mode": "sideways"})
    assert written["dpi"] == 200
    assert written["speed"] == 2.0
    assert written["voice"] == voices.DEFAULT_VOICE
    assert written["mode"] == "auto"


def test_only_settings_the_engine_honours_are_offered():
    keys = {setting.key for setting in settings.definitions()}
    # The converter writes Word documents with real headings and the original
    # file name; a control for anything else would be a control that does nothing.
    assert "format" not in keys
    assert "headings" not in keys
    assert "base_name" not in keys
    assert {"dpi", "mode", "threads", "output_dir", "keep_furniture"} <= keys


def test_the_language_setting_has_no_written_list():
    """Its list is the model's, so the definition itself carries none."""
    setting = settings.get("language")
    assert setting.choices == ()
    assert setting.default == ""


# ---------------------------------------------------------------- languages
def test_a_language_list_is_read_from_the_models_own_metadata():
    folder = _tmp()
    (folder / "languages.json").write_text(
        '{"languages": [{"code": "hi", "name": "\\u0939\\u093f\\u0928\\u094d\\u0926\\u0940"},'
        ' {"code": "fr", "name": "Fran\\u00e7ais"}]}', encoding="utf-8")
    found = languages.languages_from_dirs([folder])
    assert [item.code for item in found] == ["hi", "fr"]
    assert found[0].name == "\u0939\u093f\u0928\u094d\u0926\u0940"
    assert found[1].label == "Fran\u00e7ais"


def test_a_list_of_codes_only_keeps_the_codes_as_labels():
    """No name is invented for a code the model did not name."""
    folder = _tmp()
    (folder / "config.json").write_text('{"languages": ["hi", "en"]}', encoding="utf-8")
    found = languages.languages_from_dirs([folder])
    assert [item.label for item in found] == ["hi", "en"]


def test_a_language_code_matches_by_code_not_by_name():
    found = [languages.Language("hi", "\u0939\u093f\u0928\u094d\u0926\u0940"),
             languages.Language("en", "English")]
    assert languages.label_for("hi-IN", found) == "\u0939\u093f\u0928\u094d\u0926\u0940"
    assert languages.label_for("de", found) == "de"


def test_no_language_name_is_written_by_hand_in_the_package():
    """The rule the whole design rests on, checked over the source.

    A name in a string literal is the defect that put "Checking the Hindi text"
    in core.py.  Language names belong in the model's metadata, not in code.
    """
    names = ("Hindi", "English", "French", "Spanish", "German", "Japanese",
             "Korean", "Bengali", "Marathi", "Tamil")
    offenders = []
    for path in sorted((ROOT / "pdf_to_accessible_docx").glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for match in re.finditer(r'"([^"\n]{0,80})"|\'([^\'\n]{0,80})\'', source):
            literal = match.group(1) or match.group(2) or ""
            for name in names:
                if re.search(r"\b%s\b" % name, literal):
                    offenders.append("%s: %r" % (path.name, literal))
    assert not offenders, offenders


def test_the_language_list_is_never_empty():
    """The picker must always have something in it, model or no model.

    An empty list reads as though language is handled, and a user cannot choose
    anything in it.  The codes are the model's own, shipped with the app.
    """
    from pdf_to_accessible_docx import tts

    found = tts.Engine().languages()
    assert len(found) >= 30, found
    assert all(language.code for language in found), found
    assert all(language.label for language in found), found


def test_the_shipped_codes_are_the_models_own_and_carry_no_names():
    found = languages.bundled_languages()
    assert [item.code for item in found][:3] == ["en", "ko", "ja"]
    assert len(found) == 31
    assert all(item.name == "" for item in found), [item for item in found if item.name]


def test_a_name_from_the_model_wins_over_the_bare_code():
    base = [languages.Language("hi", ""), languages.Language("fr", "")]
    named = [languages.Language("hi", "\u0939\u093f\u0928\u094d\u0926\u0940")]
    merged = languages.merge(base, named)
    assert merged[0].label == "\u0939\u093f\u0928\u094d\u0926\u0940"
    assert merged[1].label == "fr"


# ------------------------------------------------------------------- models
class _FakeModel(models.Model):
    def __init__(self, key="fake", installed=False):
        super().__init__(key=key, title="Fake", expected_mb=10, what="nothing")
        self._installed = installed
        self.deleted = 0

    def installed(self):
        return self._installed

    def folder(self):
        return None

    def delete(self):
        self.deleted += 1
        self._installed = False


def test_a_model_is_in_one_of_four_states():
    model = _FakeModel(installed=False)
    registry = models.ModelRegistry(models=[model])
    assert registry.state("fake") == models.NOT_INSTALLED
    registry.begin_download("fake")
    assert registry.state("fake") == models.DOWNLOADING
    registry.end_download("fake", ok=True)
    model._installed = True
    assert registry.state("fake") == models.INSTALLED
    registry.acquire("fake")
    assert registry.request_delete("fake") == "pending"
    assert registry.state("fake") == models.PENDING


def test_a_delete_during_a_job_waits_for_the_result():
    model = _FakeModel(installed=True)
    registry = models.ModelRegistry(models=[model])
    registry.acquire("fake")
    assert registry.request_delete("fake") == "pending"
    assert model.deleted == 0, "the files went while the job still needed them"
    assert registry.release("fake", finished_ok=True) == ""
    assert model.deleted == 1
    assert registry.state("fake") == models.NOT_INSTALLED


def test_a_job_that_did_not_finish_keeps_the_model_and_says_so():
    model = _FakeModel(installed=True)
    registry = models.ModelRegistry(models=[model])
    registry.acquire("fake")
    registry.request_delete("fake")
    said = registry.release("fake", finished_ok=False)
    assert said == models.KEPT_TEXT
    assert model.deleted == 0
    assert registry.state("fake") == models.INSTALLED


def test_a_model_that_was_never_installed_cannot_be_held():
    registry = models.ModelRegistry(models=[_FakeModel(installed=False)])
    assert registry.acquire("fake") is False


def test_the_speech_row_quotes_the_size_that_will_really_arrive():
    """398 MB is what this download is. 129 MB is a different build of the model.

    A row that says 129 while 398 arrives teaches a user to distrust every other
    number the app shows them, so the figure is checked rather than trusted.
    """
    model = models.SupertonicModel()
    assert model.expected_mb >= 380, model.expected_mb
    assert "129" not in str(model.expected_mb)


# ---------------------------------------------------------------------- tts
def test_text_is_cut_into_pieces_and_nothing_is_lost():
    text = ("The first sentence is here. The second one follows it. "
            "A third sentence ends the paragraph.\n\nAnd a new paragraph after it.")
    found = tts.pieces(text)
    assert len(found) >= 4
    assert all(len(piece) <= tts.MAX_PIECE_CHARS for piece in found)
    joined = " ".join(found)
    for word in ("first", "second", "third", "paragraph"):
        assert word in joined


def test_a_very_long_sentence_is_broken_at_a_space():
    text = "word " * 400
    found = tts.pieces(text.strip())
    assert len(found) > 1
    assert all(len(piece) <= tts.MAX_PIECE_CHARS for piece in found)
    assert all(not piece.startswith(" ") for piece in found)


def test_empty_text_makes_no_pieces():
    assert tts.pieces("") == []
    assert tts.pieces("   \n\n ") == []


def test_samples_are_clipped_and_not_wrapped():
    assert tts._to_int16([0.0, 1.0, -1.0, 2.0, -2.0]) == [0, 32767, -32767, 32767, -32767]


def test_a_missing_model_is_named_as_a_missing_model():
    assert "Download Supertonic 3" in tts.MODEL_MISSING_TEXT
    assert "Model not found" in tts.MODEL_MISSING_TEXT


# ------------------------------------------------------------------- update
def test_versions_are_compared_by_number_not_by_looking_different():
    assert update.is_newer("1.2.0", "1.1.9") is True
    assert update.is_newer("1.1.0", "1.1.0") is False
    assert update.is_newer("1.10.0", "1.9.0") is True
    assert update.is_newer("v1.1.0", "1.1.0") is False
    assert update.is_newer("nonsense", "1.1.0") is False


# ---------------------------------------------------------------- shortcuts
def test_the_shortcut_list_is_one_list():
    text = shortcuts.as_text()
    for keys in ("Ctrl+Enter", "Ctrl+P", "Ctrl+S", "F1", "Alt+1"):
        assert keys in text, keys
    assert len(shortcuts.SHORTCUTS) >= 15


def test_every_say_call_uses_a_keyword_say_accepts():
    """A keyword say() does not take killed every automated run, silently.

    1.1 called say(..., speak=False) in seven places while say() took only
    focus_status.  The TypeError ended the automated run before it converted,
    and the exception handler then used the same keyword, so the process sat
    there with no error at all.  A blind user would have seen the same thing
    as the CI: nothing.
    """
    import ast
    import inspect

    from pdf_to_accessible_docx.gui import MainFrame
    from pdf_to_accessible_docx.pages import Page

    allowed = set(inspect.signature(MainFrame.say).parameters) - {"self"}
    assert "speak" in allowed
    assert "speak" in inspect.signature(Page.say).parameters
    assert inspect.signature(MainFrame.say).parameters["speak"].default is True

    offenders = []
    for path in sorted((ROOT / "pdf_to_accessible_docx").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr != "say":
                continue
            for keyword in node.keywords:
                if keyword.arg is not None and keyword.arg not in allowed:
                    offenders.append("%s:%d says %s=" % (path.name, node.lineno, keyword.arg))
    assert not offenders, offenders


def test_no_label_shows_or_speaks_a_mnemonic_ampersand():
    """A marker in a button's own text is read aloud as "and".

    The screen reader reads the control's text, not the name the app set, so
    "&Convert PDF  (Alt+1)" is heard as "and Convert PDF Alt+1".  The words
    stay, the shortcut stays beside them, the marker goes.
    """
    assert shortcuts.button_caption("&Convert\tCtrl+Enter") == "Convert  (Ctrl+Enter)"
    assert shortcuts.button_name("&Multiple PDF select\tCtrl+Shift+O") == "Multiple PDF select"
    # A literal ampersand in a file name still arrives as one ampersand.
    assert shortcuts.button_caption("Selected PDF: R&&D.pdf\tCtrl+O") == (
        "Selected PDF: R&D.pdf  (Ctrl+O)")
    assert shortcuts.button_name("Selected PDF: R&&D.pdf\tCtrl+O") == "Selected PDF: R&D.pdf"
    assert shortcuts.button_caption("Convert your &text") == "Convert your text"

    for label in ("&Convert PDF\tAlt+1", "&Open a PDF to convert\tCtrl+O", "&Delete Model"):
        assert "&" not in shortcuts.button_caption(label), label
        assert "&" not in shortcuts.button_name(label), label


# ------------------------------------------------------------------- speech
def test_the_models_waveform_is_flattened_before_it_is_written():
    """"Only 0-dimensional arrays can be converted to Python scalars".

    supertonic returns (1, samples): one channel wrapped in an extra
    dimension.  Iterating that gives rows, and a row is an array, so every
    sample conversion raised before a word was written.
    """
    numpy = __import__("pytest").importorskip("numpy")
    from pdf_to_accessible_docx.tts import _to_int16

    two_d = numpy.zeros((1, 4), dtype="float32")
    assert _to_int16(two_d) == [0, 0, 0, 0]
    assert len(_to_int16(numpy.array([[0.5, -0.5]]))) == 2
    assert _to_int16([0.0, 1.0, -1.0]) == [0, 32767, -32767]


def test_a_number_that_arrives_as_a_one_value_array_is_read_as_a_number():
    numpy = __import__("pytest").importorskip("numpy")
    from pdf_to_accessible_docx.tts import _one_number

    assert _one_number(numpy.array([44100])) == 44100.0
    assert _one_number(numpy.float32(0.5)) == 0.5
    assert _one_number(None, 3.0) == 3.0


def test_a_piece_of_audio_is_written_from_the_shape_the_model_returns(tmp_path):
    """The whole path, with the model's own return shape and no model."""
    numpy = __import__("pytest").importorskip("numpy")
    import wave

    from pdf_to_accessible_docx import tts

    class FakeModel:
        sample_rate = numpy.array([44100])  # a number, as an array

        def get_voice_style(self, voice_name=None):
            return object()

        def synthesize(self, text, voice_style=None, total_steps=8, speed=1.0, lang=None):
            return numpy.zeros((1, 441), dtype="float32"), numpy.float64(0.01)

    engine = tts.Engine()
    engine._tts = FakeModel()
    engine._styles["M1"] = object()
    out = tmp_path / "speech.wav"
    rendered = engine.render("one short line", out, voice="Meera", language="en")
    assert rendered.pieces == 1
    with wave.open(str(out), "rb") as handle:
        assert handle.getnframes() == 441, handle.getnframes()
        assert handle.getframerate() == 44100
