"""
Manuscript analysis (plan sections 3.3 to 3.5). Pure TF-IDF and SQL: every
number in the report can be explained from the stored parameters.

  keywords   candidate 1-3-word phrases scored tf(manuscript) x idf(corpus),
             each labelled by exact corpus document frequency
  similar    TF-IDF cosine against every corpus paper, combined with the
             cosine of local sentence embeddings when the model is available
  fits       communities, researchers and venues behind the nearest papers
  topics     TOPIC rows named by a keyword, plus topics of the nearest papers,
             each with its latest RESEARCH_TREND label
  novelty    crowdedness percentile against the corpus's own papers, and the
             keywords the corpus barely covers
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

import numpy as np
from sklearn.feature_extraction.text import CountVectorizer
from sqlalchemy import text as sql

from app.manuscripts.corpus_model import (
    CROWD_K, LEXICAL_WEIGHT, SEMANTIC_WEIGHT, CorpusModel, analyzer_kwargs, combine, mean_top_k,
)

TOP_KEYWORDS = 25
TOP_SIMILAR = 20
TOP_TOPICS = 15
SHARED_TERMS = 5
MAX_GAPS = 10
MIN_TF_LONG_DOC = 2         # in a text of >= LONG_DOC_WORDS words a phrase must recur
LONG_DOC_WORDS = 150
RARE_SHARE = 0.01           # df at or below 1% of the corpus (min 1) is "rare"
NEIGHBOUR_MIN_SIM = 0.05
SEMANTIC_FLOOR = 0.3        # embedding cosine that counts as a match on its own
TOP_COMMUNITIES = 5
TOP_AUTHORS = 10
TOP_VENUES = 5
# "Bridge" badge: a top-decile bridge score among authors who span 2+
# communities. The >= 2 floor alone is met by nearly every author on a
# small, densely tied corpus, so on its own it says nothing.
BRIDGE_PERCENTILE = 90.0
REDUNDANT_TF_RATIO = 1.5    # see _select_keywords
BANDS = ((33.0, "sparse"), (66.0, "moderate"), (101.0, "crowded"))

COVERED, RARE, ABSENT = "covered", "rare", "absent"

# Words every manuscript has (section headings, figure references, the
# boilerplate of describing one's own work). Never keywords, never gaps.
MANUSCRIPT_WORDS = frozenset("""
abstract introduction conclusion conclusions discussion results result related work background method methods
methodology experiments experiment evaluation section sections figure figures fig table tables appendix
acknowledgements acknowledgments references paper propose proposed present presents approach study et al
keywords contribution contributions
""".split())


def algorithm(embedder_name: str | None) -> str:
    """'manuscript-tfidf-v1', or the hybrid name with the embedding model."""
    if not embedder_name:
        return "manuscript-tfidf-v1"
    return f"manuscript-hybrid-v2(tfidf+{embedder_name.rsplit('/', 1)[-1]})"


def parameters(embedder_name: str | None = None) -> dict:
    semantic = {
        "semantic_model": embedder_name, "lexical_weight": LEXICAL_WEIGHT, "semantic_weight": SEMANTIC_WEIGHT,
        "semantic_floor": SEMANTIC_FLOOR,
    } if embedder_name else {"semantic_model": "none"}
    return {**semantic,
        "ngram_range": "1-3", "stop_words": "english", "tf": "sublinear (1 + ln tf)",
        "idf": "smoothed ln((1 + N) / (1 + df)) + 1", "top_keywords": TOP_KEYWORDS,
        "min_tf_long_text": MIN_TF_LONG_DOC, "rare_share": RARE_SHARE, "top_similar": TOP_SIMILAR,
        "neighbour_min_similarity": NEIGHBOUR_MIN_SIM, "crowdedness_k": CROWD_K,
        "bands": "sparse < 33rd percentile <= moderate < 66th <= crowded",
    }


# ---- keywords ---------------------------------------------------------------

def _contains(longer: str, shorter: str) -> bool:
    return longer != shorter and re.search(rf"(?<![\w-]){re.escape(shorter)}(?![\w-])", longer) is not None


def _select_keywords(ranked: list[tuple[str, float, int]], limit: int) -> list[tuple[str, float, int]]:
    """Drop a phrase when an already-kept phrase contains it (or it contains
    one) and both occur about equally often: one is then just a fragment of
    the other ("privacy" inside "differential privacy" when every mention is
    the longer phrase). The longer phrase is the one kept, at the higher of
    the two scores. When frequencies differ a lot, both carry meaning and
    both stay."""
    def similar_freq(a: int, b: int) -> bool:
        lo, hi = sorted((a, b))
        return hi <= lo * REDUNDANT_TF_RATIO

    kept: list[tuple[str, float, int]] = []
    for term, score, tf in ranked:
        if any(_contains(k, term) and similar_freq(tf, k_tf) for k, _, k_tf in kept):
            continue                                 # a fragment of a kept phrase
        fragments = [i for i, (k, _, k_tf) in enumerate(kept) if _contains(term, k) and similar_freq(tf, k_tf)]
        if fragments:                                # upgrade the fragments to this phrase
            best = max([score] + [kept[i][1] for i in fragments])
            kept[fragments[0]] = (term, best, tf)
            for i in reversed(fragments[1:]):
                del kept[i]
        else:
            kept.append((term, score, tf))
        if len(kept) == limit:
            break
    return kept


_SENTENCE = re.compile(r"(?<=[.!?;:])\s+|\n+")


def _topic_paper_counts(conn, terms: list[str]) -> dict[str, tuple[int, int]]:
    """term -> (Topic_ID, paper count) for terms that name an existing TOPIC.
    Topics also come from source keywords, which are not in the abstract
    text, so this is part of a term's corpus coverage."""
    if not terms:
        return {}
    rows = conn.execute(
        sql(
            "SELECT LOWER(t.Topic_Name) AS name, t.Topic_ID, COUNT(pt.Paper_ID) AS n FROM TOPIC t "
            "LEFT JOIN PAPER_TOPIC pt ON pt.Topic_ID = t.Topic_ID "
            "WHERE LOWER(t.Topic_Name) = ANY(:n) GROUP BY t.Topic_ID, t.Topic_Name"
        ),
        {"n": terms},
    ).mappings().all()
    return {r["name"]: (int(r["topic_id"]), int(r["n"])) for r in rows}


