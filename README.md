# Inception-of-Context

A local tool for exploring and editing a small code project. It indexes code in
ChromaDB, keeps the index up to date as files change, retrieves relevant chunks,
answers questions with a local Ollama model, and can generate and validate a
small patch.

## Start

Start Docker, then run from this directory:

```bash
make
```

Open **http://localhost:8000**. The first run builds the image and downloads
`qwen2.5:3b` if needed. Later runs reuse the model volume. The embedding model
`all-MiniLM-L6-v2` is included in the built image. The Chroma database stays in
`.chroma/`; `make down` does not delete it or the Ollama model volume.

## Use

- **Overview:** See indexed files, chunk counts, models, and watcher activity.
  Edit a file in `target_app/` to see the index update.
- **Ask & Retrieve:** Search code chunks by meaning and keywords, or ask the
  local model a question about the retrieved code.
- **Patch Loop:** Describe a small code change. The app checks the patch and
  validates it with `target_app/ioc.config.yml`; failed changes are restored.

## Other commands

| Command | Purpose |
| --- | --- |
| `make down` | Stop the containers without deleting the database or model. |
| `make logs` | Follow container logs. |
| `make ps` | Show container status. |
| `make fresh` | Stop and start the containers, keeping stored data. |

The app runs one indexer and watcher against `target_app/`. Part 1 contains the
chunker, indexer, and watcher; Part 2 contains the API and dashboard; Part 3
contains patch validation and rollback.
