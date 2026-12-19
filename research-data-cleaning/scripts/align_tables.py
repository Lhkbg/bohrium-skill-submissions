#!/usr/bin/env python3
"""Light cross-table ID alignment for research-data-cleaning (alignment only, NO merge).

Reads several CSV tables, normalizes a declared key (strip/casefold/nfkc/collapse_ws/
strip_zero_width), and reports which keys appear in which tables, per-table orphan keys
(absent from every other table) and duplicate counts inside each table. It never merges
rows and never resolves conflicting values; use the returned key map as evidence for a
human-authorized, declared merge step.

Usage:
  python3 scripts/align_tables.py --table soil=soil.csv --table water=water.csv \
      --key sample_id --out-dir /app/work/alignment [--normalize strip,casefold]
Exit 0 written (failures recorded per table); 2 usage/input failure; 3 unexpected.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, OrderedDict
from pathlib import Path

sys.dont_write_bytecode = True
ALLOWED_OPS = {"strip", "casefold", "nfkc", "collapse_ws", "strip_zero_width"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def normalize_key(value: str, ops: list) -> str:
    text = str(value if value is not None else "")
    for op in ops:
        if op == "strip":
            text = text.strip()
        elif op == "casefold":
            text = text.casefold()
        elif op == "nfkc":
            text = unicodedata.normalize("NFKC", text)
        elif op == "collapse_ws":
            text = re.sub(r"\s+", " ", text)
        elif op == "strip_zero_width":
            text = re.sub("[\u200b\u200c\u200d\ufeff]", "", text)
    return text


def safe_label(label: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", label).strip("_") or "table"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Simple multi-table ID alignment without merging.")
    parser.add_argument("--table", action="append", default=[], metavar="NAME=PATH", help="repeat for each table (2+)")
    parser.add_argument("--key", required=True, help="comma-separated key columns present in every table")
    parser.add_argument("--out-dir", type=Path, default=Path("/app/work/alignment"))
    parser.add_argument("--normalize", default="strip", help="comma list: strip,casefold,nfkc,collapse_ws,strip_zero_width")
    args = parser.parse_args(argv)
    keys = [k.strip() for k in args.key.split(",") if k.strip()]
    ops = [o.strip() for o in args.normalize.split(",") if o.strip()]
    if len(args.table) < 2 or not keys:
        print("ERROR: provide at least two --table NAME=PATH entries and a --key", file=sys.stderr)
        return 2
    if any(op not in ALLOWED_OPS for op in ops):
        print(f"ERROR: --normalize entries must be among {sorted(ALLOWED_OPS)}", file=sys.stderr)
        return 2
    tables_spec = []
    for item in args.table:
        if "=" not in item:
            print(f"ERROR: --table expects NAME=PATH, got {item!r}", file=sys.stderr)
            return 2
        name, path = item.split("=", 1)
        tables_spec.append((safe_label(name), Path(path)))
    try:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        tables = OrderedDict()
        failures = []
        for name, path in tables_spec:
            if name in tables:
                failures.append({"table": name, "error": "duplicate table label"})
                continue
            if not path.is_file():
                failures.append({"table": name, "path": str(path), "error": "file not found"})
                continue
            try:
                with path.open("r", encoding="utf-8-sig", newline="") as handle:
                    reader = csv.DictReader(handle)
                    header = list(reader.fieldnames or [])
                    missing = [k for k in keys if k not in header]
                    if missing:
                        failures.append({"table": name, "path": str(path), "error": f"key columns missing: {missing}"})
                        continue
                    counts = Counter()
                    missing_key_rows = 0
                    for row in reader:
                        raw = [row.get(k, "") for k in keys]
                        vals = [normalize_key(v, ops) for v in raw]
                        if any(v == "" for v in vals):
                            missing_key_rows += 1
                            continue
                        counts[tuple(vals)] += 1
                dup_groups = {k: c for k, c in counts.items() if c > 1}
                tables[name] = {"path": str(path.resolve()), "sha256": sha256_file(path),
                                "rows": sum(counts.values()) + missing_key_rows,
                                "keys": counts, "missing_key_rows": missing_key_rows,
                                "duplicate_key_groups": len(dup_groups),
                                "duplicate_examples": [list(k) for k, _ in list(dup_groups.items())[:10]]}
            except (OSError, UnicodeError, csv.Error) as exc:
                failures.append({"table": name, "path": str(path), "error": f"{type(exc).__name__}: {exc}"})
        if len(tables) < 2:
            print(json.dumps({"status": "failed", "failures": failures, "message": "fewer than two readable tables with the declared key"}, ensure_ascii=False))
            return 2
        all_keys = sorted(set().union(*(set(t["keys"]) for t in tables.values())))
        labels = list(tables)
        key_map_rows = []
        shared_all = 0
        for k in all_keys:
            presence = {name: tables[name]["keys"].get(k, 0) for name in labels}
            present_in = [name for name in labels if presence[name] > 0]
            if len(present_in) == len(labels):
                shared_all += 1
            data = OrderedDict([("key_normalized", "|".join(k)), ("present_in", ";".join(present_in))])
            for name in labels:
                data["rows_" + name] = presence[name]
            key_map_rows.append(data)
        fields = ["key_normalized", "present_in"] + ["rows_" + name for name in labels]
        with (args.out_dir / "crosstable_key_map.csv").open("w", encoding="utf-8", newline="\n") as handle:
            buffer = []
            import io
            sio = io.StringIO(newline="")
            writer = csv.DictWriter(sio, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for row in key_map_rows:
                writer.writerow(row)
            handle.write(sio.getvalue())
        orphans = {}
        for name in labels:
            others = set().union(*(set(tables[o]["keys"]) for o in labels if o != name))
            only = sorted(k for k in tables[name]["keys"] if k not in others)
            orphans[name] = {"orphan_key_count": len(only), "examples": ["|".join(k) for k in only[:20]]}
        report = {
            "schema_version": "1.0",
            "mode": "alignment_only",
            "note": "No rows were merged and no conflicting values were resolved. Use crosstable_key_map.csv as evidence for a declared, authorized merge; normalize+compare value fields separately before merging.",
            "key_columns": keys, "normalize_ops": ops,
            "tables": {name: {k: t[k] for k in ("path", "sha256", "rows", "missing_key_rows", "duplicate_key_groups", "duplicate_examples")} for name, t in tables.items()},
            "key_counts": {"union": len(all_keys), "in_all_tables": shared_all},
            "orphans": orphans,
            "failures": failures,
        }
        with (args.out_dir / "crosstable_alignment.json").open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"status": "aligned", "tables": labels, "union_keys": len(all_keys), "in_all_tables": shared_all,
                          "orphans": {k: v["orphan_key_count"] for k, v in orphans.items()}, "failures": len(failures)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: alignment failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
