"""Incrementally synchronize AST chunks to a local Chroma collection."""
import argparse
import hashlib
import os
import threading
from pathlib import Path

import chromadb
from sentence_transformers import SentenceTransformer

from .chunker import chunk_file, CONFIG_EXTENSIONS

SKIP_DIRS = {
    ".git", "node_modules", "dist", "build", "venv", ".venv", "__pycache__"
}
ALLOWED_EXTENSIONS = {".py"} | CONFIG_EXTENSIONS
MODEL_NAME = "all-MiniLM-L6-v2"


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class LocalIndexer:
    def __init__(self, target, db_dir):
        self.target = Path(target).resolve()
        self.db_dir = Path(db_dir).resolve()
        if not self.target.is_dir():
            raise ValueError(f"Not a directory: {self.target}")
        if self.db_dir == self.target or self.target in self.db_dir.parents:
            raise ValueError("Put the Chroma database outside the target directory")

        self.lock = threading.RLock()
        self.client = chromadb.PersistentClient(path=str(self.db_dir))
        self.collection = self.client.get_or_create_collection(
            name="ioc_chunks",
            configuration={"hnsw": {"space": "cosine"}},
            embedding_function=None,
        )
        self.model = SentenceTransformer(MODEL_NAME)
        self.last_file_hash = {}  # Only a runtime optimization

    def relative_path(self, path):
        path = Path(path)
        try:
            relative = path.resolve().relative_to(self.target)
        except ValueError:
            return None
        if (any(part.startswith(".") for part in relative.parts) or
                any(part in SKIP_DIRS for part in relative.parts[:-1])):
            return None
        if relative.suffix.lower() not in ALLOWED_EXTENSIONS:
            return None
        if path.is_symlink():
            return None
        return relative.as_posix()

    def remove_file(self, relative):
        with self.lock:
            rows = self.collection.get(where={"file": relative}, include=[])
            if rows["ids"]:
                self.collection.delete(ids=rows["ids"])
                print(f"Deleted {relative}: {len(rows['ids'])} chunks")
            self.last_file_hash.pop(relative, None)

    def sync_file(self, path):
        with self.lock:
            relative = self.relative_path(path)
            if relative is None:
                return
            path = Path(path)
            if not path.is_file():
                self.remove_file(relative)
                return

            try:
                raw = path.read_bytes()
                if b"\0" in raw:
                    self.remove_file(relative)  # Binary file
                    return
                source = raw.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                self.remove_file(relative)
                return

            file_hash = hashlib.sha256(raw).hexdigest()
            if self.last_file_hash.get(relative) == file_hash:
                return

            chunks = chunk_file(path, source)
            old_result = self.collection.get(
                where={"file": relative}, include=["metadatas"]
            )
            old = dict(zip(old_result["ids"], old_result["metadatas"]))

            new = {}
            counts = {}
            for chunk in chunks:
                key = (chunk["kind"], chunk["symbol"])
                counts[key] = counts.get(key, 0) + 1
                unique_symbol = chunk["symbol"] + f"#{counts[key]}"
                stable_id = digest(f"{relative}:{chunk['kind']}:{unique_symbol}")
                content = (
                    f"File: {relative}\nSymbol: {chunk['symbol']}\n"
                    f"Type: {chunk['kind']}\n{chunk['text']}"
                )
                metadata = {
                    "file": relative,
                    "symbol": chunk["symbol"],
                    "kind": chunk["kind"],
                    "start_line": chunk["start_line"],
                    "end_line": chunk["end_line"],
                    "content_hash": digest(content),
                }
                new[stable_id] = (content, metadata)

            to_embed = []
            to_update_metadata = []
            for stable_id, (content, metadata) in new.items():
                if stable_id not in old or old[stable_id]["content_hash"] != metadata["content_hash"]:
                    to_embed.append((stable_id, content, metadata))
                elif old[stable_id] != metadata:
                    to_update_metadata.append((stable_id, metadata))

            if to_embed:
                vectors = self.model.encode(
                    [content for _, content, _ in to_embed],
                    normalize_embeddings=True
                ).tolist()
                self.collection.upsert(
                    ids=[item[0] for item in to_embed],
                    documents=[item[1] for item in to_embed],
                    metadatas=[item[2] for item in to_embed],
                    embeddings=vectors,
                )

            for stable_id, metadata in to_update_metadata:
                self.collection.update(ids=[stable_id], metadatas=[metadata])

            removed_ids = sorted(set(old) - set(new))
            if removed_ids:
                self.collection.delete(ids=removed_ids)

            self.last_file_hash[relative] = file_hash
            if to_embed or to_update_metadata or removed_ids:
                print(
                    f"Synced {relative}: {len(to_embed)} embedded, "
                    f"{len(to_update_metadata)} metadata-only, "
                    f"{len(removed_ids)} removed"
                )

    def sync_tree(self):
        with self.lock:
            present = set()
            for root, dirs, files in os.walk(self.target):
                dirs[:] = [d for d in dirs
                           if d not in SKIP_DIRS and not d.startswith(".")
                           and not (Path(root) / d).is_symlink()]
                for filename in files:
                    path = Path(root) / filename
                    relative = self.relative_path(path)
                    if relative is not None:
                        present.add(relative)
                        self.sync_file(path)

            rows = self.collection.get(include=["metadatas"])
            indexed = {metadata["file"] for metadata in rows["metadatas"]}
            for missing in indexed - present:
                self.remove_file(missing)
            return self.collection.count()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target")
    parser.add_argument("--db", default="./.ioc-chroma")
    args = parser.parse_args()
    indexer = LocalIndexer(args.target, args.db)
    print("Total indexed chunks:", indexer.sync_tree())


if __name__ == "__main__":
    main()
