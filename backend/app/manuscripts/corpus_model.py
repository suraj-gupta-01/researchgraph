"""
Cached TF-IDF model of the corpus (plan section 3.2).

One vectorizer over every corpus paper's "title + abstract", with the same
tokenizer, stop words and 1-3-word phrases as ingestion/extract_topics.py,
so manuscript terms line up with the TOPIC vocabulary.

Unlike extract_topics there is no min_df or vocabulary cap: a phrase that
occurs in a single corpus paper still counts for similarity, and the
keyword lane needs exact document frequencies to tell "rare" from "absent".

Built lazily on first use and rebuilt when the corpus changes (paper count
or max Paper_ID differ) or after CACHE_TTL_S, which also picks up
re-ingested abstracts. Fitting a few thousand papers takes well under a
second, so there is no persisted index.

Also computes each corpus paper's leave-one-out crowdedness (the mean
similarity of its top-k neighbours, excluding itself). That distribution
calibrates the manuscript's crowdedness percentile (analyse.novelty).
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import numpy as np
from scipy.sparse import csr_matrix
from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer
from sqlalchemy import text

from app.db import get_engine

log = logging.getLogger("researchgraph.manuscripts")

TOKEN_PATTERN = r"(?u)\b[a-zA-Z][a-zA-Z\-]{2,}\b"     # same as extract_topics
NGRAMS = (1, 3)
CROWD_K = 5                                         # neighbours in the crowdedness mean
CACHE_TTL_S = 600
_LOO_CHUNK = 512
# Hybrid similarity when the embedding model is available: equal parts
# shared wording (TF-IDF cosine) and meaning (embedding cosine).
LEXICAL_WEIGHT = 0.5
SEMANTIC_WEIGHT = 0.5


def analyzer_kwargs() -> dict:
    return {"ngram_range": NGRAMS, "stop_words": "english", "token_pattern": TOKEN_PATTERN, "lowercase": True}


@dataclass
class CorpusModel:
    key: tuple[int, int]
    built_at: float
    paper_ids: list[int]
    docs: list[str]
    vectorizer: TfidfVectorizer
    matrix: csr_matrix              # L2-normalized rows, one per paper_ids entry
    loo_crowdedness: np.ndarray     # sorted ascending, on the combined similarity
    embeddings: np.ndarray | None = None   # L2-normalized rows aligned with paper_ids
    embedder_name: str | None = None

    @property
    def semantic(self) -> bool:
        return self.embeddings is not None

    @property
    def size(self) -> int:
        return len(self.paper_ids)

    def document_frequency(self, terms: list[str]) -> dict[str, int]:
        """Exact number of corpus papers containing each term."""
        if not terms or not self.docs:
            return {t: 0 for t in terms}
        counter = CountVectorizer(vocabulary=sorted(set(terms)), binary=True, **analyzer_kwargs())
        counts = np.asarray(counter.transform(self.docs).sum(axis=0)).ravel()
        vocab = counter.vocabulary_
        return {t: int(counts[vocab[t]]) for t in terms}

    def crowdedness_percentile(self, value: float) -> float:
        if not len(self.loo_crowdedness):
            return 0.0
        rank = np.searchsorted(self.loo_crowdedness, value, side="right")
        return round(100.0 * float(rank) / len(self.loo_crowdedness), 1)


def mean_top_k(sims: np.ndarray, k: int = CROWD_K) -> float:
    """Mean of the k largest values, padding with zeros when fewer exist."""
    if sims.size == 0:
        return 0.0
    top = np.sort(sims)[::-1][:k]
    return float(top.sum() / k)


def combine(lexical: np.ndarray, semantic: np.ndarray | None) -> np.ndarray:
    if semantic is None:
        return lexical
    return LEXICAL_WEIGHT * lexical + SEMANTIC_WEIGHT * np.clip(semantic, 0.0, 1.0)


def _loo_crowdedness(matrix: csr_matrix, embeddings: np.ndarray | None = None) -> np.ndarray:
    n = matrix.shape[0]
    out = np.zeros(n, dtype=np.float64)
    if n < 2:
        return out
    t = matrix.T.tocsc()
    for start in range(0, n, _LOO_CHUNK):
        block = (matrix[start:start + _LOO_CHUNK] @ t).toarray().astype(np.float32)
        if embeddings is not None:
            block = combine(block, embeddings[start:start + _LOO_CHUNK] @ embeddings.T)
        for i in range(block.shape[0]):
            row = block[i]
            row[start + i] = 0.0                     # exclude the paper itself
            out[start + i] = mean_top_k(row)
    return np.sort(out)


def corpus_key(conn) -> tuple[int, int]:
    n, max_id = conn.execute(text("SELECT COUNT(*), COALESCE(MAX(Paper_ID), 0) FROM PAPER")).one()
    return int(n), int(max_id)


def corpus_docs(conn) -> tuple[list[int], list[str]]:
    # Same fetch extract_topics uses, so both see identical text.
    from ingestion.extract_topics import _fetch_mongo_text, _fetch_papers

    papers = sorted(_fetch_papers(conn), key=lambda p: p["paper_id"])
    ids = [p["paper_id"] for p in papers]
    mongo_text = _fetch_mongo_text(ids) if ids else {}
    docs = [f"{p['title']} {mongo_text.get(p['paper_id'], {}).get('abstract') or ''}".strip() for p in papers]
    return ids, docs


def build(conn) -> CorpusModel | None:
    """A fresh model, or None when the corpus has no usable text."""
    key = corpus_key(conn)
    ids, docs = corpus_docs(conn)
    keep = [(i, d) for i, d in zip(ids, docs) if d]
    if not keep:
        return None
    ids, docs = (list(x) for x in zip(*keep))
    vectorizer = TfidfVectorizer(sublinear_tf=True, **analyzer_kwargs())
    try:
        matrix = vectorizer.fit_transform(docs).tocsr()
    except ValueError:                               # every token was a stop word
        return None
    embeddings, embedder_name = _corpus_embeddings(ids, docs)
    t0 = time.perf_counter()
    loo = _loo_crowdedness(matrix, embeddings)
    log.info("Manuscript corpus model: %d papers, %d terms, embeddings %s (calibration %.2fs)",
             len(ids), len(vectorizer.vocabulary_), embedder_name or "off", time.perf_counter() - t0)
    return CorpusModel(key=key, built_at=time.time(), paper_ids=ids, docs=docs,
                       vectorizer=vectorizer, matrix=matrix, loo_crowdedness=loo,
                       embeddings=embeddings, embedder_name=embedder_name)


def _corpus_embeddings(ids: list[int], docs: list[str]) -> tuple[np.ndarray | None, str | None]:
    """Stored vectors for every paper (embedding any that are missing or
    out of date first), or (None, None) without an embedder. A failure here
    never breaks the comparison: it falls back to TF-IDF alone."""
    from app.manuscripts.embeddings import get_embedder
    from ingestion import embed_papers

    embedder = get_embedder()
    if embedder is None:
        return None, None
    try:
        embed_papers.sync(ids, docs, embedder)
        stored = embed_papers.load(ids, embedder.name)
    except Exception:                                # noqa: BLE001
        log.warning("Corpus embeddings unavailable; using TF-IDF only", exc_info=True)
        return None, None
    if len(stored) != len(ids):
        return None, None
    return np.vstack([stored[i] for i in ids]).astype(np.float32), embedder.name


_lock = threading.Lock()
_cached: CorpusModel | None = None


def get_model(conn) -> CorpusModel | None:
    global _cached
    with _lock:
        key = corpus_key(conn)
        fresh = _cached is not None and _cached.key == key and time.time() - _cached.built_at < CACHE_TTL_S
        if not fresh:
            _cached = build(conn)
        return _cached


def invalidate() -> None:
    global _cached
    with _lock:
        _cached = None
