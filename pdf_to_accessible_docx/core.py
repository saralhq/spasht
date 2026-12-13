"""The conversion core: a PDF in, a checked .docx out.  No display, no GUI."""

from __future__ import annotations

import collections
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .blocks import build_elements, elements_to_markdown
from .docxwriter import build_docx
from .normalize import normalize_elements, normalize_text
from .textlayer import open_problem, page_count


class ConversionError(RuntimeError):
    """The PDF could not be turned into a document."""


@dataclass
class ConvertOptions:
    mode: str = "auto"          # auto | ocr | text
    dpi: int = 200          # measured: 300 reads conjuncts no better, see tools/dpi_experiment.py
    max_pages: int | None = None
    threads: int = 1            # one worker, one thread: 1 GB laptops
    keep_furniture: bool = False
    title: str | None = None
    lang: str = "hi-IN"
    font: str = "Nirmala UI"
    keep_md: str | None = None
    verbose: bool = False
    normalize: bool = True     # repair impossible Devanagari, flag doubtful words
    # The name of the language being checked, as the model calls it.  Empty when
    # the model does not name it, in which case the step says "Checking the text"
    # and no name is invented for it.
    language_name: str = ""


@dataclass
class ConvertResult:
    output_path: Path
    pages: int
    title: str
    report: dict = field(default_factory=dict)
    seconds: float = 0.0
    normalization: dict = field(default_factory=dict)

    def summary(self) -> str:
        r = self.report
        heads = ", ".join("Heading %d: %d" % (k, v) for k, v in sorted(r.get("headings", {}).items()))
        seen = r.get("languages_seen") or {}
        if len(seen) > 1:
            language = "Languages %s" % " and ".join(sorted(seen))
        else:
            language = "Language %s" % (r.get("language") or "unset")
        text = ("%d page%s. %s. %d list item%s. %d table%s. %s."
                % (self.pages, "" if self.pages == 1 else "s",
                   heads or "No headings found",
                   r.get("list_paragraphs", 0), "" if r.get("list_paragraphs") == 1 else "s",
                   r.get("tables", 0), "" if r.get("tables") == 1 else "s",
                   language))
        if r.get("title_from_document"):
            # The top line was promoted to the Word Title style, so it is not in
            # the heading count.  Without this the count just looks wrong.
            text += (" The largest line at the top was taken as the document title, "
                     "so it is not counted as a heading.")
        as_pictures = r.get("pages_as_pictures") or []
        if as_pictures:
            # Nothing is missing from the document, so this says where the page
            # is rather than that it failed: a page with no readable text is in
            # the file as the picture of the page.
            text += (" %d page%s %s in the document as a picture of the page: %s."
                     % (len(as_pictures), "" if len(as_pictures) == 1 else "s",
                        "is" if len(as_pictures) == 1 else "are",
                        ", ".join(str(page) for page in as_pictures)))
        # Only a document that has headings can have heading levels that were
        # guessed.  A PDF with a text layer and no headings at all used to be
        # told it had no text layer, which was both self-contradictory and false.
        if (r.get("headings") or {}) and not r.get("heading_levels_inferred", True):
            text += (" Heading levels could not be read from this PDF (there were no "
                     "font sizes to compare the headings with), so every heading is "
                     "level 1.")
        dropped = r.get("furniture_dropped") or 0
        if dropped:
            text += (" %d page header or footer block%s left out; turn on Keep page "
                     "headers and footers to keep them."
                     % (dropped, "" if dropped == 1 else "s"))
        return text