def number_variants(term: str) -> list[str]:
    """The term plus its singular / plural forms (last word only), so
    "hospital" counts as covered by a corpus that says "hospitals". A light
    rule set, not a stemmer: it never merges different words."""
    *head, last = term.split()
    forms = [last, last + "s"]
    if last.endswith("ies") and len(last) > 4:
        forms.append(last[:-3] + "y")
    elif last.endswith("y") and len(last) > 2 and last[-2] not in "aeiou":
        forms.append(last[:-1] + "ies")
    if last.endswith(("ses", "xes", "zes", "ches", "shes")):
        forms.append(last[:-2])
    if last.endswith("s") and not last.endswith(("ss", "us", "is")) and len(last) > 3:
        forms.append(last[:-1])
    out = []
    for f in forms:
        v = " ".join([*head, f])
        if v not in out:
            out.append(v)
    return out


def _sub_phrases(term: str) -> list[str]:
    """Contiguous 2+-word phrases inside a 3+-word term."""
    w = term.split()
    return [" ".join(w[i:j]) for i in range(len(w)) for j in range(i + 2, len(w) + 1) if (i, j) != (0, len(w))]


def keywords(conn, body: str, model: CorpusModel | None) -> tuple[list[dict], list[str]]:
    """(keywords, gaps). Gaps are the absent or rare keywords that are not
    just a covered phrase with a word added ("evaluate knowledge
    distillation" when "knowledge distillation" is covered)."""
    # Counted per sentence, so a phrase never spans a sentence or line break.
    sentences = [s for s in _SENTENCE.split(body) if s.strip()]
    counter = CountVectorizer(**analyzer_kwargs())
    try:
        counts = counter.fit_transform(sentences)
    except ValueError:
        return [], []
    terms = counter.get_feature_names_out()
    tfs = np.asarray(counts.sum(axis=0)).ravel()
    min_tf = MIN_TF_LONG_DOC if len(body.split()) >= LONG_DOC_WORDS else 1
    cands = [
        (str(t), int(c)) for t, c in zip(terms, tfs)
        # not boilerplate, and not a phrase padded by it ("propose federated learning")
        if c >= min_tf and str(t).split()[0] not in MANUSCRIPT_WORDS and str(t).split()[-1] not in MANUSCRIPT_WORDS
    ]

    n = model.size if model else 0
    lookup = sorted({v for t, _ in cands for s in [t, *_sub_phrases(t)] for v in number_variants(s)})
    text_df = model.document_frequency(lookup) if model else {t: 0 for t in lookup}
    topics_all = _topic_paper_counts(conn, lookup)

    def coverage_of(term: str) -> int:
        return max(max(text_df.get(v, 0), topics_all.get(v, (0, 0))[1]) for v in number_variants(term))

    topics = {}
    for t, _ in cands:
        hit = next((topics_all[v] for v in number_variants(t) if v in topics_all), None)
        if hit:
            topics[t] = hit
    df = {t: coverage_of(t) for t, _ in cands}
    ranked = []
    for term, tf in cands:
        if df[term] == 0 and tf < MIN_TF_LONG_DOC:
            continue                     # "not in corpus" is only claimed for recurring phrases
        idf = math.log((1 + n) / (1 + min(df[term], n))) + 1
        ranked.append((term, (1 + math.log(tf)) * idf, tf))
    ranked.sort(key=lambda r: (-r[1], -len(r[0].split()), r[0]))
    selected = _select_keywords(ranked, TOP_KEYWORDS)

    rare_max = max(1, int(n * RARE_SHARE))
    top = selected[0][1] if selected else 1.0
    out = []
    for term, score, tf in selected:
        d = df[term]
        coverage = ABSENT if d == 0 else RARE if d <= rare_max else COVERED
        out.append({"term": term, "score": round(score / top, 4), "count": tf, "corpus_papers": d,
                    "coverage": coverage, "topic_id": topics[term][0] if term in topics else None})
    # A gap must recur in the manuscript (a one-off word is noise, and on a
    # small corpus almost every word is "rare"), and must not just pad out a
    # phrase the corpus covers.
    gaps = [
        k["term"] for k in out
        if k["coverage"] in (ABSENT, RARE) and k["count"] >= MIN_TF_LONG_DOC
        and not any(coverage_of(s) > rare_max for s in _sub_phrases(k["term"]))
    ][:MAX_GAPS]
    return out, gaps


