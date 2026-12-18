"""The seven things the 1.1 audit measured, each as one small check.

Nothing here converts a PDF: these are the decisions themselves, so a
regression shows up in a second rather than in a five-minute run.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pdf_to_accessible_docx.blocks import ElementSet, _mark_captions, _running_titles
from pdf_to_accessible_docx.blocks import repair_roman_markers
from pdf_to_accessible_docx.engine import broken_text_layer
from pdf_to_accessible_docx.images import PageImages
from pdf_to_accessible_docx.util import unwritable_chars


# ------------------------------------------------------- 1. the text layer
def test_a_line_break_is_not_a_broken_layer():
    # pypdfium2 writes every line break as "\r\n".  Counting the "\r" as a
    # character the page cannot hold is what made every digital page look like a
    # legacy font and be re-OCR'd.
    layer = "\u0935\u093f\u091c\u094d\u091e\u093e\u0928 \u0914\u0930 \u092a\u094d\u0930\u0947\u092e\r\n" \
            "\u0936\u093f\u0915\u094d\u0937\u093e \u092a\u0930 \u0927\u094d\u092f\u093e\u0928\r\n"
    assert unwritable_chars(layer) == 0
    assert broken_text_layer(layer) is False


def test_a_legacy_font_layer_is_still_caught():
    # The visible page is Hindi, the layer is Kruti Dev ASCII: legal characters,
    # no English words.
    layer = "Hkkjr ljdkj\r\nty laj{k.k fjiksVZ\r\n1- ifjp;\r\n;g fjiksVZ xkaoksa esa"
    assert broken_text_layer(layer) is True
    assert broken_text_layer(layer, ["KrutiDev010"]) is True
    assert broken_text_layer("The district committees reported intermittent supply.") is False


def test_a_good_layer_in_a_legacy_font_name_is_believed_by_its_characters():
    # Hindi characters are Hindi characters: a font name alone cannot turn real
    # Devanagari into noise.
    layer = "\u092f\u0939 \u0930\u093f\u092a\u094b\u0930\u094d\u091f \u0917\u093e\u0902\u0935\u094b\u0902 \u092e\u0947\u0902 \u0939\u0948\u0964"
    assert broken_text_layer(layer, ["SomeLegacyFont"]) is False


# ------------------------------------------------ 2. the answer numerals
def test_roman_answer_numbers_are_repaired_from_their_place():
    rows = [[(False, "(\u0915) \u0936\u092c\u094d\u0926\u093e\u0930\u094d\u0925"), (False, "[0] \u0905\u0902\u0924\u093f\u092e")],
            [(False, "(\u0916) \u0928\u093f\u092e\u094d\u0928\u0932\u093f\u0916\u093f\u0924"), (False, "[DD] \u0938\u092e\u0942\u0939")],
            [(False, "(\u0917) \u0935\u0943\u0928\u094d\u0926"), (False, "[DDD] \u0938\u092c\u0938\u0947 \u092a\u0940\u091b\u0947")]]
    fixed = repair_roman_markers(rows)
    assert [row[1][1] for row in fixed] == ["[i] \u0905\u0902\u0924\u093f\u092e",
                                            "[ii] \u0938\u092e\u0942\u0939",
                                            "[iii] \u0938\u092c\u0938\u0947 \u092a\u0940\u091b\u0947"]
    # The left column is untouched, and a marker that was readable is left alone.
    assert fixed[0][0][1] == rows[0][0][1]
    already = [[(False, "a"), (False, "[ii] b")]]
    assert repair_roman_markers(already) == already


# --------------------------------------------------- 3. a table's caption
def test_a_caption_the_reader_called_a_heading_becomes_a_caption():
    out = ElementSet()
    out.elements = [
        ("table", [[(True, "\u091c\u093f\u0932\u093e")], [(False, "\u0909\u0924\u094d\u0924\u0930\u092a\u0941\u0930")]]),
        ("heading", 1, "\u0924\u093e\u0932\u093f\u0915\u093e \u0967: \u091c\u093f\u0932\u0947 \u0915\u0947 \u0905\u0928\u0941\u0938\u093e\u0930 \u0906\u092a\u0942\u0930\u094d\u0924\u093f"),
    ]
    out.headings_seen.append((1, out.elements[1][2]))
    _mark_captions(out)
    assert out.elements[1][0] == "caption"
    assert out.headings_seen == [], "a caption is not a heading in the outline"


def test_a_caption_away_from_any_table_is_left_as_it_is():
    elements = [("para", "Table 1: a sentence that is not beside a table")]
    _mark_captions(elements)
    assert elements[0][0] == "para"


# ------------------------------------------------------- 4. running titles
class _Block(dict):
    pass


class _Page:
    def __init__(self, blocks):
        self.blocks = [{"text": text, "label": "Text", "bbox": [0, 0, 10, 10]} for text in blocks]
        self.markdown = ""
        self.source = "ocr"


def test_a_line_at_the_top_of_three_pages_is_the_running_title():
    pages = [_Page(["\u091c\u0932 \u0930\u093f\u092a\u094b\u0930\u094d\u091f", "body one"]),
             _Page(["\u091c\u0932 \u0930\u093f\u092a\u094b\u0930\u094d\u091f", "body two"]),
             _Page(["\u091c\u0932 \u0930\u093f\u092a\u094b\u0930\u094d\u091f", "body three"]),
             _Page(["\u091c\u0932 \u0930\u093f\u092a\u094b\u0930\u094d\u091f", "body four"])]
    running = _running_titles(pages)
    assert "\u091c\u0932\u0930\u093f\u092a\u094b\u0930\u094d\u091f" in running
    assert len(running) == 1


def test_two_pages_are_not_enough_to_call_a_line_a_running_title():
    pages = [_Page(["one", "body"]), _Page(["one", "body"]), _Page(["other", "body"])]
    assert _running_titles(pages) == set()


# --------------------------------------------------------- 5. blank pictures
def test_a_blank_page_image_is_recognised():
    width = height = 40
    white = bytes([255]) * (width * height * 3)
    ink = bytearray(white)
    for x in range(0, width * 3, 3):
        ink[3 * width * 20 + x] = 0
    assert PageImages._blank(width, height, white) is True
    assert PageImages._blank(width, height, bytes(ink)) is False
