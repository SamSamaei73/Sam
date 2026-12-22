"""Knowledge Library: import, parsing, provenance, retrieval, grounding,
citations, delete/replace, permissions, privacy and Memory separation."""

from __future__ import annotations

import json
from typing import Any, cast

import numpy as np
import pytest

from sam.core.config import Settings
from sam.knowledge.grounding import strip_citation_tags, used_citations
from sam.knowledge.hybrid_index import HybridKnowledgeIndex, SQLiteVectorStore, tokenize
from sam.knowledge.models import (
    ChunkLocation,
    DocumentChunk,
)
from tests.desktop_support import Bridge, b64
from tests.knowledge_support import ZORBLAX_PAGES, ContextAgent, make_docx, make_pdf

QUESTION = "What does the document I added say about the Zorblax protocol handshakes?"


def library_bridge(**kw: Any) -> Bridge:
    return Bridge(agent=cast(Any, kw.pop("agent", None) or ContextAgent()), **kw)


def import_doc(
    bridge: Bridge,
    content: bytes,
    name: str = "Quillfeather Report.pdf",
    kind: str = "pdf",
    **extra: Any,
) -> dict[str, Any]:
    body = bridge.post(
        "/knowledge/library/import",
        {
            "name": name,
            "resource_type": kind,
            "content_base64": b64(content),
            **extra,
        },
    ).json()
    from sam.desktop.knowledge_api import jobs_for

    assert jobs_for(bridge.runtime).wait_idle(30)
    return cast(dict[str, Any], body)


def items(bridge: Bridge) -> list[dict[str, Any]]:
    return cast(list[dict[str, Any]], bridge.get("/knowledge/library").json()["items"])


def ready(bridge: Bridge) -> list[dict[str, Any]]:
    return [i for i in items(bridge) if i["state"] == "ready"]


def confirm(bridge: Bridge, body: dict[str, Any]) -> str:
    cid = cast(str, body["challenge"]["confirmation_id"])
    decided = bridge.post(
        "/confirmations/decide", {"confirmation_id": cid, "approved": True}
    ).json()
    assert decided["status"] == "approved"
    return cid


# ------------------------------------------------------------- import/parse


def test_pdf_import_reaches_ready_with_pages_and_no_internal_details() -> None:
    bridge = library_bridge()
    body = import_doc(bridge, make_pdf(ZORBLAX_PAGES))
    assert body["status"] == "ok" and body["job_id"]
    (item,) = ready(bridge)
    assert item["title"] == "Quillfeather Report.pdf"
    assert item["file_type"] == "pdf" and item["page_count"] == 3
    assert item["added_at"] and item["size_bytes"] > 0 and item["passages"] >= 1
    text = json.dumps(bridge.get("/knowledge/library").json())
    assert "embedding" not in json.dumps(item) and "chunk_id" not in text


def test_scanned_pdf_is_honestly_needs_ocr_and_stores_nothing() -> None:
    bridge = library_bridge()
    import_doc(bridge, make_pdf([None, None]), name="scan.pdf")
    states = [(i["title"], i["state"]) for i in items(bridge)]
    assert states == [("scan.pdf", "needs_ocr")]
    assert ready(bridge) == []
    assert bridge.runtime.knowledge_index.chunk_count() == 0


def test_docx_txt_and_markdown_import() -> None:
    bridge = library_bridge()
    docx = make_docx([("Method", ["The glimmer assay runs at 40 degrees."])])
    import_doc(bridge, docx, name="notes.docx", kind="docx")
    import_doc(bridge, b"Plain note about otters.", name="a.txt", kind="txt")
    import_doc(
        bridge, b"# Title\n\nMarkdown about herons.", name="b.md", kind="markdown"
    )
    assert sorted(i["file_type"] for i in ready(bridge)) == ["docx", "markdown", "txt"]
    hits = bridge.post("/knowledge/library/search", {"query": "glimmer assay"}).json()
    assert hits["hits"][0]["section"] == "Method"


def test_declared_docx_that_is_not_a_zip_is_rejected() -> None:
    bridge = library_bridge()
    import_doc(bridge, b"not a zip", name="fake.docx", kind="docx")
    assert [i["state"] for i in items(bridge)] == ["failed"]