# ---- similar papers ---------------------------------------------------------

def _shared_terms(model: CorpusModel, i: int, vec_row, vocab) -> list[str]:
    prod = model.matrix[i].multiply(vec_row).tocsr()
    picked: list[str] = []
    for j, _ in sorted(zip(prod.indices, prod.data), key=lambda p: -p[1]):
        term = str(vocab[j])
        if not any(_contains(p, term) or _contains(term, p) for p in picked):
            picked.append(term)
        if len(picked) == SHARED_TERMS:
            break
    return picked


def similar_papers(conn, body: str, model: CorpusModel, semantic_vec: np.ndarray | None = None) -> tuple[list[dict], np.ndarray]:
    """Top corpus papers by combined similarity, and the combined similarity
    to every corpus paper (for the crowdedness score). Without embeddings
    the combined similarity is the TF-IDF cosine."""
    vec = model.vectorizer.transform([body])
    lexical = np.asarray((model.matrix @ vec.T).toarray()).ravel()
    semantic = model.embeddings @ semantic_vec if semantic_vec is not None and model.semantic else None
    sims = combine(lexical, semantic)
    # A paper must share wording, or be clearly close in meaning: every
    # embedding pair has some small cosine, which is not a match.
    eligible = lexical > 0 if semantic is None else (lexical > 0) | (semantic >= SEMANTIC_FLOOR)
    order = [i for i in np.argsort(-sims, kind="stable") if eligible[i]][:TOP_SIMILAR]
    if not order:
        return [], sims
    vocab = model.vectorizer.get_feature_names_out()
    vec_row = vec.tocsr()

    ids = [model.paper_ids[i] for i in order]
    rows = conn.execute(
        sql(
            "SELECT p.Paper_ID, p.Title, p.Publication_Year, p.Citation_Count, v.Venue_ID, v.Venue_Name "
            "FROM PAPER p LEFT JOIN VENUE v ON v.Venue_ID = p.Venue_ID WHERE p.Paper_ID = ANY(:ids)"
        ),
        {"ids": ids},
    ).mappings().all()
    by_id = {r["paper_id"]: r for r in rows}
    out = []
    for i in order:
        pid = model.paper_ids[i]
        r = by_id.get(pid)
        if r is None:                    # deleted since the model was built
            continue
        out.append({
            "paper_id": pid, "title": r["title"], "publication_year": r["publication_year"],
            "citation_count": r["citation_count"], "venue_id": r["venue_id"], "venue_name": r["venue_name"],
            "similarity": round(float(sims[i]), 4), "lexical": round(float(lexical[i]), 4),
            "semantic": round(float(semantic[i]), 4) if semantic is not None else None,
            "shared_terms": _shared_terms(model, i, vec_row, vocab),
        })
    return out, sims


