"""Manuscript analysis against the seeded corpus (app/manuscripts/analyse.py,
corpus_model.py). Real Postgres, Mongo via mongomock."""
from __future__ import annotations

import numpy as np
import pytest

from app.manuscripts import analyse, corpus_model, extract
from tests.manuscript_fixtures import HEALTHCARE_TEXT

HEALTH_WORDS = ("hospital", "clinical", "medical", "healthcare")


@pytest.fixture(scope="module")
def pipeline(seeded, mongo):
    """Topics and trends exist, as after a real pipeline run."""
    from graph.trends import detect_and_store
    from ingestion.extract_topics import extract_topics

    extract_topics()
    detect_and_store()
    corpus_model.invalidate()
    yield
    corpus_model.invalidate()


@pytest.fixture(scope="module")
def report(pipeline, engine):
    body = extract.extract(text=HEALTHCARE_TEXT).text
    with engine.connect() as conn:
        return analyse.analyse(conn, body, corpus_model.get_model(conn))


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

    assert report["method"]["algorithm"] == analyse.ALGORITHM
    assert report["corpus"]["papers"] == q(engine, "SELECT COUNT(*) FROM PAPER")[0][0]


def test_unrelated_text_lands_in_sparse_territory(pipeline, engine):
    body = " ".join(["Volcanic basalt erupts near glaciers; tephra layers record eruptions over centuries."] * 12)
    with engine.connect() as conn:
        r = analyse.analyse(conn, body, corpus_model.get_model(conn))
    assert r["similar"] == [] and "No corpus paper shares any terms with this text." in r["notices"]
    assert r["novelty"]["band"] == "sparse" and r["novelty"]["crowdedness"] == 0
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
