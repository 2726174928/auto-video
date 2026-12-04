"""Local elapsed-time records; durations are measured, never model estimates."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import time
import uuid

from .io import write_json


class Timings:
    def __init__(self, directory, operation):
        self.started = time.perf_counter()
        self.record = {"operation": operation, "started_utc": datetime.now(timezone.utc).isoformat(),
                       "status": "running", "stages": []}
        self.path = Path(directory) / (operation + "-" + uuid.uuid4().hex + ".json")
        self.flush()

    def flush(self):
        self.record["elapsed_seconds"] = round(time.perf_counter() - self.started, 6)
        write_json(self.path, self.record)

    @contextmanager
    def stage(self, name):
        start = time.perf_counter()
        item = {"name": name, "status": "running"}
        self.record["stages"].append(item)
        self.flush()
        try:
            yield item
        except BaseException:
            item["status"] = "failed"
            raise
        else:
            item["status"] = "completed"
        finally:
            item["seconds"] = round(time.perf_counter() - start, 6)
            self.flush()

    def finish(self, status="completed", **details):
        self.record.update(status=status, **details)
        self.flush()
        return str(self.path)
