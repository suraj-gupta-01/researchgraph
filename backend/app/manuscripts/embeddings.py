"""
Local sentence embeddings for semantic similarity (plan section 7).

The model (all-MiniLM-L6-v2 by default, EMBEDDING_MODEL) is baked into the
backend image and the Hugging Face libraries run offline, so text is
embedded inside the container and never sent anywhere.

Optional by design: if sentence-transformers or the model is missing (e.g.
a host venv without PyTorch) or EMBEDDINGS_ENABLED=false, get_embedder()
returns None and the comparison falls back to TF-IDF alone, saying so in a
notice. Nothing else in the app depends on it.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Protocol

import numpy as np

log = logging.getLogger("researchgraph.manuscripts")

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
CHUNK_WORDS = 180        # MiniLM reads at most 256 word pieces; ~180 words fits
MAX_CHUNKS = 8           # a manuscript without an abstract: its first ~1,400 words
BATCH = 64


class Embedder(Protocol):
    name: str

    def encode(self, texts: list[str]) -> np.ndarray:
        """One L2-normalized float32 row per text."""


class SentenceTransformerEmbedder:
    def __init__(self, name: str):
        from sentence_transformers import SentenceTransformer

        self.name = name
        self._model = SentenceTransformer(name, device="cpu")

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        vecs = self._model.encode(texts, batch_size=BATCH, normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(vecs, dtype=np.float32)


def enabled() -> bool:
    return os.getenv("EMBEDDINGS_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")


_lock = threading.Lock()
_loaded = False
_embedder: Embedder | None = None


def get_embedder() -> Embedder | None:
    """The process-wide embedder, loaded once; None when unavailable."""
    global _loaded, _embedder
    if not enabled():
        return None
    with _lock:
        if not _loaded:
            _loaded = True
            name = os.getenv("EMBEDDING_MODEL", DEFAULT_MODEL)
            try:
                _embedder = SentenceTransformerEmbedder(name)
                log.info("Loaded embedding model %s", name)
            except Exception:                # noqa: BLE001 -- missing package, model or offline cache
                log.warning("Embedding model %s unavailable; semantic similarity is off", name, exc_info=True)
                _embedder = None
        return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    """Swap the embedder (tests)."""
    global _loaded, _embedder
    with _lock:
        _loaded, _embedder = True, embedder


def chunks(text: str, words: int = CHUNK_WORDS, limit: int = MAX_CHUNKS) -> list[str]:
    w = text.split()
    return [" ".join(w[i:i + words]) for i in range(0, min(len(w), words * limit), words)]


def manuscript_vector(embedder: Embedder, body: str, title: str | None, abstract: str | None) -> np.ndarray:
    """Embedded the way corpus papers are (title + abstract) when the
    abstract was found; otherwise the mean of the first chunks of the text,
    re-normalized."""
    if abstract:
        return embedder.encode([f"{title or ''} {abstract}".strip()])[0]
    vecs = embedder.encode(chunks(body))
    mean = vecs.mean(axis=0)
    norm = float(np.linalg.norm(mean))
    return mean / norm if norm else mean
