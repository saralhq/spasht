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
