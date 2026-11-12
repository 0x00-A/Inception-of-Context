# Part 2 walkthrough

Part 1 turns files into an index. Part 2 lets a person search that index and ask
questions about the code. Part 3 extends this same API with a safe Patch Loop;
see [the Part 3 walkthrough](../p3/WALKTHROUGH.md) for editing and rollback.

## 1. Start everything

From the repository root, with Docker running:

```bash
docker compose up -d --build
docker compose exec ollama ollama pull qwen2.5:3b
```

The second command downloads the model once into a Docker volume. After it
finishes, open http://localhost:8000. Subsequent starts only need `make up` or
`docker compose up -d`. Stop with `make down` or `docker compose down`.
Do not add `-v` to `down` unless you intend to remove the downloaded model volume.

The API can start before the LLM download finishes. Overview, retrieval, and
symbol lookup work immediately; general Ask questions need the model.
An unavailable model produces a useful HTTP 503 message instead of crashing the API.

Both models run locally. MiniLM is cached inside the indexer image and loads with
`HF_HUB_OFFLINE=1`. Ollama uses the `ollama-models` volume and has cloud support
disabled. Once the image and model are present, answering needs no Internet.
Ollama has no published host port in Compose; the API reaches it at
`http://ollama:11434` on the private Compose network.

## 2. Try the dashboard

### Overview

This shows the current target, embedding model, configured LLM, total chunk count,
per-file counts, and watcher activity. The LLM name is configuration, not a health
check: a successful general Ask request verifies that the model actually runs.

### Ask & Retrieve

Enter `How are duplicate user names handled?`, choose `k = 3`, and press **Retrieve**.
You should see ranked code chunks, their paths and line numbers, and similarity
scores. Expand a chunk to read the source. Retrieval does not use the LLM.

Press **Ask** with the same question. This time the server retrieves code and
asks the local model to explain it. The answer should describe `Users.add`, which
checks whether the name is already present, and reference the source location.

Now try:

| Question | Expected behavior |
| --- | --- |
| Is there a function called hello? | Find the indexed `hello` definition. |
| Does definitely_missing exist? | Report that no indexed definition was found. |
| What functions exist in users.py? | List all indexed methods in that file, even with k = 1. |
| Is there a method named contains in users.py? | Find `Users.contains` directly. |

These symbol questions bypass the LLM. A semantic search for the nearest three
chunks cannot reliably prove that a name is missing or list a whole file.

## 3. Understand the files

| File | What it does |
| --- | --- |
| `p1/chunker.py` | Extracts source blocks and symbol metadata. |
| `p1/index.py` | Owns the embedding function, Chroma client, collection, lock and activity history. |
| `p1/watcher.py` | Supplies the `Changes` event handler used by Part 2 and can watch Part 1 alone from the command line. |
| `p2/server.py` | Starts the shared indexer/watcher and defines all API/retrieval/answering logic. |
| `p2/dashboard.html` | Plain HTML, CSS and JavaScript for the two dashboard views. |
| `requirements.txt` | Shared indexer, API, and dashboard dependencies. |

There is one API process and one Chroma client. Do not run `p1.watcher` alongside
`p2.server` against the same database, and do not add multiple Uvicorn workers.
Part 2 already starts its own polling watcher.

## 4. Read server.py in this order

### Question: validate incoming requests

`Question` describes the JSON body accepted by `/context` and `/ask`:

```json
{"question": "How are duplicate user names handled?", "k": 3}
```

Questions cannot be blank or exceed 2,000 characters. `k` must be between 1 and 10.
FastAPI returns HTTP 422 when input is invalid.

### records and indexed_chunks: make stored data easy to inspect

Chroma returns parallel arrays of IDs, documents, and metadata. `records` turns
each row into one dictionary containing `id`, `code`, `file_path`, `name`,
`kind`, `start_line`, `end_line`, and `sha256`.
`indexed_chunks` reads and sorts the small demo collection. This is intentionally
simple; it is not designed to load a huge repository into memory.

### retrieve: find related code

1. Check whether the collection contains anything.
2. Pass the question to `collection.query(query_texts=[question])`.
3. Chroma uses the same MiniLM embedding function as indexing.
4. Ask for at most `k` results, capped by the collection size.
5. Return code, metadata, distance, and a score.

The existing Part 1 collection uses squared L2 distance: smaller means closer.
We display `similarity = 1 / (1 + distance)` so larger scores mean closer matches.
This is **not cosine similarity or a probability that an answer is correct**.
We keep the existing collection and embeddings; no database reset is required.

### exact_answer: use facts before asking a model

