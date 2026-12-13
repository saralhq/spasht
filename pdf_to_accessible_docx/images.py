"""The pictures on the page, put back into the document.

A textbook page is not only words.  Illustrations, diagrams, maps and QR codes
carry part of what the page says, and a reader who cannot see the page gets
nothing from them unless they are in the Word file with alt text saying where
they came from.

Pictures are taken from the PDF's own image objects rather than from a
screenshot of the page, so an illustration keeps the resolution it was drawn
at.  A page that is one big scan of text is the exception: that image is the
page itself, and writing it would give the reader every page twice, once as
text and once as a picture.
"""

from __future__ import annotations

import shutil
import struct
import tempfile
import zlib
from pathlib import Path

# An image smaller than this on either side is a rule, a bullet or a speck on
# the scan, not a picture.  A QR code in a class 8 book measures about 45 pt.
MIN_SIDE_PT = 28.0
# A picture covering most of a page that also carries text is that page's own
# scan.
PAGE_SCAN_FRACTION = 0.75
PAGE_SCAN_MIN_CHARS = 200
# Longest side written into the Word file, in pixels: enough for print at the
# size it is placed, and small enough that a 232-page book stays a book.
MAX_SIDE_PX = 1600


def _png(width, height, rgb):
    """A PNG from 8-bit RGB rows, so no imaging library is needed."""
    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)  # filter: none
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + chunk(b"IEND", b""))


def _rgb_rows(bitmap):
    """(width, height, rgb bytes) from a pdfium bitmap, in any of its formats."""
    width, height = bitmap.width, bitmap.height
    channels = bitmap.n_channels
    stride = bitmap.stride
    fmt = bitmap.format
    data = bytes(bitmap.buffer)
    step = 1
    while max(width, height) // step > MAX_SIDE_PX:
        step += 1
    out_w = (width + step - 1) // step
    out_h = (height + step - 1) // step
    rgb = bytearray(out_w * out_h * 3)
    for oy in range(out_h):
        y = oy * step
        row = data[y * stride:y * stride + width * channels]
        base = oy * out_w * 3
        if fmt == 1:  # grey
            for ox in range(out_w):
                value = row[ox * step]
                at = base + ox * 3
                rgb[at:at + 3] = bytes((value, value, value))
            continue
        # BGR, BGRx and BGRA all keep blue first; the alpha byte, when there is
        # one, is dropped rather than composited: Word shows the picture on the
        # page's own white.
        red = row[2::channels]
        green = row[1::channels]
        blue = row[0::channels]
        rgb[base:base + out_w * 3:3] = red[::step]
        rgb[base + 1:base + out_w * 3:3] = green[::step]
        rgb[base + 2:base + out_w * 3:3] = blue[::step]
    return out_w, out_h, bytes(rgb)


class PageImages:
    """The pictures on each page of one PDF, written out as PNG files."""

    def __init__(self, pdf_path, out_dir=None):
        self.pdf_path = Path(pdf_path)
        self.out_dir = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="spasht-images-"))
        self._doc = None
        self._owns_dir = out_dir is None

    def _document(self):
        if self._doc is None:
            import pypdfium2 as pdfium

            self._doc = pdfium.PdfDocument(str(self.pdf_path))
        return self._doc

    def page_height(self, page_index):
        """Height of one page in points, or 0 when it cannot be read."""
        try:
            return float(self._document()[page_index].get_size()[1])
        except Exception:
            return 0.0

    def for_page(self, page_index, text_chars=0):
        """[(path, width_pt, height_pt, top_pt, left_pt)] for one page, top first."""
        try:
            import pypdfium2 as pdfium

            doc = self._document()
            if page_index >= len(doc):
                return []
            page = doc[page_index]
            page_w, page_h = page.get_size()
            found = []
            index = 0
            for obj in page.get_objects():
                if obj.type != pdfium.raw.FPDF_PAGEOBJ_IMAGE:
                    continue
                index += 1
                left, bottom, right, top = obj.get_bounds()
                width, height = right - left, top - bottom
                if width < MIN_SIDE_PT or height < MIN_SIDE_PT:
                    continue
                if (width * height >= PAGE_SCAN_FRACTION * page_w * page_h
                        and text_chars >= PAGE_SCAN_MIN_CHARS):
                    # This is the page's own scan, and the page is already here
                    # as text.
                    continue
                try:
                    bitmap = obj.get_bitmap(render=False)
                except Exception:
                    continue
                try:
                    out_w, out_h, rgb = _rgb_rows(bitmap)
                finally:
                    try:
                        bitmap.close()
                    except Exception:
                        pass
                path = self.out_dir / ("page%04d-%02d.png" % (page_index + 1, index))
                path.write_bytes(_png(out_w, out_h, rgb))
                found.append((path, width, height, top, left))
            found.sort(key=lambda item: -item[3])
            return found
        except Exception:
            # A picture that cannot be read is not a reason to lose the page.
            return []

    def close(self):
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:
                pass
            self._doc = None

    def cleanup(self):
        self.close()
        if self._owns_dir:
            shutil.rmtree(self.out_dir, ignore_errors=True)