# ---- topics & trends --------------------------------------------------------

def topic_placement(conn, kws: list[dict], similar: list[dict]) -> list[dict]:
    direct: dict[int, float] = {}
    for k in kws:
        if k["topic_id"] is not None:
            direct[k["topic_id"]] = max(direct.get(k["topic_id"], 0.0), k["score"])

    neighbour: dict[int, float] = {}
    near = [s for s in similar if s["similarity"] >= NEIGHBOUR_MIN_SIM]
    if near:
        weight = {s["paper_id"]: s["similarity"] for s in near}
        total = sum(weight.values())
        for row in conn.execute(
            sql("SELECT Paper_ID, Topic_ID, Relevance_Score FROM PAPER_TOPIC WHERE Paper_ID = ANY(:ids)"),
            {"ids": list(weight)},
        ).mappings():
            neighbour[row["topic_id"]] = neighbour.get(row["topic_id"], 0.0) + \
                weight[row["paper_id"]] * float(row["relevance_score"] or 0) / total

    ids = set(direct) | set(neighbour)
    if not ids:
        return []
    strength = {t: max(direct.get(t, 0.0), neighbour.get(t, 0.0)) for t in ids}
    chosen = sorted(ids, key=lambda t: (-strength[t], t))[:TOP_TOPICS]
    info = {
        r["topic_id"]: r
        for r in conn.execute(
            sql(
                "SELECT t.Topic_ID, t.Topic_Name, "
                "  (SELECT COUNT(*) FROM PAPER_TOPIC pt WHERE pt.Topic_ID = t.Topic_ID) AS paper_count, "
                "  rt.Trend_Label, rt.Score AS trend_score, rt.Period_Year AS trend_year "
                "FROM TOPIC t "
                "LEFT JOIN LATERAL (SELECT Trend_Label, Score, Period_Year FROM RESEARCH_TREND r "
                "  WHERE r.Topic_ID = t.Topic_ID ORDER BY Period_Year DESC LIMIT 1) rt ON TRUE "
                "WHERE t.Topic_ID = ANY(:ids)"
            ),
            {"ids": chosen},
        ).mappings()
    }
    out = []
    for t in chosen:
        r = info.get(t)
        if r is None:
            continue
        via = "both" if t in direct and t in neighbour else "keyword" if t in direct else "neighbours"
        out.append({
            "topic_id": t, "name": r["topic_name"], "strength": round(strength[t], 4), "matched_via": via,
            "keyword_score": round(direct[t], 4) if t in direct else None,
            "neighbour_score": round(neighbour[t], 4) if t in neighbour else None,
            "paper_count": int(r["paper_count"]),
            "trend_label": r["trend_label"],
            "trend_score": float(r["trend_score"]) if r["trend_score"] is not None else None,
            "trend_year": r["trend_year"],
        })
    return out


# ---- novelty ----------------------------------------------------------------

