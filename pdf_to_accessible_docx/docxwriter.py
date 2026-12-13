"""Write the elements out as a real Word document.

Everything a screen reader needs is written as real Word structure, never as
visual imitation: Heading 1/2/3 paragraph styles (so NVDA, JAWS and Narrator
announce "heading level 2" and the navigation pane works), real w:tbl tables
with a marked, repeating header row and a table caption, and real w:numPr list
numbering (so the reader says "list, 3 items").
"""

from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt

from .util import xml_safe

HEADING_SIZES = {1: 18, 2: 14, 3: 12}
BODY_SIZE = 11
TABLE_SIZE = 10.5


def _set_run_fonts(rpr, font_name, size_pt=None, bold=None):
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(attr), font_name)
    if size_pt:
        for tag in ("w:sz", "w:szCs"):
            el = rpr.find(qn(tag))
            if el is None:
                el = rpr.makeelement(qn(tag), {})
                rpr.append(el)
            el.set(qn("w:val"), str(int(round(size_pt * 2))))
    if bold is not None:
        for tag in ("w:b", "w:bCs"):
            el = rpr.find(qn(tag))
            if el is None:
                el = rpr.makeelement(qn(tag), {})
                rpr.append(el)
            el.set(qn("w:val"), "1" if bold else "0")


# Word refuses more than 63 columns in a table.
MAX_TABLE_COLUMNS = 63
# A picture is never written wider than the text column of a Letter page with
# one-inch margins, however wide it was on the PDF page.
MAX_IMAGE_WIDTH_PT = 468.0


def _set_language(rpr, lang):
    el = rpr.find(qn("w:lang"))
    if el is None:
        el = rpr.makeelement(qn("w:lang"), {})
        rpr.append(el)
    el.set(qn("w:val"), lang)
    el.set(qn("w:eastAsia"), lang)
    el.set(qn("w:bidi"), lang)


def _new_numbering_id(doc, fmt, start=1):
    """A fresh list definition, so every list restarts at its own first number."""
    numbering = doc.part.numbering_part.element
    wanted = "bullet" if fmt == "bullet" else "decimal"
    abstract_id = None
    for an in numbering.findall(qn("w:abstractNum")):
        lvl = an.find(qn("w:lvl"))
        if lvl is None:
            continue
        numfmt = lvl.find(qn("w:numFmt"))
        if numfmt is not None and numfmt.get(qn("w:val")) == wanted:
            abstract_id = an.get(qn("w:abstractNumId"))
            break
    if abstract_id is None:
        return None
    ids = [int(n.get(qn("w:numId"))) for n in numbering.findall(qn("w:num"))]
    num_id = (max(ids) + 1) if ids else 1
    num = numbering.makeelement(qn("w:num"), {qn("w:numId"): str(num_id)})
    num.append(num.makeelement(qn("w:abstractNumId"), {qn("w:val"): abstract_id}))
    if fmt != "bullet":
        override = num.makeelement(qn("w:lvlOverride"), {qn("w:ilvl"): "0"})
        override.append(override.makeelement(qn("w:startOverride"),
                                             {qn("w:val"): str(max(1, start))}))
        num.append(override)
    numbering.append(num)
    return num_id


def _apply_numpr(paragraph, num_id, level=0):
    ppr = paragraph._p.get_or_add_pPr()
    numpr = ppr.find(qn("w:numPr"))
    if numpr is None:
        numpr = ppr.makeelement(qn("w:numPr"), {})
        ppr.insert(0, numpr)
    numpr.append(numpr.makeelement(qn("w:ilvl"), {qn("w:val"): str(level)}))
    numpr.append(numpr.makeelement(qn("w:numId"), {qn("w:val"): str(num_id)}))


def _mark_header_row(table):
    trpr = table.rows[0]._tr.get_or_add_trPr()
    trpr.append(trpr.makeelement(qn("w:tblHeader"), {qn("w:val"): "true"}))


DEVA = re.compile(r"[\u0900-\u097F]")


