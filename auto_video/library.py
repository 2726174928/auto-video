"""Incremental catalog of explicit human-reviewed footage; never invents tags."""
import argparse
import collections
import csv
import json
from pathlib import Path

EXTENSIONS = {".mov", ".mp4", ".m4v", ".mkv", ".webm"}
REVIEW_FIELDS = ("tags", "action", "shot_scale", "roles", "used_ranges", "review_scope")


def catalog(review_file, roots=()):
    review_file = Path(review_file).resolve()
    records = json.loads(review_file.read_text(encoding="utf-8")) if review_file.exists() else []
    if not isinstance(records, list):
        raise ValueError("Review file must contain an array")
    known = {}
    for record in records:
        source = Path(record["source"])
        if not source.is_absolute():
            source = review_file.parent / source
        key = str(source.resolve())
        if key in known:
            raise ValueError(f"Duplicate review source: {key}")
        known[key] = record
    search_roots = [Path(p).resolve() for p in roots]
    if not search_roots:
        search_roots = sorted({Path(p).parent for p in known if Path(p).parent.is_dir()})
    paths = {Path(p) for p in known}
    for root in search_roots:
        if not root.is_dir():
            raise NotADirectoryError(root)
        paths.update(p.resolve() for p in root.rglob("*") if p.is_file() and p.suffix.lower() in EXTENSIONS)
    rows = []
    for path in sorted(paths):
        old = known.get(str(path))
        exists = path.is_file()
        stat = path.stat() if exists else None
        fresh = bool(old and stat and old.get("size") == stat.st_size and old.get("mtime_ns") == stat.st_mtime_ns)
        # A tag alone does not establish that a usable range has been reviewed.
        usable = bool(fresh and old.get("tags") and old.get("used_ranges") and old.get("review_scope"))
        status = "missing" if not exists else "reviewed" if usable else "reviewed_untagged" if fresh else "changed" if old else "unreviewed"
        row = {"material": old.get("material", path.parent.name) if old else path.parent.name,
               "source": str(path), "size": stat.st_size if stat else None,
               "mtime_ns": stat.st_mtime_ns if stat else None, "status": status, "usable": usable}
        for field in REVIEW_FIELDS:
            row[field] = old.get(field, [] if field in ("tags", "roles", "used_ranges") else "") if fresh else ([] if field in ("tags", "roles", "used_ranges") else "")
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviews", default="cache/reviewed-materials.json")
    parser.add_argument("--root", action="append", default=[])
    parser.add_argument("--output", default="cache/material-library.json")
    parser.add_argument("--material")
    parser.add_argument("--tag", action="append", default=[])
    parser.add_argument("--pending", action="store_true")
    args = parser.parse_args()
    output = Path(args.output)
    csv_path = output.with_suffix(".csv")
    if output.suffix.lower() != ".json":
        parser.error("Catalog output must use the .json extension")
    if Path(args.reviews).resolve() in (output.resolve(), csv_path.resolve()):
        parser.error("Catalog output must not overwrite review records")
    rows = catalog(args.reviews, args.root)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        fields = ["material", "source", "status", *REVIEW_FIELDS]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(row[k], ensure_ascii=False) if isinstance(row[k], list) else row[k] for k in fields})
    if args.material or args.tag or args.pending:
        result = [r for r in rows if (not args.material or r["material"] == args.material)
                  and all(t in r["tags"] for t in args.tag)
                  and (not r["usable"] if args.pending else r["usable"])]
    else:
        result = dict(collections.Counter(r["status"] for r in rows))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
