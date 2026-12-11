#!/usr/bin/env python3
"""Does 300 dpi read Devanagari conjuncts better than 200 dpi?

The theory is that conjuncts (श्च, ज्ञ, प्र, क्ष, त्र) stick together at low
resolution, so a page rasterised at 300 dpi should read them better than the
same page at 200.  This measures it instead of assuming it.

Method: a page whose text is known exactly, drawn as an image (so the OCR has to
read it rather than copy a text layer) at a realistic scan resolution, then
converted twice, once at each dpi.  For both settings it counts

* how often each conjunct appears in the reference text and in the output,
* how many words came out exactly right (word error rate, token aligned),
* the wall clock time.

The same is done for the real Hindi fixtures the tests convert.

    python tools/dpi_experiment.py
"""

from __future__ import annotations

import difflib
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pdf_to_accessible_docx import ConvertOptions, convert_pdf  # noqa: E402

CONJUNCTS = ("श्च", "ज्ञ", "प्र", "क्ष", "त्र")

# Real words, every one correct Hindi, five of each conjunct per block.
CONJUNCT_LINES = (
    "पश्चात निश्चय आश्चर्य पश्चिम तत्पश्चात",
    "ज्ञान विज्ञान अज्ञात यज्ञ ज्ञात",
    "प्रेम प्रकाश प्रश्न प्राप्त प्रकृति",
    "शिक्षा रक्षा सर्वेक्षण क्षेत्र कक्षा",
    "मित्र पत्र राष्ट्र पुत्र मात्रा",
)

DEVA_FONT = "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"


def conjunct_page(path: Path, width_px=1240, points=12, repeats=7) -> str:
    """A scanned-looking page of the conjunct words; returns its exact text."""
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    dpi = width_px / (210 / 25.4)
    size = int(round(points / 72.0 * dpi))
    font = ImageFont.truetype(DEVA_FONT, size)
    image = Image.new("RGB", (width_px, int(width_px * 1.414)), "white")
    draw = ImageDraw.Draw(image)
    lines, y = [], int(0.05 * image.height)
    while len(lines) < repeats * len(CONJUNCT_LINES) and y < image.height - size * 2:
        text = CONJUNCT_LINES[len(lines) % len(CONJUNCT_LINES)]
        draw.text((int(0.08 * width_px), y), text, font=font, fill="black")
        lines.append(text)
        y += int(size * 1.9)
    jpeg = str(path) + ".jpg"
    image.convert("L").save(jpeg, "JPEG", quality=85)
    sheet = canvas.Canvas(str(path), pagesize=A4)
    sheet.drawImage(jpeg, 0, 0, width=A4[0], height=A4[1])
    sheet.showPage()
    sheet.save()
    return "\n".join(lines)


def reference_for_fixture(name: str) -> str:
    """The exact text each fixture was drawn with."""
    if name == "hindi_scan.pdf" or name == "hindi_legacy.pdf":
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "make_fixtures", str(ROOT / "tools" / "make_fixtures.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return "\n".join(text for _kind, text in module.HINDI)
    if name == "hindi_cleanup.pdf":
        return ("ज्ञान और प्रेम\n"
                "विज्ञान और प्रेम दोनों ज़रूरी हैं।\n"
                "शिक्षा पर विशेष ध्यान दें।\n"
                "राम।सीता।गीता ने कहा।")
    return ""


def convert(pdf: Path, dpi: int) -> tuple[str, float]:
    out = Path(tempfile.mkdtemp()) / "out.docx"
    started = time.time()
    convert_pdf(pdf, out, ConvertOptions(dpi=dpi))
    elapsed = time.time() - started
    from docx import Document

    text = "\n".join(p.text for p in Document(str(out)).paragraphs)
    return text, elapsed


def word_score(reference: str, output: str) -> tuple[int, int, list]:
    """(right, total, examples of what went wrong), aligned word by word."""
    ref = reference.split()
    got = output.split()
    matcher = difflib.SequenceMatcher(None, ref, got, autojunk=False)
    right, wrong = 0, []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            right += i2 - i1
        else:
            wrong.append((ref[i1:i2], got[j1:j2]))
    return right, len(ref), wrong


def report(name: str, pdf: Path, reference: str, repeats: int = 1) -> None:
    print("\n### %s" % name)
    ref_counts = {conjunct: reference.count(conjunct) for conjunct in CONJUNCTS}
    print("reference: %d words, conjuncts %s"
          % (len(reference.split()), ", ".join("%s %d" % (c, n) for c, n in ref_counts.items())))
    rows = []
    for dpi in (200, 300):
        times = []
        for _ in range(repeats):
            text, seconds = convert(pdf, dpi)
            times.append(seconds)
        seconds = sum(times) / len(times)
        counts = {conjunct: text.count(conjunct) for conjunct in CONJUNCTS}
        right, total, wrong = word_score(reference, text)
        rows.append((dpi, text, counts, right, total, wrong, seconds))
        print("dpi %3d: %5.1fs  conjuncts %s  words %d/%d right (%d wrong)  errors: %s"
              % (dpi, seconds,
                 ", ".join("%s %d" % (c, n) for c, n in counts.items()),
                 right, total, total - right,
                 "; ".join(("%s -> %s" % (" ".join(a), " ".join(b)))[:60]
                           for a, b in wrong[:3]) or "none"))
    same = rows[0][1] == rows[1][1]
    print("the two settings produced %s text" % ("identical" if same else "different"))
    if not same:
        diff = [line for line in difflib.unified_diff(
            rows[0][1].splitlines(), rows[1][1].splitlines(), "200", "300", lineterm="", n=0)
            if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))]
        print("difference: %r" % diff[:6])
    print("time: 200 dpi %.2fs, 300 dpi %.2fs (%+.0f%%), averaged over %d run(s)"
          % (rows[0][6], rows[1][6], 100.0 * (rows[1][6] - rows[0][6]) / max(rows[0][6], 0.01),
             repeats))


def main() -> int:
    work = Path(tempfile.mkdtemp())
    # The same conjunct text, drawn the way real pages arrive: a clean 150 dpi
    # scan of body text, a 300 dpi scan, and small 10pt type in both.
    for points, width in ((12, 1240), (12, 2480), (10, 1240), (10, 2480)):
        page = work / ("conjuncts-%dpt-%dpx.pdf" % (points, width))
        reference = conjunct_page(page, width_px=width, points=points)
        report("%dpt conjunct text, source image %dpx wide (~%d dpi)"
               % (points, width, round(width / (210 / 25.4))), page, reference, repeats=2)

    for name in ("hindi_scan.pdf", "hindi_legacy.pdf", "hindi_cleanup.pdf"):
        path = ROOT / "tests" / "fixtures" / name
        if path.exists():
            report("tests/fixtures/%s" % name, path, reference_for_fixture(name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
