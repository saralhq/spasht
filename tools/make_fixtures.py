#!/usr/bin/env python3
"""Build the PDF fixtures the tests convert.  Run once; the PDFs are committed.

fixtures/structured_en.pdf   real text layer, real font sizes, a table, lists
fixtures/hindi_scan.pdf      Devanagari drawn as an image: no text layer at all
fixtures/hindi_legacy.pdf    Devanagari image + a legacy-font ASCII text layer
                             (what a Kruti Dev / DevLys PDF looks like: the
                             visible text and the text layer disagree)
fixtures/hindi_cleanup.pdf   correct Hindi, drawn with a real Devanagari font:
                             the page the cleanup pass must not damage
fixtures/hindi_scan_nested.pdf  a scan whose sections are numbered 1. and 1.1
                             in Devanagari digits, so the heading hierarchy has
                             to come from the numbering
fixtures/outlined_en.pdf     a digital PDF with bookmarks and no section
                             numbers, so the hierarchy has to come from the
                             document's own outline

Only the last two need OCR, and that is the point: they are the cases where a
screen reader gets garbage from the PDF but real Hindi from the .docx.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

HERE = Path(__file__).resolve().parent.parent
FIX = HERE / "tests" / "fixtures"
DEVA = "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"
DEVA_BOLD = "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf"


def structured_en(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    y = H - 25 * mm

    def line(text, size, gap=7 * mm, bold=False, indent=0):
        nonlocal y
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(20 * mm + indent, y, text)
        y -= gap

    def para(text, size=11):
        nonlocal y
        c.setFont("Helvetica", size)
        words, row = text.split(), ""
        for w in words:
            if c.stringWidth(row + " " + w, "Helvetica", size) > (W - 45 * mm):
                c.drawString(20 * mm, y, row)
                y -= 5.5 * mm
                row = w
            else:
                row = (row + " " + w).strip()
        if row:
            c.drawString(20 * mm, y, row)
        y -= 8 * mm

    line("Water Access in Rural Districts", 24, 14 * mm, bold=True)
    line("1. Introduction", 18, 10 * mm, bold=True)
    para("This report summarises the household survey carried out in twelve "
         "districts during the monsoon season. Every household in the sample "
         "was visited twice, once before the repairs and once after them.")
    line("1.1 Background", 14, 9 * mm, bold=True)
    para("The district water committees reported intermittent supply for most "
         "of the previous year. The survey was designed to measure how often "
         "water reached each household and how long it stayed available.")
    line("The main findings were:", 11, 7 * mm)
    for b in ["Two thirds of households received water for less than one hour a day.",
              "Half of the hand pumps needed repair at least once a year.",
              "Most families stored water in open containers."]:
        line("\u2022  " + b, 11, 6 * mm, indent=4 * mm)
    y -= 2 * mm
    line("1.2 Objectives", 14, 9 * mm, bold=True)
    for i, item in enumerate(["Measure the daily supply window in each district.",
                              "Record the condition of every public hand pump.",
                              "Compare the results with the previous survey."], 1):
        line("%d.  %s" % (i, item), 11, 6 * mm, indent=4 * mm)
    c.showPage()

    y = H - 25 * mm
    line("2. Results", 18, 11 * mm, bold=True)
    para("Table 1 lists the supply window and the number of working hand pumps "
         "for each district that took part in the survey.")
    rows = [["District", "Supply window", "Working pumps", "Households"],
            ["Northpur", "45 minutes", "18", "240"],
            ["Southpur", "70 minutes", "22", "310"],
            ["Eastpur", "30 minutes", "11", "185"]]
    x0, top, col_w, row_h = 20 * mm, y, [40 * mm, 40 * mm, 35 * mm, 35 * mm], 8 * mm
    c.setFont("Helvetica", 10)
    for r, row in enumerate(rows):
        x = x0
        for cidx, cell in enumerate(row):
            c.setFont("Helvetica-Bold" if r == 0 else "Helvetica", 10)
            c.rect(x, top - (r + 1) * row_h, col_w[cidx], row_h)
            c.drawString(x + 2 * mm, top - (r + 1) * row_h + 2.5 * mm, cell)
            x += col_w[cidx]
    y = top - (len(rows) + 1) * row_h - 6 * mm
    line("Table 1: Supply window by district", 10)
    c.showPage()

    y = H - 25 * mm
    line("3. Conclusion", 18, 11 * mm, bold=True)
    line("3.1.1 Repairs and monitoring", 12, 9 * mm, bold=True)
    para("Repairs alone did not lengthen the supply window. Districts that "
         "also published a daily schedule kept their pumps working for longer.")
    c.save()


def _hindi_image(lines, path, width=1240):
    """Draw Devanagari with PIL (raqm shapes it) into a white page image."""
    fnt_title = ImageFont.truetype(DEVA_BOLD, 58)
    fnt_h1 = ImageFont.truetype(DEVA_BOLD, 40)
    fnt_h2 = ImageFont.truetype(DEVA_BOLD, 30)
    fnt = ImageFont.truetype(DEVA, 24)
    img = Image.new("RGB", (width, 1754), "white")
    d = ImageDraw.Draw(img)
    y = 90
    for kind, text in lines:
        f = {"title": fnt_title, "h1": fnt_h1, "h2": fnt_h2, "p": fnt, "li": fnt}[kind]
        x = 70 if kind != "li" else 100
        d.text((x, y), text, font=f, fill="black")
        y += {("title"): 95, ("h1"): 70, ("h2"): 60, ("p"): 46, ("li"): 44}[kind]
    img.convert("L").save(path, "JPEG", quality=85)
    return path


HINDI = [
    ("title", "\u091c\u0932 \u0938\u0902\u0930\u0915\u094d\u0937\u0923 \u0930\u093f\u092a\u094b\u0930\u094d\u091f"),
    ("h1", "\u0967. \u092a\u0930\u093f\u091a\u092f"),
    ("p", "\u092f\u0939 \u0930\u093f\u092a\u094b\u0930\u094d\u091f \u0917\u093e\u0902\u0935\u094b\u0902 \u092e\u0947\u0902 \u092a\u0940\u0928\u0947 \u0915\u0947 \u092a\u093e\u0928\u0940 \u0915\u0940 \u0938\u094d\u0925\u093f\u0924\u093f \u092a\u0930 \u0939\u0948\u0964"),
    ("p", "\u0938\u0930\u094d\u0935\u0947\u0915\u094d\u0937\u0923 \u0926\u094b \u091c\u093f\u0932\u094b\u0902 \u092e\u0947\u0902 \u0915\u093f\u092f\u093e \u0917\u092f\u093e \u0925\u093e\u0964"),
    ("h1", "\u0968. \u0928\u0924\u0940\u091c\u0947"),
    ("li", "\u2022 \u092a\u093e\u0928\u0940 \u0926\u093f\u0928 \u092e\u0947\u0902 \u0915\u0947\u0935\u0932 \u090f\u0915 \u0918\u0902\u091f\u093e \u092e\u093f\u0932\u0924\u093e \u0939\u0948\u0964"),
    ("li", "\u2022 \u0928\u0932\u0915\u0942\u092a \u092c\u093e\u0930-\u092c\u093e\u0930 \u0916\u0930\u093e\u092c \u0939\u094b\u0924\u0947 \u0939\u0948\u0902\u0964"),
    ("li", "\u2022 \u0932\u094b\u0917 \u092a\u093e\u0928\u0940 \u0916\u0941\u0932\u0947 \u092c\u0930\u094d\u0924\u0928\u094b\u0902 \u092e\u0947\u0902 \u0930\u0916\u0924\u0947 \u0939\u0948\u0902\u0964"),
]


def hindi_scan(path: Path) -> None:
    png = _hindi_image(HINDI, "/tmp/_hindi_page.jpg")
    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawImage(png, 0, 0, width=A4[0], height=A4[1])
    c.showPage()
    c.save()


# Legacy-font ASCII that a Kruti Dev text layer actually contains.  The visible
# page is Devanagari; this layer is what a copy-paste or a screen reader would
# get from the PDF, which is why the page has to be OCR'd instead.
KRUTI_LAYER = ["Hkkjr ljdkj", "ty laj{k.k fjiksVZ", "1- ifjp;", ";g fjiksVZ xkaoksa esa"]
LEGACY_MAP = {
    "\u091c\u0932": "ty", "\u0938\u0902\u0930\u0915\u094d\u0937\u0923": "laj{k.k",
    "\u0930\u093f\u092a\u094b\u0930\u094d\u091f": "fjiksVZ", "\u092a\u0930\u093f\u091a\u092f": "ifjp;",
}


def hindi_legacy(path: Path) -> None:
    import pymupdf

    png = _hindi_image(HINDI, "/tmp/_hindi_page2.jpg")
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_image(page.rect, filename=png)
    y = 40
    for layer_line in KRUTI_LAYER:
        page.insert_text((50, y), layer_line, fontsize=12, render_mode=3)  # invisible
        y += 20
    doc.save(str(path))
    doc.close()


def hindi_cleanup(path: Path) -> None:
    """A clean Hindi page, for the cleanup pass.

    Every word on this page is correct as drawn, which is the point: the test
    converts it and then insists that ज्ञान, प्रेम and विज्ञान are still there
    afterwards.  Whatever OCR makes of the page, the cleanup pass must not make
    it worse.
    """
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    pdfmetrics.registerFont(TTFont("NotoDeva", DEVA))
    c = canvas.Canvas(str(path), pagesize=A4)
    _w, h = A4
    y = h - 30 * mm

    def line(text, size, gap=10 * mm):
        nonlocal y
        c.setFont("NotoDeva", size)
        c.drawString(20 * mm, y, text)
        y -= gap

    line("\u091c\u094d\u091e\u093e\u0928 \u0914\u0930 \u092a\u094d\u0930\u0947\u092e", 22, 14 * mm)
    line("\u0935\u093f\u091c\u094d\u091e\u093e\u0928 \u0914\u0930 "
         "\u092a\u094d\u0930\u0947\u092e \u0926\u094b\u0928\u094b\u0902 "
         "\u091c\u093c\u0930\u0942\u0930\u0940 \u0939\u0948\u0902\u0964", 12)
    line("\u0936\u093f\u0915\u094d\u0937\u093e \u092a\u0930 "
         "\u0935\u093f\u0936\u0947\u0937 \u0927\u094d\u092f\u093e\u0928 "
         "\u0926\u0947\u0902\u0964", 12)
    line("\u0930\u093e\u092e\u0964\u0938\u0940\u0924\u093e\u0964"
         "\u0917\u0940\u0924\u093e \u0928\u0947 \u0915\u0939\u093e\u0964", 12)
    c.showPage()
    c.save()


NESTED_HINDI = [
    ("title", "\u091c\u0932 \u0938\u0902\u0930\u0915\u094d\u0937\u0923 \u0930\u093f\u092a\u094b\u0930\u094d\u091f"),
    ("h1", "\u0967. \u092a\u0930\u093f\u091a\u092f"),
    ("p", "\u092f\u0939 \u0930\u093f\u092a\u094b\u0930\u094d\u091f \u0917\u093e\u0902\u0935\u094b\u0902 \u092e\u0947\u0902 \u092a\u0940\u0928\u0947 \u0915\u0947 \u092a\u093e\u0928\u0940 \u0915\u0940 \u0938\u094d\u0925\u093f\u0924\u093f \u092a\u0930 \u0939\u0948\u0964"),
    ("h2", "\u0967.\u0967 \u092a\u093e\u0928\u0940 \u0915\u0940 \u0906\u092a\u0942\u0930\u094d\u0924\u093f"),
    ("p", "\u0938\u0930\u094d\u0935\u0947\u0915\u094d\u0937\u0923 \u0926\u094b \u091c\u093f\u0932\u094b\u0902 \u092e\u0947\u0902 \u0915\u093f\u092f\u093e \u0917\u092f\u093e \u0925\u093e\u0964"),
    ("h1", "\u0968. \u0928\u0924\u0940\u091c\u0947"),
    ("h2", "\u0968.\u0967 \u0928\u0932\u0915\u0942\u092a"),
    ("p", "\u0928\u0932\u0915\u0942\u092a \u092c\u093e\u0930-\u092c\u093e\u0930 \u0916\u0930\u093e\u092c \u0939\u094b\u0924\u0947 \u0939\u0948\u0902\u0964"),
]


def hindi_scan_nested(path: Path) -> None:
    """A scan whose hierarchy is only visible in its section numbers.

    Every heading is drawn at the same size, so no measurement can tell them
    apart: "1." against "1.1" is the whole of the structure.
    """
    png = _hindi_image(NESTED_HINDI, "/tmp/_hindi_nested.jpg")
    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawImage(png, 0, 0, width=A4[0], height=A4[1])
    c.showPage()
    c.save()


def outlined_en(path: Path) -> None:
    """A digital PDF that says what its structure is, in its own bookmarks.

    No section numbers anywhere, so numbering cannot answer; the outline can.
    """
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    y = H - 25 * mm

    def heading(text, size, key, level, gap=10 * mm):
        nonlocal y
        c.bookmarkPage(key)
        c.addOutlineEntry(text, key, level=level, closed=False)
        c.setFont("Helvetica-Bold", size)
        c.drawString(20 * mm, y, text)
        y -= gap

    def para(text, size=11):
        nonlocal y
        c.setFont("Helvetica", size)
        words, row = text.split(), ""
        for w in words:
            if c.stringWidth(row + " " + w, "Helvetica", size) > (W - 45 * mm):
                c.drawString(20 * mm, y, row)
                y -= 5.5 * mm
                row = w
            else:
                row = (row + " " + w).strip()
        if row:
            c.drawString(20 * mm, y, row)
        y -= 8 * mm

    heading("Drinking Water in Two Districts", 24, "title", 0, 14 * mm)
    heading("Introduction", 18, "intro", 0)
    para("This note describes the household survey carried out in two districts.")
    heading("Background", 14, "background", 1)
    para("The district committees reported intermittent supply for most of the year.")
    heading("Objectives", 14, "objectives", 1)
    para("Measure the daily supply window and record the state of every hand pump.")
    heading("Results", 18, "results", 0)
    para("Two thirds of households received water for less than one hour a day.")
    heading("Conclusion", 18, "conclusion", 0)
    para("Repairs alone did not lengthen the supply window.")
    c.showOutline()
    c.showPage()
    c.save()


# The two halves of a matching exercise, as a Hindi textbook prints them: the
# words on the left, their answers on the right, and the answers are fewer and
# some run onto a second line.  Pairing the two halves by counting puts every
# item after the first difference beside the wrong answer; pairing them by the
# height they stand at cannot.
MATCH_LEFT = [
    "(क) शब्दार्थ",
    "(ख) निम्नलिखित",
    "(ग) वृन्द",
    "(घ) ज्ञान",
    "(ङ) प्रेम",
    "(च) विज्ञान",
    "(छ) शास्त्र",
    "(ज) पश्चिम",
]
MATCH_RIGHT = ["[i] अंतिम", "[ii] समूह",
               "[iii] सबसे पीछे"]


def hindi_matching(path: Path) -> None:
    """A scanned page with a two-column matching exercise and text around it."""
    fnt = ImageFont.truetype(DEVA, 26)
    fnt_head = ImageFont.truetype(DEVA_BOLD, 34)
    fnt_small = ImageFont.truetype(DEVA, 22)
    img = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(img)
    d.text((70, 40), "वार्षिक परीक्षा 2026",
           font=fnt_small, fill="black")
    d.text((70, 1700), "सामान्य भाषा विज्ञान",
           font=fnt_small, fill="black")
    y = 110
    d.text((70, y), "पाठ 7 : शब्द और अर्थ",
           font=fnt_head, fill="black")
    y += 70
    d.text((70, y), "इस पाठ में हम शब्दों के अर्थ समझेंगे।",
           font=fnt, fill="black")
    y += 62
    d.text((70, y), "नीचे दिए गए शब्दों को अर्थ से मिलाइये।",
           font=fnt, fill="black")
    y += 60
    ly = y
    for item in MATCH_LEFT:
        d.text((100, ly), item, font=fnt, fill="black")
        ly += 44
        if item.startswith("(ख)"):
            d.text((150, ly), "प्रश्न आगे दिए गए हैं",
                   font=fnt, fill="black")
            ly += 44
    ry = y
    for i, item in enumerate(MATCH_RIGHT):
        d.text((620, ry), item, font=fnt, fill="black")
        ry += 44
        if i == 0:
            d.text((660, ry), "अर्थात अंत में",
                   font=fnt, fill="black")
            ry += 44
    y = max(ly, ry) + 70
    d.text((70, y), "उत्तर पुस्तिका में मिलान लिखिए।",
           font=fnt, fill="black")
    y += 46
    d.text((70, y), "प्रत्येक सही मिलान के दो अंक हैं।",
           font=fnt, fill="black")
    png = "/tmp/_hindi_matching.jpg"
    img.convert("L").save(png, "JPEG", quality=88)
    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawImage(png, 0, 0, width=A4[0], height=A4[1])
    c.showPage()
    c.save()


def main() -> int:
    FIX.mkdir(parents=True, exist_ok=True)
    structured_en(FIX / "structured_en.pdf")
    hindi_scan(FIX / "hindi_scan.pdf")
    hindi_legacy(FIX / "hindi_legacy.pdf")
    hindi_cleanup(FIX / "hindi_cleanup.pdf")
    hindi_scan_nested(FIX / "hindi_scan_nested.pdf")
    outlined_en(FIX / "outlined_en.pdf")
    hindi_matching(FIX / "hindi_matching.pdf")
    for p in sorted(FIX.glob("*.pdf")):
        print(p.name, p.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
