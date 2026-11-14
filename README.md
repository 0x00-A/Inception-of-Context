# Inception-of-Context

Part 1 indexes a small Python project locally and keeps ChromaDB synchronized.
Part 2 adds retrieval, local Q&A, and an Ask & Retrieve dashboard.
Part 3 adds a small JSON Patch Loop that generates, checks, validates, retries,
and rolls back local changes. See [the Part 3 walkthrough](p3/WALKTHROUGH.md).

## Run with Docker

Start Docker, then run from this repository:

```bash
make       # Starts the app and downloads the Ollama model if missing.
# Or restart containers without deleting local Chroma or Ollama model data:
make fresh
# Or, without Make:
docker compose up -d --build indexer
# First run only when using Docker Compose directly:
docker compose exec ollama ollama pull qwen2.5:3b
```

Open **http://localhost:8000** for total chunks, target path, embedding model,
configured LLM, per-file counts, and live activity. The Ask & Retrieve tab searches
the index with MiniLM vectors and BM25 keywords, or asks the local model to
explain retrieved code.
The Patch Loop tab generates a small JSON patch, validates it, and restores the
target if validation never succeeds. The Overview refreshes every second. Edit
files in `target_app/` to see updates.

The first image build downloads dependencies and `all-MiniLM-L6-v2`.
The image contains the model; runtime uses `HF_HUB_OFFLINE=1`.
Embeddings and the database stay local. The target is writable only because the
Part 3 Patch Loop edits it; Chroma persists in ignored `.chroma/`, outside the
watched target.

```bash
make logs   # Or: docker compose logs -f indexer
make down   # Stop containers; preserve the database
make test   # Run all unit/API tests in the indexer image
make smoke  # Run the tiny target_app program once
```

For Part 3, select **Patch Loop**, enter an intent, and optionally name a target
such as `app.py`. The target's [validation command](target_app/ioc.config.yml)
runs before a generated patch is kept.

## Run Python directly

Use Python 3.10+ (3.12 recommended). For the subject's isolated container/VM
requirement, use Docker above. Run these commands from the repository root:

```bash
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell instead:
# .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

# One-time indexing:
python -m p1.index target_app --db .chroma
# Part 1 only (Ctrl+C to stop):
python -m p1.watcher target_app --db .chroma
# Part 2 instead (also starts the indexer and watcher; requires local Ollama):
python -m p2.server target_app --db .chroma
```

Part 3 uses that same Part 2 server and dashboard. Open the Patch Loop tab after
startup; `target_app/ioc.config.yml` supplies its validation command.

Use `--port 8001` if port 8000 is busy. `--db` must be outside the target;
use a separate database for each target project.
The same project's database can be reused from Python and Docker: chunk paths
are relative, so the Windows path and Docker's `/target` mount are equivalent.
Run only one indexer/watcher against that database at a time. Startup synchronizes
it to the target you supply; do not reuse it for an unrelated project.
After the first successful model download, explicitly enable offline operation:

```bash
# Linux/macOS:
HF_HUB_OFFLINE=1 python -m p1.watcher target_app --db .chroma
```

```powershell
# Windows PowerShell:
$env:HF_HUB_OFFLINE = '1'
python -m p1.watcher target_app --db .chroma
```

## Key project files

| File | Responsibility |
| --- | --- |
| `p1/chunker.py` | AST functions, async functions, classes and methods; decorators, source ranges, module code/comments. |
| `p1/index.py` | Local embeddings, persistent ChromaDB, SHA-256 comparison, metadata-only updates, stale-chunk deletion. |
| `p1/watcher.py` | PollingObserver plus create/edit/move/delete handling. |
| `p2/server.py` | FastAPI retrieval, local Q&A, live events, and the Patch Loop endpoint. |
| `p2/dashboard.html` | The Docker dashboard for Overview, Ask & Retrieve, and Patch Loop. |
| `p3/loop.py` | JSON patch checks, temporary staging, validation, retry, and exact rollback. |

`p2/dashboard.html` is the project's only dashboard. `Dockerfile` packages
one API process, plain HTML, and the local Ollama integration—no frontend
framework, ORM, or RAG framework.

## How synchronization works

Each chunk ID contains its relative file path, kind, qualified name, and occurrence
number. Metadata stores `file_path`, `name`, `kind`, `start_line`, `end_line`,
and `sha256`. Lines are one-based and inclusive.

For a changed file, fetch its stored chunks and compare hashes. Upsert only
new/changed chunks; update metadata alone when line numbers move; delete IDs
that disappeared. Other files are untouched. Startup reconciles changes made
while the watcher was stopped. Polling works on Docker bind mounts too.

Hidden paths, `node_modules`, `dist`, `build`, `venv`, `__pycache__`, symlinks,
NUL-containing files, and non-UTF-8 files are skipped. `.git` and `.venv` are
covered by the hidden-path rule. Other UTF-8 text (README, TOML, YAML, etc.)
uses whole-file fallback. Invalid Python uses this fallback until fixed.
Temporary read errors preserve the last good index and are reported.

Deliberate simplifications for a small Python demo:

- Classes contain their full source; methods also have separate chunks. Editing
  a method re-embeds that method and its enclosing class. Nested functions also
  overlap their parent. This keeps the chunker easy to read.
- Only Python has language-aware parsing; other text is one block per file.
- Duplicate symbols use occurrence numbers; inserting a duplicate may change
  later IDs. MiniLM truncates long inputs, so keep demo functions/classes small.
- The Overview reads the small collection each second and keeps the latest 50
  activity messages in memory. It is a local development dashboard.

## Verify indexing and the API

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

Tests use real ChromaDB/watchdog with a deterministic test embedder (no download).
They check chunk boundaries, unchanged embedding reuse, metadata-only moves,
deletions, renames, restart reconciliation, ignore rules, and dashboard responses.
Part 2 tests additionally check API validation, pagination, retrieval, symbol
answers, unavailable-model errors, and the Patch endpoint. Part 3 tests check
hard refusals, retry, validation, and rollback. LLM responses are mocked in
those tests; use the dashboard to check real local model answers.

For a real-model check, run the indexer/watcher above and:

1. Confirm the Overview lists the target files and nonzero chunk counts.
2. Change a return value in `app.py`. Only that file should appear in new activity.
3. Add blank lines above a function: its log should say `metadata-only`.
4. Create a small `.py` file, then delete it. Its row/chunks should disappear.
5. Restart offline: existing chunks should report zero embeddings.

Generated databases and model weights must remain ignored by Git.
