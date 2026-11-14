# Part 2: retrieval and local Q&A

`server.py` shares the Part 1 indexer with a polling watcher and exposes a small
FastAPI API. `dashboard.html` provides Overview and Ask & Retrieve views.

Read [WALKTHROUGH.md](WALKTHROUGH.md) for setup, examples, and code explanations.
Retrieval combines Chroma vector ranks with BM25 keyword ranks. Symbol existence
and listing questions still use all indexed definitions for complete answers.
