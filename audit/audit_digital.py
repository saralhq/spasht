#!/usr/bin/env python3
"""Second Windows pass: the digital page, the table, and why the page builder failed.

Prints everything to stdout and to the step summary:
  * which Devanagari font this machine has and whether PIL can shape with it;
  * the exception from building a page image, in full, if one is raised;
  * a digital Hindi PDF printed by Chrome/Edge, converted by the app, with the
    table's column count, the cells, and any caption written as a heading.
"""
from __future__ import annotations

import json, os, subprocess, sys, tempfile, traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "audit" / "out2"
OUT.mkdir(parents=True, exist_ok=True)

TITLE = "जल संरक्षण और शिक्षा"
P1 = ("पानी जीवन का आधार है। गाँवों में पीने का पानी अक्सर दूर से लाना पड़ता है। "
      "सरकारी रिपोर्ट कहती है कि साठ प्रतिशत घरों को दिन में केवल एक घंटा पानी मिलता है।")
ROWS = [["जिला", "आपूर्ति", "नलकूप", "घर"], ["उत्तरपुर", "४५ मिनट", "१८", "२४०"],
        ["दक्षिणपुर", "७० मिनट", "२२", "३१०"], ["पूर्वपुर", "३० मिनट", "११", "१८५"],
        ["पश्चिमपुर", "९० मिनट", "२६", "४०२"]]
CAPTION = "तालिका १: जिले के अनुसार आपूर्ति"


def say(text):
    print(text)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def font_report():
    from PIL import ImageFont, features
    candidates = ["C:/Windows/Fonts/Nirmala.ttf", "C:/Windows/Fonts/NirmalaB.ttf",
                  "C:/Windows/Fonts/mangal.ttf", "C:/Windows/Fonts/Mangal.ttf",
                  "C:/Windows/Fonts/arial.ttf",
                  "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"]
    found = [c for c in candidates if os.path.exists(c)]
    say("raqm (Devanagari shaping in PIL): %s" % features.check("raqm"))
    say("fonts found: %s" % (found or "none"))
    for path in found[:3]:
        try:
            font = ImageFont.truetype(path, 30)
            say("  %s -> %s" % (path, font.getname()))
        except Exception as exc:
            say("  %s -> %s: %s" % (path, type(exc).__name__, exc))


def page_report():
    """Build one page image, and say exactly what went wrong if it cannot."""
    from PIL import Image, ImageDraw, ImageFont
    path = "C:/Windows/Fonts/Nirmala.ttf"
    if not os.path.exists(path):
        path = "C:/Windows/Fonts/mangal.ttf"
    if not os.path.exists(path):
        say("no Devanagari font on this runner; page image not built")
        return None
    try:
        img = Image.new("RGB", (1654, 2339), "white")
        d = ImageDraw.Draw(img)
        font = ImageFont.truetype(path, 30)
        d.text((140, 160), P1, font=font, fill="black")
        img.convert("L").save(OUT / "page.pdf", "PDF", resolution=200.0)
        say("page image and PDF written with %s" % path)
        return OUT / "page.pdf"
    except Exception:
        say("building a page image failed:\n" + traceback.format_exc()[-1200:])
        return None


def digital_page():
    import shutil
    html = ("<!doctype html><meta charset='utf-8'><style>body{font-family:sans-serif;"
            "font-size:12pt;line-height:1.5;margin:40px}h1{font-size:20pt}"
            "table{border-collapse:collapse}td,th{border:1px solid #000;padding:4px 8px}</style>"
            "<h1>%s</h1><p>%s</p><table><tr>%s</tr>%s</table><p>%s</p>"
            % (TITLE, P1, "".join("<th>%s</th>" % c for c in ROWS[0]),
               "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r) for r in ROWS[1:]),
               CAPTION))
    exe = next((p for p in ("C:/Program Files/Google/Chrome/Application/chrome.exe",
                            "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
                            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
                            "C:/Program Files/Microsoft/Edge/Application/msedge.exe")
                if os.path.exists(p)), None) or shutil.which("google-chrome")
    if not exe:
        say("no Chrome or Edge on this runner: the digital page cannot be printed")
        return None
    target = OUT / "hi_digital.pdf"
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder) / "page.html"
        src.write_text(html, encoding="utf-8")
        try:
            subprocess.run([exe, "--headless", "--disable-gpu", "--no-sandbox",
                            "--no-pdf-header-footer", "--print-to-pdf=%s" % target,
                            src.as_uri()], check=True, capture_output=True, timeout=240)
        except Exception:
            say("chrome print failed:\n" + traceback.format_exc()[-800:])
            return None
    say("digital PDF printed by %s (%d bytes)" % (Path(exe).name, target.stat().st_size))
    return target if target.exists() else None


def convert_and_report(pdf):
    docx = OUT / (pdf.stem + ".docx")
    md = OUT / (pdf.stem + ".md")
    js = OUT / (pdf.stem + ".json")
    proc = subprocess.run([sys.executable, "-m", "pdf_to_accessible_docx", str(pdf.resolve()),
                           "-o", str(docx), "--keep-md", str(md), "--verify-json", str(js)],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=1800,
                          errors="replace")
    if proc.returncode != 0:
        say("conversion failed (rc %s): %s" % (proc.returncode, proc.stderr[-600:]))
        return
    from docx import Document
    doc = Document(str(docx))
    tables = [[[c.text.strip() for c in row.cells] for row in t.rows] for t in doc.tables]
    headings = [(p.style.name, p.text.strip()) for p in doc.paragraphs
                if p.style.name.startswith("Heading")]
    say("converted %s in one run: tables %d, headings %d" % (pdf.name, len(tables), len(headings)))
    if tables:
        widths = sorted({len(r) for r in tables[0]})
        say("columns per row: %s (the page has 4)" % widths)
        for row in tables[0][:5]:
            say("   | " + " | ".join(row))
    say("headings: %s" % headings)
    say("caption written as a heading: %s"
        % [h for h in headings if h[1].startswith(("तालिका", "चित्र", "Table", "Figure"))])


def main():
    say("## Second Windows pass")
    font_report()
    page_report()
    pdf = digital_page()
    if pdf:
        convert_and_report(pdf)
    return 0


if __name__ == "__main__":
    sys.exit(main())
