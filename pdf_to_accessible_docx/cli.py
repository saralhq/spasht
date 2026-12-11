"""Command line entry point: the headless path, used by the tests and by CI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import ConvertOptions, ConversionError, convert_pdf


def build_parser():
    ap = argparse.ArgumentParser(
        prog="spasht",
        description="Convert a PDF into a screen-reader-friendly Word file with "
                    "Indra OCR.  Runs entirely on this machine.")
    ap.add_argument("input", help="input PDF")
    ap.add_argument("-o", "--output", required=True, help="output .docx")
    ap.add_argument("--mode", default="auto", choices=["auto", "ocr", "text"],
                    help="auto (default) reads a good text layer and OCRs the rest")
    ap.add_argument("--dpi", type=int, default=200, help="render resolution (default 200)")
    ap.add_argument("--max-pages", type=int, default=None, help="read at most N pages")
    ap.add_argument("--threads", type=int, default=1, help="OCR threads (default 1)")
    ap.add_argument("--keep-furniture", action="store_true", help="keep page headers and footers")
    ap.add_argument("--title", default=None, help="document title (default: first heading)")
    ap.add_argument("--lang", default="hi-IN",
                    choices=["hi-IN", "en-US", "detect"],
                    help="document language: hi-IN (default), en-US, or detect, "
                         "which tags each paragraph by its own script")
    ap.add_argument("--font", default="Nirmala UI", help="font name (default Nirmala UI)")
    ap.add_argument("--keep-md", default=None, help="also write the intermediate markdown here")
    ap.add_argument("--verify-json", default=None, help="write the verification report as JSON here")
    ap.add_argument("--no-normalize", action="store_true",
                    help="leave the Hindi text exactly as the OCR read it")
    ap.add_argument("--verbose", action="store_true", help="print every heading and its level")
    return ap


def main(argv=None):
    # A Windows console is not UTF-8 by default; printing Hindi JSON to it
    # would fail.  Ask for UTF-8 with replacement rather than crashing.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = build_parser().parse_args(argv)

    def progress(fraction, message):
        print(message, file=sys.stderr)

    opts = ConvertOptions(mode=args.mode, dpi=args.dpi, max_pages=args.max_pages,
                          threads=args.threads, keep_furniture=args.keep_furniture,
                          title=args.title, lang=args.lang, font=args.font,
                          keep_md=args.keep_md, verbose=args.verbose,
                          normalize=not args.no_normalize)
    try:
        result = convert_pdf(args.input, args.output, opts, progress=progress)
    except ConversionError as exc:
        print("Error: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped. Nothing was written.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001
        # Last resort: never hand a user a traceback.
        print("Error: %s could not be converted. %s"
              % (Path(args.input).name, " ".join(str(exc).split())[:200]),
              file=sys.stderr)
        return 1

    report = dict(result.report)
    report["pages"] = result.pages
    report["output"] = str(result.output_path)
    report["seconds"] = result.seconds
    if args.verify_json:
        Path(args.verify_json).parent.mkdir(parents=True, exist_ok=True)
        with open(args.verify_json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