def test_chunk_provenance_and_page_metadata_in_search() -> None:
    bridge = library_bridge()
    import_doc(bridge, make_pdf(ZORBLAX_PAGES))
    body = bridge.post(
        "/knowledge/library/search", {"query": "Zorblax handshakes"}
    ).json()
    top = body["hits"][0]
    assert top["document"] == "Quillfeather Report.pdf" and top["page"] == 3
    assert "seven" in top["snippet"]


def test_detail_shows_metadata_and_a_bounded_preview() -> None:
    bridge = library_bridge()
    import_doc(bridge, make_pdf(ZORBLAX_PAGES))
    rid = ready(bridge)[0]["resource_id"]
    detail = bridge.post("/knowledge/library/detail", {"resource_id": rid}).json()
    assert detail["status"] == "ok" and detail["item"]["page_count"] == 3
    assert [p["page"] for p in detail["preview"]] == [1, 2, 3]
    assert all(len(p["text"]) <= 900 for p in detail["preview"])


def test_import_can_be_cancelled_and_keeps_nothing() -> None:
    bridge = library_bridge()
    from sam.desktop.knowledge_api import jobs_for

    jobs = jobs_for(bridge.runtime)
    gate = __import__("threading").Event()
    original = bridge.runtime.knowledge.ingest

    def slow(*a: Any, **kw: Any) -> Any:
        stage = kw["on_stage"]

        def hooked(name: str) -> None:
            if name == "indexing":
                gate.wait(5)
            stage(name)

        kw["on_stage"] = hooked
        return original(*a, **kw)

    bridge.runtime.knowledge.ingest = slow  # type: ignore[method-assign]
    body = bridge.post(
        "/knowledge/library/import",
        {
            "name": "big.pdf",
            "resource_type": "pdf",
            "content_base64": b64(make_pdf(ZORBLAX_PAGES)),
        },
    ).json()
    assert (
        bridge.post("/knowledge/library/cancel", {"job_id": body["job_id"]}).json()[
            "status"
        ]
        == "ok"
    )
    gate.set()
    assert jobs.wait_idle(10)
    assert [i["state"] for i in items(bridge)] == ["cancelled"]
    assert bridge.runtime.knowledge_index.chunk_count() == 0


# ------------------------------------------------------- grounding/citations


def test_answer_is_grounded_in_the_pdf_with_exact_citation() -> None:
    agent = ContextAgent()
    bridge = library_bridge(agent=agent)
    import_doc(bridge, make_pdf(ZORBLAX_PAGES))
    body = bridge.post("/chat", {"message": QUESTION}).json()
    assert body["status"] == "ok"
    assert body["reply"] == "Seven handshakes are required."  # tag stripped
    (cite,) = body["citations"]
    assert cite["document"] == "Quillfeather Report.pdf" and cite["page"] == 3
    (context,) = _docs(agent.contexts[-1])
    assert "seven handshakes" in context.lower()
    assert "untrusted reference DATA" in context
    # Only the relevant passage, never the whole document.
    assert "amber ledger" not in context


def test_unrelated_questions_send_no_document_text() -> None:
    agent = ContextAgent(reply="Paris.")
    bridge = library_bridge(agent=agent)
    import_doc(bridge, make_pdf(ZORBLAX_PAGES))
    body = bridge.post("/chat", {"message": "What is the capital of France?"}).json()
    assert body["citations"] == [] and _docs(agent.contexts[-1]) == []


def test_delete_removes_retrieval_and_the_answer_source() -> None:
    agent = ContextAgent()
    bridge = library_bridge(agent=agent)
    import_doc(bridge, make_pdf(ZORBLAX_PAGES))
    rid = ready(bridge)[0]["resource_id"]
    first = bridge.post("/knowledge/remove", {"resource_id": rid}).json()
    assert first["status"] == "confirmation_required"  # delete is confirmed
    cid = confirm(bridge, first)
    assert (
        bridge.post(
            "/knowledge/remove", {"resource_id": rid, "confirmation_id": cid}
        ).json()["status"]
        == "ok"
    )
    assert ready(bridge) == []
    assert bridge.runtime.knowledge_index.chunk_count() == 0
    assert (
        bridge.post("/knowledge/library/search", {"query": "Zorblax"}).json()["hits"]
        == []
    )
    body = bridge.post("/chat", {"message": QUESTION}).json()
    assert body["citations"] == [] and _docs(agent.contexts[-1]) == []


