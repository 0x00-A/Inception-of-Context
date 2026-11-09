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