def convert_pdf(pdf_path, out_path, options=None, progress=None, cancel=None,
                engine=None) -> ConvertResult:
    """Convert one PDF.  progress(fraction_or_None, message) reports progress.

    Raises ConversionError when nothing readable was found, ConversionCancelled
    when cancel() returns True between pages.
    """
    from .engine import ConversionCancelled, IndraEngine

    opts = options or ConvertOptions()
    pdf_path = Path(pdf_path)
    out_path = Path(out_path)
    say = progress or (lambda fraction, message: None)
    started = time.time()

    if not pdf_path.exists():
        raise ConversionError("The file %s does not exist." % pdf_path.name)

    problem = open_problem(pdf_path)
    if problem:
        raise ConversionError(problem)

    total = page_count(pdf_path) or None
    if engine is None:
        engine = IndraEngine(threads=opts.threads, mode=opts.mode, dpi=opts.dpi,
                             furniture=opts.keep_furniture)

    say(0.01 if total else None, "Reading %s" % pdf_path.name)
    pages = []
    failed_pages = []
    try:
        for index, page in engine.iter_pages(pdf_path, max_pages=opts.max_pages):
            if cancel and cancel():
                raise ConversionCancelled("The conversion was cancelled.")
            if getattr(page, "source", "") == "error":
                failed_pages.append({"page": index + 1,
                                     "note": getattr(page, "note", "") or "no reason given"})
                say(None, "Page %d could not be read" % (index + 1))
            pages.append(page)
            done = index + 1
            fraction = (done / float(total)) * 0.85 if total else None
            say(fraction, "Read page %d of %s" % (done, total or "?"))
    except (ConversionCancelled, ConversionError):
        raise
    except Exception as exc:  # noqa: BLE001
        # The reader raises its own error types; a traceback is not something a
        # user can act on, and the CLI and the window should say the same thing.
        raise ConversionError(_read_problem(exc, pdf_path.name)) from exc

    if not pages:
        raise ConversionError("Nothing could be read from %s." % pdf_path.name)
    if failed_pages and len(failed_pages) == len(pages):
        raise ConversionError(
            "%s could not be read at all: every page failed. The reader said: %s"
            % (pdf_path.name, failed_pages[0]["note"]))

    say(0.9, "Building the Word document")
    elements = build_elements(pages, pdf_path, dpi=opts.dpi,
                              keep_furniture=opts.keep_furniture, verbose=opts.verbose)
    if not elements.elements:
        from .engine import models_present
        if not models_present():
            # The models can look installed and still be incomplete; blaming the
            # PDF for that sends the user looking at the wrong thing.
            raise ConversionError(
                "The OCR models are missing or incomplete, so nothing could be read "
                "from %s. Download them again from the Convert menu, Download OCR "
                "models." % pdf_path.name)
        raise ConversionError("The pages of %s held no readable text." % pdf_path.name)

    normalization = {}
    if opts.normalize:
        # A language's name is never written in this file.  It comes from the
        # model's own metadata, and when the model does not name it the step
        # simply does not name it either.
        if opts.language_name:
            say(0.92, "Checking the text in %s" % opts.language_name)
        else:
            say(0.92, "Checking the text")
        elements.elements, report_norm = normalize_elements(elements.elements)
        normalization = report_norm.as_dict()

    title = (opts.title or elements.title
             or (elements.headings_seen[0][1] if elements.headings_seen else pdf_path.stem))
    if opts.normalize:
        title = normalize_text(title)[0]
    try:
        build_docx(elements.elements, out_path, title, opts.lang, opts.font)
    except OSError as exc:
        raise ConversionError(_write_problem(exc, out_path)) from exc

    if opts.keep_md:
        keep_md = Path(opts.keep_md)
        keep_md.parent.mkdir(parents=True, exist_ok=True)
        keep_md.write_text(elements_to_markdown(elements.elements), encoding="utf-8")

    say(0.97, "Checking the Word file")
    report = verify_docx(out_path)
    report["body_size"] = elements.body_size
    report["heading_sizes"] = elements.heading_sizes
    report["furniture_dropped"] = elements.furniture_dropped
    report["failed_pages"] = failed_pages
    report["pages_as_pictures"] = elements.pages_as_pictures
    report["heading_levels_inferred"] = elements.heading_levels_inferred
    report["title_from_document"] = bool(elements.title)
    report["normalization"] = normalization
    say(1.0, "Finished")
    return ConvertResult(output_path=out_path, pages=len(pages), title=title,
                         report=report, seconds=round(time.time() - started, 1),
                         normalization=normalization)


