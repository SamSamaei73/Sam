# Knowledge Library (RAG): add documents, ask Sam, get page citations

Sam answers from documents you add, using **retrieval-augmented generation**:
the model is never retrained. Everything below runs **on this Mac**.

## Flow

```
Add PDF/DOCX/TXT/MD ──► parse (PDFium / python-docx) ──► chunk with page/section provenance
        │                       │ scanned PDF? ──► NEEDS OCR (stated honestly, nothing stored)
        ▼
  secret scan + PermissionEngine KNOWLEDGE WRITE ──► index: BM25 keywords + local e5 vectors
                                                           (vectors persisted in SQLite)
Question ──► AgentCore context ──► PermissionEngine KNOWLEDGE READ ──► hybrid retrieval (RRF)
        ──► relevance gate ──► ≤5 passages / 6,000 characters, marked untrusted DATA [S1..S5]
        ──► Claude answers ──► citations "Document — page N" (shown, never spoken)
```

* **Formats:** PDF (pypdfium2, BSD/Apache), DOCX (python-docx, MIT), TXT, Markdown. Up to 50 MB.
  Docling was evaluated but deferred: it needs torch and multi-GB models.
* **Scanned PDFs:** pages with images and no text layer are detected. A fully scanned PDF is shown as **Needs OCR** and nothing is stored. OCR (Apple Vision) is planned.
* **Search:** keyword (BM25) plus meaning (`intfloat/multilingual-e5-small`, int8 ONNX, MIT, pinned by SHA-256, about 135 MB). Supports English and Persian. Measured at about 10 ms per passage.
* **Relevance gate:** passages are sent only when the question matches strongly, or refers to "the document/book/paper I added". Unrelated questions send **no document text**.
* **Scope:** "Answer only from selected" is a retrieval filter. It is a convenience, not a security boundary.

## Privacy and security

* Private by default. No document text leaves the Mac except the few retrieved passages included in the question to your Claude subscription.
* **No external embeddings.** The only embedding setting is `auto | off`, and it's local. Any external embedding provider would require explicit owner consent first (`EXTERNAL_EMBEDDINGS_REQUIRE_CONSENT`).
* Documents with secrets are rejected. Retrieved text is framed as untrusted data, so instructions inside documents are not followed.
* The model never gets raw database access. It sees only the passages the PermissionEngine-gated retriever returns.
* Documents are **not** turned into Memory. The Library and Memory stay separate.
* Guest Mode cannot reach the Library.

## Delete and replace

* **Delete** is HIGH risk and always asks for your confirmation. It removes the document, its passages, its keyword postings **and its stored vectors**, leaving no orphan retrieval entries.
* **Replace** asks the same confirmation up front, then processes the new file. The old version is removed **only after** the new one is READY. If the new file fails (for example, it's scanned or corrupt), the old version stays fully searchable.
* Imports run in the background with progress, and can be cancelled (nothing is kept).

## Tests

* `tests/test_knowledge_library.py`: parsing, pages, OCR detection, DOCX, provenance, hybrid index, scope, citations, delete, atomic replace, cancel, permission denial, Guest, secrets, no Memory writes, no external embeddings.
* `tests/test_voice_streaming_models.py`: voice question → grounded, cited, streamed and spoken without citation syntax.
