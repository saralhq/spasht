"""Repair Devanagari text, and only where no correct word can be hurt.

OCR of Devanagari mixes up a few shapes, and the confusions are not
substitutions: `ज्ञ` is sometimes a misread `जा`, but `ज्ञान` is also a real
word, and `प्रेम`, `शास्त्र`, `पश्चिम` are all correct.  A blanket replace would
quietly wreck them.

So this module does one job: it repairs sequences that no correct Devanagari
word contains.  Everything else passes through untouched, byte for byte.

Repaired here:

* Unicode NFC, so the same letter is always spelled the same way;
* a zero-width joiner inside a conjunct, and a stray zero-width non-joiner
  (one straight after a halant is a real explicit halant and is kept);
* a vowel sign sitting on a halant, and a word that starts with a vowel sign;
* a doubled halant;
* a nukta written as a separate mark, written as one character instead;
* spaces around a danda.

Nothing in here guesses a word.
"""

from __future__ import annotations

import collections
import re
import unicodedata
from dataclasses import dataclass, field

VIRAMA = "\u094d"          # ्  halant
NUKTA = "\u093c"           # ़
ZWJ = "\u200d"
ZWNJ = "\u200c"
DANDA = "\u0964"           # ।
DDANDA = "\u0965"          # ॥

MATRA_CLASS = "\u093e-\u094c\u0962\u0963"      # ा ि ी ... ौ, ॢ ॣ (not the halant)
CONSONANT_CLASS = "\u0915-\u0939\u0958-\u095f"  # क ... ह, and the precomposed nukta forms

# Consonants that have a precomposed nukta form.  Unicode keeps these out of
# NFC (they are composition exclusions), so NFC splits them apart and this puts
# them back together: one character is easier to search for than two.
COMPOSED_NUKTA = {
    "\u0915": "\u0958",   # क -> क़
    "\u0916": "\u0959",   # ख -> ख़
    "\u0917": "\u095a",   # ग -> ग़
    "\u091c": "\u095b",   # ज -> ज़
    "\u0921": "\u095c",   # ड -> ड़
    "\u0922": "\u095d",   # ढ -> ढ़
    "\u092b": "\u095e",   # फ -> फ़
    "\u092f": "\u095f",   # य -> य़
}

_WORD_START = r"(^|[\s\u0964\u0965()\[\]{}\"'\u201c\u201d\u2018\u2019\-/|,;:])"


@dataclass
class NormalizeReport:
    changes: dict = field(default_factory=dict)
    lines: int = 0

    @property
    def fixed(self) -> int:
        return sum(self.changes.values())

    def summary(self) -> str:
        if not self.fixed:
            return ""
        return "Repaired %d spot%s in the Hindi text (%s)." % (
            self.fixed, "" if self.fixed == 1 else "s",
            ", ".join("%s: %d" % (name, count)
                      for name, count in sorted(self.changes.items())))

    def as_dict(self) -> dict:
        return {"changes": dict(self.changes), "fixed": self.fixed,
                "lines_checked": self.lines}


def _joiners(s, changes):
    """Drop zero-width joiners where they only break a conjunct."""
    s, n = re.subn(VIRAMA + ZWJ, VIRAMA, s)
    changes["zero-width joiner removed"] += n
    s, n = re.subn(ZWJ + VIRAMA, VIRAMA, s)
    changes["zero-width joiner removed"] += n
    # A ZWNJ straight after a halant is a real explicit halant and stays.
    s, n = re.subn("(?<!" + VIRAMA + ")" + ZWNJ, "", s)
    changes["zero-width non-joiner removed"] += n
    return s


def _initial_matra(s, changes):
    """ि cannot start a word: move it after the consonant it belongs to."""
    pattern = _WORD_START + "\u093f([" + CONSONANT_CLASS + "])"
    s, n = re.subn(pattern, lambda m: m.group(1) + m.group(2) + "\u093f", s)
    changes["vowel sign moved after its consonant"] += n
    return s


def _halant_before_matra(s, changes):
    """A vowel sign needs a consonant to sit on, never a halant."""
    s, n = re.subn(VIRAMA + "(?=[" + MATRA_CLASS + "])", "", s)
    changes["halant dropped before a vowel sign"] += n
    return s


def _double_halant(s, changes):
    s, n = re.subn(VIRAMA + "{2,}", VIRAMA, s)
    changes["repeated halant"] += n
    return s


def _nukta(s, changes, original):
    """One character instead of two, where the pair is really one letter.

    NFC splits these pairs apart (they are composition exclusions), so the count
    comes from the text as it arrived: a document that already used the single
    character has nothing repaired, even though it passes through the pair.
    """
    pattern = "([" + "".join(COMPOSED_NUKTA) + "])" + NUKTA
    changes["nukta written as a separate mark"] += len(re.findall(pattern, original))
    return re.sub(pattern, lambda m: COMPOSED_NUKTA[m.group(1)], s)


def _danda(s, changes):
    s, n = re.subn(r"[ \t]+([" + DANDA + DDANDA + "])", r"\1", s)
    changes["space before a danda"] += n
    s, n = re.subn("([" + DANDA + DDANDA + "])[ \t]{2,}", r"\1 ", s)
    changes["double space after a danda"] += n
    s, n = re.subn("([" + DANDA + DDANDA + "])(?=[^\\s" + DANDA + DDANDA +
                   r")\]}\"'\u201d\u2019|])", r"\1 ", s)
    changes["missing space after a danda"] += n
    return s


def normalize_text(text: str) -> tuple[str, dict]:
    """Apply every safe repair.  Returns (text, what changed and how often)."""
    original = text or ""
    changes = collections.Counter()
    s = unicodedata.normalize("NFC", original)
    s = _joiners(s, changes)
    s = _initial_matra(s, changes)
    s = _double_halant(s, changes)
    s = _halant_before_matra(s, changes)
    s = _nukta(s, changes, original)
    s = _danda(s, changes)
    if s == original:
        return s, {}
    return s, {name: count for name, count in changes.items() if count}


def normalize_elements(elements) -> tuple[list, NormalizeReport]:
    """Walk the document elements and repair every piece of text in them.

    Elements are the tuples blocks.build_elements produces: ("para", text),
    ("heading", level, text), ("list", fmt, [items]), ("table", rows).
    """
    report = NormalizeReport()

    def one(text):
        fixed, changes = normalize_text(text)
        for name, count in changes.items():
            report.changes[name] = report.changes.get(name, 0) + count
        report.lines += 1
        return fixed

    out = []
    for element in elements:
        kind = element[0]
        if kind in ("title", "para", "caption"):
            out.append((kind, one(element[1])))
        elif kind == "heading":
            out.append((kind, element[1], one(element[2])))
        elif kind == "list":
            out.append((kind, element[1], [one(item) for item in element[2]]))
        elif kind == "table":
            rows = []
            for row in element[1]:
                rows.append([(cell[0], one(cell[1])) for cell in row])
            out.append((kind, rows))
        else:
            out.append(element)
    return out, report
