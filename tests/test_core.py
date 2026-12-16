#!/usr/bin/env python3
"""Headless tests.  They convert real PDFs and read the .docx back.

Run with `pytest tests` or directly with `python tests/test_core.py`.
The OCR tests need the Indra models on disk; they download them on the first
run (about 89 MB) unless INDRA_OCR_MODEL_DIR points at a folder.
"""
from __future__ import annotations

import re
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pdf_to_accessible_docx import ConvertOptions, convert_pdf, verify_docx  # noqa: E402
from pdf_to_accessible_docx.blocks import split_list_block  # noqa: E402
from pdf_to_accessible_docx.util import has_marker, numbering_depth  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
DEVA = re.compile(r"[\u0900-\u097F]")


def _convert(name, **opts):
    out = Path(tempfile.mkdtemp()) / (name.replace(".pdf", "") + ".docx")
    result = convert_pdf(FIX / name, out, ConvertOptions(**opts))
    return result, out


def _xml(path, part="word/document.xml"):
    with zipfile.ZipFile(path) as z:
        return z.read(part).decode("utf-8")


def _text(path):
    from docx import Document

    doc = Document(str(path))
    body = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            body.extend(c.text for c in row.cells)
    return "\n".join(body)


# ---------------------------------------------------------------- unit tests
def test_markers_and_depth():
    assert has_marker("\u2022 item")
    assert has_marker("1. item")
    assert has_marker("(3) item")
    assert not has_marker("Just prose")
    assert numbering_depth("1. Intro") == 1
    assert numbering_depth("2.3 Detail") == 2
    assert numbering_depth("4.1.2 Deep") == 3
    assert numbering_depth("no number") is None


def test_confused_bullet_recovery():
    fmt, items, token = split_list_block(["D first point", "D second point", "D third point"])
    assert fmt == "bullet"
    assert token == "D"
    assert items == ["first point", "second point", "third point"]


# ------------------------------------------------------- real conversion tests
def test_english_structure():
    result, out = _convert("structured_en.pdf")
    r = result.report
    assert r["headings"].get(1, 0) >= 3, r["headings"]
    assert r["headings"].get(2, 0) >= 2, r["headings"]
    assert r["headings"].get(3, 0) >= 1, r["headings"]
    assert r["list_paragraphs"] >= 5, r
    assert r["tables"] == 1 and r["tables_with_header_row"] == 1, r
    assert r["tables_with_caption"] == 1, r
    assert r["language"] == "hi-IN"
    assert r["title"] == "Water Access in Rural Districts"


def test_english_docx_xml_is_real_structure():
    _, out = _convert("structured_en.pdf")
    document = _xml(out)
    styles = _xml(out, "word/styles.xml")
    numbering = _xml(out, "word/numbering.xml")
    # Real heading styles, defined and used.
    for level in (1, 2, 3):
        assert 'w:styleId="Heading%d"' % level in styles
        assert 'w:val="Heading%d"' % level in document
    # A real table, with a header row that repeats across pages.
    assert "<w:tbl>" in document
    assert "<w:tblHeader" in document
    assert "TableGrid" in document or "Table Grid" in styles
    # Real list numbering, with a numbering definition behind it.
    assert "<w:numPr>" in document
    assert "<w:abstractNum" in numbering
    # Document language is tagged, not just the font.
    assert 'w:val="hi-IN"' in styles


def test_hindi_scan_needs_ocr():
    result, out = _convert("hindi_scan.pdf")
    text = _text(out)
    assert DEVA.search(text), text[:200]
    assert len(DEVA.findall(text)) > 50
    assert result.report["headings"].get(1, 0) >= 2, result.report["headings"]
    assert result.report["list_paragraphs"] >= 3, result.report
    assert result.report["language"] == "hi-IN"


def test_hindi_legacy_layer_is_ocrd_not_copied():
    result, out = _convert("hindi_legacy.pdf")
    text = _text(out)
    assert DEVA.search(text)
    # The PDF's own text layer is legacy-font ASCII.  If it had been trusted,
    # the output would contain that ASCII instead of Devanagari.
    for legacy in ("Hkkjr", "fjiksVZ", "laj{k.k", "ifjp;"):
        assert legacy not in text, "the broken text layer was copied: %r" % legacy


def test_cleanup_pass_does_not_damage_correct_hindi():
    """The page is correct as drawn: ज्ञान and प्रेम must survive it.

    This is the check the whole cleanup pass is judged by.  The pass may repair
    what OCR broke, and it may list doubtful words, but a correct word has to
    come out the way it went in.
    """
    result, out = _convert("hindi_cleanup.pdf")
    text = _text(out)
    assert "\u091c\u094d\u091e\u093e\u0928" in text, text[:300]      # ज्ञान
    assert "\u092a\u094d\u0930\u0947\u092e" in text, text[:300]      # प्रेम
    # No vowel sign may be left sitting on a halant, and no danda may run
    # straight into the next word: those are the repairs that must always hold.
    assert not re.search(r"\u094d[\u093e-\u094c]", text), "a vowel sign is still on a halant"
    assert not re.search(r"\u0964[^\s\u0964\u0965]", text), "a danda is still touching a word"
    norm = result.report["normalization"]
    assert norm["lines_checked"] >= 3, norm


def test_cleanup_reports_what_it_did():
    result, _ = _convert("hindi_cleanup.pdf")
    norm = result.report["normalization"]
    assert "changes" in norm and "fixed" in norm
    assert norm["lines_checked"] >= 3


def test_cleanup_can_be_switched_off():
    result, out = _convert("hindi_cleanup.pdf", normalize=False)
    assert result.report["normalization"] == {}


