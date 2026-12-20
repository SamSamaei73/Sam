"""Synthetic documents for Knowledge Library tests (no external files)."""

from __future__ import annotations

import io
import zlib
from typing import Any

from sam.agent.models import AgentRequest, AgentResponse, ExecutionStatus


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[str | None]) -> bytes:
    """A valid PDF: each entry is a page of text (Helvetica), or ``None`` for
    a scanned-style page that contains only an image (no text layer)."""

    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    image_data = zlib.compress(bytes([128]) * 64)
    image = add(
        b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ColorSpace"
        b" /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode /Length "
        + str(len(image_data)).encode()
        + b" >>\nstream\n"
        + image_data
        + b"\nendstream"
    )
    pages_id = len(objects) + 1 + 2 * len(pages)
    kids = []
    for text in pages:
        if text is None:
            stream = b"q 400 0 0 400 100 200 cm /Im1 Do Q"
        else:
            lines = [ln for ln in text.split("\n")]
            ops = ["BT /F1 11 Tf 14 TL 60 760 Td"]
            for line in lines:
                ops.append(f"({_escape(line)}) Tj T*")
            ops.append("ET")
            stream = "\n".join(ops).encode("latin-1")
        content = add(
            b"<< /Length "
            + str(len(stream)).encode()
            + b" >>\nstream\n"
            + stream
            + b"\nendstream"
        )
        page = add(
            b"<< /Type /Page /Parent "
            + str(pages_id).encode()
            + b" 0 R /MediaBox [0 0 612 792] /Contents "
            + str(content).encode()
            + b" 0 R /Resources << /Font << /F1 "
            + str(font).encode()
            + b" 0 R >> /XObject << /Im1 "
            + str(image).encode()
            + b" 0 R >> >> >>"
        )
        kids.append(page)
    assert (
        add(
            b"<< /Type /Pages /Kids ["
            + b" ".join(str(k).encode() + b" 0 R" for k in kids)
            + b"] /Count "
            + str(len(kids)).encode()
            + b" >>"
        )
        == pages_id
    )
    catalog = add(b"<< /Type /Catalog /Pages " + str(pages_id).encode() + b" 0 R >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 " + str(len(objects) + 1).encode() + b"\n")
    out.write(b"0000000000 65535 f \n")
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        b"trailer\n<< /Size "
        + str(len(objects) + 1).encode()
        + b" /Root "
        + str(catalog).encode()
        + b" 0 R >>\nstartxref\n"
        + str(xref).encode()
        + b"\n%%EOF\n"
    )
    return out.getvalue()


def make_docx(sections: list[tuple[str, list[str]]]) -> bytes:
    import docx

    document = docx.Document()
    for heading, paragraphs in sections:
        document.add_heading(heading, level=1)
        for paragraph in paragraphs:
            document.add_paragraph(paragraph)
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Metric"
    table.rows[0].cells[1].text = "Value"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


ZORBLAX_PAGES: list[str | None] = [
    "Introduction to the Quillfeather Archive.\nThis report describes internal "
    "procedures of the fictional Quillfeather research station.",
    "Chapter 2. Signal handling.\nOperators log every signal in the amber ledger.",
    "Chapter 3. The Zorblax protocol.\nThe Zorblax protocol requires exactly seven "
    "handshakes before the quantum relay opens.\nThe seventh handshake is "
    "performed by the night warden.",
]


class ContextAgent:
    """Records messages AND the trusted context AgentCore receives."""

    def __init__(self, reply: str = "Seven handshakes are required. [S1]") -> None:
        self.reply = reply
        self.messages: list[str] = []
        self.contexts: list[list[str]] = []

    def execute(
        self,
        request: AgentRequest,
        execution_id: str = "direct",
        *,
        response_language: str | None = None,
        history: Any = (),
        context: Any = (),
    ) -> AgentResponse:
        self.messages.append(request.message)
        self.contexts.append(list(context))
        return AgentResponse(
            message=self.reply,
            execution_id=execution_id,
            status=ExecutionStatus.COMPLETED,
        )
