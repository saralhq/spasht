#!/usr/bin/env python3
"""Spasht 1.1 audit on Windows: convert known Hindi pages, score them, test speech.

Run from the repository root:  python audit/audit_ci.py
Writes audit/out/report.json and appends a readable report to GITHUB_STEP_SUMMARY.
"""
from __future__ import annotations

import json, os, re, subprocess, sys, time, traceback, unicodedata, wave
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CORPUS = ROOT / "audit" / "corpus"
OUT = ROOT / "audit" / "out"
OUT.mkdir(parents=True, exist_ok=True)
CORPUS.mkdir(parents=True, exist_ok=True)

TITLE = "जल संरक्षण और शिक्षा"
H1, H2 = "१. परिचय", "२. नतीजे"
P1 = ("पानी जीवन का आधार है। गाँवों में पीने का पानी अक्सर दूर से लाना पड़ता है। "
      "सरकारी रिपोर्ट कहती है कि साठ प्रतिशत घरों को दिन में केवल एक घंटा पानी मिलता है।")
P2 = ("शिक्षा और स्वास्थ्य पर खर्च बढ़ाना ज़रूरी है। ज्ञान, विज्ञान और तकनीक तीनों साथ चलते हैं। "
      "जब बच्चे स्कूल छोड़ देते हैं तो परिवार की स्थिति और कठिन हो जाती है।")
P3 = ("क्षेत्रीय भाषाओं में छपी किताबें महँगी होती हैं। छात्रों को पुस्तकालय से पत्र-पत्रिकाएँ मिलनी चाहिए। "
      "श्रद्धा और परिश्रम से पढ़ाई पूरी होती है।")
P4 = ("रिपोर्ट के अनुसार सर्वेक्षण दो जिलों में किया गया। नलकूप बार-बार खराब होते हैं और मरम्मत में "
      "महीनों लग जाते हैं। लोग पानी खुले बर्तनों में रखते हैं, इससे बीमारियाँ फैलती हैं।")
MIXED = ("इस अध्याय में PDF फ़ाइल से Word फ़ाइल बनाना सिखाया गया है। Ctrl+O से फ़ाइल खोलें और Enter दबाएँ। "
         "200 DPI पर पृष्ठ पढ़ा जाता है। OCR और TTS दोनों इसी कंप्यूटर पर चलते हैं।")
ROWS = [["जिला", "आपूर्ति", "नलकूप", "घर"], ["उत्तरपुर", "४५ मिनट", "१८", "२४०"],
        ["दक्षिणपुर", "७० मिनट", "२२", "३१०"], ["पूर्वपुर", "३० मिनट", "११", "१८५"],
        ["पश्चिमपुर", "९० मिनट", "२६", "४०२"]]
CAPTION = "तालिका १: जिले के अनुसार आपूर्ति"

# What the repository's own fixtures say (tools/make_fixtures.py).
SCAN = ["जल संरक्षण रिपोर्ट", "१. परिचय",
        "यह रिपोर्ट गांवों में पीने के पानी की स्थिति पर है।",
        "सर्वेक्षण दो जिलों में किया गया था।", "२. नतीजे",
        "• पानी दिन में केवल एक घंटा मिलता है।", "• नलकूप बार-बार खराब होते हैं।",
        "• लोग पानी खुले बर्तनों में रखते हैं।"]
