#!/usr/bin/env python3
"""Read-only SQLite schema probe for research-data-cleaning (catalog only, not a DB tool).

Opens the database with a read-only URI (mode=ro), lists user tables/views with columns,
declared types, NOT NULL/default/PK flags, foreign keys and indexes; records any failed
query instead of guessing. Never writes to the database.

Usage: python3 scripts/sqlite_catalog.py --db path/to/file.sqlite --out-dir OUT
Outputs: db_field_catalog.csv, db_schema.json
Exit 0 catalog written (query failures recorded); 2 cannot open; 3 unexpected.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.dont_write_bytecode = True


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read-only SQLite schema catalog (no data writes, no arbitrary SQL execution).")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    db_path = args.db.resolve()
    out = args.out_dir or db_path.parent / "db_schema_probe"
    if not db_path.is_file():
        print(f"ERROR: database file not found: {db_path}", file=sys.stderr)
        return 2
    try:
        out.mkdir(parents=True, exist_ok=True)
        sha = sha256_file(db_path)
        # as_uri() percent-encodes spaces, '#', '?', CJK etc.; naive "file:" + path
        # truncates at '#' or misparses '?', silently opening the wrong/empty database.
        uri = db_path.as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = None
        failures = []
        tables = []

        def try_query(sql: str, params=()):
            try:
                cur = conn.execute(sql, params)
                return [list(row) for row in cur.fetchall()], None
            except sqlite3.Error as exc:
                failures.append({"sql": sql, "error": str(exc)})
                return [], str(exc)

        try:
            dblist = [list(row) for row in conn.execute("PRAGMA database_list").fetchall()]
        except sqlite3.Error as exc:
            conn.close()
            print(f"ERROR: cannot inspect SQLite file {db_path}: {exc}", file=sys.stderr)
            return 2
        main_file = next((row[2] for row in dblist if len(row) >= 3 and row[1] == "main" and row[2]), "")
        if not main_file or os.path.normcase(str(Path(main_file).resolve())) != os.path.normcase(str(db_path)):
            conn.close()
            print(f"ERROR: read-only SQLite URI resolved to {main_file!r}, expected {str(db_path)!r}", file=sys.stderr)
            return 2
        try:
            rows = [list(row) for row in conn.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
        except sqlite3.Error as exc:
            conn.close()
            print(f"ERROR: not a readable SQLite database: {exc}", file=sys.stderr)
            return 2
        catalog = []
        for name, kind in rows:
            info, err = try_query("PRAGMA table_info(" + quote_ident(name) + ")")
            fks, fk_err = try_query("PRAGMA foreign_key_list(" + quote_ident(name) + ")")
            idx, idx_err = try_query("PRAGMA index_list(" + quote_ident(name) + ")")
            fk_map = {}
            for fk in fks:
                # (id, seq, table, from, to, on_update, on_delete, match)
                if len(fk) >= 5:
                    fk_map[str(fk[3])] = f"{fk[2]}({fk[4]})"
            columns = []
            for col in info:
                # (cid, name, type, notnull, dflt_value, pk)
                cid, cname, ctype, notnull, dflt, pk = (col + [None] * 6)[:6]
                record = {"table": name, "table_kind": kind, "column": cname, "ordinal": cid,
                          "declared_type": ctype or "", "not_null": bool(notnull),
                          "default_value": "" if dflt is None else str(dflt),
                          "primary_key_position": int(pk or 0),
                          "foreign_key_ref": fk_map.get(str(cname), ""), "parse_status": "ok"}
                columns.append(record)
                catalog.append(record)
            tables.append({"name": name, "kind": kind, "columns": columns,
                           "indexes": [{"name": i[1], "unique": bool(i[2])} for i in idx if len(i) >= 3],
                           "foreign_keys": [{"from": fk[3], "to_table": fk[2], "to_column": fk[4]} for fk in fks if len(fk) >= 5],
                           "foreign_key_probe_error": fk_err or ""})
        conn.close()
        fields = ["table", "table_kind", "column", "ordinal", "declared_type", "not_null",
                  "default_value", "primary_key_position", "foreign_key_ref", "parse_status"]
        sio = io.StringIO(newline="")
        writer = csv.DictWriter(sio, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in catalog:
            writer.writerow({k: row.get(k, "") for k in fields})
        with (out / "db_field_catalog.csv").open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(sio.getvalue())
        schema = {
            "schema_version": "1.0", "mode": "read_only_schema_catalog", "database": str(db_path),
            "database_sha256": sha, "opened_read_only": True,
            "table_count": len(tables), "column_count": len(catalog), "tables": tables,
            "query_failures": failures,
            "note": "Schema probe only: no data modification, no arbitrary SQL, no query result caching. Row counts and data quality require a separately authorized read-only query.",
        }
        with (out / "db_schema.json").open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"status": "catalogued", "tables": len(tables), "columns": len(catalog),
                          "query_failures": len(failures), "out_dir": str(out)}, ensure_ascii=False))
        return 0
    except sqlite3.Error as exc:
        print(f"ERROR: cannot read SQLite schema: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"ERROR: sqlite probe failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover
        print(f"ERROR: unexpected: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