def _lang_for(text, fallback):
    """The language to tag this run with, when the user asked for detection."""
    if fallback != "detect":
        return fallback
    return "hi-IN" if DEVA.search(text or "") else "en-US"


def _tag_each_run(doc, fallback):
    """Give every run the language of the text in it, and the file a dominant one.

    A screen reader switches voice on the language of the run: an English
    sentence tagged hi-IN is read by a Hindi voice, which for a blind reader is
    not a cosmetic problem but the difference between understandable and not.
    """
    counts = {}
    runs = []
    for paragraph in doc.paragraphs:
        runs.extend(paragraph.runs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    runs.extend(paragraph.runs)
    for run in runs:
        language = _lang_for(run.text, fallback)
        counts[language] = counts.get(language, 0) + len(run.text or "")
        _set_language(run._r.get_or_add_rPr(), language)
    dominant = max(counts, key=counts.get) if counts else "hi-IN"
    _set_document_language(doc, dominant)
    doc.core_properties.language = dominant
    return dominant


def _set_table_caption(table, caption):
    """w:tblCaption / w:tblDescription: what Word's accessibility checker wants."""
    if not caption:
        return
    tblpr = table._tbl.tblPr
    for tag, value in (("w:tblCaption", caption), ("w:tblDescription", caption)):
        el = tblpr.find(qn(tag))
        if el is None:
            el = tblpr.makeelement(qn(tag), {})
            tblpr.append(el)
        el.set(qn("w:val"), value[:255])


def _set_document_language(doc, lang):
    """Write the language into docDefaults too, so the whole file is tagged."""
    styles_el = doc.styles.element
    rpr_default = styles_el.find(qn("w:docDefaults") + "/" + qn("w:rPrDefault"))
    if rpr_default is None:
        return
    rpr = rpr_default.find(qn("w:rPr"))
    if rpr is None:
        return
    _set_language(rpr, lang)


def _element_text(el):
    """Everything an element holds, as one plain string.

    Used when an element cannot be written as what it is: the words still reach
    the reader even when the structure cannot be built.
    """
    kind = el[0]
    if kind in ("title", "para", "note", "caption"):
        return el[-1]
    if kind == "heading":
        return el[2]
    if kind == "list":
        return "\n".join(el[2])
    if kind == "image":
        return el[4]
    if kind == "table":
        return "\n".join(" | ".join(cell[1] for cell in row) for row in el[1])
    return ""


def _write_element(doc, el, position, elements, pending_caption, safe, font):
    """Write one element and return the caption still waiting for its table."""
    kind = el[0]
    if kind == "title":
        doc.add_paragraph(safe(el[1]), style="Title")
        pending_caption = None
    elif kind == "heading":
        doc.add_heading(safe(el[2]), level=el[1])
        pending_caption = None
    elif kind == "para":
        doc.add_paragraph(safe(el[1]))
        pending_caption = None
    elif kind == "note":
        note = doc.add_paragraph()
        note.add_run(safe(el[1])).italic = True
        pending_caption = None
    elif kind == "caption":
        p = doc.add_paragraph()
        p.add_run(safe(el[1])).italic = True
        pending_caption = el[1]
    elif kind == "list":
        fmt, items = el[1], el[2]
        start = 1
        if fmt == "number":
            m = re.match(r"^\(?(\d{1,3})[.)]", items[0]) if items else None
            if m:
                start = int(m.group(1))
            items = [re.sub(r"^\(?\d{1,3}[.)]\s*", "", it) for it in items]
        num_id = _new_numbering_id(doc, fmt, start)
        style = "List Bullet" if fmt == "bullet" else "List Number"
        for text in items:
            p = doc.add_paragraph(style=style)
            p.add_run(safe(text))
            if num_id is not None:
                _apply_numpr(p, num_id)
        pending_caption = None
    elif kind == "image":
        # The picture itself, with alt text saying where it came from: without
        # alt text Word's accessibility checker flags the document and a screen
        # reader says only "graphic".
        path, width_pt, alt = el[1], el[2], el[4]
        paragraph = doc.add_paragraph()
        run = paragraph.add_run()
        shape = run.add_picture(str(path), width=Pt(min(width_pt, MAX_IMAGE_WIDTH_PT)))
        docpr = shape._inline.docPr
        docpr.set("descr", safe(alt))
        docpr.set("title", safe(alt))
    elif kind == "table":
        rows = el[1]
        ncols = min(MAX_TABLE_COLUMNS, max(len(r) for r in rows))
        table = doc.add_table(rows=len(rows), cols=ncols)
        table.style = "Table Grid"
        for i, row in enumerate(rows):
            for j in range(ncols):
                cell = table.cell(i, j)
                cell.text = ""
                text = row[j][1] if j < len(row) else ""
                run = cell.paragraphs[0].add_run(safe(text))
                # A row can be shorter than the widest row: Indra writes one
                # <td> for a cell that spans several columns, so a table with a
                # merged header row has fewer cells in that row than below it.
                if i == 0 and j < len(row) and row[j][0]:
                    run.bold = True
                _set_run_fonts(run._r.get_or_add_rPr(), font, TABLE_SIZE)
        # A header row only when Indra really called those cells th.  Marking
        # a data row as a header makes Word repeat it on every page and tells
        # a screen reader those numbers are the column names.
        if rows and all(cell[0] for cell in rows[0]):
            _mark_header_row(table)
        caption = pending_caption
        if not caption and position + 1 < len(elements) and elements[position + 1][0] == "caption":
            caption = elements[position + 1][1]
        _set_table_caption(table, caption)
        pending_caption = None
        doc.add_paragraph()  # spacer so tables do not butt against text


def build_docx(elements, out_path, title, lang="hi-IN", font="Nirmala UI"):
    """Write the .docx.  Every string is made XML-safe on the way in."""
    def safe(text):
        return xml_safe(text)
    doc = Document()
    # "detect" is a choice, not a language: the styles get a real tag, and every
    # run is then tagged with the language of its own text.
    style_lang = lang if lang != "detect" else "hi-IN"

    normal = doc.styles["Normal"]
    normal.font.name = font
    normal.font.size = Pt(BODY_SIZE)
    _set_run_fonts(normal.element.get_or_add_rPr(), font, BODY_SIZE)
    _set_language(normal.element.get_or_add_rPr(), style_lang)

    for level, size in HEADING_SIZES.items():
        st = doc.styles["Heading %d" % level]
        st.font.name = font
        st.font.size = Pt(size)
        st.font.bold = True
        st.font.color.rgb = None
        rpr = st.element.get_or_add_rPr()
        _set_run_fonts(rpr, font, size, bold=True)
        _set_language(rpr, style_lang)
        st.paragraph_format.space_before = Pt(12 if level == 1 else 10)
        st.paragraph_format.space_after = Pt(6)
        st.paragraph_format.keep_with_next = True

    for name in ("List Bullet", "List Number"):
        try:
            st = doc.styles[name]
            _set_run_fonts(st.element.get_or_add_rPr(), font, BODY_SIZE)
            _set_language(st.element.get_or_add_rPr(), style_lang)
        except KeyError:
            pass

    _set_document_language(doc, lang if lang != "detect" else "hi-IN")
    doc.core_properties.title = safe(title)
    doc.core_properties.language = lang if lang != "detect" else "hi-IN"
    doc.core_properties.comments = ""

    pending_caption = None
    for position, el in enumerate(elements):
        try:
            pending_caption = _write_element(doc, el, position, elements,
                                             pending_caption, safe, font)
        except Exception:
            # One element that cannot be written must not cost the reader the
            # rest of the document: the words of this one are kept as text and
            # the next element is written as usual.
            pending_caption = None
            text = _element_text(el)
            if text:
                doc.add_paragraph(safe(text))

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if lang == "detect":
        _tag_each_run(doc, lang)
    doc.save(str(out_path))
    return out_path
