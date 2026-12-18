"""Small text helpers shared by the reader, the builder and the writer."""

from __future__ import annotations

import collections
import re

BULLET_CHARS = "\u2022\u25cf\u25aa\u25e6\u2023\u2219\u00b7\uf0b7\uf0a7\uf0d8\uf0fc\uf0a8\uf076"

_WS = re.compile(r"[\s\u200b\u200c\u200d\ufeff]+")


def norm(s):
    """Strip everything that layout noise changes: spaces, ZWJ, punctuation."""
    return _WS.sub("", s or "")


# What a Hindi or English page can legitimately contain: Devanagari, printable
# ASCII, the Latin-1 punctuation a textbook uses (©, °, ×, ÷, fractions), the
# general punctuation block (dashes, quotes, bullets, ellipsis), currency (₹),
# arrows, maths operators and the geometric shapes used as bullets.
#
# Everything else is noise.  It arrives two ways: a legacy Devanagari font's
# broken character map puts Greek and Latin-Extended codepoints where the letters
# should be, and the OCR model itself emits the occasional Thai, Myanmar, Korean
# or Ethiopic character.  A word with one of those inside it is not a word, and
# written into the document it reads as noise, which for a blind reader is worse
# than a gap.
ALLOWED_RANGES = ((0x0020, 0x007E), (0x00A0, 0x00FF), (0x0900, 0x097F),
                  (0x2000, 0x206F), (0x20A0, 0x20BF), (0x2190, 0x21FF),
                  (0x2200, 0x22FF), (0x25A0, 0x25FF))
_NOT_ALLOWED = re.compile("[^%s]" % "".join(
    "%s-%s" % (re.escape(chr(low)), re.escape(chr(high)))
    for low, high in ALLOWED_RANGES))


# Line breaks and the other control characters a text layer uses to lay itself
# out are not evidence about the page.  pypdfium2 writes every line break as
# "\r\n", so a counter that strips "\n" but not "\r" finds one illegal
# character per line and calls a perfectly good layer a broken one: every page
# with two or more lines was then re-OCR'd, which damaged digital Hindi and
# made a long book take minutes instead of seconds.
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f]")


def unwritable_chars(text):
    """How many characters of this text could not belong to any real page."""
    cleaned = (text or "").replace("\n", "").replace("\t", "")
    return len(_NOT_ALLOWED.findall(_CONTROL.sub("", cleaned)))


def clean_inline(s):
    s = (s or "").replace("\u200b", "").replace("\u200c", "").replace("\uf0b7", "\u2022")
    s = _NOT_ALLOWED.sub("", s)
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def has_marker(line):
    """Does this line really start a list item?"""
    t = (line or "").lstrip()
    if not t:
        return False
    if t[0] in BULLET_CHARS:
        return True
    if re.match(r"^[-*\u2013\u2014]\s", t):
        return True
    if re.match(r"^\(?\d{1,3}[.)](\s|$)", t):
        return True
    if re.match(r"^\(?[\u0966-\u096f]{1,3}[.)](\s|$)", t):
        return True
    return False


def strip_bullet(text):
    t = (text or "").lstrip()
    while t and t[0] in BULLET_CHARS:
        t = t[1:].lstrip()
    t = re.sub(r"^[-*\u2022]\s+", "", t)
    return t.strip()


_DEVANAGARI_DIGITS = str.maketrans(
    "\u0966\u0967\u0968\u0969\u096a\u096b\u096c\u096d\u096e\u096f",
    "0123456789")


def numbering_depth(text):
    """'1.' -> 1, '2.3' -> 2, '4.1.2' -> 3, '२.१' -> 2, else None.

    A Hindi book numbers its sections in Devanagari digits, so "\u0968. \u0928\u0924\u0940\u091c\u0947"
    is a section and "\u0968.\u0967 ..." is a subsection.  Reading only ASCII digits left
    every heading in a scanned Hindi book at the same level.
    """
    t = (text or "").translate(_DEVANAGARI_DIGITS)
    m = re.match(r"^\s*\(?(\d{1,3}(?:\.\d{1,3})*)[.)]?(?:\s|$)", t)
    if not m:
        return None
    return min(3, m.group(1).count(".") + 1)


def unique_output_names(inputs, out_dir, suffix=".docx"):
    """One output path per input, and never the name of a file already there.

    Two PDFs both called report.pdf would otherwise write the same
    report.docx, and the second would quietly replace the first.  The first
    keeps its own name; the others take the folder name they came from (the
    file list shows it), then a number, and anything that would land on a file
    that already exists is numbered past it.  Returns [(input, output,
    renamed)] so the caller can say what it did before converting.
    """
    from pathlib import Path

    inputs = [Path(p) for p in inputs]
    out_dir = Path(out_dir)
    counts = collections.Counter(p.stem.lower() for p in inputs)
    taken = set()
    rows = []
    for path in inputs:
        base = path.stem
        same_name = counts[path.stem.lower()] > 1
        if same_name and path.parent.name:
            base = "%s - %s" % (path.stem, path.parent.name)
        candidate = base + suffix
        number = 2
        taken_by_batch = candidate.lower() in taken
        already_there = (out_dir / candidate).exists()
        while taken_by_batch or already_there:
            candidate = "%s (%d)%s" % (base, number, suffix)
            number += 1
            taken_by_batch = candidate.lower() in taken
            already_there = (out_dir / candidate).exists()
        taken.add(candidate.lower())
        if candidate == path.stem + suffix:
            reason = None
        elif same_name:
            reason = "another PDF in the list has the same name"
        elif already_there:
            reason = "a Word file with that name is already in the output folder"
        else:
            reason = "a Word file with that name is already in the output folder"
        rows.append((path, out_dir / candidate, reason))
    return rows


def short_error(text, limit=200):
    """The first sentence of a library message, without the dump after it."""
    text = " ".join(str(text).split())
    for marker in (" Details:", " Traceback", " Stacktrace"):
        if marker in text:
            text = text.split(marker)[0]
    return text[:limit]


# Everything lxml refuses: C0 controls except tab/newline/carriage return, and
# lone surrogates that arrive from a badly decoded text layer.
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")


def xml_safe(text):
    """Text Word will accept.  One control character used to kill a conversion."""
    if not text:
        return text
    return _BAD_XML.sub("", str(text))
