"""Turn a PDF into a screen-reader-friendly Word file, on the user's own machine.

The reading is done by Indra OCR (CPU, ONNX Runtime, no cloud).  The writing is
done here: real Heading 1/2/3 styles, real tables with a marked header row, real
list numbering, a document title and a document language.

Public API (no GUI, no display, safe on CI)::

    from pdf_to_accessible_docx import convert_pdf, ConvertOptions
    result = convert_pdf("in.pdf", "out.docx", ConvertOptions(lang="hi-IN"))
    print(result.report)
"""

from .core import ConvertOptions, ConvertResult, convert_pdf, verify_docx

__all__ = ["ConvertOptions", "ConvertResult", "convert_pdf", "verify_docx"]
__version__ = "1.0.0"
