"""Production parsers for the Knowledge Library: PDF (PDFium) and DOCX.

Both run entirely on this Mac; no document byte ever leaves it here.

``PdfiumParser`` uses PDFium (via ``pypdfium2``, BSD-3/Apache-2.0) for robust
text extraction in reading order with exact page boundaries. A page with no
text layer but with image objects is counted as *image-only*; a document
whose pages are all image-only raises ``OcrRequiredError`` ("needs OCR") —
an empty extraction is never reported as success. Docling was evaluated and
deferred: its layout models pull torch and multi-GB model downloads.

``DocxParser`` uses ``python-docx`` (MIT). DOCX has no fixed pages, so
provenance is the heading (section) and paragraph index; tables are read
row by row. The ZIP container is size-checked before parsing (zip bombs).

Both treat input as untrusted and raise typed ``KnowledgeError``s only.
"""

from __future__ import annotations

import io
import re
import zipfile

from sam.knowledge.errors import (
    OcrRequiredError,
    ParsingError,
    ResourceTooLargeError,
)
from sam.knowledge.models import (
    MAX_EXTRACTED_TEXT_CHARS,
    DocumentMetadata,
    ParsedDocument,
    ParsedSegment,
    ResourceType,
)

MAX_PDF_PAGES = 5_000
MAX_DOCX_UNCOMPRESSED = 200_000_000
MAX_DOCX_ENTRIES = 5_000
_MIN_PAGE_TEXT = 12  # non-whitespace characters below this = no text layer
_WS = re.compile(r"[ \t\u00a0]+")


def _clean(text: str) -> str:
    # PDFium marks soft line ends with \r\n; normalise and drop control chars
    # (except newline) so chunk text is stable and safe to display.
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x02", "")
    text = "".join(ch for ch in text if ch == "\n" or ch == "\t" or ch.isprintable())
    lines = [_WS.sub(" ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


class PdfiumParser:
    def supports(self, resource_type: ResourceType) -> bool:
        return resource_type is ResourceType.PDF

    def parse(self, source: bytes, metadata: DocumentMetadata) -> ParsedDocument:
        try:
            import pypdfium2 as pdfium  # type: ignore[import-untyped]
            import pypdfium2.raw as pdfium_c  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover - dependency is locked
            raise ParsingError("PDF support is not installed") from exc
        try:
            document = pdfium.PdfDocument(source)
        except Exception as exc:  # noqa: BLE001 - PdfiumError, password, corrupt
            raise ParsingError("this PDF could not be opened") from exc
        try:
            pages = len(document)
            if pages > MAX_PDF_PAGES:
                raise ResourceTooLargeError("this PDF has too many pages")
            segments: list[ParsedSegment] = []
            image_only = 0
            total = 0
            for index in range(pages):
                page = document[index]
                try:
                    textpage = page.get_textpage()
                    try:
                        text = _clean(textpage.get_text_bounded())
                    finally:
                        textpage.close()
                    if len(re.sub(r"\s", "", text)) < _MIN_PAGE_TEXT:
                        has_image = any(
                            True
                            for _ in page.get_objects(
                                filter=(pdfium_c.FPDF_PAGEOBJ_IMAGE,), max_depth=2
                            )
                        )
                        if has_image:
                            image_only += 1
                        if not text:
                            continue
                    total += len(text)
                    if total > MAX_EXTRACTED_TEXT_CHARS:
                        raise ResourceTooLargeError("extracted text is too large")
                    segments.append(ParsedSegment(text=text, page_number=index + 1))
                finally:
                    page.close()
        finally:
            document.close()
        if not segments and image_only:
            raise OcrRequiredError("scanned PDF: no text layer (needs OCR)")
        return ParsedDocument(
            resource_type=ResourceType.PDF,
            segments=tuple(segments),
            page_count=pages,
            image_only_pages=image_only,
        )


class DocxParser:
    def supports(self, resource_type: ResourceType) -> bool:
        return resource_type is ResourceType.DOCX

    def parse(self, source: bytes, metadata: DocumentMetadata) -> ParsedDocument:
        try:
            with zipfile.ZipFile(io.BytesIO(source)) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_DOCX_ENTRIES or (
                    sum(e.file_size for e in entries) > MAX_DOCX_UNCOMPRESSED
                ):
                    raise ResourceTooLargeError("this DOCX expands too large")
                if "word/document.xml" not in archive.namelist():
                    raise ParsingError("this is not a Word document")
        except zipfile.BadZipFile as exc:
            raise ParsingError("this DOCX could not be opened") from exc
        try:
            import docx
            from docx.table import Table
            from docx.text.paragraph import Paragraph

            document = docx.Document(io.BytesIO(source))
        except ImportError as exc:  # pragma: no cover - dependency is locked
            raise ParsingError("DOCX support is not installed") from exc
        except Exception as exc:  # noqa: BLE001 - malformed package/XML
            raise ParsingError("this DOCX could not be read") from exc

        segments: list[ParsedSegment] = []
        section: str | None = None
        buffer: list[str] = []
        paragraph_index = 0
        total = 0

        def flush() -> None:
            nonlocal buffer, total
            text = _clean("\n".join(buffer))
            buffer = []
            if not text:
                return
            total += len(text)
            if total > MAX_EXTRACTED_TEXT_CHARS:
                raise ResourceTooLargeError("extracted text is too large")
            segments.append(
                ParsedSegment(
                    text=text, section_title=section, paragraph_index=paragraph_index
                )
            )

        try:
            body = document.element.body
            for child in body.iterchildren():
                tag = child.tag.rsplit("}", 1)[-1]
                if tag == "p":
                    paragraph = Paragraph(child, document)
                    text = paragraph.text.strip()
                    style = (paragraph.style.name or "") if paragraph.style else ""
                    if style.lower().startswith(("heading", "title")) and text:
                        flush()
                        section = text[:300]
                        paragraph_index += 1
                        buffer.append(text)
                        continue
                    if text:
                        buffer.append(text)
                        paragraph_index += 1
                elif tag == "tbl":
                    table = Table(child, document)
                    for row in table.rows:
                        cells = [c.text.strip() for c in row.cells]
                        if any(cells):
                            buffer.append(" | ".join(cells))
            flush()
        except ResourceTooLargeError:
            raise
        except Exception as exc:  # noqa: BLE001 - malformed document structure
            raise ParsingError("this DOCX could not be read") from exc
        return ParsedDocument(resource_type=ResourceType.DOCX, segments=tuple(segments))


__all__ = ["DocxParser", "PdfiumParser"]