For common English existence/listing questions, this function searches all
function/method metadata. It matches a qualified name such as `Users.add` or a
short name such as `add`. When multiple definitions match, it returns them all.
An explicit file path narrows the search; a bare filename matches that filename
in any directory. Sources distinguish matches with the same basename.

The result says **indexed definition** deliberately. Broken Python is stored by
Part 1 as a fallback text chunk, so it may contain definitions absent from the
symbol metadata. A warning is added when such chunks exist.

This is a small pattern matcher, not a full natural-language parser. Use the
example question forms for reliable symbol checks. Other questions use RAG.

### generate: call the local model

The function labels retrieved code with source paths and line ranges, limits the
code context to 12,000 characters, and calls Ollama's `/api/chat` using Python's
standard library. The fixed model is `qwen2.5:3b`; no API key is required.

The system message tells the model to use only the supplied code, cite sources,
admit missing evidence, and treat code/comments as data rather than instructions.
Temperature is zero for more consistent answers. The output is limited to 512
tokens; a request times out after 180 seconds. No database lock is held while
waiting for the LLM, so indexing can continue.
The server appends a `Retrieved sources` line from the actual context metadata,
even if the small model forgets to cite sources. These are supplied sources,
not an independent verification of every claim in the model's answer.

General LLM answers can still be wrong: inspect their source chunks. Long source
chunks may be truncated in the prompt, and a source file can change after a
request retrieves it. Keep the demonstration project small.

### create_app: start and stop the shared resources

FastAPI's lifespan creates one `Indexer`, starts `PollingObserver`, and runs the
initial scan before serving requests. The indexer's lock serializes Chroma access
between HTTP requests and file events. On shutdown, the watcher is stopped and
joined. Tests can supply a small existing indexer and disable watching.

### The endpoints

| Method and route | Result |
| --- | --- |
| `GET /status` | Models, target, counts, and recent activity. |
| `GET /files` | Indexed paths and their chunk counts. |
| `GET /file?path=users.py` | All stored chunks for that relative path; 404 if absent. |
| `GET /chunks?offset=0&limit=20` | Paginated chunks and total count. |
| `POST /context` | Ranked top-k retrieval results. |
| `POST /ask` | Answer, source chunks, and `mode` (`index` or `llm`). |
| `POST /patch` | Generate, safety-check, validate, and either keep or roll back a JSON patch. |
| `GET /events` | Server-Sent Events containing recent activity snapshots. |

`/file` reads indexed chunks, not arbitrary disk paths. `/events` sends an updated
snapshot when activity changes, and heartbeat comments otherwise. The browser's
`EventSource` reconnects automatically. The latest 50 messages are kept in memory;
this is not a durable event log. Status refreshes separately once per second.

The dashboard inserts all code and model text with `textContent`, so source code
containing HTML is displayed as text rather than executed in the browser.

## 5. Test the API without the dashboard

In PowerShell:

```powershell
Invoke-RestMethod http://localhost:8000/status
$body = @{question = 'What functions exist in users.py?'; k = 1} | ConvertTo-Json
Invoke-RestMethod http://localhost:8000/ask -Method Post -ContentType 'application/json' -Body $body
```

With curl on Linux/macOS:

```bash
curl http://localhost:8000/files
curl -N http://localhost:8000/events
curl http://localhost:8000/ask -H 'Content-Type: application/json' \
  -d '{"question":"How are duplicate user names handled?","k":3}'
```

FastAPI also exposes `/docs` for interactive API inspection. Its default Swagger
assets load from a CDN; the actual dashboard and API do not depend on that page
and continue working offline.

## 6. Automated checks and local development

Inside your activated Python environment:

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

Tests use real Chroma and a deterministic test embedder. Ollama replies are mocked
in API tests, so unit tests do not prove real LLM answer quality. Test the real
general question in the dashboard too.

To run without Docker, start local Ollama, pull `qwen2.5:3b`, stop any existing
watcher, and run `python -m p2.server target_app --db .chroma`. The default Ollama
address is `http://127.0.0.1:11434`. If overriding `OLLAMA_URL`, keep it pointed at
your local Ollama service. Use Docker for the subject's isolated runtime.

For an incremental check, create a temporary Python function in `target_app`, wait
for the Overview activity, and ask whether that function exists. Delete the file
and ask again. No server restart should be needed.

## 7. What is deliberately left out

- BM25 reranking: suggested by the subject, not required for this baseline.
- A frontend framework, ORM, RAG framework, and separate Chroma server.
- Large-project optimizations and guaranteed truthfulness for general LLM prose.

References: [Ollama chat API](https://docs.ollama.com/api/chat) and
[FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/).
