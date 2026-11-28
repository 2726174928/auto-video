# Incremental reviewed-material library

Run `auto-video library --root input` to scan filenames and write `cache/material-library.json` and a CSV. This command does not decode footage or generate tags. Use `auto-video inspect` and watch the relevant ranges before recording decisions.

Create `cache/reviewed-materials.json` as an array of records:

```json
[
  {
    "source": "../input/example.mp4",
    "material": "demo",
    "size": 123456,
    "mtime_ns": 1700000000000000000,
    "tags": ["reading", "close-up"],
    "action": "Reading a book",
    "shot_scale": "close-up",
    "roles": ["lifestyle"],
    "review_scope": "Reviewed the first three seconds only",
    "used_ranges": [{"in": 0, "out": 3, "reason": "Visible page turn"}]
  }
]
```

The numbers above are placeholders. Record the actual file size and nanosecond modification time with `Path(source).stat().st_size` and `.st_mtime_ns` **when reviewing**. Paths in this file are relative to its containing directory. Record actual watched ranges and truthful scope, not just a filename-based guess.

```sh
auto-video library --root input
auto-video library --material demo --tag reading
auto-video library --pending
auto-video library --reviews work/reviews.json --root input --output work/catalog.json
```

Without `--root`, source folders are inferred from review records. Repeat `--root` for multiple input folders. Tag filters require all supplied tags. `--pending` selects rows that are not usable; without it, filtered queries return only usable rows. The full catalog is always saved, independent of the query.

Statuses: `reviewed`, `reviewed_untagged` (incomplete review metadata), `changed`, `unreviewed`, `missing`. A usable row needs matching size and modification time, tags, ranges and review scope. Changed files lose exported tags/ranges until reviewed again; original review records are preserved. Size/mtime are inexpensive freshness indicators, not cryptographic integrity guarantees. This catalog assists plan authoring; the renderer does not automatically pick shots from it.

Catalogs contain local source paths and are private workspace data. Keep them outside version control.