def novelty(sims: np.ndarray | None, model: CorpusModel | None, kws: list[dict], gaps: list[str]) -> dict:
    absent = sum(1 for k in kws if k["coverage"] == ABSENT)
    if model is None or sims is None:
        return {"crowdedness": None, "percentile": None, "band": None, "gaps": gaps,
                "absent_keyword_share": round(absent / len(kws), 4) if kws else 0.0}
    crowd = mean_top_k(sims)
    pct = model.crowdedness_percentile(crowd)
    band = next(name for limit, name in BANDS if pct < limit)
    return {"crowdedness": round(crowd, 4), "percentile": pct, "band": band, "gaps": gaps,
            "absent_keyword_share": round(absent / len(kws), 4) if kws else 0.0}


# ---- people & venues --------------------------------------------------------

def _neighbour_weights(similar: list[dict]) -> dict[int, float]:
    near = {s["paper_id"]: s["similarity"] for s in similar if s["similarity"] >= NEIGHBOUR_MIN_SIM}
    total = sum(near.values())
    return {pid: w / total for pid, w in near.items()} if total else {}


def where_it_fits(conn, similar: list[dict]) -> dict:
    """Communities, researchers and venues behind the nearest papers. Each
    nearest paper carries a weight (its share of the neighbours' total
    similarity); a paper's weight is split evenly among its authors, so a
    `share` is the part of that neighbourhood each one accounts for."""
    weight = _neighbour_weights(similar)
    if not weight:
        return {"communities": [], "authors": [], "venues": []}
    ids = list(weight)

    authorship = conn.execute(
        sql("SELECT Paper_ID, Author_ID FROM AUTHORSHIP WHERE Paper_ID = ANY(:ids)"), {"ids": ids}
    ).mappings().all()
    authors_of: dict[int, list[int]] = {}
    for r in authorship:
        authors_of.setdefault(r["paper_id"], []).append(r["author_id"])

    author_share: dict[int, float] = {}
    author_papers: dict[int, int] = {}
    for pid, aids in authors_of.items():
        for aid in aids:
            author_share[aid] = author_share.get(aid, 0.0) + weight[pid] / len(aids)
            author_papers[aid] = author_papers.get(aid, 0) + 1

    # ---- communities: author shares, summed per community
    community_rows = conn.execute(
        sql(
            "SELECT cm.Author_ID, rc.Community_ID, rc.Label FROM COMMUNITY_MEMBER cm "
            "JOIN RESEARCH_COMMUNITY rc ON rc.Community_ID = cm.Community_ID WHERE cm.Author_ID = ANY(:a)"
        ),
        {"a": list(author_share)},
    ).mappings().all() if author_share else []
    comm_share: dict[int, float] = {}
    comm_label: dict[int, str | None] = {}
    comm_members: dict[int, set[int]] = {}
    labels_of: dict[int, list[str]] = {}
    for r in community_rows:
        cid = r["community_id"]
        comm_share[cid] = comm_share.get(cid, 0.0) + author_share[r["author_id"]]
        comm_label[cid] = r["label"]
        comm_members.setdefault(cid, set()).add(r["author_id"])
        labels_of.setdefault(r["author_id"], []).append(r["label"] or f"Community {cid}")
    sizes = dict(conn.execute(
        sql("SELECT Community_ID, COUNT(*) FROM COMMUNITY_MEMBER WHERE Community_ID = ANY(:c) GROUP BY Community_ID"),
        {"c": list(comm_share)},
    ).all()) if comm_share else {}
    communities = [
        {"community_id": cid, "label": comm_label[cid], "share": round(comm_share[cid], 4),
         "members_in_neighbourhood": len(comm_members[cid]), "member_count": int(sizes.get(cid, 0))}
        for cid in sorted(comm_share, key=lambda c: (-comm_share[c], c))[:TOP_COMMUNITIES]
    ]

    # ---- researchers
    top_authors = sorted(author_share, key=lambda a: (-author_share[a], a))[:TOP_AUTHORS]
    info = {
        r["author_id"]: r
        for r in conn.execute(
            sql(
                "WITH ranked AS (SELECT Author_ID, Bridge_Score, Communities_Touched, "
                "  100 * PERCENT_RANK() OVER (ORDER BY Bridge_Score) AS pct FROM AUTHOR_INFLUENCE) "
                "SELECT a.Author_ID, a.Full_Name, "
                "  (SELECT COUNT(*) FROM AUTHORSHIP x WHERE x.Author_ID = a.Author_ID) AS paper_count, "
                "  r.Bridge_Score, r.Communities_Touched, r.pct "
                "FROM AUTHOR a LEFT JOIN ranked r ON r.Author_ID = a.Author_ID "
                "WHERE a.Author_ID = ANY(:a)"
            ),
            {"a": top_authors},
        ).mappings()
    } if top_authors else {}
    authors = []
    for aid in top_authors:
        r = info.get(aid)
        if r is None:
            continue
        touched = int(r["communities_touched"] or 0)
        pct = round(float(r["pct"]), 1) if r["pct"] is not None else None
        authors.append({
            "author_id": aid, "name": r["full_name"], "share": round(author_share[aid], 4),
            "similar_papers": author_papers[aid], "paper_count": int(r["paper_count"]),
            "is_bridge": touched >= 2 and pct is not None and pct >= BRIDGE_PERCENTILE,
            "bridge_score": float(r["bridge_score"]) if r["bridge_score"] is not None else None,
            "bridge_percentile": pct,
            "communities": sorted(set(labels_of.get(aid, []))),
        })

    # ---- venues
    venue_share: dict[int, float] = {}
    venue_papers: dict[int, int] = {}
    for s in similar:
        if s["paper_id"] in weight and s["venue_id"] is not None:
            venue_share[s["venue_id"]] = venue_share.get(s["venue_id"], 0.0) + weight[s["paper_id"]]
            venue_papers[s["venue_id"]] = venue_papers.get(s["venue_id"], 0) + 1
    vinfo = {
        r["venue_id"]: r
        for r in conn.execute(
            sql("SELECT Venue_ID, Venue_Name, Venue_Type FROM VENUE WHERE Venue_ID = ANY(:v)"), {"v": list(venue_share)}
        ).mappings()
    } if venue_share else {}
    venues = [
        {"venue_id": vid, "name": vinfo[vid]["venue_name"], "venue_type": vinfo[vid]["venue_type"],
         "share": round(venue_share[vid], 4), "similar_papers": venue_papers[vid]}
        for vid in sorted(venue_share, key=lambda v: (-venue_share[v], v))[:TOP_VENUES] if vid in vinfo
    ]
    return {"communities": communities, "authors": authors, "venues": venues}


