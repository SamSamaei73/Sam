"""Local multilingual semantic embeddings for the Knowledge Library.

Model: ``intfloat/multilingual-e5-small`` (MIT; 384 dims; ~100 languages
including English and Persian), int8 ONNX export from ``Xenova/
multilingual-e5-small`` pinned by revision, size and SHA-256 and installed into
``~/Library/Application Support/Sam/models`` by the same verified installer as
the voice models. Inference runs with onnxruntime on this Mac's CPU: document
text NEVER leaves the Mac to be embedded. There is no external embedding
provider wired; one would require explicit owner consent (see
``EXTERNAL_EMBEDDINGS_REQUIRE_CONSENT``).

E5 requires the prefixes ``"query: "`` / ``"passage: "``; vectors are mean-
pooled over the attention mask and L2-normalised, so cosine == dot product.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from pathlib import Path
from threading import RLock
from typing import Any, Literal

from sam.voice_local.registry import (
    ModelFile,
    TrustedModel,
    default_model_root,
    model_dir,
    verify_model,
)

EMBEDDING_MODEL = TrustedModel(
    "embed-e5-small",
    "Xenova/multilingual-e5-small",
    "761b726dd34fb83930e26aab4e9ac3899aa1fa78",
    "MIT",
    (
        ModelFile(
            "onnx/model_quantized.onnx",
            "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
            118_308_185,
        ),
        ModelFile(
            "tokenizer.json",
            "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
            17_082_730,
        ),
    ),
)
EMBEDDING_ID = "e5-small-int8@761b726d"
DIMENSION = 384
MAX_TOKENS = 512
BATCH = 16
EXTERNAL_EMBEDDINGS_REQUIRE_CONSENT = True

Kind = Literal["query", "passage"]


class EmbeddingUnavailable(RuntimeError):
    pass


class LocalE5Embedder:
    """Lazy, thread-safe, offline. ``available()`` never downloads."""

    model_id = EMBEDDING_ID

    def __init__(self, root: Path | None = None, *, threads: int | None = None) -> None:
        self._dir = model_dir(root or default_model_root(), EMBEDDING_MODEL)
        self._threads = threads or max(1, min(4, (os.cpu_count() or 2) // 2))
        self._lock = RLock()
        self._session: Any = None
        self._tokenizer: Any = None
        self._verified: bool | None = None

    def available(self) -> bool:
        with self._lock:
            if self._verified is None:
                try:
                    import onnxruntime  # noqa: F401
                    import tokenizers  # noqa: F401
                except ImportError:
                    self._verified = False
                else:
                    self._verified = verify_model(self._dir, EMBEDDING_MODEL)
            return self._verified

    def reset(self) -> None:
        with self._lock:
            self._verified = None

    def _load(self) -> None:
        if self._session is not None:
            return
        if not self.available():
            raise EmbeddingUnavailable("embedding model not installed")
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = self._threads
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self._session = ort.InferenceSession(
            str(self._dir / "onnx/model_quantized.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        tokenizer = Tokenizer.from_file(str(self._dir / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=MAX_TOKENS)
        tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        self._tokenizer = tokenizer

    def embed(
        self,
        texts: Sequence[str],
        kind: Kind = "passage",
        *,
        on_batch: Callable[[int], None] | None = None,
    ) -> list[Any]:
        """Unit vectors (numpy float32, length 384), one per text."""

        import numpy as np

        with self._lock:
            self._load()
            prefix = "query: " if kind == "query" else "passage: "
            names = {i.name for i in self._session.get_inputs()}
            vectors: list[Any] = []
            for start in range(0, len(texts), BATCH):
                batch = [prefix + t for t in texts[start : start + BATCH]]
                encoded = self._tokenizer.encode_batch(batch)
                ids = np.array([e.ids for e in encoded], dtype=np.int64)
                mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
                feeds = {"input_ids": ids, "attention_mask": mask}
                if "token_type_ids" in names:
                    feeds["token_type_ids"] = np.zeros_like(ids)
                hidden = self._session.run(None, feeds)[0]
                weights = mask[..., None].astype(np.float32)
                pooled = (hidden * weights).sum(axis=1) / np.clip(
                    weights.sum(axis=1), 1e-9, None
                )
                norms = np.linalg.norm(pooled, axis=1, keepdims=True)
                pooled = (pooled / np.clip(norms, 1e-12, None)).astype(np.float32)
                vectors.extend(pooled)
                if on_batch is not None:
                    on_batch(len(batch))
            return vectors


__all__ = [
    "DIMENSION",
    "EMBEDDING_ID",
    "EMBEDDING_MODEL",
    "EmbeddingUnavailable",
    "LocalE5Embedder",
]