def test_verify_reads_back_what_was_written():
    _, out = _convert("structured_en.pdf")
    report = verify_docx(out)
    assert report["heading_styles_defined"] == ["Heading 1", "Heading 2", "Heading 3"]
    assert report["tables_with_header_row"] == 1


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except AssertionError as exc:
                failures += 1
                print("FAIL", name, "-", exc)
    sys.exit(1 if failures else 0)


# --------------------------------------------------- two-column exercises
def test_matching_exercise_pairs_items_by_height():
    """The two halves of an exercise are paired by height, not by counting.

    On this page the answers are fewer than the words, and two of them run onto
    a second line.  Counting the cells pairs every word after the first
    difference with its neighbour's answer; the page itself says which answer
    stands beside which word, and that is what the table has to say too.
    """
    from docx import Document

    result, out = _convert("hindi_matching.pdf")
    doc = Document(str(out))
    assert len(doc.tables) == 1, [t._tbl.xml[:200] for t in doc.tables]
    rows = [[c.text.strip() for c in row.cells] for row in doc.tables[0].rows]
    assert len(doc.tables[0].columns) == 2
    # Eight words, eight rows: a word that ran onto a second line is still one
    # row, and no row is a piece of a word.
    assert len(rows) == 8, rows
    assert all(row[0].startswith("(") for row in rows), rows
    # The second line of the answer stands beside (ख) and belongs with it.
    assert "\u0928\u093f\u092e\u094d\u0928\u0932\u093f\u0916\u093f\u0924" in rows[1][0]   # निम्नलिखित
    assert "\u092a\u094d\u0930\u0936\u094d\u0928" in rows[1][0]                            # प्रश्न
    # An answer that ran onto a second line is still one answer.
    assert "\u0905\u0902\u0924\u093f\u092e" in rows[0][1]                                  # अंतिम
    assert "\u0905\u0930\u094d\u0925\u093e\u0924" in rows[0][1]                            # अर्थात
    # A word with nothing written beside it keeps a row of its own.
    assert rows[-1][1] == ""


def _line(x0, y0, x1, y1, text):
    return ((float(x0), float(y0), float(x1), float(y1)), text)


def test_items_beside_each_other_are_paired_and_skipped():
    from pdf_to_accessible_docx.blocks import exercise_rows

    lines = [_line(100, 100, 300, 140, "(\u0915) \u0936\u092c\u094d\u0926\u093e\u0930\u094d\u0925"),
             _line(100, 150, 300, 190, "(\u0916) \u0935\u0943\u0928\u094d\u0926"),
             _line(100, 200, 300, 240, "(\u0917) \u091c\u094d\u091e\u093e\u0928"),
             _line(700, 105, 900, 145, "[i] \u092c\u094b\u0927"),
             _line(700, 155, 900, 195, "[ii] \u0938\u092e\u0942\u0939")]
    rows = exercise_rows(lines)
    assert rows is not None
    assert [text for _h, text in rows[0]] == ["(\u0915) \u0936\u092c\u094d\u0926\u093e\u0930\u094d\u0925", "[i] \u092c\u094b\u0927"]
    assert [text for _h, text in rows[1]] == ["(\u0916) \u0935\u0943\u0928\u094d\u0926", "[ii] \u0938\u092e\u0942\u0939"]
    # Nothing stands beside the third word, so it keeps a row of its own
    # rather than being pushed onto its neighbour's answer.
    assert [text for _h, text in rows[2]] == ["(\u0917) \u091c\u094d\u091e\u093e\u0928", ""]


def test_page_text_across_the_columns_is_not_part_of_the_table():
    """A line that runs across both columns is the page's own text."""
    from pdf_to_accessible_docx.blocks import exercise_rows

    lines = [_line(100, 100, 300, 140, "(\u0915) \u0936\u092c\u094d\u0926\u093e\u0930\u094d\u0925"),
             _line(700, 100, 900, 140, "[i] \u092c\u094b\u0927"),
             _line(100, 160, 300, 200, "(\u0916) \u0935\u0943\u0928\u094d\u0926"),
             _line(700, 160, 900, 200, "[ii] \u0938\u092e\u0942\u0939"),
             _line(100, 300, 900, 340, "\u092f\u0939 \u092a\u0942\u0930\u0947 \u092a\u0928\u094d\u0928\u0947 \u0915\u0940 \u0932\u093f\u0916\u093e\u0935\u091f \u0939\u0948")]
    assert exercise_rows(lines) is None
    # And two columns of prose are not a table either, because neither half is
    # a list.
    prose = [_line(100, 100, 600, 140, "\u0907\u0938 \u092a\u093e\u0920 \u092e\u0947\u0902 \u0939\u092e \u0936\u092c\u094d\u0926\u094b\u0902 \u0915\u0947 \u0905\u0930\u094d\u0925"),
             _line(100, 150, 600, 190, "\u0938\u092e\u091d\u0947\u0902\u0917\u0947 \u0914\u0930 \u0909\u0926\u093e\u0939\u0930\u0923 \u0926\u0947\u0916\u0947\u0902\u0917\u0947"),
             _line(700, 100, 1200, 140, "\u092f\u0939\u093e\u0902 \u092a\u0930 \u0926\u0942\u0938\u0930\u093e \u0932\u0902\u092c\u093e \u0935\u093e\u0915\u094d\u092f \u0939\u0948"),
             _line(700, 150, 1200, 190, "\u0914\u0930 \u092f\u0939 \u0909\u0938\u0915\u0940 \u0905\u0917\u0932\u0940 \u092a\u0902\u0915\u094d\u0924\u093f \u0939\u0948")]
    assert exercise_rows(prose) is None