FIXTURES = {
    "hindi_scan.pdf": SCAN,
    "hindi_legacy.pdf": SCAN,
    "hindi_scan_nested.pdf": ["जल संरक्षण रिपोर्ट", "१. परिचय",
                              "यह रिपोर्ट गांवों में पीने के पानी की स्थिति पर है।",
                              "१.१ पानी की आपूर्ति", "सर्वेक्षण दो जिलों में किया गया था।",
                              "२. नतीजे", "२.१ नलकूप", "नलकूप बार-बार खराब होते हैं।"],
    "hindi_cleanup.pdf": ["ज्ञान और प्रेम", "विज्ञान और प्रेम दोनों ज़रूरी हैं।",
                          "शिक्षा पर विशेष ध्यान दें।", "राम।सीता।गीता ने कहा।"],
    "hindi_matching.pdf": ["पाठ 7 : शब्द और अर्थ", "इस पाठ में हम शब्दों के अर्थ समझेंगे।",
                           "नीचे दिए गए शब्दों को अर्थ से मिलाइये।", "(क) शब्दार्थ",
                           "(ख) निम्नलिखित", "(ग) वृन्द", "(घ) ज्ञान", "(ङ) प्रेम",
                           "(च) विज्ञान", "(छ) शास्त्र", "(ज) पश्चिम", "[i] अंतिम",
                           "[ii] समूह", "[iii] सबसे पीछे", "उत्तर पुस्तिका में मिलान लिखिए।",
                           "प्रत्येक सही मिलान के दो अंक हैं।"],
    "structured_en.pdf": ["Water Access in Rural Districts", "1. Introduction",
                          "1.1 Background", "1.2 Objectives", "2. Results",
                          "District | Supply window | Working pumps | Households",
                          "Northpur | 45 minutes | 18 | 240", "Southpur | 70 minutes | 22 | 310",
                          "Eastpur | 30 minutes | 11 | 185",
                          "Table 1: Supply window by district", "3. Conclusion"],
    "outlined_en.pdf": ["Drinking Water in Two Districts", "Introduction", "Background",
                        "Objectives", "Results", "Conclusion"],
}
MATCH_LEFT = ["शब्दार्थ", "निम्नलिखित", "वृन्द", "ज्ञान", "प्रेम", "विज्ञान", "शास्त्र", "पश्चिम"]
MATCH_RIGHT = ["अंतिम", "समूह", "सबसे पीछे"]

MATRAS = set("ािीुूृेैोौंँः़्")
ALLOWED = ((0x20, 0x7E), (0xA0, 0xFF), (0x900, 0x97F), (0x2000, 0x206F),
           (0x20A0, 0x20BF), (0x2190, 0x21FF), (0x2200, 0x22FF), (0x25A0, 0x25FF))

NUKTA = {"\u0958": "\u0915\u093c", "\u0959": "\u0916\u093c", "\u095a": "\u0917\u093c",
         "\u095b": "\u091c\u093c", "\u095c": "\u0921\u093c", "\u095d": "\u0922\u093c",
         "\u095e": "\u092b\u093c", "\u095f": "\u092f\u093c"}


def norm(t):
    """Letters only, one spelling of a nukta letter, no markdown markers."""
    t = unicodedata.normalize("NFC", t or "")
    for z in ("\u200b", "\u200c", "\u200d", "\ufeff"):
        t = t.replace(z, "")
    for pre, dec in NUKTA.items():
        t = t.replace(pre, dec)
    t = re.sub(r"^[#\-\*\u2022\s]+", "", t, flags=re.M)
    return re.sub(r"\s+", "", t)


def toks(t):
    t = re.sub(r"^[#\-\*\u2022]+", "", (t or ""), flags=re.M)
    for pre, dec in NUKTA.items():
        t = t.replace(pre, dec)
    return [w for w in re.split(r"[\s\u00a0]+", t.strip()) if w and w not in ("\u2022",)]


def cer(exp, got):
    a, b = norm(exp), norm(got)
    if not a:
        return 0.0
    sm = SequenceMatcher(None, a, b, autojunk=False)
    return 1.0 - sum(m.size for m in sm.get_matching_blocks()) / float(len(a))


def wer(exp, got):
    a, b = toks(exp), toks(got)
    if not a:
        return 0.0
    sm = SequenceMatcher(None, a, b, autojunk=False)
    return 1.0 - sum(m.size for m in sm.get_matching_blocks()) / float(len(a))


def wrong_words(exp, got, limit=8):
    a, b = toks(exp), toks(got)
    out = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            out.append([" ".join(a[i1:i2]), " ".join(b[j1:j2])])
        if len(out) >= limit:
            break
    return out


def error_classes(exp, got):
    a, b = norm(exp), norm(got)
    c = {"matra_or_vowel_sign": 0, "broken_conjunct": 0, "dropped": 0, "inserted": 0, "substituted": 0}
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        old, new = a[i1:i2], b[j1:j2]
        if tag == "delete":
            c["dropped"] += len(old)
        elif tag == "insert":
            c["inserted"] += len(new)
        else:
            c["substituted"] += max(len(old), len(new))
            if any(ch in MATRAS for ch in old) or any(ch in MATRAS for ch in new):
                c["matra_or_vowel_sign"] += 1
            if "्" in old and "्" not in new:
                c["broken_conjunct"] += 1
    return c


def junk(t):
    return sorted({ch for ch in (t or "")
                   if not any(lo <= ord(ch) <= hi for lo, hi in ALLOWED) and ch not in "\n\r\t"})


