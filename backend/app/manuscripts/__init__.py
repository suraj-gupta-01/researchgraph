"""
Manuscript comparison: a signed-in user submits a paper or draft (PDF, DOCX
or pasted text) and gets a report placing it against the corpus. See
docs/plans/manuscript-compare.md.

  extract.py       bytes / text -> cleaned text, title and abstract guesses
  corpus_model.py  cached TF-IDF model of the corpus (title + abstract)
  analyse.py       keywords, similar papers, topic & trend placement, novelty
  store.py         private per-user history in Mongo

Manuscripts are never written to PAPER or any analysis table, so uploading
one cannot change communities, trends or any other corpus result.
"""
