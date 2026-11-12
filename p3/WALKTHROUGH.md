# Part 3 walkthrough

Part 3 turns an intent into a small, validated change to `target_app/`. It uses
the same local `qwen2.5:3b` Ollama model as Part 2, so no cloud API or second
model is needed.

## Run it

```bash
docker compose up -d --build
docker compose exec ollama ollama pull qwen2.5:3b
```

Open http://localhost:8000, select **Patch Loop**, enter an intent, and leave
the target-file field empty to choose the most relevant indexed file. Supplying
`app.py` or `users.py` is useful when you want a specific file.

Try a small change first, such as: `Add a function called status that returns
"ok" to app.py.` The result shows every attempt and the final JSON patch. A
successful result has passed validation and remains on disk. A failed result
means every attempted change was restored.

`target_app/ioc.config.yml` contains the validation command:

```yaml
validation:
  command: "python -m py_compile {files}"
```

`{files}` expands to changed, non-deleted paths. The command runs from the
target-project root. Replace it with a test command when the demo grows.

## The loop

1. Part 2 retrieves relevant chunks and chooses a target file when the user did
   not select one.
2. The local model returns JSON shaped as `summary` plus complete-file
   `create`, `modify`, or `delete` operations.
3. Before writing, `p3/loop.py` checks the JSON shape, keeps paths inside the
   target project, limits the patch to three files, rejects retrieval markers,
   existing creates, empty replacements, stub Python functions, and reductions
   greater than 60%.
4. It snapshots every touched file, writes all replacement content to
   `*.ioc.tmp`, and swaps temporary files in only after staging succeeds.
5. It runs `ioc.config.yml`. On any failed validation or apply, it restores the
   snapshot before the next attempt. After three unsuccessful attempts the
   target is still exactly as it was before the loop began.
6. After success, the API synchronizes only changed files into ChromaDB. The
   polling watcher also observes the final change; temporary patch files are
   ignored.

## Verify it

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

`tests/test_p3.py` uses a fake generator. It verifies the hard refusals, that a
syntax-error attempt is restored before a valid retry, and that three failed
attempts remove newly created files and restore modified files. `tests/test_p2.py`
also checks the `/patch` API and immediate ChromaDB update without calling Ollama.

For a manual rollback check, temporarily set the validation command to a command
that exits non-zero, run a patch, then compare `target_app/` before and after.
Restore the normal compile command when finished.
