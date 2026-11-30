"""
Corpus embeddings for semantic similarity (Mongo collection
`paper_embedding`, one document per paper):

    { _id: paper_id, model, text_hash, vector: [float, ...] }

Incremental and idempotent: a paper is (re-)embedded only when its
"title + abstract" text or the model changed, and rows for papers no
longer in PAPER are removed. Run after ingestion like the other jobs:

    docker compose exec backend python -m ingestion.embed_papers

The backend also runs it at start-up (app/bootstrap.py) and before building
its comparison model, so a missed run only costs time, never correctness.
"""
from __future__ import annotations

import hashlib
import logging

import numpy as np

from app.db import get_engine, get_mongo_db

log = logging.getLogger("researchgraph.embed_papers")

COLLECTION = "paper_embedding"


def _hash(model: str, text: str) -> str:
    return hashlib.sha1(f"{model}\x00{text}".encode()).hexdigest()


def load(paper_ids: list[int], model: str) -> dict[int, np.ndarray]:
    col = get_mongo_db()[COLLECTION]
    out = {}
    for d in col.find({"_id": {"$in": paper_ids}, "model": model}, {"vector": 1}):
        out[d["_id"]] = np.asarray(d["vector"], dtype=np.float32)
    return out


def sync(paper_ids: list[int], docs: list[str], embedder) -> dict[str, int]:
    """Make the stored vectors match (paper_ids, docs) for this embedder."""
    from pymongo import ReplaceOne

    col = get_mongo_db()[COLLECTION]
    want = {pid: _hash(embedder.name, doc) for pid, doc in zip(paper_ids, docs)}
    have = {d["_id"]: d for d in col.find({}, {"text_hash": 1, "model": 1})}
    todo = [(pid, doc) for pid, doc in zip(paper_ids, docs)
            if have.get(pid, {}).get("text_hash") != want[pid]]
    for start in range(0, len(todo), 256):
        batch = todo[start:start + 256]
        vecs = embedder.encode([doc for _, doc in batch])
        col.bulk_write([
            ReplaceOne({"_id": pid}, {"_id": pid, "model": embedder.name, "text_hash": want[pid],
                                      "vector": [float(x) for x in vec]}, upsert=True)
            for (pid, _), vec in zip(batch, vecs)
        ])
    stale = [pid for pid in have if pid not in want]
    if stale:
        col.delete_many({"_id": {"$in": stale}})
    return {"papers": len(paper_ids), "embedded": len(todo), "removed": len(stale)}


def embed_corpus() -> dict[str, int] | None:
    """Embed every corpus paper that needs it; None when no embedder."""
    from app.manuscripts.corpus_model import corpus_docs
    from app.manuscripts.embeddings import get_embedder

    embedder = get_embedder()
    if embedder is None:
        log.info("No embedding model available; skipping corpus embeddings")
        return None
    with get_engine().connect() as conn:
        ids, docs = corpus_docs(conn)
    keep = [(i, d) for i, d in zip(ids, docs) if d]
    stats = sync([i for i, _ in keep], [d for _, d in keep], embedder)
    log.info("Corpus embeddings (%s): %s", embedder.name, stats)
    return stats


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    embed_corpus()
