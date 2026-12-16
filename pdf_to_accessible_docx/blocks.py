"""Turn Indra OCR pages into a flat list of document elements.

An element is a small tuple so it stays readable in a debugger and cheap to
serialise for the --keep-md dump:

    ("title", text)
    ("heading", level, text)
    ("para", text)
    ("caption", text)
    ("list", "bullet"|"number", [item, ...])
    ("table", [[(is_header, text), ...], ...])
"""

from __future__ import annotations

import collections
import html as htmlmod
import re
from dataclasses import dataclass, field

from .images import PageImages
from .textlayer import pdf_outline, pdf_page_lines, size_for_block
from .util import clean_inline, has_marker, norm, numbering_depth, strip_bullet

SKIP_LABELS = {"Page-Header", "Page-Footer"}

# "Table 1: ..." / "तालिका 2 ..." beside a table is that table's caption, even
# when Indra labels it as ordinary text.  Word wants the caption on the table
# itself for its accessibility checker.
#
# The number has to be followed by a colon, a full stop, a dash or the end of
# the paragraph.  A sentence that happens to open with "Table 1 lists the ..."
# is a cross-reference in the text, not the table's caption, and making it one
# tells a screen reader that sentence is what the table is called.
CAPTION_RE = re.compile(
    r"^\s*(?:table|figure|chart|map|\u0924\u093e\u0932\u093f\u0915\u093e|"
    r"\u091a\u093f\u0924\u094d\u0930|\u0906\u0915\u0943\u0924\u093f)"
    r"\s*[\d\u0966-\u096fIVXivx]+\s*(?:[:.\-\u2013\u2014]|$)", re.I)

# A caption is a label, not a paragraph: past this length it is prose.
MAX_CAPTION_CHARS = 200

# A round bullet read by OCR comes back as one of these instead of a bullet.
CONFUSED_BULLETS = set("DdeEoO\u00a9\u00ae*\u2022\u25cf\u25aa-\u2013\u2014vV")


# Word refuses more than 63 columns, so no single cell can span more than that.
_MAX_SPAN = 63
_SPAN_ATTR = r'%s\s*=\s*"?\s*(\d+)'


def _span(attrs, name):
    m = re.search(_SPAN_ATTR % name, attrs or "", re.I)
    if not m:
        return 1
    try:
        return max(1, min(_MAX_SPAN, int(m.group(1))))
    except ValueError:
        return 1


def parse_html_table(table_html):
    """[[(is_header, text), ...], ...] from Indra's <table> HTML.

    A cell that spans columns or rows is laid out over the grid it covers, so
    every row of the table has the same columns and each cell's text stays under
    its own heading.  Counting a colspan="2" cell as one cell shifted every cell
    after it one column to the left, which turned a worksheet's sub-questions
    and a matching exercise's two halves into the wrong columns.
    """
    rows = []
    # column index -> [rows still to fill, is_header, text], for rowspan cells.
    pending = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table_html, re.S | re.I):
        cells = []
        for m in re.finditer(r"<t([hd])([^>]*)>(.*?)</t\1>", tr, re.S | re.I):
            txt = re.sub(r"<[^>]+>", " ", m.group(3))
            txt = htmlmod.unescape(txt)
            txt = re.sub(r"\s*\n\s*", " ", txt)
            cells.append((m.group(1).lower() == "h", clean_inline(txt),
                          _span(m.group(2), "colspan"), _span(m.group(2), "rowspan")))
        if not cells and not pending:
            continue
        row = []
        col = 0
        queue = list(cells)

        def take_pending(column):
            left, is_header, text = pending[column]
            row.append((is_header, text))
            if left <= 1:
                del pending[column]
            else:
                pending[column] = [left - 1, is_header, text]

        while queue or col in pending:
            if col in pending:
                take_pending(col)
                col += 1
                continue
            is_header, text, colspan, rowspan = queue.pop(0)
            for k in range(colspan):
                row.append((is_header, text if k == 0 else ""))
                if rowspan > 1:
                    pending[col + k] = [rowspan - 1, is_header, text if k == 0 else ""]
            col += colspan
        while col in pending:
            take_pending(col)
            col += 1
        if row:
            rows.append(row)
    return rows


# Two items stand in the same row when they share at least this much of the
# shorter one's height.  Less than that is one item beside the gap between two
# others, and it keeps a row of its own rather than being paired with a guess.
SAME_ROW = 0.5

# A block that can hold the two halves of an exercise.  A table, a heading or a
# picture is its own kind of thing and is left to its own pass.
TEXTISH_LABELS = {"Text", "Footnote", "Table-Of-Contents", "Form"}

