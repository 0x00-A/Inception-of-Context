"""Real Chroma/watchdog checks without downloading an embedding model."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from chromadb.api.types import EmbeddingFunction
from http.server import ThreadingHTTPServer
from watchdog.observers.polling import PollingObserver

from p1.chunker import chunk_file
from p1.index import Indexer
from p1.watcher import Changes, dashboard


class TestEmbedding(EmbeddingFunction):
    def __init__(self):
        self.calls = []

    def __call__(self, input):
        self.calls.extend(input)
        return [[float(len(text)), 1.0, 0.5] for text in input]

    @staticmethod
    def name():
        return "p1-test"

    def get_config(self):
        return {}


class ChunkerTests(unittest.TestCase):
    def test_decorators_methods_nested_and_module_text(self):
        source = ('# Keep this comment\nLIMIT = 3\n\n'
                  '@decorate\nclass Service:\n'
                  '    @staticmethod\n    async def fetch():\n'
                  '        def nested():\n            return 1\n'
                  '        return nested()\n\nAFTER = True\n')
        chunks = chunk_file(Path("app.py"), source)
        named = {c["name"]: c for c in chunks if c["kind"] != "module"}
        self.assertEqual(set(named), {"Service", "Service.fetch", "Service.fetch.nested"})
        self.assertEqual(named["Service.fetch"]["kind"], "method")
        self.assertTrue(named["Service"]["text"].startswith("@decorate"))
        self.assertTrue(named["Service.fetch"]["text"].startswith("    @staticmethod"))
        for chunk in chunks:
            self.assertEqual(chunk["text"], "".join(source.splitlines(keepends=True)[
                chunk["start_line"] - 1:chunk["end_line"]]))
        modules = "".join(c["text"] for c in chunks if c["kind"] == "module")
        self.assertIn("# Keep this comment", modules)
        self.assertIn("AFTER = True", modules)

    def test_fallbacks_and_conditional_definitions(self):
        for path, source in [("README.md", "# Hello\n"), ("app.py", "def broken(\n")]:
            self.assertEqual(chunk_file(Path(path), source)[0]["text"], source)
        chunks = chunk_file(Path("app.py"), "if True:\n    def f():\n        return 1\n")
        self.assertIn("f", [c["name"] for c in chunks])
        self.assertEqual(chunk_file(Path("empty.py"), "\n"), [])


class IndexTests(unittest.TestCase):
    def setUp(self):
        # Windows Chroma keeps SQLite handles open until process exit.
        self.base = Path(tempfile.mkdtemp(prefix="p1-test-"))
        self.target = self.base / "target"
        self.target.mkdir()
        self.embedder = TestEmbedding()
        model = patch("p1.index.SentenceTransformerEmbeddingFunction", return_value=self.embedder)
        model.start()
        self.addCleanup(model.stop)
        self.indexer = Indexer(self.target, self.base / "db")

    def write(self, name, text):
        path = self.target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def rows(self, name):
        return self.indexer.collection.get(where={"file_path": name}, include=["metadatas", "documents"])

    def test_incremental_metadata_deletions_and_restart(self):
        original = "def first():\n    return 1\n\ndef second():\n    return 2\n"
        path = self.write("app.py", original)
        self.write("other.py", "def untouched():\n    return 9\n")
        self.indexer.sync_tree()
        other = self.rows("other.py")
        self.embedder.calls.clear()
        self.indexer.sync_tree()
        self.assertEqual(self.embedder.calls, [])
        self.write("app.py", original.replace("return 1", "return 100"))
        self.indexer.sync_file(path)
        self.assertEqual(len(self.embedder.calls), 1)
        self.assertEqual(self.rows("other.py"), other)
        self.embedder.calls.clear()
        self.write("app.py", "\n\n" + original.replace("return 1", "return 100"))
        self.indexer.sync_file(path)
        self.assertEqual(self.embedder.calls, [])
        self.assertEqual(min(m["start_line"] for m in self.rows("app.py")["metadatas"]), 3)
        self.write("app.py", "def second():\n    return 2\n")
        self.indexer.sync_file(path)
        self.assertEqual(len(self.rows("app.py")["ids"]), 1)
        path.unlink()
        self.indexer.sync_file(path)
        self.assertEqual(self.rows("app.py")["ids"], [])
        (self.target / "other.py").unlink()
        reopened = Indexer(self.target, self.base / "db")
        self.assertEqual(reopened.sync_tree(), 0)

    def test_ignored_files_binary_and_database_location(self):
        for directory in [".git", ".hidden", "node_modules", "dist", "build", "venv", ".venv", "__pycache__"]:
            self.write(f"{directory}/skip.py", "def ignored(): return 1\n")
        self.write("README.md", "# Example\n")
        self.write("settings.toml", "count = 3\n")
        self.write("patch.py.ioc.tmp", "def temporary(): return 1\n")
        path = self.write("binary.py", "def real(): return 1\n")
        self.indexer.sync_tree()
        self.assertEqual(self.indexer.collection.count(), 3)
        path.write_bytes(b"\x00\xffbinary")
        self.indexer.sync_file(path)
        self.assertEqual(self.rows("binary.py")["ids"], [])
        with self.assertRaisesRegex(ValueError, "outside"):
            Indexer(self.target, self.target / ".chroma")

    def test_database_survives_target_relocation_and_legacy_absolute_paths(self):
        self.write("app.py", "def hello(): return 'hello'\n")
        self.indexer.sync_tree()
        before = self.indexer.collection.get(include=["documents", "metadatas", "embeddings"])
        moved = self.base / "mounted-target"
        self.target.rename(moved)
        self.embedder.calls.clear()

        # Existing databases may contain either the host or Docker absolute path.
        for old_path in [r"C:\Users\example\project\target_app", "/target"]:
            self.indexer.collection.modify(metadata={"target": old_path})
            reopened = Indexer(moved, self.base / "db")
            self.assertEqual(reopened.sync_tree(), 1)
            after = reopened.collection.get(include=["documents", "metadatas", "embeddings"])
            self.assertEqual(after["ids"], before["ids"])
            self.assertEqual(after["documents"], before["documents"])
            self.assertEqual(after["metadatas"], before["metadatas"])
            self.assertEqual(after["embeddings"].tolist(), before["embeddings"].tolist())
        self.assertEqual(self.embedder.calls, [])

    def test_polling_create_edit_move_delete_and_dashboard(self):
        observer = PollingObserver(timeout=0.1)
        observer.schedule(Changes(self.indexer), str(self.target), recursive=True)
        observer.start()
        self.addCleanup(lambda: (observer.stop(), observer.join()))

        def wait_for(check):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                with self.indexer.lock:
                    if check():
                        return
                time.sleep(0.05)
            self.fail("Polling did not synchronize within 8 seconds")

        path = self.write("folder/a.py", "def a(): return 1\n")
        wait_for(lambda: bool(self.rows("folder/a.py")["ids"]))
        self.write("folder/a.py", "def a(): return 1000\n")
        wait_for(lambda: "1000" in self.rows("folder/a.py")["documents"][0])
        renamed = self.target / "renamed"
        path.parent.rename(renamed)
        wait_for(lambda: not self.rows("folder/a.py")["ids"] and bool(self.rows("renamed/a.py")["ids"]))

        server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard(self.indexer))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with urlopen(url + "/status") as response:
                status = json.load(response)
            self.assertEqual(status["files"], {"renamed/a.py": 1})
            self.assertTrue(status["events"])
            with urlopen(url) as response:
                self.assertIn(b"Live activity", response.read())
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

        (renamed / "a.py").unlink()
        renamed.rmdir()
        wait_for(lambda: self.indexer.collection.count() == 0)


if __name__ == "__main__":
    unittest.main()
