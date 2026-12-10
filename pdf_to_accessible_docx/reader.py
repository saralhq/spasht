"""Turn a converted .docx into the sentences the Listen feature speaks.

The order is the document order, so a listener hears the same thing a screen
reader would read: title, headings, paragraphs, list items and table rows.
"""

from __future__ import annotations

from pathlib import Path

from docx.oxml.ns import qn


def document_lines(path) -> list[str]:
    """Speakable lines, in document order."""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(str(path))
    lines = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            text = Paragraph(child, doc).text.strip()
            if text:
                lines.append(text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, doc)
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    lines.append(", ".join(cells) + ".")
    return lines


def plain_text(path) -> str:
    return "\n".join(document_lines(path))


def save_audio(text, path, speaker=None) -> Path:
    """Write the spoken text to a WAV file with the chosen engine."""
    from . import tts

    engine = speaker or tts.default_speaker()
    engine.save_wav(text, path)
    return Path(path)