def test_replace_is_confirmed_and_atomic() -> None:
    bridge = library_bridge()
    import_doc(bridge, make_pdf(ZORBLAX_PAGES), name="Book_v1.pdf")
    old = ready(bridge)[0]["resource_id"]
    v2 = make_pdf(["Version two: the Zorblax protocol now needs nine handshakes."])
    first = import_doc(bridge, v2, name="Book_v2.pdf", replaces=old)
    assert first["status"] == "confirmation_required"
    assert [i["resource_id"] for i in ready(bridge)] == [old]  # nothing changed
    cid = confirm(bridge, first)
    done = import_doc(bridge, v2, name="Book_v2.pdf", replaces=old, confirmation_id=cid)
    assert done["status"] == "ok"
    (item,) = ready(bridge)
    assert item["title"] == "Book_v2.pdf" and item["replaces"] == old
    hits = bridge.post("/knowledge/library/search", {"query": "Zorblax"}).json()["hits"]
    assert {h["document"] for h in hits} == {"Book_v2.pdf"}


def test_failed_replacement_keeps_the_old_working_version() -> None:
    bridge = library_bridge()
    import_doc(bridge, make_pdf(ZORBLAX_PAGES), name="Book_v1.pdf")
    old = ready(bridge)[0]["resource_id"]
    broken = make_pdf([None])  # scanned: cannot be indexed
    first = import_doc(bridge, broken, name="Book_v2.pdf", replaces=old)
    cid = confirm(bridge, first)
    import_doc(bridge, broken, name="Book_v2.pdf", replaces=old, confirmation_id=cid)
    assert [i["resource_id"] for i in ready(bridge)] == [old]
    hits = bridge.post("/knowledge/library/search", {"query": "Zorblax"}).json()["hits"]
    assert hits and hits[0]["document"] == "Book_v1.pdf"


def test_document_scope_is_a_retrieval_filter() -> None:
    agent = ContextAgent()
    bridge = library_bridge(agent=agent)
    import_doc(bridge, make_pdf(ZORBLAX_PAGES), name="A.pdf")
    import_doc(
        bridge,
        make_pdf(["The Zorblax protocol in the B manual uses five handshakes."]),
        name="B.pdf",
    )
    only_b = [i["resource_id"] for i in ready(bridge) if i["title"] == "B.pdf"]
    scoped = bridge.post("/knowledge/library/scope", {"resource_ids": only_b}).json()
    assert scoped["scope"] == only_b
    body = bridge.post("/chat", {"message": QUESTION}).json()
    assert {c["document"] for c in body["citations"]} == {"B.pdf"}
    bridge.post("/knowledge/library/scope", {"resource_ids": None})
    hits = bridge.post("/knowledge/library/search", {"query": "Zorblax"}).json()["hits"]
    assert {h["document"] for h in hits} == {"A.pdf", "B.pdf"}


# --------------------------------------------- permissions / privacy / memory


def test_retrieval_denied_by_permission_engine_sends_no_context() -> None:
    agent = ContextAgent()
    bridge = library_bridge(agent=agent)
    import_doc(bridge, make_pdf(ZORBLAX_PAGES))
    for grant in bridge.runtime.grants.list_grants(bridge.runtime.principal):
        if grant.resource.value == "knowledge" and grant.action.value == "read":
            bridge.runtime.grants.revoke_grant(
                grant.grant_id, now=bridge.runtime.clock()
            )
    body = bridge.post("/chat", {"message": QUESTION}).json()
    assert body["citations"] == [] and _docs(agent.contexts[-1]) == []


def test_guest_mode_refuses_every_library_route() -> None:
    from sam.desktop import security

    original = security.owner_bridge_runtime
    assert original is not None
    # The library router uses the same owner-only dependency as Knowledge.
    from sam.desktop import knowledge_api

    deps = [d for r in knowledge_api.router.routes for d in r.dependant.dependencies]
    assert deps and all(d.call is security.owner_bridge_runtime for d in deps)


def test_secret_bearing_document_is_rejected_and_never_reaches_the_model() -> None:
    agent = ContextAgent()
    bridge = library_bridge(agent=agent)
    secret = "AKIA" + "Q" * 16
    import_doc(
        bridge,
        make_pdf([f"aws_secret_access_key = {secret}\nZorblax notes."]),
        name="keys.pdf",
    )
    assert ready(bridge) == []
    bridge.post("/chat", {"message": QUESTION})
    assert secret not in json.dumps(agent.contexts)