def fonts():
    from PIL import ImageFont
    for pair in (("C:/Windows/Fonts/Nirmala.ttf", "C:/Windows/Fonts/NirmalaB.ttf"),
                 ("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
                  "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf")):
        if os.path.exists(pair[0]):
            return pair[0], (pair[1] if os.path.exists(pair[1]) else pair[0])
    url = ("https://raw.githubusercontent.com/google/fonts/main/ofl/notosansdevanagari/"
           "NotoSansDevanagari%5Bwdth%2Cwght%5D.ttf")
    target = CORPUS / "NotoSansDevanagari.ttf"
    if not target.exists():
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "spasht-audit"})
        with urllib.request.urlopen(req, timeout=180) as response:
            target.write_bytes(response.read())
    return str(target), str(target)


def wrap(draw, text, font, width):
    lines, row = [], ""
    for word in text.split():
        trial = (row + " " + word).strip()
        if draw.textlength(trial, font=font) <= width:
            row = trial
        else:
            lines.append(row)
            row = word
    if row:
        lines.append(row)
    return lines


def page_image(blocks, degraded=False):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    reg, bold = fonts()
    W, H = 1654, 2339
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    body = ImageFont.truetype(reg, 30)
    head = ImageFont.truetype(bold, 40)
    title = ImageFont.truetype(bold, 58)
    x, y = 140, 160
    expected = []
    for kind, text in blocks:
        if kind == "title":
            d.text((x, y), text, font=title, fill="black"); expected.append(text); y += 110
        elif kind == "h1":
            d.text((x, y), text, font=head, fill="black"); expected.append(text); y += 90
        else:
            for piece in wrap(d, text, body, W - 2 * x):
                d.text((x, y), piece, font=body, fill="black"); expected.append(piece); y += 56
            y += 24
    if degraded:
        img = img.rotate(1.4, resample=Image.BICUBIC, fillcolor="white")
        img = img.filter(ImageFilter.GaussianBlur(0.8)).resize((1075, 1520), Image.LANCZOS)
    return img.convert("L"), expected


def images_to_pdf(images, path, quality=80):
    images[0].convert("RGB").save(path, "PDF", resolution=200.0, quality=quality,
                                 save_all=True,
                                 append_images=[i.convert("RGB") for i in images[1:]])


def digital_pdf(path):
    """A real digital Hindi PDF: Chrome prints the page, so its text layer is real."""
    import shutil, tempfile
    html = ("<!doctype html><meta charset='utf-8'><style>body{font-family:sans-serif;"
            "font-size:12pt;line-height:1.5;margin:40px}h1{font-size:20pt}"
            "table{border-collapse:collapse}td,th{border:1px solid #000;padding:4px 8px}</style>"
            "<h1>%s</h1><h2>%s</h2><p>%s</p><p>%s</p><h2>%s</h2><p>%s</p><table><tr>%s</tr>%s</table>"
            "<p>%s</p><p>%s</p>" % (TITLE, H1, P1, P2, H2, P3,
                                    "".join("<th>%s</th>" % c for c in ROWS[0]),
                                    "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r)
                                            for r in ROWS[1:]),
                                    CAPTION, MIXED))
    exe = next((p for p in ("C:/Program Files/Google/Chrome/Application/chrome.exe",
                            "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
                            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
                            "C:/Program Files/Microsoft/Edge/Application/msedge.exe")
                if os.path.exists(p)), None) or shutil.which("google-chrome") or shutil.which("chromium")
    if not exe:
        return None
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder) / "page.html"
        src.write_text(html, encoding="utf-8")
        try:
            subprocess.run([exe, "--headless", "--disable-gpu", "--no-sandbox",
                            "--no-pdf-header-footer", "--print-to-pdf=%s" % path, src.as_uri()],
                           check=True, capture_output=True, timeout=240)
        except Exception as exc:
            print("chrome print failed: %s" % exc)
            return None
    return path if path.exists() else None


