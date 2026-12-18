#!/usr/bin/env python3
"""Which path did each page take, and what did it say?

For every page of every file in the audit corpus and in the repository's
fixtures: the page's own text layer, the verdict passed on it, whether the page
was then read from that layer or OCR'd from its picture, and the first lines
the page produced.  Nothing in the app is patched: this asks the app's own
reader, page by page, and writes down what it did.

    python audit/audit_pages.py --label after --json audit/out/pages-after.json
    python audit/audit_pages.py --compare audit/out/pages-before.json audit/out/pages-after.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "audit"))
OUT = ROOT / "audit" / "out"
OUT.mkdir(parents=True, exist_ok=True)


def audit_module():
    import audit_ci
    return audit_ci


def page_layer(pdf, index):
    """The page's own text layer, the fonts it names, and the verdict on it."""
    layer = ""
    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(pdf))
        try:
            layer = doc[index].get_textpage().get_text_bounded()
        finally:
            doc.close()
    except Exception as exc:  # noqa: BLE001
        return "", [], "unreadable: %s" % exc
    fonts = []
    try:
        from pdf_to_accessible_docx import textlayer
        fonts = textlayer.pdf_page_fonts(pdf, index)
    except Exception:
        fonts = []
    from pdf_to_accessible_docx.engine import broken_text_layer
    try:
        verdict = bool(broken_text_layer(layer, fonts))
    except TypeError:
        # Older code: the verdict did not know about the font's name.
        try:
            verdict = bool(broken_text_layer(layer))
        except Exception as exc:  # noqa: BLE001
            verdict = "error: %s" % exc
    except Exception as exc:  # noqa: BLE001
        verdict = "error: %s" % exc
    return layer, fonts, verdict


def lines_of(text):
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def dirt(text, expected_all, audit):
    """Everything in this page's text that should not be there."""
    rows = lines_of(text)
    repeated = [rows[i] for i in range(1, len(rows)) if rows[i] == rows[i - 1]]
    known = audit.norm(expected_all)
    not_on_page = []
    for line in rows:
        wanted = audit.norm(line)
        if wanted and wanted[:25] not in known:
            not_on_page.append(line)
    return {
        "junk": audit.junk(text),
        "doubled_spaces": len(re.findall(r"\S  +\S", text or "")),
        "repeated_lines": repeated[:5],
        "not_on_page": not_on_page[:5],
        "not_on_page_count": len(not_on_page),
    }


def score(text, expected, audit, single_page):
    """How close this page's text is to the lines it was supposed to hold.

    A one-page file can be scored against the whole file.  A page of a longer
    file cannot: it holds only part of it, so it is scored against the expected
    lines it actually contains, and the count of lines that were not found says
    the rest.
    """
    known = audit.norm(text)
    matched = [line for line in expected
               if audit.norm(line)[:20] and audit.norm(line)[:20] in known]
    if single_page:
        wanted, scope = "\n".join(expected), "whole file"
    else:
        wanted, scope = "\n".join(matched), "lines this page holds"
    if not wanted:
        return {"matched": 0, "expected_total": len(expected), "cer": None, "wer": None}
    return {"matched": len(matched), "expected_total": len(expected), "cer_scope": scope,
            "cer": round(audit.cer(wanted, text), 4),
            "wer": round(audit.wer(wanted, text), 4)}


def scan(pdf, expected, audit):
    from pdf_to_accessible_docx.engine import IndraEngine

    engine = IndraEngine(threads=1, mode="auto", dpi=200)
    expected_all = "\n".join(expected or [])
    try:
        from pdf_to_accessible_docx.textlayer import page_count
        single_page = page_count(pdf) == 1
    except Exception:
        single_page = True
    pages = []
    started = time.time()
    try:
        for index, page in engine.iter_pages(pdf):
            text = getattr(page, "markdown", "") or ""
            layer, fonts, verdict = page_layer(pdf, index)
            source = getattr(page, "source", "") or ""
            row = {
                "page": index + 1,
                "path": source,
                "layer_chars": len(layer.strip()),
                "layer_fonts": fonts[:4],
                "layer_verdict_broken": verdict,
                "chars": len(text.strip()),
                "first_lines": lines_of(text)[:3],
                "note": getattr(page, "note", "") or "",
            }
            row.update(dirt(text, expected_all, audit))
            if expected:
                row.update(score(text, expected, audit, single_page))
            # The one combination the fix is about: a real text layer, judged
            # good, and read from the picture anyway.
            row["good_layer_ocrd_anyway"] = bool(
                source == "ocr" and row["layer_chars"] > 20 and verdict is False)
            pages.append(row)
    finally:
        try:
            engine.close()
        except Exception:
            pass
    return {"seconds": round(time.time() - started, 1), "pages": pages}


def corpus_files(audit, build=True):
    truth = {}
    if build:
        try:
            truth = audit.build_corpus()
        except Exception:
            print("corpus build failed:\n%s" % traceback.format_exc()[-800:])
    else:
        # The same pages, made once by the run this one is compared with.
        saved = audit.CORPUS / "truth.json"
        if saved.exists():
            truth = json.loads(saved.read_text(encoding="utf-8"))
    files = []
    for name in list(truth) + [k for k in audit.FIXTURES if k not in truth]:
        pdf = audit.CORPUS / name
        if not pdf.exists():
            pdf = ROOT / "tests" / "fixtures" / name
        if not pdf.exists():
            continue
        files.append((name, pdf, truth.get(name) or audit.FIXTURES.get(name) or []))
    return files