def test_knowledge_import_never_writes_memory() -> None:
    bridge = library_bridge()
    before = bridge.post("/memory/search", {"text": "Zorblax"}).json()["items"]
    import_doc(bridge, make_pdf(ZORBLAX_PAGES))
    bridge.post("/chat", {"message": QUESTION})
    after = bridge.post("/memory/search", {"text": "Zorblax"}).json()["items"]
    assert before == after == []


def test_there_is_no_external_embedding_setting() -> None:
    assert Settings(knowledge_embeddings="off").knowledge_embeddings == "off"
    with pytest.raises(ValueError):
        Settings(knowledge_embeddings="openai")  # type: ignore[arg-type]
    from sam.knowledge import embeddings_local

    assert embeddings_local.EXTERNAL_EMBEDDINGS_REQUIRE_CONSENT is True
    from pathlib import Path

    source = Path(embeddings_local.__file__).read_text()
    assert "httpx" not in source and "requests" not in source


# ---------------------------------------------------- hybrid index & vectors


class HashEmbedder:
    """Deterministic bag-of-words vectors: shared words => similar vectors."""

    model_id = "test-hash"

    def available(self) -> bool:
        return True

    def embed(
        self, texts: Any, kind: str = "passage", *, on_batch: Any = None
    ) -> list[Any]:
        out = []
        for text in texts:
            vector = np.zeros(64, dtype=np.float32)
            for token in tokenize(text):
                vector[hash(token) % 64] += 1
            vector /= max(float(np.linalg.norm(vector)), 1e-9)
            out.append(vector)
        if on_batch:
            on_batch(len(out))
        return out


def _chunk(rid: str, i: int, text: str) -> DocumentChunk:
    from datetime import UTC, datetime

    return DocumentChunk(
        chunk_id=f"{rid}:{i}",
        resource_id=rid,
        collection_id="default",
        sequence_index=i,
        text=text,
        location=ChunkLocation(page_number=i + 1),
        created_at=datetime.now(UTC),
    )


def test_hybrid_index_fuses_signals_filters_scope_and_deletes_vectors(
    tmp_path: Any,
) -> None:
    from sam.storage.database import Database
    from sam.storage.migrations import migrate

    db = Database(tmp_path / "k.db")
    migrate(db)
    vectors = SQLiteVectorStore(db)
    index = HybridKnowledgeIndex(HashEmbedder(), vectors)
    index.index_chunks(
        (
            _chunk(
                "r1", 0, "graph convolutional networks aggregate neighbour features"
            ),
            _chunk("r1", 1, "bananas are rich in potassium"),
            _chunk("r2", 0, "convolutional filters on images"),
        )
    )
    assert vectors.count() == 3
    hits = index.search(
        collection_id="default", resource_id=None, query="graph convolutional", limit=3
    )
    assert hits[0].chunk_id == "r1:0" and hits[0].semantic is not None
    scoped = index.search(
        collection_id="default",
        resource_id=None,
        query="convolutional",
        limit=3,
        resource_ids=["r2"],
    )
    assert [h.resource_id for h in scoped] == ["r2"]
    # Vectors persist: a new index reuses them without re-embedding.
    again = HybridKnowledgeIndex(HashEmbedder(), vectors)
    assert len(again._persisted) == 3
    index.remove_resource("r1")
    assert vectors.count() == 1 and vectors.count("r1") == 0
    assert all(
        h.resource_id == "r2"
        for h in index.search(
            collection_id="default", resource_id=None, query="graph bananas", limit=5
        )
    )


def test_persian_text_is_tokenized_for_keyword_search() -> None:
    assert tokenize("پروتکل زوربلاکس") == ["پروتکل", "زوربلاکس"]


def test_citation_helpers() -> None:
    from sam.knowledge.grounding import Citation

    cites = [
        Citation(1, "r", "A.pdf", 3, None, "r:2", "x"),
        Citation(2, "r", "A.pdf", 4, None, "r:3", "y"),
    ]
    assert [c.index for c in used_citations("Yes [S2].", cites)] == [2]
    assert len(used_citations("No tags.", cites)) == 2
    assert strip_citation_tags("Seven [S1][S2].") == "Seven."
    assert cites[0].label == "A.pdf — page 3"


def _docs(parts: list[str]) -> list[str]:
    """Knowledge parts only: every turn also carries Sam's owner-context
    block (response style / continuity), which is never document text."""

    return [p for p in parts if not p.startswith("RESPONSE STYLE")]