def _read_problem(exc, name):
    """One sentence for a PDF the reader could not get through."""
    text = " ".join(str(exc).split())
    low = text.lower()
    if "password" in low:
        return ("%s is locked with a password. This app cannot open a "
                "password-protected PDF yet: open it in a PDF reader, save a copy "
                "without the password, and convert that one." % name)
    if any(word in low for word in ("not a pdf", "damaged", "corrupt", "cannot open",
                                    "unsupported", "invalid")):
        return ("%s could not be read as a PDF. It may be damaged or only partly "
                "downloaded: open it once in a PDF reader to check it, then try "
                "again." % name)
    return "%s could not be read. The reader said: %s" % (name, text[:200] or "no reason given")


def _write_problem(exc, out_path):
    """One sentence for a Word file that could not be written."""
    if isinstance(exc, PermissionError):
        return ("The Word file could not be written into %s: that folder is "
                "read-only or not yours to write, or the file is open in Word. "
                "Choose another folder with Change output folder (Ctrl+D), or "
                "close the file and try again." % Path(out_path).parent)
    if isinstance(exc, (FileExistsError, IsADirectoryError, NotADirectoryError)):
        return ("The Word file could not be written: something called %s is in the "
                "way. Choose another output folder with Change output folder "
                "(Ctrl+D)." % Path(out_path).name)
    return ("The Word file could not be written to %s: %s"
            % (out_path, " ".join(str(exc).split())[:200]))


def verify_docx(path) -> dict:
    """Read the .docx back and count the structure that a screen reader uses."""
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(path))
    headings = collections.Counter()
    list_paras = 0
    for p in doc.paragraphs:
        m = re.match(r"Heading (\d)", p.style.name)
        if m:
            headings[int(m.group(1))] += 1
        ppr = p._p.find(qn("w:pPr"))
        if ppr is not None and ppr.find(qn("w:numPr")) is not None:
            list_paras += 1

    tables = doc.tables
    cells = empty = header_rows = captions = 0
    for t in tables:
        for row in t.rows:
            for c in row.cells:
                cells += 1
                if not c.text.strip():
                    empty += 1
        trpr = t.rows[0]._tr.find(qn("w:trPr"))
        if trpr is not None and trpr.find(qn("w:tblHeader")) is not None:
            header_rows += 1
        if t._tbl.tblPr.find(qn("w:tblCaption")) is not None:
            captions += 1

    style_lang = None
    rpr = doc.styles["Normal"].element.find(qn("w:rPr"))
    if rpr is not None:
        el = rpr.find(qn("w:lang"))
        if el is not None:
            style_lang = el.get(qn("w:bidi")) or el.get(qn("w:val"))

    # What the runs really carry.  With language detection the style says one
    # thing and the paragraphs say another, and it is the paragraphs a screen
    # reader reads, so that is what the result must report.
    run_langs = collections.Counter()
    for p in doc.paragraphs:
        for run in p.runs:
            el = run._r.find(qn("w:rPr"))
            if el is None:
                continue
            el = el.find(qn("w:lang"))
            if el is None:
                continue
            value = el.get(qn("w:val"))
            if value:
                run_langs[value] += len(run.text or "")
    lang = run_langs.most_common(1)[0][0] if run_langs else style_lang

    heading_styles = set()
    for name in ("Heading 1", "Heading 2", "Heading 3"):
        try:
            heading_styles.add(doc.styles[name].name)
        except KeyError:
            pass

    return {
        "headings": dict(headings),
        "list_paragraphs": list_paras,
        "tables": len(tables),
        "table_cells": cells,
        "empty_cells": empty,
        "tables_with_header_row": header_rows,
        "tables_with_caption": captions,
        "title": doc.core_properties.title,
        "language": lang,
        "languages_seen": dict(run_langs),
        "heading_styles_defined": sorted(heading_styles),
    }
