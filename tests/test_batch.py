#!/usr/bin/env python3
"""Tests for the fixes from the independent audit, without needing OCR.

These are the cheap ones: they check the decisions, not the reading of a page,
so they run in a second and do not download anything.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pdf_to_accessible_docx.blocks import CAPTION_RE, MAX_CAPTION_CHARS, _mark_captions
from pdf_to_accessible_docx.core import ConvertResult, _read_problem, _write_problem
from pdf_to_accessible_docx.engine import _dir_size_mb
from pdf_to_accessible_docx.engine import folder_has_models
from pdf_to_accessible_docx.tts import speech_error
from pdf_to_accessible_docx.util import unique_output_names


def _tmp():
    return Path(tempfile.mkdtemp())


# --------------------------------------------------------------- output names
def test_two_files_with_one_name_get_two_names():
    folder = _tmp()
    inputs = [Path("/a/report.pdf"), Path("/b/report.pdf")]
    rows = unique_output_names(inputs, folder)
    names = [out.name for _path, out, _reason in rows]
    assert len(set(names)) == 2, names
    assert all(name.endswith(".docx") for name in names)
    # the folder they came from is used first, because the list shows it
    assert names[0] == "report - a.docx", names
    assert names[1] == "report - b.docx", names
    assert "another PDF in the list" in rows[0][2], rows[0][2]


def test_a_name_already_in_the_folder_says_so():
    folder = _tmp()
    (folder / "normal.docx").write_bytes(b"the user's own file")
    rows = unique_output_names([Path("/x/normal.pdf")], folder)
    _path, out, reason = rows[0]
    assert out.name == "normal (2).docx", out.name
    assert "already in the output folder" in reason, reason
    assert "same name" not in reason, reason


def test_an_existing_document_is_never_replaced():
    folder = _tmp()
    (folder / "report.docx").write_text("a document the user already had", encoding="utf-8")
    rows = unique_output_names([Path("/x/report.pdf")], folder)
    out = rows[0][1]
    assert out.name == "report (2).docx", out.name
    assert (folder / "report.docx").read_text(encoding="utf-8") == "a document the user already had"


def test_a_plain_name_is_left_alone():
    folder = _tmp()
    rows = unique_output_names([Path("/x/notes.pdf")], folder)
    assert rows[0][1].name == "notes.docx"
    assert rows[0][2] is None


# ------------------------------------------------------------------- captions
def test_a_sentence_about_a_table_is_not_a_caption():
    for sentence in ("Table 1 lists the results for every group.",
                     "Figure 3 shows the same trend in Hindi.",
                     "Table 2 is discussed in the next section."):
        assert not CAPTION_RE.match(sentence), sentence


def test_a_real_caption_label_is_a_caption():
    for caption in ("Table 1: results", "Table 2 - enrolment", "Figure 3.",
                    "तालिका 1: परिणाम", "Table 4"):
        assert CAPTION_RE.match(caption), caption


def test_a_long_paragraph_is_never_a_caption():
    long_text = "Table 1: " + ("x " * MAX_CAPTION_CHARS)
    assert len(long_text) > MAX_CAPTION_CHARS
    elements = [("para", long_text), ("table", [[(True, "a")]])]
    _mark_captions(elements)
    assert elements[0][0] == "para"


def test_the_caption_after_the_table_wins_over_a_sentence_before_it():
    elements = [
        ("para", "Table 1: something that follows the table"),
        ("table", [[(True, "h")], [(False, "v")]]),
    ]
    _mark_captions(elements)
    assert elements[0][0] == "caption"

    elements = [
        ("para", "Table 1: the table that follows"),
        ("table", [[(True, "h")]]),
        ("caption", "Table 1: the real caption"),
    ]
    _mark_captions(elements)
    assert elements[0][0] == "para", "a table that has its own caption keeps it"
    assert elements[2][0] == "caption"


# --------------------------------------------------------------------- sizes
def test_the_model_size_is_counted_once():
    cache = _tmp()
    blobs = cache / "blobs"
    blobs.mkdir()
    (blobs / "one").write_bytes(b"x" * 1_000_000)
    snapshots = cache / "snapshots" / "abc"
    snapshots.mkdir(parents=True)
    (snapshots / "det.onnx").write_bytes(b"x" * 1_000_000)
    # The library keeps the same bytes twice: blobs, and the snapshot's copy.
    assert _dir_size_mb(cache) == 1.0, _dir_size_mb(cache)


# ------------------------------------------------------------------ messages
def test_every_error_sentence_says_what_to_do():
    assert "password" in _read_problem(RuntimeError("PDF is password protected"), "a.pdf").lower()
    assert "open it in a PDF reader" in _read_problem(RuntimeError("password"), "a.pdf")
    damaged = _read_problem(RuntimeError("not a PDF, damaged header"), "b.pdf")
    assert "damaged" in damaged and "PDF reader" in damaged
    readonly = _write_problem(PermissionError(13, "Permission denied"), Path("/x/out.docx"))
    assert "read-only" in readonly and "Ctrl+D" in readonly
    in_the_way = _write_problem(FileExistsError(17, "File exists"), Path("/x/out.docx"))
    assert "in the way" in in_the_way and "Ctrl+D" in in_the_way


def test_a_speech_failure_is_a_sentence_not_a_com_tuple():
    said = speech_error((-2147200966, None, (None, None, None, 0, None)))
    assert "audio device" in said and "headphones" in said, said
    assert "None" not in said and "2147200966" not in said, said
    other = speech_error(RuntimeError("disk full"))
    assert "disk full" in other and "try again" in other, other


def test_the_result_says_how_many_headers_were_left_out():
    result = ConvertResult(output_path=Path("/x/a.docx"), pages=1, title="t",
                           report={"furniture_dropped": 3, "language": "hi-IN"})
    assert "3 page header or footer blocks left out" in result.summary()
    quiet = ConvertResult(output_path=Path("/x/a.docx"), pages=1, title="t",
                          report={"furniture_dropped": 0, "language": "hi-IN"})
    assert "left out" not in quiet.summary()


# ------------------------------------------------------------------- document
def test_a_table_without_header_cells_is_not_marked_as_a_header_row():
    from docx import Document
    from docx.oxml.ns import qn

    from pdf_to_accessible_docx.docxwriter import build_docx

    out = _tmp() / "t.docx"
    rows = [[(False, "78"), (False, "91")], [(False, "12"), (False, "14")]]
    build_docx([("table", rows)], out, "t", lang="en-US")
    table = Document(str(out)).tables[0]
    trpr = table.rows[0]._tr.find(qn("w:trPr"))
    assert trpr is None or trpr.find(qn("w:tblHeader")) is None, "a data row was marked as a header"

    out2 = _tmp() / "t2.docx"
    build_docx([("table", [[(True, "Name"), (True, "Mark")], [(False, "Asha"), (False, "78")]])],
               out2, "t", lang="en-US")
    table2 = Document(str(out2)).tables[0]
    trpr2 = table2.rows[0]._tr.find(qn("w:trPr"))
    assert trpr2 is not None and trpr2.find(qn("w:tblHeader")) is not None


def test_detect_tags_each_paragraph_in_its_own_language():
    from docx import Document
    from docx.oxml.ns import qn

    from pdf_to_accessible_docx.docxwriter import build_docx

    out = _tmp() / "lang.docx"
    build_docx([("para", "This sentence is English."),
                ("para", "यह वाक्य हिंदी में है।")], out, "t", lang="detect")
    doc = Document(str(out))
    tags = []
    for paragraph in doc.paragraphs:
        for run in paragraph.runs:
            lang = run._r.find(qn("w:rPr"))
            tag = None
            if lang is not None:
                el = lang.find(qn("w:lang"))
                if el is not None:
                    tag = el.get(qn("w:val"))
            tags.append((run.text[:12], tag))
    assert tags[0][1] == "en-US", tags
    assert tags[1][1] == "hi-IN", tags
    # "detect" is a choice, never a language written into the file
    import zipfile
    with zipfile.ZipFile(out) as zf:
        xml = zf.read("word/document.xml").decode("utf-8")
        styles = zf.read("word/styles.xml").decode("utf-8")
    assert "detect" not in xml and "detect" not in styles, "the word detect was written as a language"


def test_a_progress_window_that_is_already_closed_does_not_raise():
    from pdf_to_accessible_docx.gui_helpers import step_dialog

    class Closed:
        def step(self, text, fraction=None):
            raise RuntimeError("wrapped C/C++ object of type ProgressDialog has been deleted")

    step_dialog(Closed(), "Read page 2 of 200")  # must not raise

    class Open:
        def __init__(self):
            self.seen = []

        def step(self, text, fraction=None):
            self.seen.append((text, fraction))

    open_dialog = Open()
    step_dialog(open_dialog, "Read page 2 of 200", 0.4)
    assert open_dialog.seen == [("Read page 2 of 200", 0.4)]


def test_the_reported_language_is_the_one_the_text_carries():

    from pdf_to_accessible_docx.core import verify_docx
    from pdf_to_accessible_docx.docxwriter import build_docx

    out = _tmp() / "mixed.docx"
    build_docx([("para", "This is an English sentence with more words in it."),
                ("para", "यह हिंदी में लिखा एक छोटा वाक्य है।")], out, "t", lang="detect")
    report = verify_docx(out)
    assert report["languages_seen"].get("en-US"), report["languages_seen"]
    assert report["languages_seen"].get("hi-IN"), report["languages_seen"]
    assert report["language"] == "en-US", report["language"]

    result = ConvertResult(output_path=out, pages=1, title="t", report=report)
    assert "Languages en-US and hi-IN" in result.summary(), result.summary()


def test_audio_that_never_finishes_still_answers():
    from pdf_to_accessible_docx.gui_helpers import bounded_answer

    said = []

    def start(_done):
        pass  # never finishes: a SAPI call blocking on a machine with no device

    bounded_answer(start, said.append, seconds=90)
    assert len(said) == 1, said
    assert "Still writing after 90 seconds" in said[0], said


def test_audio_that_finishes_answers_once():
    from pdf_to_accessible_docx.gui_helpers import bounded_answer

    said = []
    late = []

    def start(done):
        done("Saved the audio to /x/a.wav")

    bounded_answer(start, said.append, seconds=90, call_later=lambda ms, fn, *a: late.append(fn))
    import time
    for _ in range(50):
        if said:
            break
        time.sleep(0.02)
    assert said == ["Saved the audio to /x/a.wav"], said
    for fn in late:  # the timeout must not add a second sentence
        fn()
    assert len(said) == 1, said


def test_a_failure_does_not_say_the_file_name_twice():
    # what the window does with a failed file: prefix the name only when the
    # sentence does not already carry it
    failed = [("zero.pdf", "zero.pdf could not be opened as a PDF. Open it in a reader.")]
    joined = "; ".join(error if name in error else "%s: %s" % (name, error)
                       for name, error in failed)
    assert joined.count("zero.pdf") == 1, joined


def test_a_control_character_does_not_kill_the_conversion():
    from docx import Document

    from pdf_to_accessible_docx.docxwriter import build_docx
    from pdf_to_accessible_docx.util import xml_safe

    assert xml_safe("a\x00b\x07c\nok") == "abc\nok"
    out = _tmp() / "control.docx"
    build_docx([("para", "before\x00after"), ("heading", 1, "head\x0ber")], out, "t")
    text = "\n".join(p.text for p in Document(str(out)).paragraphs)
    assert "beforeafter" in text, text
    assert "header" in text, text


def test_a_page_the_reader_could_not_read_is_never_announced_in_the_document():
    """The document must never tell the reader a page failed.

    The page's own content is kept instead, and a page that is only a picture is
    in the file as that picture.  The old behaviour wrote a note into the
    document saying the page could not be read, which is exactly what the app
    promises never to say.
    """
    from pdf_to_accessible_docx.blocks import build_elements

    class Page:
        def __init__(self, source="ocr", note="", blocks=None, markdown=""):
            self.source = source
            self.note = note
            self.blocks = blocks or []
            self.markdown = markdown

    pages = [
        Page(blocks=[{"label": "Text", "text": "page one", "bbox": None}]),
        Page(source="error", note="the page could not be rendered", markdown="page two text"),
        Page(blocks=[{"label": "Text", "text": "page three", "bbox": None}]),
    ]
    out = build_elements(pages, Path("nothing.pdf"))
    assert not [el for el in out.elements if el[0] == "note"], out.elements
    said = " ".join(str(el[-1]) for el in out.elements)
    assert "could not be read" not in said, said
    assert "page one" in said and "page three" in said, out.elements
    assert "page two text" in said, out.elements


def test_the_result_says_where_a_page_without_text_is_in_the_document():
    result = ConvertResult(output_path=Path("/x/a.docx"), pages=3, title="t",
                           report={"pages_as_pictures": [2], "language": "hi-IN"})
    said = result.summary()
    assert "1 page is in the document as a picture of the page: 2" in said, said
    assert "could not be read" not in said, said


def test_the_result_says_when_heading_levels_were_a_guess():
    result = ConvertResult(output_path=Path("/x/a.docx"), pages=1, title="t",
                           report={"headings": {1: 3}, "heading_levels_inferred": False,
                                   "language": "hi-IN"})
    said = result.summary()
    assert "every heading is level 1" in said, said
    assert "do not stand in a hierarchy" in said, said
    assert "text layer" not in said, said


def test_a_pdf_with_no_headings_is_not_told_it_has_no_text_layer():
    # A PDF with a perfectly good text layer but no headings reported "No
    # headings found ... it has no text layer to compare sizes with": the
    # sentence contradicted itself and the reason was false.
    result = ConvertResult(output_path=Path("/x/a.docx"), pages=2, title="t",
                           report={"headings": {}, "heading_levels_inferred": False,
                                   "language": "en-US"})
    said = result.summary()
    assert "No headings found" in said, said
    assert "text layer" not in said, said
    assert "could not be read" not in said, said
    assert "level 1" not in said, said


def test_a_model_folder_is_only_usable_when_it_is_complete():
    folder = _tmp()
    for name in ("det.onnx", "meta.json", "rec_cjk.onnx"):
        (folder / name).write_bytes(b"x")
    assert not folder_has_models(folder), "order.onnx missing must not count as usable"
    (folder / "order.onnx").write_bytes(b"x")
    assert folder_has_models(folder)
    (folder / "rec_cjk.onnx").unlink()
    assert not folder_has_models(folder), "no recogniser must not count as usable"


def test_a_table_wider_than_word_allows_is_capped():
    from docx import Document

    from pdf_to_accessible_docx.docxwriter import MAX_TABLE_COLUMNS, build_docx

    out = _tmp() / "wide.docx"
    rows = [[(False, str(n)) for n in range(70)]]
    build_docx([("table", rows)], out, "t")
    table = Document(str(out)).tables[0]
    assert len(table.columns) == MAX_TABLE_COLUMNS, len(table.columns)


def test_settings_that_are_not_a_mapping_are_ignored():
    from pdf_to_accessible_docx import paths, settings

    folder = _tmp()
    (folder / "settings.json").write_text("[1, 2, 3]", encoding="utf-8")
    original, original_legacy = paths.settings_path, paths.legacy_settings_path
    try:
        paths.settings_path = lambda: folder / "settings.json"
        paths.legacy_settings_path = lambda: folder / "no-legacy-here.json"
        loaded = settings.load_settings()
    finally:
        paths.settings_path, paths.legacy_settings_path = original, original_legacy
    assert loaded == {}, loaded


def test_settings_are_written_atomically():
    from pdf_to_accessible_docx import paths, settings

    folder = _tmp()
    original = paths.settings_path
    try:
        paths.settings_path = lambda: folder / "settings.json"
        settings.save_settings({"output_dir": str(folder), "lang": "detect"})
    finally:
        paths.settings_path = original
    written = json.loads((folder / "settings.json").read_text(encoding="utf-8"))
    assert written["lang"] == "detect"
    assert not (folder / "settings.json.tmp").exists(), "the temporary file was left behind"


def test_save_wav_refuses_a_machine_with_no_audio_device():
    from pdf_to_accessible_docx import tts

    speaker = tts.SapiSpeaker.__new__(tts.SapiSpeaker)  # no COM, no Windows needed
    original = tts.audio_output_devices
    tts.audio_output_devices = lambda: 0
    try:
        try:
            speaker.save_wav("hello", Path("/tmp/never-written.wav"))
        except tts.SpeechError as exc:
            assert "no audio output device" in str(exc), str(exc)
            assert "Word file itself is fine" in str(exc), str(exc)
        else:
            raise AssertionError("a machine with no device must be refused at once")
    finally:
        tts.audio_output_devices = original


def test_a_render_that_never_finishes_is_abandoned_and_cleaned_up():
    import time

    from pdf_to_accessible_docx import tts

    folder = _tmp()
    target = folder / "half.wav"
    target.write_bytes(b"half a file")
    started = time.time()
    try:
        tts.run_with_deadline(lambda: time.sleep(30), 0.2, target)
    except tts.SpeechError as exc:
        assert "did not finish" in str(exc), str(exc)
    else:
        raise AssertionError("a call that never returns must be abandoned")
    assert time.time() - started < 5, "the deadline did not fire promptly"
    assert not target.exists(), "a half-written file was left behind"


def test_a_speech_error_keeps_its_own_sentence():
    from pdf_to_accessible_docx import tts

    assert tts.speech_error(tts.SpeechError("no device here")) == "no device here"


def test_the_save_deadline_grows_with_the_document():
    from pdf_to_accessible_docx import tts

    short = tts.save_deadline("a" * 1000)
    long = tts.save_deadline("a" * 200000)
    assert short >= 120, short
    assert long > short, (short, long)
    assert long <= 1800, long


class _Page:
    """Just enough of a reader page for the heading-level pass."""

    source = "ocr"

    def __init__(self, blocks):
        self.blocks = blocks


def _block(label, text, top, height=40.0):
    return {"label": label, "text": text, "bbox": [0.0, float(top), 100.0, float(top + height)]}


def test_section_numbers_are_read_in_devanagari_too():
    from pdf_to_accessible_docx.util import numbering_depth

    assert numbering_depth("\u0967. \u092a\u0930\u093f\u091a\u092f") == 1
    assert numbering_depth("\u0968.\u0967 \u0928\u0932\u0915\u0942\u092a") == 2
    assert numbering_depth("\u0969.\u0967.\u0968 x") == 3
    assert numbering_depth("no number here") is None


def test_numbering_gives_the_hierarchy_a_scan_cannot_show_any_other_way():
    from pdf_to_accessible_docx.blocks import _levels_from_numbering

    blocks = [(0, 0, "\u0967. \u092a\u0930\u093f\u091a\u092f", 40.0),
              (0, 1, "\u0967.\u0967 \u092a\u093e\u0928\u0940", 40.0),
              (0, 2, "\u0968. \u0928\u0924\u0940\u091c\u0947", 40.0)]
    assert _levels_from_numbering(blocks) == [1, 2, 1]


def test_one_numbering_depth_is_not_a_hierarchy():
    from pdf_to_accessible_docx.blocks import _levels_from_numbering

    blocks = [(0, 0, "1. Introduction", 40.0), (0, 1, "2. Results", 40.0)]
    assert _levels_from_numbering(blocks) is None, "every heading at depth 1 is flat"


def test_one_numbered_heading_does_not_restructure_the_document():
    from pdf_to_accessible_docx.blocks import _levels_from_numbering

    blocks = [(0, 0, "1. Introduction", 40.0),
              (0, 1, "Background", 40.0),
              (0, 2, "Objectives", 40.0),
              (0, 3, "Scope", 40.0)]
    assert _levels_from_numbering(blocks) is None, "one numbered heading is not a hierarchy"


def test_two_numbered_depths_are_enough_and_leave_the_rest_to_be_filled():
    from pdf_to_accessible_docx.blocks import _levels_from_numbering

    blocks = [(0, 0, "1. Introduction", 40.0),
              (0, 1, "Background", 40.0),
              (0, 2, "1.1 Detail", 40.0)]
    assert _levels_from_numbering(blocks) == [1, None, 2]


def test_near_equal_sizes_count_as_one_level_and_clear_ones_do_not():
    from pdf_to_accessible_docx.blocks import _cluster

    assert _cluster([18.0, 17.8, 14.0, 13.9, 12.0], 0.04) == [18.0, 14.0, 12.0]
    # 37.3 and 33.0 are within 12% of each other, so they are one level; the
    # 44.8 heading is 17% above them and stays a level of its own.
    assert _cluster([37.3, 44.8, 33.0], 0.12) == [44.8, 37.3]


def test_the_pdf_outline_decides_the_levels_when_it_has_one():
    from pdf_to_accessible_docx import blocks as blocks_mod

    page = _Page([_block("Section-Header", "Introduction", 100),
                  _block("Section-Header", "Background", 200),
                  _block("Section-Header", "Results", 300)])
    original = blocks_mod.pdf_outline
    blocks_mod.pdf_outline = lambda _path: [("Introduction", 1), ("Background", 2),
                                            ("Results", 1)]
    try:
        levels, _body, _sizes, _title, inferred, source = blocks_mod._heading_levels(
            [page], "no-such-file.pdf", 200, False)
    finally:
        blocks_mod.pdf_outline = original
    assert levels == {(0, 0): 1, (0, 1): 2, (0, 2): 1}, levels
    assert inferred is True
    assert source == "the PDF outline"


def test_with_no_signal_at_all_the_headings_stay_flat_and_say_so():
    from pdf_to_accessible_docx.blocks import _heading_levels

    page = _Page([_block("Section-Header", "Introduction", 100, 40.0),
                  _block("Section-Header", "Background", 200, 40.0)])
    levels, _body, _sizes, _title, inferred, _source = _heading_levels(
        [page], "no-such-file.pdf", 200, False)
    assert levels == {(0, 0): 1, (0, 1): 1}, levels
    assert inferred is False, "nothing was read, so the levels must not be claimed"


def test_the_model_prompt_keeps_its_paragraphs_and_its_question():
    from pdf_to_accessible_docx.gui_helpers import model_prompt

    said = model_prompt(89)
    assert said.count("\n\n") == 5, said.count("\n\n")
    assert said.endswith("Download them now?"), repr(said[-40:])
    assert "cannot be interrupted" in said
    assert "\u0926\u092c\u093e\u090f\u0902\u0964\n\nDownload them now?" in said, "the question must have its own paragraph"


def test_the_summary_says_when_the_top_line_became_the_title():
    result = ConvertResult(output_path=Path("/x/a.docx"), pages=1, title="t",
                           report={"headings": {1: 2}, "title_from_document": True,
                                   "language": "hi-IN"})
    said = result.summary()
    assert "largest line at the top was taken as the document title" in said, said
    assert "Heading 1: 2" in said, said


def test_a_summary_with_no_title_element_says_nothing_about_one():
    result = ConvertResult(output_path=Path("/x/a.docx"), pages=1, title="t",
                           report={"headings": {1: 3}, "title_from_document": False,
                                   "language": "hi-IN"})
    assert "document title" not in result.summary()


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        try:
            fn()
        except AssertionError as exc:
            failures += 1
            print("FAIL %s: %s" % (name, exc))
        else:
            print("ok   %s" % name)
    print("\n%d failure(s)" % failures)
    sys.exit(1 if failures else 0)