# One item of an exercise is a marker and a few words.  Past this it is prose
# that happens to begin with a marker.
MAX_EXERCISE_WORDS = 20

# A line that opens a new item in a column: "(\u0915)", "(4)", "[ii]", "3.".
_ITEM_MARKER = re.compile(
    r"""^\s*
        (?:[\(\[\{]\s*)?
        (?:\d{1,3}|[\u0966-\u096f]{1,3}|[\u0915-\u0939]|[A-Za-z]{1,4})
        \s*[\)\]\}\.\-:]
    """, re.X)


def _line_box(line):
    """x0, y0, x1, y1 of a line: the reader calls it ``box``, a block ``bbox``."""
    box = getattr(line, "box", None) or getattr(line, "bbox", None)
    if not box or len(box) < 4:
        return None
    return float(box[0]), float(box[1]), float(box[2]), float(box[3])


def _lines_inside(page, block):
    """The page's own lines that stand inside this block's box, top first.

    The box is the boundary.  A matching exercise is a table on the page, and
    the sentence that introduces it and the paragraph after it are the page's
    text, not rows of the table, so only what stands inside the box is read.
    """
    box = block.get("bbox") or ()
    if len(box) < 4:
        return []
    x0, y0, x1, y1 = (float(v) for v in box[:4])
    inside = []
    for line in getattr(page, "lines", None) or []:
        b = _line_box(line)
        if b is None:
            continue
        cx, cy = (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0
        if not (x0 - 1 <= cx <= x1 + 1 and y0 - 1 <= cy <= y1 + 1):
            continue
        text = clean_inline(getattr(line, "text", "") or "")
        if text:
            inside.append((b, text))
    inside.sort(key=lambda item: (item[0][1], item[0][0]))
    return inside


def _two_columns(lines):
    """(left items, right items) when these lines stand in two columns."""
    if len(lines) < 4:
        return None
    height = _median_height(lines)
    split = _column_split(lines, height)
    if split is None:
        return None
    left, right = [], []
    for box, text in lines:
        if box[0] < split < box[2]:
            # A line that runs across the gap is the page's own text, not a
            # cell of anything: it is the boundary of the exercise.
            return None
        if (box[0] + box[2]) / 2.0 < split:
            left.append((box, text))
        else:
            right.append((box, text))
    return _column_items(left, height), _column_items(right, height)


def _may_hold_exercise(block):
    return (block.get("label") in TEXTISH_LABELS
            and bool((block.get("text") or "").strip()))


def _is_exercise_item(text):
    """Is this the whole of one item of an exercise: a marker and its words?"""
    if not text or len(text.split()) > MAX_EXERCISE_WORDS:
        return False
    return bool(_ITEM_MARKER.match(text))


def exercise_rows(lines):
    """Rows when these lines are the two halves of one matching exercise.

    Both halves have to be lists - every item carries its own marker - because
    that is what separates an exercise from two columns of prose set side by
    side.  Without it, a page laid out in two columns would be rebuilt as a
    table of fragments.
    """
    found = _two_columns(lines)
    if found is None:
        return None
    left, right = found
    if len(left) < 2 or len(right) < 2:
        return None
    if not all(_is_exercise_item(item[2]) for item in left + right):
        return None
    if (min(item[1] for item in left) >= max(item[1] for item in right)
            or min(item[1] for item in right) >= max(item[1] for item in left)):
        # One list under the other, not two halves beside each other.
        return None
    pairs = _pair_by_height(left, right)
    if not _mostly_paired(left, right, pairs):
        return None
    placed = []
    for i, item in enumerate(left):
        j = pairs.get(i)
        placed.append((item[0], [item[2], right[j][2] if j is not None else ""]))
    paired = set(pairs.values())
    for j, item in enumerate(right):
        if j not in paired:
            placed.append((item[0], ["", item[2]]))
    placed.sort(key=lambda row: row[0])
    return [[(False, texts[0]), (False, texts[1])] for _top, texts in placed]


def find_exercises(page):
    """({first block index: rows}, {block index used}) for the page's exercises.

    A run of neighbouring text blocks is read as one exercise for as long as
    adding the next block still leaves two columns of marked items.  The run
    stops at the first block that does not, so the prose above and below an
    exercise is never pulled into it.
    """
    blocks = getattr(page, "blocks", None) or []
    found, used = {}, set()
    start = 0
    while start < len(blocks):
        if not _may_hold_exercise(blocks[start]):
            start += 1
            continue
        lines, best, index = [], None, start
        while index < len(blocks) and _may_hold_exercise(blocks[index]):
            lines.extend(_lines_inside(page, blocks[index]))
            rows = exercise_rows(lines)
            if rows:
                best = (rows, index + 1)
            elif best is not None:
                break
            index += 1
        if best is None:
            start += 1
            continue
        rows, after = best
        found[start] = rows
        used.update(range(start, after))
        start = after
    return found, used


def _median_height(inside):
    heights = sorted(b[3] - b[1] for b, _ in inside)
    return heights[len(heights) // 2] or 1.0


def _column_split(inside, height):
    """The x that divides two columns of lines, or None when they do not divide.

    The widest vertical space that runs down the middle of the block is the
    gap between the columns.  A gap no wider than the space between two words
    is not a column gap.
    """
    boxes = sorted((b[0], b[2]) for b, _ in inside)
    widest = None
    for k in range(1, len(boxes)):
        left_edge = max(b[1] for b in boxes[:k])
        right_edge = min(b[0] for b in boxes[k:])
        gap = right_edge - left_edge
        if gap > 0 and (widest is None or gap > widest[1]):
            widest = ((left_edge + right_edge) / 2.0, gap)
    if widest is None or widest[1] < max(0.8 * height, 8.0):
        return None
    return widest[0]


def _column_items(lines, height):
    """[(top, bottom, text)] for the lines of one column, top first.

    A line that carries its own marker, or that stands more than half a line
    away from the one above it, opens a new item.  Any other line is the rest
    of the item above it: an answer that ran onto a second line is one answer.
    """
    items = []
    for box, text in lines:
        if not items:
            items.append([box[1], box[3], text])
            continue
        gap = box[1] - items[-1][1]
        token = _first_token(text)
        opens = bool(_ITEM_MARKER.match(text)) or (
            token is not None and token in CONFUSED_BULLETS)
        if opens or gap > 1.2 * height:
            items.append([box[1], box[3], text])
        else:
            items[-1][1] = max(items[-1][1], box[3])
            items[-1][2] = (items[-1][2] + " " + text).strip()
    return [tuple(item) for item in items]


def _pair_by_height(left, right):
    """{left index: right index}: the two columns lined up by where they stand.

    Both columns are walked in order and an item may be passed over on either
    side, so a word with nothing beside it does not push the rest down by one.
    Two items are lined up when they overlap vertically; the pairing that
    covers the most of both columns wins.
    """
    n, m = len(left), len(right)

    def overlap(i, j):
        top = max(left[i][0], right[j][0])
        bottom = min(left[i][1], right[j][1])
        if bottom <= top:
            return 0.0
        shortest = min(left[i][1] - left[i][0], right[j][1] - right[j][0])
        return (bottom - top) / max(1.0, shortest)

    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        back[i][0] = "skip-left"
    for j in range(1, m + 1):
        back[0][j] = "skip-right"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            choice, how = best[i - 1][j], "skip-left"
            if best[i][j - 1] > choice:
                choice, how = best[i][j - 1], "skip-right"
            shared = overlap(i - 1, j - 1)
            if shared >= SAME_ROW and best[i - 1][j - 1] + shared > choice:
                choice, how = best[i - 1][j - 1] + shared, "pair"
            best[i][j], back[i][j] = choice, how
    pairs = {}
    i, j = n, m
    while i and j:
        how = back[i][j]
        if how == "pair":
            pairs[i - 1] = j - 1
            i -= 1
            j -= 1
        elif how == "skip-left":
            i -= 1
        else:
            j -= 1
    return pairs


def _mostly_paired(left, right, pairs):
    """Is the page really saying these two lists stand row for row?

    An item may have no partner - one list can be longer than the other - but
    when most of them have none, the two lists are simply side by side, and a
    table of alternating empty cells would invent rows the page does not have.
    """
    return len(pairs) * 2 >= min(len(left), len(right))


def _words(cells):
    """The words of a set of cells, so two ways of grouping them can be compared."""
    words = collections.Counter()
    for cell in cells:
        for token in (cell or "").split():
            token = norm(token)
            if token:
                words[token] += 1
    return words


def aligned_two_column_rows(rows, page, block):
    """``rows`` with the two columns paired by height, or None to keep them.

    The reader pairs a table's cells by counting: the first cell of the left
    column with the first cell of the right one.  A matching exercise does not
    hold the same number of items on both sides - an answer can run to two
    lines, the last few words have nothing written beside them - and once the
    columns differ by one, every item after it is paired with its neighbour's
    answer.  Counting equal numbers is no better: it cannot see where a row
    starts.  The page can: two items belong in one row when they stand at the
    same height, and an item with nothing beside it keeps a row of its own.
    """
    if not rows or any(len(row) != 2 for row in rows):
        return None
    inside = _lines_inside(page, block)
    if len(inside) < 4:
        return None
    height = _median_height(inside)
    split = _column_split(inside, height)
    if split is None:
        return None
    left = _column_items([l for l in inside if (l[0][0] + l[0][2]) / 2.0 < split], height)
    right = _column_items([l for l in inside if (l[0][0] + l[0][2]) / 2.0 >= split], height)
    if len(left) < 2 or not right:
        return None
    # The same words, or these are not that table's lines and the reader's
    # rows stand as they are.
    if _words([c for row in rows for c in (row[0][1], row[1][1])]) != _words(
            [item[2] for item in left] + [item[2] for item in right]):
        return None
    pairs = _pair_by_height(left, right)
    if not _mostly_paired(left, right, pairs):
        return None
    placed = []
    for i, item in enumerate(left):
        j = pairs.get(i)
        placed.append((item[0], [item[2], right[j][2] if j is not None else ""]))
    paired = set(pairs.values())
    for j, item in enumerate(right):
        if j not in paired:
            placed.append((item[0], ["", item[2]]))
    placed.sort(key=lambda row: row[0])
    header = bool(rows[0][0][0] or rows[0][1][0])
    out = []
    for position, (_top, texts) in enumerate(placed):
        is_header = header and position == 0
        out.append([(is_header, texts[0]), (is_header, texts[1])])
    if [[a[1] for a in row] for row in out] == [[a[1] for a in row] for row in rows]:
        # The page and the reader already agree: nothing to re-pair.
        return None
    return out


def _first_token(line):
    t = (line or "").lstrip()
    m = re.match(r"^(\S)\s+", t)
    return m.group(1) if m else None


def split_list_block(raw_lines):
    """('bullet'|'number', [item, ...]) when these lines are a list, else None.

    Two cases: a real bullet or number marker, and the common OCR confusion
    where every line starts with the same look-alike character (a round bullet
    often comes back as "D", "o" or "e").
    """
    if not raw_lines:
        return None, [], None
    marked = [has_marker(l) for l in raw_lines]
    if any(marked):
        numbered = sum(1 for l, m in zip(raw_lines, marked)
                       if m and re.match(r"^\(?[\d\u0966-\u096f]{1,3}[.)]", l))
        fmt = "number" if numbered * 2 >= sum(marked) else "bullet"
        items = []
        for line, is_marked in zip(raw_lines, marked):
            if is_marked:
                items.append(strip_bullet(line))
            elif items:
                items[-1] = (items[-1] + " " + line).strip()
            else:
                items.append(strip_bullet(line))
        return fmt, items, None

    if len(raw_lines) >= 2:
        tokens = [_first_token(l) for l in raw_lines]
        counts = collections.Counter(t for t in tokens if t)
        if counts:
            token, hits = counts.most_common(1)[0]
            if token in CONFUSED_BULLETS and hits >= max(2, int(0.6 * len(raw_lines))):
                items = []
                for line in raw_lines:
                    t = line.lstrip()
                    if t.startswith(token) and t[len(token):len(token) + 1].isspace():
                        t = t[len(token):].lstrip()
                    items.append(t.strip())
                return "bullet", items, token
    return None, [], None


@dataclass
class ElementSet:
    elements: list = field(default_factory=list)
    headings_seen: list = field(default_factory=list)
    body_size: float | None = None
    heading_sizes: list = field(default_factory=list)
    title: str | None = None
    # How many page headers and footers were dropped, so the result can say so
    # instead of losing them silently.
    furniture_dropped: int = 0
    # False when the heading levels are a guess: nothing in the document gave a
    # hierarchy, so the result must not imply a structure it invented.
    heading_levels_inferred: bool = True
    # Which signal decided the levels, for the report and for --verbose.
    heading_level_source: str = ""
    # How many pictures were carried into the document, and where they were
    # written while the .docx was being built.
    images: int = 0
    image_dir: str | None = None
    # Pages that had no readable text of their own and are in the document as
    # the picture of the page.  Nothing is lost, so nothing is announced as
    # missing; the result may still say the page is there as a picture.
    pages_as_pictures: list = field(default_factory=list)

    @property
    def levels(self):
        return sorted({lv for lv, _ in self.headings_seen})


def _block_line_height(block):
    """One line's height in points, from the box the reader drew around it.

    A scan has no font sizes at all, so the height of the line is what there is
    to rank headings by.  A block of several lines is divided by its line count,
    so it can be compared with a one-line heading.
    """
    bbox = block.get("bbox")
    if not bbox or len(bbox) < 4:
        return None
    try:
        height = abs(float(bbox[3]) - float(bbox[1]))
    except (TypeError, ValueError):
        return None
    if height <= 0:
        return None
    lines = max(1, (block.get("text") or "").count("\n") + 1)
    return height / lines


def _cluster(values, tolerance):
    """Distinct sizes, biggest first, with near-equal ones counted as one.

    Font sizes from a text layer are exact, so 4% is enough to tell two levels
    apart.  Measured line heights are not: the same heading can measure 37 and
    33 on the same page, and a tighter rule would invent a level out of that.
    """
    merged = []
    for value in sorted({round(v, 1) for v in values if v}, reverse=True):
        if merged and abs(merged[-1] - value) / max(merged[-1], 0.1) <= tolerance:
            continue
        merged.append(value)
    return merged


def _levels_from_outline(pdf_path, header_blocks):
    """Levels from the PDF's own bookmarks, when it has an outline that matches.

    Nothing is guessed here: the document says what its structure is.  It is
    only used when it actually covers the headings, at least 40% of them and at
    least two, so one stray bookmark cannot restructure a whole document.
    """
    entries = pdf_outline(pdf_path)
    if not entries:
        return None
    by_title = {}
    for title, level in entries:
        by_title.setdefault(norm(clean_inline(title)), level)
    levels = [by_title.get(norm(clean_inline(text))) for _p, _b, text, _s in header_blocks]
    matched = sum(1 for lv in levels if lv)
    if matched < 2 or matched < 0.4 * len(header_blocks):
        return None
    return levels


def _levels_from_numbering(header_blocks):
    """Levels from the document's own section numbers.

    "1." is one level, "1.1" two, "2.2.1" three, in ASCII or Devanagari digits.
    The shallowest depth the document uses becomes level 1, so a book whose
    sections start at "3." is not three levels deep.  This is structure, not a
    keyword rule: no word is ever looked at, only the number in front of it.
    """
    depths = [numbering_depth(text) for _p, _b, text, _s in header_blocks]
    distinct = {d for d in depths if d}
    numbered = sum(1 for d in depths if d)
    if len(distinct) < 2 or numbered < max(2, int(0.5 * len(header_blocks))):
        return None
    base = min(distinct)
    return [min(3, d - base + 1) if d else None for d in depths]


def _heading_levels(pages, pdf_path, dpi, verbose):
    """Decide H1/H2/H3 for every Section-Header block, and say how it decided.

    Indra says "this is a heading" but not which level, so the level comes from
    the strongest source the document offers, in this order:

    1. the PDF's own outline (bookmarks), which is the document's own statement;
    2. the depth of its section numbering ("1." against "1.1");
    3. the font size, from the text layer of a digital PDF;
    4. the measured line height, which is all a scan has.

    When none of them gives a hierarchy, every heading stays level 1 rather than
    inventing one, and `heading_levels_inferred` is False so the result can say
    so.
    """
    all_sizes = collections.Counter()
    for pno, page in enumerate(pages):
        try:
            for txt, size, _y in pdf_page_lines(pdf_path, pno)[0]:
                all_sizes[size] += len(txt)
        except Exception:
            pass
    body_size_guess = all_sizes.most_common(1)[0][0] if all_sizes else None

    # What ordinary body text measures, for a scan with no font sizes at all:
    # a heading stands out by being taller than this.
    body_heights = []
    for page in pages:
        for block in getattr(page, "blocks", None) or []:
            if block.get("label") in ("Text", "List-Group") and len(block.get("text") or "") >= 20:
                height = _block_line_height(block)
                if height:
                    body_heights.append(height)
    body_height_guess = None
    if body_heights:
        body_heights.sort()
        body_height_guess = body_heights[len(body_heights) // 2]

    header_blocks = []  # (page_no, block_no, text, size_or_measured_height)
    measured_is_size = False
    for pno, page in enumerate(pages):
        try:
            lines, page_h = pdf_page_lines(pdf_path, pno)
        except Exception:
            lines, page_h = [], 0.0
        for bno, block in enumerate(getattr(page, "blocks", None) or []):
            label = block.get("label")
            size = (size_for_block(block.get("text") or "", lines, block.get("bbox"), page_h, dpi)
                    if lines else None)
            if size:
                measured_is_size = True
            else:
                size = _block_line_height(block)
            if label == "List-Group" and size:
                # Indra sometimes labels a real heading as a list line.  A single
                # line set larger than body text is a heading: by font size on a
                # digital page, by measured height on a scan.  Nothing here looks
                # at the words, only at how big they are.
                text = block["text"].strip()
                taller = ((lines and body_size_guess and size > body_size_guess * 1.05)
                          or (not lines and body_height_guess
                              and size > body_height_guess * 1.10))
                if taller and "\n" not in text and not re.match(r"^\s*[\u2022\uf0b7\-*]", text):
                    label = "Section-Header"
            if label == "Section-Header":
                header_blocks.append((pno, bno, block["text"], size))

    tolerance = 0.04 if measured_is_size else 0.12

    def same(a, b, tol=None):
        if measured_is_size:
            return abs(a - b) <= 0.5
        return abs(a - b) <= (tol if tol is not None else 0.06) * max(a, b)

    # A document title is one line, set much larger than any heading, at the top
    # of page 1.  Letting it eat Heading 1 would push every real section down a
    # level, so it becomes the Word "Title" style and the sections keep theirs.
    #
    # The title test uses a tight clustering even on a scan: measured heights of
    # Devanagari headings drift by a few percent with the matras on the line, so
    # the loose tolerance used for ranking would swallow a real title.
    tight = _cluster([h[3] for h in header_blocks], 0.04)
    title_key = None
    if len(tight) >= 2 and tight[0] >= tight[1] * 1.3:
        top = [h for h in header_blocks if h[3] and same(h[3], tight[0], 0.02)]
        if len(top) == 1 and top[0][0] == 0 and top[0][1] == header_blocks[0][1]:
            title_key = (top[0][0], top[0][1])

    ranked = [h[3] for h in header_blocks
              if not (title_key and (h[0], h[1]) == title_key)]
    merged = _cluster(ranked, tolerance)

    size_levels = None
    if len(merged) >= 2:
        level_by_size = {size: min(3, i + 1) for i, size in enumerate(merged)}

        def level_for(size):
            if size is None:
                return None
            nearest = min(merged, key=lambda s: abs(s - size))
            return level_by_size[nearest]

        size_levels = [None if (title_key and (h[0], h[1]) == title_key) else level_for(h[3])
                       for h in header_blocks]

    chosen, source = None, "nothing to go on"
    for name, levels in (
            ("the PDF outline", _levels_from_outline(pdf_path, header_blocks)),
            ("section numbering", _levels_from_numbering(header_blocks)),
            ("font size" if measured_is_size else "line height", size_levels)):
        if levels and any(lv for lv in levels):
            chosen, source = levels, name
            break

    levels = {}
    previous = 1
    for i, (pno, bno, text, size) in enumerate(header_blocks):
        if title_key and (pno, bno) == title_key:
            continue
        lv = chosen[i] if chosen else None
        if lv is None and size_levels:
            lv = size_levels[i]
        if lv is None:
            lv = previous
        lv = max(1, min(3, lv))
        levels[(pno, bno)] = lv
        previous = lv
        if verbose:
            print("  heading p%d size=%s level=%d from %s :: %s"
                  % (pno + 1, size, lv, source, clean_inline(text)[:60]))

    if levels:
        counts = collections.Counter(levels.values())
        common, count = counts.most_common(1)[0]
        if len(counts) > 1 and count >= 0.8 * len(levels):
            # Nearly every heading measured the same size, and only a handful
            # measured differently.  That is not a hierarchy: it is one size of
            # heading and a few outliers, and using it puts a whole book at
            # "heading level 3" with nothing above it.  Flat headings are
            # honest and navigable; an outline that starts at level 3 is not.
            levels = {key: 1 for key in levels}
            return levels, body_size_guess, merged, title_key, False, "one size of heading"
    if levels and 1 not in set(levels.values()):
        # An outline with nothing at level 1 is not a hierarchy.  A screen
        # reader's heading list would open at level 3 with nothing above it, and
        # the reader would hear "heading level 3" for a chapter title.  The
        # measurement gave sizes, not structure, so the headings stay flat
        # rather than implying a shape the document does not have.
        levels = {key: 1 for key in levels}
        return levels, body_size_guess, merged, title_key, False, "no level 1 in the outline"
    return levels, body_size_guess, merged, title_key, bool(chosen), source


def _emit_page(pno, page, out, levels, title_key, keep_furniture, positions=None):
    """Turn one page's blocks into elements, appending them to ``out``.

    ``positions`` collects (top y of the block, index of its first element) so a
    picture can be written where it sits on the page instead of at the end.
    """
    tables_html = re.findall(r"<table>.*?</table>", page.markdown or "", re.S | re.I)
    table_i = 0
    # A matching exercise is two lists beside each other, and the reader
    # flattens it into one paragraph.  Where the page itself shows the two
    # halves, they are written as a table whose rows are the items that stand
    # side by side.
    exercises, exercise_blocks = find_exercises(page)
    list_buffer = {"fmt": None, "items": [], "token": None}

    def flush_list():
        if list_buffer["items"]:
            out.elements.append(("list", list_buffer["fmt"], list_buffer["items"]))
            list_buffer["items"] = []
            list_buffer["fmt"] = None
            list_buffer["token"] = None

    def add_list(fmt, items, token=None):
        if list_buffer["fmt"] and list_buffer["fmt"] != fmt:
            flush_list()
        list_buffer["fmt"] = fmt
        if token:
            list_buffer["token"] = token
        list_buffer["items"].extend(items)

    for bno, block in enumerate(page.blocks):
        label = block["label"]
        if positions is not None:
            bbox = block.get("bbox") or ()
            positions.append((float(bbox[1]) if len(bbox) >= 2 else None,
                              len(out.elements)))
        if bno in exercises:
            flush_list()
            out.elements.append(("table", exercises[bno]))
            continue
        if bno in exercise_blocks:
            continue
        text = block["text"] or ""
        if label in SKIP_LABELS and not keep_furniture:
            out.furniture_dropped += 1
            continue
        raw_lines = [clean_inline(l) for l in text.split("\n") if l.strip()]

        # A block the level pass promoted from List-Group to a heading is a
        # heading here too, or it would be given a level and then written
        # out as a list item.
        if label == "Section-Header" or (pno, bno) in levels:
            flush_list()
            clean = clean_inline(text.replace("\n", " "))
            if not clean:
                continue
            if title_key and (pno, bno) == title_key:
                out.elements.append(("title", clean))
                out.title = clean
                continue
            lv = levels.get((pno, bno), 1)
            out.elements.append(("heading", lv, clean))
            out.headings_seen.append((lv, clean))
        elif label == "List-Group":
            found = split_list_block(raw_lines)
            if found[0] is None:
                # No bullet or number anywhere: justified prose that Indra
                # grouped as a list.  Keep it a paragraph instead.
                flush_list()
                para = clean_inline(" ".join(raw_lines))
                if para:
                    out.elements.append(("para", para))
                continue
            add_list(*found)
        elif label == "Table":
            flush_list()
            if table_i < len(tables_html):
                rows = parse_html_table(tables_html[table_i])
                table_i += 1
                if rows:
                    # A two-column exercise whose two halves do not line up
                    # cell for cell is paired from the page itself, not by
                    # counting the cells.
                    aligned = aligned_two_column_rows(rows, page, block)
                    out.elements.append(("table", aligned or rows))
        elif label == "Caption":
            flush_list()
            out.elements.append(("caption", clean_inline(text.replace("\n", " "))))
        else:  # Text, Footnote, Table-Of-Contents, Form, anything else
            found = split_list_block(raw_lines) if len(raw_lines) > 1 else (None, [], None)
            if found[0] is None and len(raw_lines) == 1 and list_buffer["token"]:
                # One more bullet read as the same look-alike character:
                # it belongs to the list that is still open.
                line = raw_lines[0]
                token = list_buffer["token"]
                if line.startswith(token + " "):
                    found = ("bullet", [line[len(token):].strip()], None)
            if found[0] is not None:
                add_list(*found)
                continue
            flush_list()
            para = clean_inline(" ".join(text.split("\n")))
            if para:
                out.elements.append(("para", para))
    flush_list()


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_TABLE = re.compile(r"<table>.*?</table>", re.S | re.I)


def _markdown_elements(text):
    """Elements from the reader's own markdown, for a page with no blocks."""
    elements = []

    def lines(chunk):
        for raw in chunk.splitlines():
            line = raw.strip()
            if not line:
                continue
            m = _MD_HEADING.match(line)
            if m:
                heading = clean_inline(m.group(2))
                if heading:
                    elements.append(("heading", min(3, len(m.group(1))), heading))
                continue
            if not line.strip("#"):
                # A heading mark with no heading under it: nothing to write.
                continue
            clean = clean_inline(re.sub(r"^[-*]\s+", "", line))
            if clean:
                elements.append(("para", clean))

    pos = 0
    for m in _MD_TABLE.finditer(text):
        lines(text[pos:m.start()])
        rows = parse_html_table(m.group(0))
        if rows:
            elements.append(("table", rows))
        pos = m.end()
    lines(text[pos:])
    return elements


def _page_text_elements(page, out):
    """What a page still gives when its blocks gave nothing at all.

    A page the layout pass hands back with no blocks is not an empty page.  The
    reader still has its markdown, and a single coloured line, a lone table or a
    page of plain paragraphs can end up there with no block at all.  Taking the
    page's silence for emptiness is what lost two whole pages of a 232-page book.
    """
    elements = _markdown_elements(getattr(page, "markdown", "") or "")
    for el in elements:
        if el[0] == "heading":
            out.headings_seen.append((el[1], el[2]))
        elif el[0] == "title":
            out.title = el[1]
    return elements


def _insert_images(out, page_start, positions, pictures, dpi, page_h_pt, page_no):
    """Write a page's pictures between the blocks they sit between.

    The pictures arrive top first; they are inserted bottom first so that the
    element indexes of the ones above them stay correct.
    """
    count = 0
    for path, width_pt, height_pt, top_pt, _left in reversed(pictures):
        count += 1
        top_px = (page_h_pt - top_pt) * dpi / 72.0 if page_h_pt else None
        at = page_start
        for y, element_index in positions:
            if top_px is None or y is None or y <= top_px:
                at = element_index + 1
        alt = "Picture from page %d of the PDF" % page_no
        out.elements.insert(at, ("image", path, width_pt, height_pt, alt))
    return count


def build_elements(pages, pdf_path, *, dpi=200, keep_furniture=False, verbose=False,
                   images=True):
    levels, body_size, sizes, title_key, inferred, source = _heading_levels(
        pages, pdf_path, dpi, verbose)

    out = ElementSet(body_size=body_size, heading_sizes=sizes,
                     heading_levels_inferred=inferred, heading_level_source=source)
    picture_source = PageImages(pdf_path) if images else None
    for pno, page in enumerate(pages):
        start = len(out.elements)
        positions = []
        if getattr(page, "source", "") != "error":
            try:
                _emit_page(pno, page, out, levels, title_key, keep_furniture, positions)
            except Exception:  # noqa: BLE001
                # One page that cannot be rebuilt must not take the rest of the
                # document with it.  Whatever it wrote before failing is
                # dropped, and the page's own text is kept in its place.
                del out.elements[start:]
        if len(out.elements) == start:
            # The page gave no elements at all: no block became anything, and
            # the page would vanish from the document.  Its own text is still
            # there, so it is written instead of nothing.
            out.elements.extend(_page_text_elements(page, out))
        wrote_text = len(out.elements) > start
        if picture_source is not None:
            chars = len((getattr(page, "markdown", "") or "").strip()) + sum(
                len(b.get("text") or "") for b in getattr(page, "blocks", None) or [])
            pictures = picture_source.for_page(pno, chars)
            if pictures:
                out.images += _insert_images(out, start, positions, pictures, dpi,
                                             picture_source.page_height(pno), pno + 1)
                if not wrote_text:
                    # A page of text that could not be read, or a page that is
                    # only a picture: the page is here as itself.  Nothing is
                    # missing, so nothing in the document says it is.
                    out.pages_as_pictures.append(pno + 1)
    if picture_source is not None:
        out.image_dir = str(picture_source.out_dir)
        picture_source.close()
    _mark_captions(out.elements)
    return out


def _mark_captions(elements):
    """Turn a real "Table 3: ..." label beside a table into a caption.

    A caption that follows its table wins: a sentence that precedes a table is
    more likely to be a cross-reference in the text, and if the table already
    has a caption of its own, the sentence stays a sentence.
    """
    for i, el in enumerate(elements):
        if el[0] != "para" or len(el[1]) > MAX_CAPTION_CHARS or not CAPTION_RE.match(el[1]):
            continue
        before = elements[i - 1][0] if i else None
        after = elements[i + 1][0] if i + 1 < len(elements) else None
        if before == "table":
            # It follows a table, which is where a caption belongs.
            elements[i] = ("caption", el[1])
        elif after == "table":
            # It precedes one: only a caption when that table has none of its own.
            following = elements[i + 2][0] if i + 2 < len(elements) else None
            if following != "caption":
                elements[i] = ("caption", el[1])


def elements_to_markdown(elements) -> str:
    chunks = []
    for el in elements:
        if el[0] == "title":
            chunks.append("# " + el[1] + "\n")
        elif el[0] == "heading":
            chunks.append("#" * el[1] + " " + el[2] + "\n")
        elif el[0] in ("para", "caption"):
            chunks.append(el[1] + "\n")
        elif el[0] == "note":
            chunks.append("> " + el[1] + "\n")
        elif el[0] == "list":
            for item in el[2]:
                chunks.append(("- " if el[1] == "bullet" else "") + item)
            chunks.append("")
        elif el[0] == "image":
            chunks.append("![" + el[4] + "](" + str(el[1]) + ")\n")
        elif el[0] == "table":
            for row in el[1]:
                chunks.append(" | ".join(c[1] for c in row))
            chunks.append("")
    return "\n".join(chunks) + "\n"
