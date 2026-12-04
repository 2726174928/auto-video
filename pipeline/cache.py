"""Content-bound local caches. No provider calls, shared mutable media or approval reuse."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid

from .config import workspace
from .io import fingerprint, read_json, replace_atomic, sha256, write_json


def key_for(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode("utf8")).hexdigest()


def copy_atomic(source, destination):
    source, destination = Path(source), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(destination.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        shutil.copy2(source, temp)
        replace_atomic(temp, destination)
    finally:
        if temp.exists():
            temp.unlink()


class LocalCache:
    def __init__(self, root=None):
        self.root = Path(root or os.environ.get("AUTO_VIDEO_CACHE", workspace()/"cache/production-v1"))
        self.hits = self.misses = 0

    def identity(self, path):
        path = Path(path).resolve()
        # Always validate content. On Windows ctime can be creation time, so
        # size + restored mtime/ctime alone cannot safely admit a cached hash.
        before = {**fingerprint(path), "ctime_ns": path.stat().st_ctime_ns}
        digest = sha256(path)
        after = {**fingerprint(path), "ctime_ns": path.stat().st_ctime_ns}
        if before != after:
            raise ValueError("Input changed while hashing: " + str(path))
        return {**before, "sha256": digest}

    def run(self, operation, inputs, parameters, outputs, produce):
        """produce(tempdir) writes named files and returns JSON metadata, once per identity."""
        if not operation.replace("-", "").isalnum():
            raise ValueError("Invalid cache operation")
        for name in outputs:
            if Path(name).name != name or name in (".", ".."):
                raise ValueError("Cache output names must be simple filenames")
        sources = [self.identity(p) for p in inputs]
        # Derived artifacts are reusable across projects/staging paths. The key
        # binds actual contents; full fingerprints remain recorded as provenance.
        identity = {"schema": 1, "operation": operation,
                    "inputs": [{"sha256": s["sha256"], "size": s["source_size"]} for s in sources],
                    "parameters": parameters}
        entry = self.root / operation / key_for(identity)
        manifest = entry / "manifest.json"
        hit = False
        try:
            saved = read_json(manifest)
            if saved["identity"] == identity and set(saved["files"]) == set(outputs):
                folder = entry / saved["generation"]
                hit = all((folder/name).is_file() and sha256(folder/name) == digest
                          for name, digest in saved["files"].items())
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if hit:
            self.hits += 1
        else:
            self.misses += 1
            generation = uuid.uuid4().hex
            folder = entry / generation
            folder.mkdir(parents=True)
            data = produce(folder)
            if [self.identity(p) for p in inputs] != sources:
                raise ValueError('Input changed while building cached artifacts')
            files = {name: sha256(folder/name) for name in outputs}
            # A failed build never replaces the previous valid manifest.
            saved = {"identity": identity, "input_sources": sources, "generation": generation,
                     "files": files, "data": data}
            write_json(manifest, saved)
        for name, dest in outputs.items():
            dest = Path(dest)
            if not dest.is_file() or sha256(dest) != saved["files"][name]:
                copy_atomic(folder/name, dest)
        return saved.get("data")

    def probe(self, source):
        from .config import executable
        from .media import probe
        return self.run("probe", [source, executable("ffprobe")], {}, {}, lambda _: probe(source))

    def loudness(self, source):
        from .config import executable
        from .media import loudness
        return self.run("loudness", [source, executable("ffmpeg")], {}, {}, lambda _: loudness(source))
