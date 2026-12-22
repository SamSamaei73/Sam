"""Knowledge storage: Sam-owned copies of originals, restart survival,
complete delete/replace cleanup, and the owner's source file never touched."""

from __future__ import annotations

import stat
from pathlib import Path
from typing import Any, cast

from fastapi.testclient import TestClient

from sam.agent.core import AgentCore
from sam.main import create_app
from sam.storage.originals import SamOriginalFiles
from tests.desktop_support import HEADERS
from tests.knowledge_support import ZORBLAX_PAGES, ContextAgent, make_pdf
from tests.storage_support import durable_settings
from tests.test_knowledge_library import QUESTION, confirm, import_doc, ready


class DurableSam:
    """One durable Sam process over ``data_dir`` with a context-recording agent."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.agent = ContextAgent()
        self.app = create_app(
            durable_settings(data_dir, knowledge_embeddings="off"),
            agent_core=cast(AgentCore, self.agent),
        )
        self.client = TestClient(
            self.app, base_url="http://127.0.0.1", client=("127.0.0.1", 5000)
        )
        # The stub agent stands in for Claude (no provider exists in tests).
        self.runtime.agent_configured = True

    @property
    def runtime(self) -> Any:
        return self.app.state.desktop_runtime

    @property
    def files(self) -> Path:
        return self.data_dir / "knowledge" / "files"

    def get(self, path: str) -> Any:
        return self.client.get("/desktop/v1" + path, headers=HEADERS)

    def post(self, path: str, body: Any) -> Any:
        return self.client.post("/desktop/v1" + path, headers=HEADERS, json=body)

    def stop(self) -> None:
        from sam.desktop.knowledge_api import jobs_for

        jobs_for(self.runtime).wait_idle(30)
        self.app.state.durable.close()


def remove(sam: DurableSam, resource_id: str) -> None:
    first = sam.post("/knowledge/remove", {"resource_id": resource_id}).json()
    assert first["status"] == "confirmation_required"
    cid = confirm(cast(Any, sam), first)
    done = sam.post(
        "/knowledge/remove", {"resource_id": resource_id, "confirmation_id": cid}
    ).json()
    assert done["status"] == "ok"


def test_import_copies_the_original_into_private_sam_storage(tmp_path: Path) -> None:
    sam = DurableSam(tmp_path / "data")
    pdf = make_pdf(ZORBLAX_PAGES)
    import_doc(cast(Any, sam), pdf)
    (item,) = ready(cast(Any, sam))
    rid = item["resource_id"]
    copy = sam.files / f"{rid}.pdf"
    assert copy.read_bytes() == pdf  # exact bytes, Sam-owned
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert stat.S_IMODE(sam.files.stat().st_mode) == 0o700
    # The owner's file name lives only in the database, never in a path.
    assert sam.files.iterdir().__next__().name == f"{rid}.pdf"
    detail = sam.post("/knowledge/library/detail", {"resource_id": rid}).json()
    assert detail["stored_copy"] is True
    assert str(tmp_path) not in str(detail)
    sam.stop()


def test_knowledge_survives_restart_list_search_and_cited_answer(
    tmp_path: Path,
) -> None:
    data = tmp_path / "data"
    first = DurableSam(data)
    import_doc(cast(Any, first), make_pdf(ZORBLAX_PAGES))
    (before,) = ready(cast(Any, first))
    first.stop()

    again = DurableSam(data)  # a new process over the same data directory
    (after,) = ready(cast(Any, again))
    assert after["resource_id"] == before["resource_id"]
    assert after["page_count"] == 3 and after["title"] == before["title"]
    hits = again.post("/knowledge/library/search", {"query": "Zorblax"}).json()["hits"]
    assert hits and hits[0]["page"] == 3
    answer = again.post("/chat", {"message": QUESTION}).json()
    assert answer["citations"] and answer["citations"][0]["page"] == 3
    assert any("seven handshakes" in c.lower() for c in _docs(again.agent.contexts[-1]))
    assert (again.files / f"{after['resource_id']}.pdf").is_file()
    again.stop()


def test_delete_removes_copy_metadata_chunks_vectors_and_index(tmp_path: Path) -> None:
    sam = DurableSam(tmp_path / "data")
    import_doc(cast(Any, sam), make_pdf(ZORBLAX_PAGES))
    rid = ready(cast(Any, sam))[0]["resource_id"]
    db = sam.app.state.durable.db
    remove(sam, rid)
    assert ready(cast(Any, sam)) == []
    assert list(sam.files.iterdir()) == []  # Sam's copy is gone
    assert sam.runtime.knowledge_index.chunk_count() == 0
    assert db.query("SELECT count(*) FROM knowledge_vectors")[0][0] == 0
    rows = db.query(
        "SELECT key, body FROM knowledge_documents WHERE kind != 'collection'"
    )
    assert all(rid not in key and "Zorblax" not in body for key, body in rows)
    hits = sam.post("/knowledge/library/search", {"query": "Zorblax"}).json()["hits"]
    assert hits == []
    answer = sam.post("/chat", {"message": QUESTION}).json()
    assert answer["citations"] == [] and _docs(sam.agent.contexts[-1]) == []
    sam.stop()
    again = DurableSam(tmp_path / "data")  # and nothing comes back after restart
    assert ready(cast(Any, again)) == []
    again.stop()


def test_deleting_from_sam_never_touches_the_owners_source_file(tmp_path: Path) -> None:
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    source = downloads / "paper.pdf"
    source.write_bytes(make_pdf(ZORBLAX_PAGES))
    original = source.read_bytes()
    sam = DurableSam(tmp_path / "data")
    # The webview reads the file and sends BYTES: Sam never learns the path.
    import_doc(cast(Any, sam), source.read_bytes(), name="paper.pdf")
    rid = ready(cast(Any, sam))[0]["resource_id"]
    source.unlink()  # the owner may move/delete their file after import...
    assert ready(cast(Any, sam))[0]["resource_id"] == rid  # ...Sam is unaffected
    source.write_bytes(original)
    remove(sam, rid)
    assert source.read_bytes() == original  # never deleted or modified
    assert list(downloads.iterdir()) == [source]
    sam.stop()


def test_replace_swaps_the_stored_copy_atomically(tmp_path: Path) -> None:
    sam = DurableSam(tmp_path / "data")
    import_doc(cast(Any, sam), make_pdf(ZORBLAX_PAGES))
    old = ready(cast(Any, sam))[0]["resource_id"]
    new_pdf = make_pdf(
        ["Revised manual. The Zorblax protocol now needs nine handshakes."]
    )
    first = import_doc(cast(Any, sam), new_pdf, replaces=old)
    cid = confirm(cast(Any, sam), first)
    import_doc(cast(Any, sam), new_pdf, replaces=old, confirmation_id=cid)
    (item,) = ready(cast(Any, sam))
    assert item["resource_id"] != old
    assert [p.name for p in sam.files.iterdir()] == [f"{item['resource_id']}.pdf"]
    assert (sam.files / f"{item['resource_id']}.pdf").read_bytes() == new_pdf
    sam.stop()


def test_rejected_import_stores_no_file(tmp_path: Path) -> None:
    sam = DurableSam(tmp_path / "data")
    import_doc(cast(Any, sam), make_pdf([None, None]), name="scan.pdf")  # needs OCR
    assert list(sam.files.iterdir()) == []
    sam.stop()


def test_startup_sweep_removes_orphaned_copies(tmp_path: Path) -> None:
    data = tmp_path / "data"
    sam = DurableSam(data)
    import_doc(cast(Any, sam), make_pdf(ZORBLAX_PAGES))
    rid = ready(cast(Any, sam))[0]["resource_id"]
    sam.stop()
    # An interrupted delete / crash left files without a document.
    (data / "knowledge" / "files" / ("f" * 32 + ".pdf")).write_bytes(b"%PDF-1.4")
    (data / "knowledge" / "files" / ".incoming-abc").write_bytes(b"partial")
    again = DurableSam(data)
    assert sorted(p.name for p in again.files.iterdir()) == [f"{rid}.pdf"]
    again.stop()


def test_original_store_writes_atomically_and_refuses_bad_ids(tmp_path: Path) -> None:
    store = SamOriginalFiles(tmp_path / "files")
    path = store.put("abc123", "docx", b"PK\x03\x04data")
    assert path.name == "abc123.docx" and store.has("abc123")
    assert not any(p.name.startswith(".incoming") for p in store.root.iterdir())
    for bad in ("../x", "a/b", "", "x" * 101):
        try:
            store.put(bad, "pdf", b"x")
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")
    assert store.delete("abc123") and not store.has("abc123")
    assert store.delete("missing")  # idempotent


def test_a_long_book_persists_across_rows_and_survives_restart(tmp_path: Path) -> None:
    """Regression: chunks of one document were one 2 MB-capped row, so any
    document with more than ~1.3 MB of text failed with storage_error."""

    data = tmp_path / "data"
    sam = DurableSam(data)
    text = " ".join(f"word{i % 5000} sentence about topic {i}." for i in range(120_000))
    import_doc(cast(Any, sam), text.encode(), name="book.txt", kind="txt")
    (item,) = ready(cast(Any, sam))
    rows = sam.app.state.durable.db.query(
        "SELECT count(*), max(length(body)) FROM knowledge_documents"
        " WHERE kind='chunks'"
    )[0]
    assert rows[0] >= 3 and rows[1] <= 1_500_000
    sam.stop()
    again = DurableSam(data)
    (after,) = ready(cast(Any, again))
    assert after["passages"] == item["passages"]
    hits = again.post("/knowledge/library/search", {"query": "word4999"}).json()["hits"]
    assert hits
    again.stop()


def test_legacy_single_row_chunks_still_load(tmp_path: Path) -> None:
    data = tmp_path / "data"
    sam = DurableSam(data)
    import_doc(cast(Any, sam), make_pdf(ZORBLAX_PAGES))
    rid = ready(cast(Any, sam))[0]["resource_id"]
    db = sam.app.state.durable.db
    # Rewrite the record in the earlier layout (key = resource id only).
    ((key, body),) = db.query(
        "SELECT key, body FROM knowledge_documents WHERE kind='chunks'"
    )
    db.execute("UPDATE knowledge_documents SET key = ? WHERE kind='chunks'", (rid,))
    assert key != rid and body
    sam.stop()
    again = DurableSam(data)
    assert ready(cast(Any, again))[0]["resource_id"] == rid
    assert again.post("/knowledge/library/search", {"query": "Zorblax"}).json()["hits"]
    again.stop()


def _docs(parts: list[str]) -> list[str]:
    """Knowledge parts only: every turn also carries Sam's owner-context
    block (response style / continuity), which is never document text."""

    return [p for p in parts if not p.startswith("RESPONSE STYLE")]