def build_corpus():
    truth = {}
    clean, lines = page_image([("title", TITLE), ("h1", H1), ("p", P1), ("p", P2), ("p", P3)])
    images_to_pdf([clean], CORPUS / "hi_prose_clean.pdf", quality=88)
    truth["hi_prose_clean.pdf"] = lines
    photo, lines = page_image([("title", TITLE), ("h1", H1), ("p", P1), ("p", P2), ("p", P3)],
                              degraded=True)
    images_to_pdf([photo], CORPUS / "hi_prose_photo.pdf", quality=45)
    truth["hi_prose_photo.pdf"] = lines
    two, lines = page_image([("h1", H1), ("p", P1), ("p", P2), ("p", P3), ("p", P4)])
    images_to_pdf([two], CORPUS / "hi_prose_more.pdf", quality=85)
    truth["hi_prose_more.pdf"] = lines
    if digital_pdf(CORPUS / "hi_digital.pdf"):
        truth["hi_digital.pdf"] = [TITLE, H1, P1, P2, H2, P3] + \
            [" | ".join(r) for r in ROWS] + [CAPTION, MIXED]
    (CORPUS / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
    return truth


def convert(pdf):
    docx, md, js = OUT / (pdf.stem + ".docx"), OUT / (pdf.stem + ".md"), OUT / (pdf.stem + ".json")
    started = time.time()
    proc = subprocess.run([sys.executable, "-m", "pdf_to_accessible_docx", str(pdf.resolve()),
                           "-o", str(docx), "--keep-md", str(md), "--verify-json", str(js)],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=2400,
                          errors="replace")
    return {"rc": proc.returncode, "seconds": round(time.time() - started, 1),
            "stderr": " ".join(proc.stderr.strip().splitlines()[-3:])[-400:],
            "report": json.loads(js.read_text(encoding="utf-8")) if js.exists() else {},
            "md": md.read_text(encoding="utf-8") if md.exists() else "",
            "docx": docx if docx.exists() else None}


def docx_facts(path):
    from docx import Document
    doc = Document(str(path))
    return {"tables": [[[c.text.strip() for c in row.cells] for row in t.rows] for t in doc.tables],
            "pictures": len(doc.inline_shapes),
            "headings": [(p.style.name, p.text.strip()) for p in doc.paragraphs
                         if p.style.name.startswith("Heading")]}


def check(pdf, expected):
    res = convert(pdf)
    facts = docx_facts(res["docx"]) if res["docx"] else {"tables": [], "pictures": 0, "headings": []}
    exp, got = "\n".join(expected), res["md"]
    got_norm, found = norm(got), 0
    for line in expected:
        if norm(line)[:25] and norm(line)[:25] in got_norm:
            found += 1
    entry = {"rc": res["rc"], "seconds": res["seconds"], "stderr": res["stderr"],
             "cer": round(cer(exp, got), 4), "wer": round(wer(exp, got), 4),
             "sentences_found": "%d/%d" % (found, len(expected)),
             "errors": error_classes(exp, got), "wrong_words": wrong_words(exp, got),
             "junk": junk(got), "pages": res["report"].get("pages"),
             "pages_as_pictures": res["report"].get("pages_as_pictures"),
             "failed_pages": res["report"].get("failed_pages"),
             "tables": len(facts["tables"]), "grid": facts["tables"],
             "pictures_in_docx": facts["pictures"], "headings": facts["headings"],
             "caption_as_heading": [h for h in facts["headings"]
                                    if re.match(r"^(तालिका|चित्र|Table|Figure)\b", h[1])],
             "md": got}
    if facts["tables"]:
        widths = sorted({len(r) for r in facts["tables"][0]})
        entry["table_columns_per_row"] = widths
        entry["table_cells_exact"] = sum(
            1 for row in ROWS for cell in row
            if any(cell in (c or "") for line in facts["tables"][0] for c in line))
        entry["table_expected_cells"] = sum(len(r) for r in ROWS)
    return entry


def text_layer_probe(pdfs):
    import pypdfium2 as pdfium
    from pdf_to_accessible_docx.engine import BROKEN_LAYER_MIN, IndraEngine, broken_text_layer
    from pdf_to_accessible_docx.util import unwritable_chars
    rows, layers = [], []
    engine = IndraEngine(threads=1, mode="auto", dpi=200)
    for pdf in pdfs:
        doc = pdfium.PdfDocument(str(pdf))
        layers = [doc[i].get_textpage().get_text_bounded() for i in range(len(doc))]
        doc.close()
        for index, page in engine.iter_pages(pdf):
            if index >= 3:
                break
            layer = layers[index] if index < len(layers) else ""
            rows.append({"pdf": pdf.name, "page": index + 1, "layer_chars": len(layer),
                         "carriage_returns": layer.count("\r"),
                         "unwritable": unwritable_chars(layer),
                         "verdict_broken": broken_text_layer(layer),
                         "page_read_as": getattr(page, "source", "")})
    engine.close()
    return {"threshold": BROKEN_LAYER_MIN, "pages": rows,
            "sample_layer": layers[0][:200] if layers else ""}


HI = "नमस्ते। यह आवाज़ इसी कंप्यूटर पर बनी है।"
HI_LONG = (P1 + " " + P2)
EN = "This report is about drinking water in the villages."


def wav_facts(path):
    import hashlib
    import numpy as np
    with wave.open(str(path), "rb") as h:
        frames, rate = h.getnframes(), h.getframerate()
        data = np.frombuffer(h.readframes(frames), dtype=np.int16).astype(np.float32) / 32768.0
    if data.size == 0:
        return {"empty": True, "seconds": 0.0}
    return {"bytes": path.stat().st_size, "rate": rate, "seconds": round(frames / float(rate or 1), 2),
            "peak": round(float(np.max(np.abs(data))), 4),
            "rms": round(float(np.sqrt(np.mean(data ** 2))), 5),
            "silent_fraction": round(float(np.mean(np.abs(data) < 0.01)), 3),
            "clipped_fraction": round(float(np.mean(np.abs(data) > 0.999)), 5),
            "hash": hashlib.sha1(data[:rate * 2].tobytes()).hexdigest()[:12]}


def speech():
    from pdf_to_accessible_docx import models, paths, tts, voices
    paths.bootstrap()
    out = {}
    model = models.SupertonicModel()
    out["installed_before"] = model.installed()
    if not model.installed():
        started = time.time()
        model.download()
        out["download_seconds"] = round(time.time() - started, 1)
    out["installed_after"] = model.installed()
    out["model_mb"] = model.size_mb()
    engine = tts.Engine()
    codes = [l.code for l in engine.languages()]
    out["offers_hindi"] = "hi" in codes
    out["language_count"] = len(codes)

    def render(name, text, voice="Meera", language="hi", **kw):
        target = OUT / (name + ".wav")
        started = time.time()
        try:
            done = engine.render(text, str(target), voice=voice, language=language, **kw)
        except Exception as exc:
            return {"name": name, "error": "%s: %s" % (type(exc).__name__, exc)}
        facts = wav_facts(target) if target.exists() else {"missing": True}
        facts.update({"name": name, "pieces": done.pieces, "chars": len(text),
                      "chars_per_second": round(len(text) / max(0.01, facts.get("seconds", 0)), 2),
                      "took_seconds": round(time.time() - started, 1)})
        return facts

    out["renders"] = [render("hi_short", HI), render("hi_long", HI_LONG),
                      render("en_short", EN, language="en"),
                      render("hi_as_english", HI, language="en")]
    by = {r["name"]: r for r in out["renders"]}
    s, l, e = by["hi_short"], by["hi_long"], by["hi_as_english"]
    out["silent"] = bool(s.get("rms", 1) < 0.002 or s.get("peak", 1) < 0.02)
    out["truncated"] = bool(l.get("seconds", 0) < 2.0 * max(0.1, s.get("seconds", 0)))
    out["language_changes_audio"] = s.get("hash") != e.get("hash")
    out["language_duration_ratio"] = round((e.get("seconds") or 0) / max(0.01, s.get("seconds") or 0.01), 2)
    hashes, errors = {}, {}
    for name in voices.voice_names():
        facts = render("voice_" + name.lower(), HI, voice=name)
        if facts.get("error"):
            errors[name] = facts["error"]
        else:
            hashes[name] = facts.get("hash")
    out["voice_hashes"] = hashes
    out["voice_errors"] = errors
    groups = {}
    for name, value in hashes.items():
        groups.setdefault(value, []).append(name)
    out["voices_that_sound_identical"] = [g for g in groups.values() if len(g) > 1]
    try:
        out["mp3_bytes"] = tts.encode_mp3(OUT / "hi_short.wav", OUT / "hi_short.mp3").stat().st_size
    except Exception as exc:
        out["mp3_error"] = "%s: %s" % (type(exc).__name__, exc)
    target = OUT / "cancelled.wav"
    done = engine.render(HI_LONG, str(target), voice="Meera", language="hi", cancel=lambda: True)
    out["cancel"] = {"cancelled": done.cancelled, "file_left": target.exists()}
    return out


def report_md(rep):
    L = ["# Spasht 1.1 audit (%s)" % rep["label"], ""]
    L += ["| document | rc | sec | CER | WER | sentences | pages | tables | pics |",
          "|---|---|---|---|---|---|---|---|---|"]
    for name, d in rep["documents"].items():
        L.append("| %s | %s | %s | %.2f%% | %.2f%% | %s | %s | %s | %s |"
                 % (name, d.get("rc"), d.get("seconds"), (d.get("cer") or 0) * 100,
                    (d.get("wer") or 0) * 100, d.get("sentences_found"), d.get("pages"),
                    d.get("tables"), d.get("pictures_in_docx")))
    L.append("")
    for name, d in rep["documents"].items():
        L.append("### %s" % name)
        if d.get("stderr"):
            L.append("app said: \u0060%s\u0060" % d["stderr"])
        if d.get("wrong_words"):
            L.append("wrong words: " + "; ".join("%s -> %s" % (a or "(nothing)", b or "(dropped)")
                                                 for a, b in d["wrong_words"]))
        for key in ("caption_as_heading", "table_columns_per_row", "table_cells_exact",
                    "table_expected_cells", "junk", "pages_as_pictures", "failed_pages"):
            if d.get(key) not in (None, [], 0):
                L.append("- %s: \u0060%s\u0060" % (key, d[key]))
        L.append("")
    s = rep["speech"]
    L += ["## Speech", ""]
    for key in ("installed_before", "model_mb", "offers_hindi", "language_count", "silent",
                "truncated", "language_changes_audio", "language_duration_ratio",
                "voices_that_sound_identical", "voice_errors", "mp3_bytes", "mp3_error", "cancel"):
        if key in s:
            L.append("- %s: \u0060%s\u0060" % (key, s[key]))
    L += ["", "| render | pieces | seconds | chars/s | rms | peak | silent |", "|---|---|---|---|---|---|---|"]
    for r in s.get("renders", []):
        L.append("| %s | %s | %s | %s | %s | %s | %s |"
                 % (r.get("name"), r.get("pieces"), r.get("seconds"), r.get("chars_per_second"),
                    r.get("rms"), r.get("peak"), r.get("silent_fraction")))
    t = rep["text_layers"]
    L += ["", "## Text-layer decisions", "",
          "| pdf | page | layer chars | CRs | unwritable | verdict | page read as |",
          "|---|---|---|---|---|---|---|"]
    for row in t.get("pages", []):
        L.append("| %s | %s | %s | %s | %s | %s | %s |"
                 % (row["pdf"], row["page"], row["layer_chars"], row["carriage_returns"],
                    row["unwritable"], row["verdict_broken"], row["page_read_as"]))
    if rep.get("pytest"):
        L += ["", "## pytest", "\u0060\u0060\u0060", rep["pytest"][-2000:], "\u0060\u0060\u0060"]
    return "\n".join(L)


def main():
    rep = {"label": os.environ.get("RUN_LABEL", "1.1"), "started": time.strftime("%Y-%m-%d %H:%M:%S"),
           "documents": {}}
    try:
        truth = build_corpus()
    except Exception:
        truth = {}
        rep["corpus_error"] = traceback.format_exc()[-1200:]
    for name, expected in list(truth.items()) + [(k, v) for k, v in FIXTURES.items()]:
        pdf = (CORPUS / name) if (CORPUS / name).exists() else (ROOT / "tests" / "fixtures" / name)
        if not pdf.exists():
            continue
        try:
            rep["documents"][name] = check(pdf, expected)
            d = rep["documents"][name]
            print("%-22s CER %5.2f%% WER %5.2f%% %ss" % (name, d["cer"] * 100, d["wer"] * 100, d["seconds"]))
        except Exception:
            rep["documents"][name] = {"error": traceback.format_exc()[-1000:]}
    try:
        rep["text_layers"] = text_layer_probe(
            [p for p in (CORPUS / "hi_digital.pdf", ROOT / "tests/fixtures/structured_en.pdf",
                         ROOT / "tests/fixtures/hindi_cleanup.pdf") if p.exists()])
    except Exception:
        rep["text_layers"] = {"pages": [], "error": traceback.format_exc()[-1000:]}
    try:
        rep["speech"] = speech()
    except Exception:
        rep["speech"] = {"error": traceback.format_exc()[-1500:]}
    try:
        proc = subprocess.run([sys.executable, "-m", "pytest", "tests", "-q"], cwd=str(ROOT),
                              capture_output=True, text=True, timeout=1800)
        rep["pytest"] = (proc.stdout + proc.stderr)[-3000:]
    except Exception as exc:
        rep["pytest"] = "pytest did not run: %s" % exc
    (OUT / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    text = report_md(rep)
    (OUT / "summary.md").write_text(text, encoding="utf-8")
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text)
    print(text[:15000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
