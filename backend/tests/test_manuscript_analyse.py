"""Manuscript analysis against the seeded corpus (app/manuscripts/analyse.py,
corpus_model.py). Real Postgres, Mongo via mongomock."""
from __future__ import annotations

import numpy as np
import pytest

from app.manuscripts import analyse, corpus_model, embeddings, extract
from tests.manuscript_fixtures import HEALTHCARE_TEXT

HEALTH_WORDS = ("hospital", "clinical", "medical", "healthcare")


@pytest.fixture(scope="module")
def pipeline(seeded, mongo):
    """Topics, trends, communities and influence exist, as after a real pipeline run."""
    from graph.build_graph import build_and_summarize
    from graph.communities import detect_and_store as detect_communities
    from graph.influence import detect_and_store as detect_influence
    from graph.trends import detect_and_store
    from ingestion.extract_topics import extract_topics

    extract_topics()
    build_and_summarize()
    detect_communities()
    detect_and_store()
    detect_influence()
    corpus_model.invalidate()
    yield
    corpus_model.invalidate()


@pytest.fixture(scope="module")
def report(pipeline, engine):
    with engine.connect() as conn:
        ex = extract.extract(text=HEALTHCARE_TEXT)
        return analyse.analyse(conn, ex.text, corpus_model.get_model(conn), title=ex.title, abstract=ex.abstract)


def _terms(report):
    return [k["term"] for k in report["keywords"]]


def test_similar_papers_come_from_the_matching_cluster(report):
    top = report["similar"][:5]
    assert len(top) == 5
    for p in top:
        assert any(w in p["title"].lower() for w in HEALTH_WORDS), p["title"]
        assert p["shared_terms"]
    sims = [p["similarity"] for p in report["similar"]]
    assert sims == sorted(sims, reverse=True) and 0 < sims[0] <= 1


def test_keywords_name_the_subject_and_fold_fragments(report):
    terms = _terms(report)
    assert "medical imaging" in terms and "knowledge distillation" in terms
    assert "imaging" not in terms            # only ever used as part of "medical imaging"
    assert len(terms) <= analyse.TOP_KEYWORDS
    assert report["keywords"][0]["score"] == 1.0


def test_references_do_not_become_keywords(report):
    assert not any("byzantine" in t for t in _terms(report))


def test_invented_phrase_used_twice_is_absent_and_a_gap(report):
    kw = {k["term"]: k for k in report["keywords"]}
    assert kw["quantum hedgehog routing"]["coverage"] == "absent"
    assert kw["quantum hedgehog routing"]["corpus_papers"] == 0
    assert "quantum hedgehog routing" in report["novelty"]["gaps"]


def test_a_phrase_used_once_is_never_claimed_absent(report):
    assert not any("glimmerwing" in t for t in _terms(report))


def test_covered_keyword_links_its_topic(report, engine):
    from tests.conftest import q

    kw = {k["term"]: k for k in report["keywords"]}
    tid = q(engine, "SELECT Topic_ID FROM TOPIC WHERE LOWER(Topic_Name) = 'medical imaging'")[0][0]
    assert kw["medical imaging"]["topic_id"] == tid
    assert kw["medical imaging"]["coverage"] == "covered"


def test_topic_placement_has_trend_labels(report):
    names = {t["name"].lower(): t for t in report["topics"]}
    assert "medical imaging" in names or "clinical data" in names
    assert any(t["trend_label"] in ("Emerging", "Stable", "Declining", "Converging") for t in report["topics"])
    strengths = [t["strength"] for t in report["topics"]]
    assert strengths == sorted(strengths, reverse=True)
    for t in report["topics"]:
        assert t["matched_via"] in ("keyword", "neighbours", "both")
        assert (t["keyword_score"] is not None) == (t["matched_via"] in ("keyword", "both"))


