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
# A page scan with less ink than this share of its pixels is a blank page, and a
# picture of nothing is worse than no picture: it is announced as a graphic and
# it interrupts the text.
BLANK_INK = 0.0005
# The figure pass looks at the page in a grid of about this many cells across,
# so a whole page costs one array operation instead of millions of pixel reads.
FIGURE_GRID = 240
# A cell counts as ink when this share of it is dark.
FIGURE_CELL_INK = 0.02
# A figure is at least this many cells of ink, so a stray rule or a speck of
# scan noise is not written into the document as a diagram.
FIGURE_MIN_CELLS = 12


def _blank(width, height, rgb):
    """True when this picture is a page of nothing: no ink at all.

    A blank page in a scanned document is one big white image, and writing it
    puts a picture of nothing in the Word file, which a screen reader announces
    as a graphic and which tells the reader nothing.
    """
    if width < 1 or height < 1:
        return True
    step = max(1, min(width, height) // 200)
    dark = total = 0
    for y in range(0, height, step):
        base = y * width * 3
        for x in range(0, width, step):
            at = base + x * 3
            total += 1
            if rgb[at] < 160 or rgb[at + 1] < 160 or rgb[at + 2] < 160:
                dark += 1
    return total == 0 or dark < BLANK_INK * total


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
        # Page index -> the render the figure pass already made, so a page is
        # never rendered twice.
        self._renders = {}

    def _document(self):
        if self._doc is None:
            import pypdfium2 as pdfium

            self._doc = pdfium.PdfDocument(str(self.pdf_path))
        return self._doc

    @staticmethod
    def _blank(width, height, rgb):
        """True when this picture is a page of nothing: no ink at all."""
        return _blank(width, height, rgb)

    def page_height(self, page_index):
        """Height of one page in points, or 0 when it cannot be read."""
        try:
            return float(self._document()[page_index].get_size()[1])
        except Exception:
            return 0.0

    def _render(self, page_index, dpi):
        """(width, height, grey bytes, scale) for one page, cached per dpi."""
        key = (page_index, dpi)
        if key in self._renders:
            return self._renders[key]
        page = self._document()[page_index]
        scale = max(1.0, float(dpi) / 72.0)
        bitmap = page.render(scale=scale, grayscale=True)
        width, height = bitmap.width, bitmap.height
        if bitmap.format != 1:
            width, height, rgb = _rgb_rows(bitmap)
            grey = bytes(rgb[0::3])
        else:
            raw = bytes(bitmap.buffer)
            if bitmap.stride == width:
                grey = raw
            else:
                grey = b"".join(raw[y * bitmap.stride:y * bitmap.stride + width]
                                for y in range(height))
        result = (width, height, grey, scale)
        self._renders[key] = result
        return result

    @staticmethod
    def _ink_grid(width, height, grey):
        """A boolean grid: which cells of the page hold ink."""
        step = max(4, int(round(width / float(FIGURE_GRID))))
        cols, rows = width // step, height // step
        if cols < 2 or rows < 2:
            return None
        try:
            import numpy as np

            pixels = np.frombuffer(grey, dtype=np.uint8, count=width * height)
            pixels = pixels.reshape(height, width)[:rows * step, :cols * step]
            dark = pixels < 160
            share = dark.reshape(rows, step, cols, step).mean(axis=(1, 3))
            grid = share >= FIGURE_CELL_INK
        except Exception:
            grid = [[False] * cols for _ in range(rows)]
            for row in range(rows):
                base = row * step
                for col in range(cols):
                    dark = 0
                    for y in range(base, base + step):
                        line = grey[y * width:(y + 1) * width]
                        for value in line[col * step:(col + 1) * step]:
                            if value < 160:
                                dark += 1
                    grid[row][col] = dark >= FIGURE_CELL_INK * step * step
        return grid, step

    @staticmethod
    def _ink_share(width, height, grey):
        """How much of the page is dark at all, for spotting a blank page."""
        try:
            import numpy as np

            pixels = np.frombuffer(grey, dtype=np.uint8, count=width * height)
            return float((pixels < 160).mean())
        except Exception:
            step = max(1, width // 300)
            dark = total = 0
            for y in range(0, height, step):
                line = grey[y * width:(y + 1) * width]
                for value in line[::step]:
                    total += 1
                    if value < 160:
                        dark += 1
            return (dark / float(total)) if total else 0.0

    def _crop(self, page_index, width, height, grey, scale, box_px, tag):
        """Write one region of a page as a PNG, and describe it in points."""
        left, top, right, bottom = box_px
        pad = 4
        left, top = max(0, left - pad), max(0, top - pad)
        right, bottom = min(width, right + pad), min(height, bottom + pad)
        if right - left < 4 or bottom - top < 4:
            return None
        step = 1
        while max(right - left, bottom - top) // step > MAX_SIDE_PX:
            step += 1
        out_w = (right - left + step - 1) // step
        out_h = (bottom - top + step - 1) // step
        rgb = bytearray(out_w * out_h * 3)
        for oy in range(out_h):
            y = top + oy * step
            line = grey[y * width + left:y * width + right]
            for ox in range(out_w):
                value = line[min(len(line) - 1, ox * step)]
                at = (oy * out_w + ox) * 3
                rgb[at] = rgb[at + 1] = rgb[at + 2] = value
        path = self.out_dir / ("page%04d-%s.png" % (page_index + 1, tag))
        path.write_bytes(_png(out_w, out_h, bytes(rgb)))
        return (path, (right - left) / scale, (bottom - top) / scale,
                top / scale, left / scale)

    def figures(self, page_index, text_boxes, dpi, alt=""):
        """Pictures drawn on a page that the reader found no picture for.

        A scanned page is one image, so its diagrams are not image objects of
        their own: the reader sees the text and the drawing is left in the scan
        it came from, which the document never carries because the page is
        already here as text.  What is left of the page after the text boxes
        are taken out is the drawing, so that is what is measured and cropped.
        """
        try:
            if page_index >= len(self._document()):
                return []
            width, height, grey, scale = self._render(page_index, dpi)
            made = self._ink_grid(width, height, grey)
            if made is None:
                return []
            grid, step = made
            rows, cols = len(grid), len(grid[0])
            # Take the text out of the picture: what a text block covers is not
            # a drawing, and leaving it in would merge every figure into the
            # paragraph beside it.
            for box in text_boxes or ():
                try:
                    x0 = int(float(box[0]) / step) - 1
                    y0 = int(float(box[1]) / step) - 1
                    x1 = int(float(box[2]) / step) + 1
                    y1 = int(float(box[3]) / step) + 1
                except (TypeError, ValueError, IndexError):
                    continue
                for row in range(max(0, y0), min(rows, y1 + 1)):
                    line = grid[row]
                    for col in range(max(0, x0), min(cols, x1 + 1)):
                        line[col] = False
            candidates, seen = [], set()
            keep_out = []
            for box in text_boxes or ():
                try:
                    keep_out.append((float(box[0]) / scale, float(box[1]) / scale,
                                     float(box[2]) / scale, float(box[3]) / scale))
                except (TypeError, ValueError, IndexError):
                    continue
            for row in range(rows):
                for col in range(cols):
                    if not grid[row][col] or (row, col) in seen:
                        continue
                    stack, cells = [(row, col)], []
                    seen.add((row, col))
                    min_r = max_r = row
                    min_c = max_c = col
                    while stack:
                        r, c = stack.pop()
                        cells.append((r, c))
                        min_r, max_r = min(min_r, r), max(max_r, r)
                        min_c, max_c = min(min_c, c), max(max_c, c)
                        for dr in (-1, 0, 1):
                            for dc in (-1, 0, 1):
                                nr, nc = r + dr, c + dc
                                if 0 <= nr < rows and 0 <= nc < cols and grid[nr][nc] \
                                        and (nr, nc) not in seen:
                                    seen.add((nr, nc))
                                    stack.append((nr, nc))
                    if len(cells) < FIGURE_MIN_CELLS:
                        continue
                    box_px = (min_c * step, min_r * step,
                              min(cols, max_c + 1) * step, min(rows, max_r + 1) * step)
                    box_pt = ((box_px[2] - box_px[0]) / scale, (box_px[3] - box_px[1]) / scale)
                    if min(box_pt) < MIN_SIDE_PT:
                        continue
                    # A rule drawn round a table or a box drawn round a
                    # paragraph is a frame, not a figure: what is left of it
                    # after the text is taken out is the frame itself, and its
                    # box is mostly text.
                    left_pt, top_pt = box_px[0] / scale, box_px[1] / scale
                    right_pt, bottom_pt = box_px[2] / scale, box_px[3] / scale
                    area = max(0.0, (right_pt - left_pt) * (bottom_pt - top_pt))
                    covered = 0.0
                    for t_left, t_top, t_right, t_bottom in keep_out:
                        wide = max(0.0, min(right_pt, t_right) - max(left_pt, t_left))
                        tall = max(0.0, min(bottom_pt, t_bottom) - max(top_pt, t_top))
                        covered += wide * tall
                    if area > 0 and covered / area > 0.4:
                        continue
                    candidates.append(((left_pt, top_pt, right_pt, bottom_pt), box_px))
            # A diagram's own parts are not diagrams of their own: the circle
            # inside a labelled box is inside that box, and writing both would
            # put the same drawing in the document twice.
            candidates.sort(key=lambda item: -((item[0][2] - item[0][0]) * (item[0][3] - item[0][1])))
            kept = []
            for box_pt, box_px in candidates:
                inside = False
                for other, _px in kept:
                    wide = max(0.0, min(box_pt[2], other[2]) - max(box_pt[0], other[0]))
                    tall = max(0.0, min(box_pt[3], other[3]) - max(box_pt[1], other[1]))
                    area = max(0.0, (box_pt[2] - box_pt[0]) * (box_pt[3] - box_pt[1]))
                    if area > 0 and (wide * tall) / area >= 0.8:
                        inside = True
                        break
                if not inside:
                    kept.append((box_pt, box_px))
            found = []
            for box_pt, box_px in kept:
                cropped = self._crop(page_index, width, height, grey, scale, box_px,
                                     "fig%d" % (len(found) + 1))
                if cropped:
                    found.append(cropped)
            found.sort(key=lambda item: -item[3])
            return found
        except Exception:
            return []

    def for_page(self, page_index, text_chars=0, has_text=False):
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
                page_scan = (width * height >= PAGE_SCAN_FRACTION * page_w * page_h)
                if page_scan and has_text:
                    # This is the page's own scan, and the page is already here
                    # as text.  Writing it as well would give the reader the
                    # page twice, once read and once as a picture.
                    continue
                try:
                    bitmap = obj.get_bitmap(render=False)
                except Exception:
                    continue
                out_w, out_h, rgb = _rgb_rows(bitmap)
                if (page_scan or text_chars < PAGE_SCAN_MIN_CHARS) and _blank(out_w, out_h, rgb):
                    # A page that is only a picture, and a picture of nothing:
                    # a blank page is not something the reader is missing.
                    continue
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
