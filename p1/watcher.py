"""Poll for file changes and serve the Part 1 Overview dashboard."""
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers.polling import PollingObserver

from .index import Indexer, MODEL, arguments


class Changes(FileSystemEventHandler):
    def __init__(self, indexer):
        self.indexer = indexer

    def on_any_event(self, event):
        if event.is_directory:
            return  # Recursive polling reports the individual files too.
        paths = [event.src_path]
        if event.event_type == "moved":
            paths.append(event.dest_path)
        for path in paths:
            try:
                self.indexer.sync_file(path)
            except Exception as error:
                self.indexer.log(f"Sync failed for {path}: {error}")


def dashboard(indexer):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                body = Path(__file__).with_name("overview.html").read_bytes()
                content_type = "text/html; charset=utf-8"
            elif self.path == "/status":
                with indexer.lock:
                    rows = indexer.collection.get(include=["metadatas"])
                    data = {"target": str(indexer.target), "embedding_model": MODEL,
                            "llm_model": "None (Part 1 does not use an LLM)",
                            "chunks": len(rows["ids"]),
                            "files": Counter(m["file_path"] for m in rows["metadatas"]),
                            "events": list(indexer.events)}
                body = json.dumps(data).encode("utf-8")
                content_type = "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def main():
    args = arguments(watch=True)
    indexer = Indexer(args.target, args.db)
    server = ThreadingHTTPServer((args.host, args.port), dashboard(indexer))
    observer = PollingObserver(timeout=1)
    observer.schedule(Changes(indexer), str(indexer.target), recursive=True)
    try:
        # Snapshot before scanning so changes during the initial scan are queued.
        with indexer.lock:
            observer.start()
            indexer.sync_tree()
        print(f"Overview: http://{args.host}:{args.port} (Ctrl+C to stop)", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()
        server.server_close()


if __name__ == "__main__":
    main()
