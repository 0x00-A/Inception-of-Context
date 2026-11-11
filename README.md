# Inception-of-Context

Repository scaffold:

```text
repository-root/
├── p1/                  # Indexer, AST chunker, and incremental watcher
├── p2/                  # FastAPI orchestrator, BM25 re-ranker, and RAG /ask endpoints
├── p3/                  # JSON patch generator, sanity checks, atomic apply, and rollback loop
├── target_app/          # Minimal demo codebase to test your indexer and patch loop
├── docker-compose.yml   # Stack definition used by Makefile targets
├── Makefile             # Exposes `make up`, `make down`, etc. (backed by docker-compose)
└── .gitignore           # Ignores local index/model artifacts and temp files
```

## Start the stack

From repository root:

```bash
make up
```

Stop and clean up:

```bash
make down
```

Useful helpers:

```bash
make ps
make logs
```

# IoC Lesson 7 starter

A learning-oriented implementation of Python AST logical chunking, per-chunk ChromaDB sync, and filesystem watching. It is **not** a complete IoC submission (the subject also requires a dashboard, API, validation loop, and more language-aware chunking).

Python 3.10+ recommended. Run from the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m p1.index demo --db .ioc-chroma
python -m p1.watch demo --db .ioc-chroma
```

The Chroma database stays outside the `demo` target. The first run downloads `all-MiniLM-L6-v2` and subsequent runs can use its cache offline.

To test incremental updates, add a new method, add blank lines above existing definitions, delete a method, or delete a source file while the watcher runs. Observe the `embedded`, `metadata-only`, and `removed` counters.

Current limitations: only Python has AST-aware chunking; config files are treated as single blocks; invalid Python is captured as a fallback file chunk; annotations/comments outside AST statements may be omitted; nested definitions can overlap their enclosing function; chunk IDs use symbol occurrence counters, which may shift if duplicate symbols are inserted; the full DB is scanned for deletion reconciliation, which suits a small demo but should be paginated for larger projects. Add more robust handling before submission.
