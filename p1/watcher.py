"""Poll for file changes and incrementally synchronize the index."""
import time

from watchdog.events import FileSystemEventHandler
from watchdog.observers.polling import PollingObserver

from .index import Indexer, arguments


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


def main():
    args = arguments()
    indexer = Indexer(args.target, args.db)
    observer = PollingObserver(timeout=1)
    observer.schedule(Changes(indexer), str(indexer.target), recursive=True)
    try:
        # Snapshot before scanning so changes during the initial scan are queued.
        with indexer.lock:
            observer.start()
            indexer.sync_tree()
        print("Watching for changes (Ctrl+C to stop)", flush=True)
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()


if __name__ == "__main__":
    main()