def test_novelty_is_calibrated(report):
    n = report["novelty"]
    assert 0 <= n["percentile"] <= 100 and isinstance(n["percentile"], float)
    assert n["band"] in ("sparse", "moderate", "crowded")
    assert 0 < n["crowdedness"] <= 1


def test_report_carries_method_and_corpus(report, engine):
    from tests.conftest import q

    assert report["method"]["algorithm"] == analyse.algorithm(report["method"]["parameters"]["semantic_model"] if report["method"]["parameters"]["semantic_model"] != "none" else None)
    assert report["corpus"]["papers"] == q(engine, "SELECT COUNT(*) FROM PAPER")[0][0]


def test_unrelated_text_lands_in_sparse_territory(pipeline, engine):
    body = " ".join(["Volcanic basalt erupts near glaciers; tephra layers record eruptions over centuries."] * 12)
    with engine.connect() as conn:
        r = analyse.analyse(conn, body, corpus_model.get_model(conn))
    assert r["similar"] == [] and "No corpus paper is close to this text." in r["notices"]
    assert r["novelty"]["band"] == "sparse" and r["novelty"]["percentile"] < 10
    assert any("basalt" in g for g in r["novelty"]["gaps"])


def test_without_a_corpus_only_keywords_are_extracted(pipeline, engine):
    with engine.connect() as conn:
        r = analyse.analyse(conn, HEALTHCARE_TEXT, None)
    assert r["keywords"] and r["similar"] == []
    assert r["novelty"]["band"] is None and r["corpus"]["papers"] == 0
    assert any("only keywords" in n for n in r["notices"])


def test_model_is_cached_until_the_corpus_changes(pipeline, engine, monkeypatch):
    with engine.connect() as conn:
        a = corpus_model.get_model(conn)
        assert corpus_model.get_model(conn) is a
        real_key = corpus_model.corpus_key
        monkeypatch.setattr(corpus_model, "corpus_key", lambda c: (real_key(c)[0] + 1, 0))
        assert corpus_model.get_model(conn) is not a
    corpus_model.invalidate()


def test_select_keywords_upgrades_every_fragment():
    ranked = [("imaging", 1.0, 4), ("medical", 1.0, 4), ("medical imaging", 0.9, 4), ("clinical", 0.5, 9)]
    assert analyse._select_keywords(ranked, 10) == [("medical imaging", 1.0, 4), ("clinical", 0.5, 9)]


def test_select_keywords_keeps_a_much_more_frequent_fragment():
    ranked = [("privacy", 1.0, 12), ("differential privacy", 0.8, 3)]
    assert [t for t, _, _ in analyse._select_keywords(ranked, 10)] == ["privacy", "differential privacy"]


def test_mean_top_k_pads_with_zeros():
    assert corpus_model.mean_top_k(np.array([0.5, 0.5]), k=5) == pytest.approx(0.2)
    assert corpus_model.mean_top_k(np.array([])) == 0.0


def test_singular_and_plural_share_coverage(report):
    kw = {k["term"]: k for k in report["keywords"]}
    for term in ("hospital", "model"):
        if term in kw:
            assert kw[term]["coverage"] != "absent", term
    assert "hospital" not in report["novelty"]["gaps"] and "model" not in report["novelty"]["gaps"]


def test_a_covered_phrase_with_a_word_added_is_not_a_gap(report):
    assert not any("knowledge distillation" in g for g in report["novelty"]["gaps"])


def test_number_variants():
    assert analyse.number_variants("hospital") == ["hospital", "hospitals"]
    assert set(analyse.number_variants("medical images")) == {"medical images", "medical imagess", "medical image"}
    assert "study" in analyse.number_variants("studies") and "studies" in analyse.number_variants("study")
    assert "clas" not in analyse.number_variants("class") and "analysi" not in analyse.number_variants("analysis")
    assert "boxe" in analyse.number_variants("boxes") and "box" in analyse.number_variants("boxes")


def test_sub_phrases():
    assert analyse._sub_phrases("evaluate knowledge distillation") == ["evaluate knowledge", "knowledge distillation"]
    assert analyse._sub_phrases("medical imaging") == []


