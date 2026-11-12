"""Persist logical chunks, embedding only new or changed content."""
import argparse
from collections import Counter, deque
import hashlib
import os
from pathlib import Path
import threading
import time

import chromadb
from chromadb.config import Settings
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction

from .chunker import chunk_file

MODEL = "all-MiniLM-L6-v2"
SKIP = {"node_modules", "dist", "build", "venv", "__pycache__"}


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Indexer:
    def __init__(self, target, db=".chroma"):
        self.target, self.db = Path(target).resolve(), Path(db).resolve()
        if not self.target.is_dir():
            raise ValueError(f"Target directory does not exist: {self.target}")
        if self.db == self.target or self.target in self.db.parents:
            raise ValueError("Keep --db outside the target so it is never watched.")
        self.lock = threading.RLock()
        self.events = deque(maxlen=50)
        self.client = chromadb.PersistentClient(
            path=str(self.db), settings=Settings(anonymized_telemetry=False))
        self.collection = self.client.get_or_create_collection(
            # Chunk paths are relative: the same project can be mounted elsewhere.
            name="codebase",
            embedding_function=SentenceTransformerEmbeddingFunction(model_name=MODEL))

    def relative(self, path):
        """Return an indexable relative path, or None for ignored paths."""
        path = Path(path)
        try:
            relative = path.absolute().relative_to(self.target)
        except ValueError:
            return None
        if relative.name.endswith(".ioc.tmp") or any(p.startswith(".") or p in SKIP for p in relative.parts):
            return None
        if any(p.is_symlink() for p in [path, *path.parents]):
            return None
        return relative.as_posix()

    def log(self, message):
        with self.lock:
            self.events.appendleft(f"{time.strftime('%H:%M:%S')} {message}")
        print(message, flush=True)

    def sync_file(self, path):
        path = Path(path)
        relative = self.relative(path)
        if relative is None:
            return
        with self.lock:
            try:
                raw = path.read_bytes()
                # Binary/non-UTF-8 files are not source text.
                source = "" if b"\0" in raw else raw.decode("utf-8-sig")
            except (FileNotFoundError, UnicodeDecodeError):
                source = ""
            except OSError as error:
                self.log(f"Cannot read {relative}: {error}")
                return  # Preserve the last good index on a temporary read error.

            rows = self.collection.get(where={"file_path": relative}, include=["metadatas"])
            old = dict(zip(rows["ids"], rows["metadatas"]))
            current, counts = set(), Counter()
            embedded = updated = 0
            for chunk in chunk_file(path, source):
                text = chunk.pop("text")
                key = f"{relative}::{chunk['kind']}::{chunk['name']}"
                counts[key] += 1
                chunk_id = f"{key}::{counts[key]}"
                current.add(chunk_id)
                metadata = dict(chunk, file_path=relative, sha256=digest(text))
                previous = old.get(chunk_id, {})
                if previous.get("sha256") != metadata["sha256"]:
                    self.collection.upsert(ids=[chunk_id], documents=[text], metadatas=[metadata])
                    embedded += 1
                elif previous != metadata:
                    # Moving unchanged code only needs new line numbers.
                    self.collection.update(ids=[chunk_id], metadatas=[metadata])
                    updated += 1
            stale = sorted(set(old) - current)
            if stale:
                self.collection.delete(ids=stale)
            self.log(f"{relative}: {embedded} embedded, {updated} metadata-only, {len(stale)} removed")

    def sync_tree(self):
        """Initial scan also removes files deleted while the watcher was stopped."""
        with self.lock:
            present = set()
            for root, dirs, files in os.walk(self.target):
                dirs[:] = [d for d in dirs if self.relative(Path(root) / d) is not None]
                for name in sorted(files):
                    path = Path(root) / name
                    relative = self.relative(path)
                    if relative is not None:
                        present.add(relative)
                        self.sync_file(path)
            rows = self.collection.get(include=["metadatas"])
            missing = [i for i, m in zip(rows["ids"], rows["metadatas"])
                       if m["file_path"] not in present]
            if missing:
                self.collection.delete(ids=missing)
                self.log(f"Removed {len(missing)} chunks from missing/ignored files")
            return self.collection.count()


def arguments(watch=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="Small project directory to index")
    parser.add_argument("--db", default=".chroma", help="Database directory, outside target")
    if watch:
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", type=int, default=8000)
    return parser.parse_args()


if __name__ == "__main__":
    args = arguments()
    print("Indexed chunks:", Indexer(args.target, args.db).sync_tree())
