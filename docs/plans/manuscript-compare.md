# Plan: upload a manuscript, extract keywords, compare with the corpus

Branch: `feature/paper-upload-compare` (local only until the work can be pushed and merged).

## 1. What the feature is

A signed-in user (viewer or above) submits a research paper or draft and gets a
report that places it against the corpus already in ResearchGraph:

1. **Keywords**: the key phrases of the manuscript, scored, each tagged with how
   well the corpus covers it.
2. **Similar papers**: the closest corpus papers by text similarity, with the
   terms they share.
3. **Topic & trend placement**: the existing topics it belongs to, and whether
   each one is Emerging, Stable or Declining (from `RESEARCH_TREND`).
4. **Novelty / gaps**: phrases the corpus barely covers, plus a "how crowded is
   this area" score calibrated against the corpus's own papers.

Decided scope:

| Decision | Choice |
|---|---|
| Inputs | PDF, DOCX, or pasted text |
| Storage | Private history per user (Mongo). **Never** added to the corpus, so no existing analysis changes |
| Access | `viewer` and above. Every record is visible to its owner only |
| Not in v1 | People & venues (communities, possible reviewers, where to submit), OCR for scanned PDFs, embeddings, promoting an upload into `PAPER` |

Naming: the feature is called **manuscripts** (`/manuscripts`), so it never gets
confused with corpus `papers`.

## 2. User flow

```
/manuscripts            "Compare a manuscript"
  [ Upload PDF/DOCX ] or [ Paste text ]   optional title
  -> Analyse            (a few seconds; spinner)
  -> redirect to /manuscripts/:id
  Below the form: your past analyses (title, date, top keywords, delete)

/manuscripts/:id        the report
  Header     title, source (file/pages/characters), corpus size at analysis time
  Notices    e.g. "Abstract not detected", "References section excluded", "Only 2 pages had text"
  Keywords   term | score | corpus coverage (covered / rare / not in corpus)
  Similar    ranked corpus papers -> /papers/:id, similarity bar, shared terms
  Topics     matched topics -> /topics/:id, match strength, latest trend label
  Novelty    crowdedness percentile, novel + rare phrases
  Method     algorithm and parameters, same <Method> pattern as the other analyses
```

## 3. How it works (NLP and comparison)

All of it reuses the TF-IDF approach in `ingestion/extract_topics.py` (same
tokenizer, stop words and 1-3-word phrases), so manuscript keywords line up
with the existing `TOPIC` vocabulary. No new ML dependency.

**3.1 Text extraction** (`app/manuscripts/extract.py`)
- PDF: `pypdf`, text per page, capped at 60 pages. If no text layer is found,
  return 422 "scanned PDF, OCR not supported".
- DOCX: `python-docx`, paragraphs in order. Check the zip entries' uncompressed
  size before parsing (defends against zip bombs).
- Pasted text: used as is, capped at 200k characters.
- Clean-up: rejoin words hyphenated across line breaks, collapse whitespace, and
  cut the References/Bibliography section, so cited titles don't skew the keywords.
- Best-effort structure: guess the title (PDF metadata or first line) and the
  abstract (from "Abstract" to "Introduction"/"1"). Report it in a notice when
  not found.
- The original file is **never stored**. Only the extracted text is kept, so
  the analysis can be re-run.

**3.2 Corpus model** (`app/manuscripts/corpus_model.py`)
- `TfidfVectorizer` fitted on every corpus paper's title + abstract, using the
  `extract_topics` parameters.
- Cached in process and rebuilt when the corpus changes (key: paper count +
  max `Paper_ID` + latest topic-extraction run). Fitting 3,000 papers takes well
  under a second, so no extra infrastructure is needed.
- Also caches, once per fit, each corpus paper's leave-one-out
  nearest-neighbour similarity. These calibrate the crowdedness score (3.5).