# ============================================================
# Semantic similarity (local embedding model)
# ============================================================

needs_model = pytest.mark.skipif(embeddings.get_embedder() is None, reason="embedding model not installed")


@needs_model
def test_similar_papers_carry_both_scores(report):
    for p in report["similar"]:
        assert p["semantic"] is not None
        expected = corpus_model.LEXICAL_WEIGHT * p["lexical"] + corpus_model.SEMANTIC_WEIGHT * max(0.0, p["semantic"])
        assert p["similarity"] == pytest.approx(expected, abs=2e-4)
    assert report["method"]["parameters"]["semantic_model"].endswith("all-MiniLM-L6-v2")
    assert report["method"]["algorithm"].startswith("manuscript-hybrid-v2")


@needs_model
def test_meaning_matches_without_shared_vocabulary(pipeline, engine):
    """A paraphrase that avoids the corpus's healthcare wording still lands
    on the healthcare papers, through the embedding."""
    body = " ".join([
        "We train diagnostic neural networks jointly across several medical centres without pooling patient records.",
        "Each centre keeps its scans locally and only shares model updates with a coordinating server.",
        "Doctors at small clinics benefit from diagnosis models learned with partners elsewhere.",
    ] * 3)
    with engine.connect() as conn:
        model = corpus_model.get_model(conn)
        r = analyse.analyse(conn, body, model)
    top = r["similar"][:3]
    assert top and all(any(w in p["title"].lower() for w in HEALTH_WORDS) for p in top), [p["title"] for p in top]
    assert all(p["semantic"] >= analyse.SEMANTIC_FLOOR for p in top)


def test_without_the_model_matching_is_lexical_only(pipeline, engine):
    previous = embeddings.get_embedder()
    embeddings.set_embedder(None)
    corpus_model.invalidate()
    try:
        with engine.connect() as conn:
            r = analyse.analyse(conn, HEALTHCARE_TEXT, corpus_model.get_model(conn))
    finally:
        embeddings.set_embedder(previous)
        corpus_model.invalidate()
    assert r["similar"] and all(p["semantic"] is None and p["similarity"] == p["lexical"] for p in r["similar"])
    assert r["method"]["algorithm"] == "manuscript-tfidf-v1"
    assert any("matched on shared wording only" in n for n in r["notices"])


class _FakeEmbedder:
    name = "fake-hash"

    def __init__(self):
        self.calls = 0

    def encode(self, texts):
        self.calls += len(texts)
        out = np.zeros((len(texts), 8), dtype=np.float32)
        for i, t in enumerate(texts):
            out[i, hash(t) % 8] = 1.0
        return out


def test_embedding_sync_is_incremental(mongo):
    from ingestion import embed_papers

    col = mongo[embed_papers.COLLECTION]
    saved = list(col.find({}))
    col.delete_many({})
    try:
        fake = _FakeEmbedder()
        assert embed_papers.sync([1, 2], ["alpha", "beta"], fake) == {"papers": 2, "embedded": 2, "removed": 0}
        assert embed_papers.sync([1, 2], ["alpha", "beta"], fake)["embedded"] == 0
        assert embed_papers.sync([1, 2], ["alpha", "beta changed"], fake)["embedded"] == 1
        assert embed_papers.sync([1], ["alpha"], fake) == {"papers": 1, "embedded": 0, "removed": 1}
        assert set(embed_papers.load([1, 2], "fake-hash")) == {1}
        assert embed_papers.load([1], "another-model") == {}
        assert fake.calls == 3
    finally:
        col.delete_many({})
        if saved:
            col.insert_many(saved)


def test_manuscript_vector_uses_the_abstract_when_found():
    fake = _FakeEmbedder()
    v = embeddings.manuscript_vector(fake, "body " * 500, "Title", "The abstract")
    assert fake.calls == 1 and v.shape == (8,)
    fake2 = _FakeEmbedder()
    w = embeddings.manuscript_vector(fake2, "word " * 500, None, None)
    assert fake2.calls == 3 and np.linalg.norm(w) == pytest.approx(1.0)


