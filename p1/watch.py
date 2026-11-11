"""Watch source files, with a periodic scan if events are missed."""
import argparse
import time
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver

from .index import LocalIndexer


class ChangeHandler(FileSystemEventHandler):
    def __init__(self, indexer):
        self.indexer = indexer

    def on_any_event(self, event):
        if event.is_directory:
            return  # The periodic scan also catches directory changes.
        self.indexer.sync_file(Path(event.src_path))
        if event.event_type == "moved":
            self.indexer.sync_file(Path(event.dest_path))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target")
    parser.add_argument("--db", default="./.ioc-chroma")
    args = parser.parse_args()
    indexer = LocalIndexer(args.target, args.db)
    indexer.sync_tree()

    handler = ChangeHandler(indexer)
    observer = Observer()
    observer.schedule(handler, str(indexer.target), recursive=True)
    try:
        observer.start()
    except OSError:
        observer = PollingObserver(timeout=2)
        observer.schedule(handler, str(indexer.target), recursive=True)
        observer.start()

    print("Watching:", indexer.target)
    try:
        while True:
            time.sleep(5)
            indexer.sync_tree()  # Reconcile events silently lost by filesystem
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()


if __name__ == "__main__":
    main()