**3.3 Keywords**
- Candidate 1-3-word phrases from the manuscript, scored as
  `tf(manuscript) x idf(corpus)` with smoothed IDF. A phrase the corpus has
  never seen gets the maximum IDF.
- Each phrase is labelled by corpus document frequency: **covered**,
  **rare** (at or below 1% of papers) or **not in corpus** (df = 0, and it must
  occur at least twice in the manuscript, which filters one-off noise).
- Keep the top 25, normalized to [0, 1] against the top score, the same way
  `extract_topics` normalizes per paper.

**3.4 Similar papers**
- Cosine similarity between the manuscript vector and every corpus vector.
  Return the top 20 with score, year, venue and citation count, plus the shared
  terms (the intersection of each side's highest-weighted terms).

**3.5 Topic, trend and novelty**
- Matched topics = `TOPIC` rows whose name equals a manuscript keyword
  (direct), plus topics from the top-20 similar papers' `PAPER_TOPIC`, weighted
  by similarity x relevance (via neighbours). Each one carries its latest
  `RESEARCH_TREND` label and score, and its paper count.
- **Crowdedness** = the mean similarity of the top 5 neighbours, given as a
  percentile of the corpus's own leave-one-out distribution ("more crowded than
  82% of corpus papers"). Bands: sparse < 33rd percentile <= moderate < 66th <=
  crowded.
- **Gaps** = phrases that are not in the corpus or rare, ranked by manuscript score.

Every number is explainable from the stored report. No black-box model.

## 4. Backend

New dependencies (`requirements.txt`, pinned at implementation time):
`pypdf`, `python-docx`, `python-multipart` (FastAPI needs it for `UploadFile`).

New files:
```
backend/app/manuscripts/__init__.py
backend/app/manuscripts/extract.py        3.1, pure functions
backend/app/manuscripts/corpus_model.py   3.2, cached vectorizer
backend/app/manuscripts/analyse.py        3.3-3.5 -> report dict
backend/app/manuscripts/store.py          Mongo persistence
backend/app/routers/manuscripts.py        API
backend/tests/test_manuscript_extract.py
backend/tests/test_manuscript_analyse.py
backend/tests/test_manuscripts_api.py
```

API (router mounted with the `_viewer` dependency in `app/main.py`):

| Method | Path | Notes |
|---|---|---|
| POST | `/manuscripts` | multipart: `file` **or** `text`, optional `title`. Extracts, analyses, stores and returns the report. CSRF-guarded |
| GET | `/manuscripts` | the caller's analyses, paginated: id, title, created, source kind, top 5 keywords |
| GET | `/manuscripts/{id}` | the full stored report. 404 if it belongs to someone else (never 403, so ids aren't confirmed to other users) |
| POST | `/manuscripts/{id}/reanalyse` | re-runs it against the current corpus, from the stored text |
| DELETE | `/manuscripts/{id}` | CSRF-guarded. `DELETE` is added to the CORS `allow_methods` |

Pydantic schemas go in `app/schemas.py`:
`ManuscriptSummary`, `ManuscriptReport`, `ManuscriptKeyword`, `SimilarPaper`,
`TopicPlacement`, `Novelty`, `ManuscriptMethod`.

Mongo collection `manuscripts`:
```
{ _id, owner, title, created_at, analysed_at,
  source: { kind: pdf|docx|text, filename, bytes, pages, chars },
  text,                       # extracted, capped; the original file is never kept
  notices: [..],
  report: { keywords, similar, topics, novelty, method },
  corpus: { papers, max_paper_id } }
index: (owner, created_at desc)
```

Limits and safety:
- 10 MB per upload, read in chunks (413 if exceeded). The type is checked by
  magic bytes (`%PDF-` / zip with `word/document.xml`), not the file extension
  (415 otherwise).
- Per user: 20 analyses an hour (429 + `Retry-After`, modelled on the login
  limiter) and at most 100 stored (oldest first, or a 409 asking the user to delete some).
- Parser errors on hostile files become a clean 422. Nothing is ever executed
  or rendered as HTML.
- With `AUTH_ENABLED=false` the owner is `"anonymous"` (shared history), which
  is documented.

## 5. Frontend

```
frontend/src/api/manuscripts.ts              upload (FormData), list, get, reanalyse, delete
frontend/src/api/client.ts                   add FormData + DELETE support to send()
frontend/src/features/manuscripts/
  ManuscriptsPage.tsx                        upload form + history
  UploadForm.tsx                             file / paste tabs, client-side size and type checks
  ManuscriptReport.tsx                       report page
  KeywordTable.tsx, SimilarPapers.tsx, TopicPlacement.tsx, NoveltyPanel.tsx
  *.test.tsx
frontend/src/App.tsx                         /manuscripts and /manuscripts/:id routes
frontend/src/app/Shell.tsx                   nav item "Compare a manuscript"
frontend/src/api/schema.d.ts                 regenerated (npm run gen:api)
frontend/src/api/coverage.ts                 register the 5 new operations (check:coverage)
```

Reuse the existing `DataTable`, `EntityLink`, `MetricBar`, `NoticeBar`,
`Method`, `NotComputed` and `Pagination` components. All API values are
rendered as text only, the same rule as the rest of the app.

## 6. Build order

1. **Extraction + analysis core**: pure functions plus unit tests. Done when a
   manuscript built from the seed's "healthcare" cluster ranks healthcare
   papers top and matches `medical imaging` / `clinical data`, and an invented
   phrase used twice is flagged "not in corpus".
2. **Persistence + API + limits**: API tests cover sign-in required, CSRF
   required, owner isolation (user B gets 404), 413, 415, 422 (empty PDF), 429,
   delete and reanalyse.
3. **Frontend**: upload, history and report pages with component tests, then a
   manual run through the real stack with PDF, DOCX and paste.
4. **Docs and checks**: a README section, the Mongo collection in
   `docs/schema.md`, the method on `/methods`, `check:coverage` passing, and the
   full backend and frontend suites green.

## 7. After v1

Done (v2):

- **People & venues** (`analyse.where_it_fits`). Each of the nearest papers
  (similarity >= 0.05) is weighted by its share of the neighbours' total
  similarity, and that weight is split evenly among its authors. The result is
  the best-fit communities (summed member shares, via `COMMUNITY_MEMBER`), the
  top 10 researchers, with the bridge flag from `AUTHOR_INFLUENCE`
  (`Communities_Touched >= 2`), and the top 5 venues. The UI labels the
  researchers as possible reviewers or collaborators and says to check
  conflicts of interest.
- **Embedding similarity**. A local `sentence-transformers/all-MiniLM-L6-v2`
  model is baked into the backend image, and Hugging Face runs offline, so no
  text leaves the container. Corpus vectors are stored in the Mongo
  `paper_embedding` collection by `ingestion/embed_papers.py`, which is
  incremental and keyed by a text + model hash. It runs at start-up and in
  `seed_dev`. A manuscript is embedded as title + abstract when the abstract is
  found, otherwise as the mean of its first 8 chunks of about 180 words.
  Similarity = 0.5 TF-IDF cosine + 0.5 embedding cosine. A paper with no
  shared wording counts only if its embedding cosine is >= 0.3. Crowdedness is
  calibrated on the same combined similarity. Without the model (a host venv,
  or `EMBEDDINGS_ENABLED=false`) everything falls back to TF-IDF, with a notice.
- **OCR** (`app/manuscripts/ocr.py`). PDF pages with fewer than 20 text
  characters are rendered with pdfium at 200 dpi (capped at 12 megapixels) and
  read by Tesseract (English), with a 30 s limit per page and at most 15
  pages. The report says how many pages were read with OCR.

Still open:

- Optionally promoting a manuscript into the corpus (it would touch every
  analysis, so it needs its own design).
- OCR languages other than English (add the `tesseract-ocr-<lang>` package and a setting).