# ============================================================
# Where it fits: communities, researchers, venues
# ============================================================

def test_best_fit_community_is_the_matching_one(report):
    comms = report["communities"]
    assert comms and "clinical" in (comms[0]["label"] or "").lower()
    shares = [c["share"] for c in comms]
    assert shares == sorted(shares, reverse=True) and sum(shares) <= 1.0001
    for c in comms:
        assert 0 < c["members_in_neighbourhood"] <= c["member_count"]


def test_researchers_are_authors_of_the_nearest_papers(report, engine):
    from tests.conftest import q

    authors = report["authors"]
    assert 0 < len(authors) <= analyse.TOP_AUTHORS
    assert [a["share"] for a in authors] == sorted((a["share"] for a in authors), reverse=True)
    near = {p["paper_id"] for p in report["similar"] if p["similarity"] >= analyse.NEIGHBOUR_MIN_SIM}
    for a in authors:
        wrote = {r[0] for r in q(engine, "SELECT Paper_ID FROM AUTHORSHIP WHERE Author_ID = :a", a=a["author_id"])}
        assert len(wrote & near) == a["similar_papers"] >= 1
        assert a["paper_count"] == len(wrote)
        assert a["name"]


def test_bridge_flag_matches_influence_table(report, engine):
    from tests.conftest import q

    ranked = dict(q(engine, "SELECT Author_ID, 100 * PERCENT_RANK() OVER (ORDER BY Bridge_Score) FROM AUTHOR_INFLUENCE"))
    touched = dict(q(engine, "SELECT Author_ID, Communities_Touched FROM AUTHOR_INFLUENCE"))
    for a in report["authors"]:
        pct = ranked.get(a["author_id"])
        assert a["bridge_percentile"] == (round(float(pct), 1) if pct is not None else None)
        expected = touched.get(a["author_id"], 0) >= 2 and pct is not None and float(pct) >= analyse.BRIDGE_PERCENTILE
        assert a["is_bridge"] == expected
    # the seed corpus makes every author span 2+ communities; the badge must still be selective
    assert not all(a["is_bridge"] for a in report["authors"])


def test_venues_come_from_the_nearest_papers(report):
    venues = report["venues"]
    assert venues and len(venues) <= analyse.TOP_VENUES
    near_venues = {p["venue_id"] for p in report["similar"] if p["similarity"] >= analyse.NEIGHBOUR_MIN_SIM}
    assert {v["venue_id"] for v in venues} <= near_venues
    assert sum(v["similar_papers"] for v in venues) <= len(report["similar"])


def test_nothing_near_means_no_fits(pipeline, engine):
    with engine.connect() as conn:
        assert analyse.where_it_fits(conn, []) == {"communities": [], "authors": [], "venues": []}


def test_gaps_recur_and_skip_manuscript_boilerplate(report):
    counts = {k["term"]: k["count"] for k in report["keywords"]}
    for g in report["novelty"]["gaps"]:
        assert counts[g] >= analyse.MIN_TF_LONG_DOC, g
    terms = [k["term"] for k in report["keywords"]]
    assert "introduction" not in terms and "results" not in terms and "method" not in terms


def test_manuscript_words_never_become_keywords(pipeline, engine):
    body = " ".join(["Introduction. Results. Methods. Figure table section. Related work and discussion."] * 6
                    + ["Glacier tephra stratigraphy records eruptions; glacier tephra stratigraphy dates layers."] * 3)
    with engine.connect() as conn:
        kws, gaps = analyse.keywords(conn, body, corpus_model.get_model(conn))
    terms = {k["term"] for k in kws}
    assert not terms & analyse.MANUSCRIPT_WORDS
    assert any("tephra" in t for t in terms) and any("tephra" in g for g in gaps)