# ---- entry point ------------------------------------------------------------

def analyse(conn, body: str, model: CorpusModel | None, *, title: str | None = None, abstract: str | None = None) -> dict:
    """The full report for one manuscript text."""
    from app.manuscripts.embeddings import get_embedder, manuscript_vector

    notices: list[str] = []
    kws, gaps = keywords(conn, body, model)
    semantic_vec = None
    if model is None:
        notices.append("The corpus has no papers with text yet, so only keywords were extracted.")
        similar, sims = [], None
    else:
        embedder = get_embedder() if model.semantic else None
        if embedder is not None and embedder.name == model.embedder_name:
            semantic_vec = manuscript_vector(embedder, body, title, abstract)
        else:
            notices.append("Similarity in meaning is unavailable (no embedding model), so papers are matched on shared wording only.")
        similar, sims = similar_papers(conn, body, model, semantic_vec)
        if not similar:
            notices.append("No corpus paper is close to this text.")
    topics = topic_placement(conn, kws, similar)
    fits = where_it_fits(conn, similar)
    used = model.embedder_name if semantic_vec is not None else None
    return {
        "keywords": kws,
        "similar": similar,
        "topics": topics,
        "novelty": novelty(sims, model, kws, gaps),
        **fits,
        "notices": notices,
        "method": {"algorithm": algorithm(used), "parameters": parameters(used)},
        "corpus": {"papers": model.size if model else 0, "max_paper_id": model.key[1] if model else 0},
        "analysed_at": datetime.now(timezone.utc),
    }
