#!/usr/bin/env python3
"""Install this portable skill for the current user without overwriting edits."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

NAME = "bedding-video-style"


def inventory(root):
    result = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if "__pycache__" in relative.parts or path.suffix == ".pyc":
            continue
        if path.is_symlink():
            raise ValueError("Skill packages must not contain symbolic links")
        if path.is_file():
            result[relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def install(skills_dir):
    source = Path(__file__).resolve().parents[1]
    if not (source / "SKILL.md").is_file() or source.name != NAME:
        raise ValueError("Keep install.py inside the original skill/scripts directory")
    expected = inventory(source)
    destination = skills_dir.expanduser().resolve() / NAME
    if destination.exists():
        if inventory(destination) == expected:
            return {"status": "already_installed", "path": str(destination)}
        raise FileExistsError("A different local skill already exists; preserve or back it up before replacing: " + str(destination))
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".bedding-video-style-", dir=destination.parent))
    try:
        for relative in expected:
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / relative, target)
        if inventory(stage) != expected:
            raise IOError("Installed bytes differ from the source package")
        # Atomic rename within one directory; never removes an existing installation.
        stage.rename(destination)
    except Exception as exc:
        raise RuntimeError("Installation did not finish; recoverable staging directory: " + str(stage)) from exc
    return {"status": "installed", "path": str(destination), "files": len(expected), "network_requests": 0}


def main():
    codex_root = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", type=Path, default=codex_root / "skills")
    args = parser.parse_args()
    try:
        print(json.dumps(install(args.skills_dir), ensure_ascii=False, indent=2))
    except (ValueError, OSError, RuntimeError) as exc:
        print(json.dumps({"status": "not_installed", "message": str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