def run(label, build=True):
    audit = audit_module()
    report = {"label": label, "commit": commit(), "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
              "files": {}}
    for name, pdf, expected in corpus_files(audit, build):
        try:
            report["files"][name] = {"pdf": str(pdf), "expected_lines": len(expected)}
            report["files"][name].update(scan(pdf, expected, audit))
            print("%-22s %s page(s) %ss" % (name, len(report["files"][name]["pages"]),
                                            report["files"][name]["seconds"]), flush=True)
        except Exception:
            report["files"][name] = {"pdf": str(pdf), "error": traceback.format_exc()[-1200:]}
            print("%-22s FAILED: %s" % (name, report["files"][name]["error"].splitlines()[-1]))
    return report


def commit():
    try:
        import subprocess
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT),
                              capture_output=True, text=True).stdout.strip()
    except Exception:
        return ""


def table(report):
    lines = ["## Pages and the path each one took (%s, %s)" % (report["label"], report["commit"]), "",
             "| file | page | path | layer chars | layer broken | chars out | lines found | CER (what it is measured against) | junk | doubled spaces | not on page |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, entry in report["files"].items():
        if entry.get("error"):
            lines.append("| %s | - | ERROR | | | | | | | | %s |"
                         % (name, entry["error"].splitlines()[-1][:80]))
            continue
        for row in entry.get("pages", []):
            lines.append("| %s | %s | %s | %s | %s | %s | %s/%s | %s | %s | %s | %s |"
                         % (name, row["page"], row["path"], row["layer_chars"],
                            row["layer_verdict_broken"], row["chars"],
                            row.get("matched", "-"), row.get("expected_total", "-"),
                            ("%.2f%% (%s)" % (row["cer"] * 100, row.get("cer_scope", ""))
                             if row.get("cer") is not None else "-"),
                            ",".join(row["junk"]) or "-", row["doubled_spaces"],
                            row["not_on_page_count"]))
    return "\n".join(lines)


def first_lines_table(report):
    lines = ["", "### The first lines of every page (%s)" % report["label"], ""]
    for name, entry in report["files"].items():
        if entry.get("error"):
            continue
        for row in entry.get("pages", []):
            lines.append("- **%s p%s** (%s, %s chars): %s"
                         % (name, row["page"], row["path"], row["chars"],
                            " / ".join(row["first_lines"])[:300] or "(nothing)"))
    return "\n".join(lines)


def compare(before_path, after_path):
    before = json.loads(Path(before_path).read_text(encoding="utf-8"))
    after = json.loads(Path(after_path).read_text(encoding="utf-8"))
    lines = ["## Before (%s) and after (%s), page by page" % (before.get("commit"), after.get("commit")), "",
             "| file | page | path before -> after | CER before -> after | junk before -> after | words not on the page before -> after |",
             "|---|---|---|---|---|---|"]
    changed = 0
    for name, entry in after["files"].items():
        old = (before["files"].get(name) or {})
        old_pages = {row["page"]: row for row in old.get("pages", [])}
        for row in entry.get("pages", []):
            was = old_pages.get(row["page"])
            if not was:
                lines.append("| %s | %s | (no before row) | | | |" % (name, row["page"]))
                continue
            cer_before = was.get("cer")
            cer_after = row.get("cer")
            flag = ""
            if cer_before is not None and cer_after is not None and cer_after > cer_before + 0.005:
                flag = " **WORSE**"
                changed += 1
            if was.get("path") != row.get("path"):
                flag += " **PATH CHANGED**"
            lines.append("| %s | %s | %s -> %s | %s -> %s%s | %s -> %s | %s -> %s |"
                         % (name, row["page"], was.get("path"), row.get("path"),
                            "%.2f%%" % (cer_before * 100) if cer_before is not None else "-",
                            "%.2f%%" % (cer_after * 100) if cer_after is not None else "-", flag,
                            ",".join(was.get("junk") or []) or "-", ",".join(row.get("junk") or []) or "-",
                            was.get("not_on_page_count", 0), row.get("not_on_page_count", 0)))
    lines.append("")
    lines.append("pages whose text got worse: %d" % changed)
    text = "\n".join(lines)
    print(text)
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="after")
    ap.add_argument("--json", default=None)
    ap.add_argument("--no-build", action="store_true",
                    help="use the corpus already on disk instead of making it again")
    ap.add_argument("--compare", nargs=2, default=None)
    args = ap.parse_args()
    if args.compare:
        text = compare(args.compare[0], args.compare[1])
        target = os.environ.get("GITHUB_STEP_SUMMARY")
        if target:
            with open(target, "a", encoding="utf-8") as handle:
                handle.write(text + "\n")
        return 0
    report = run(args.label, build=not args.no_build)
    text = table(report) + "\n" + first_lines_table(report)
    if args.json:
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print("report written to %s" % path, flush=True)
    print(text)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
