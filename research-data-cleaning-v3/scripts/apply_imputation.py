#!/usr/bin/env python3
"""Authorized derived-column imputation for research-data-cleaning (never edits cleaned.csv).

Default policy is NO imputation. This script only runs when a spec file carries an explicit
authorization record; it writes a NEW table (imputed.csv) adding <field>__imputed and
<field>__imputation_method columns next to the untouched cleaned.csv.

Spec JSON:
{
  "authorization": "workorder clause / dated PI approval (required, non-empty)",
  "methods": [
    {"field": "value", "method": "median"},
    {"field": "value", "method": "lod_half", "applies_to": ["below_limit"]},
    {"field": "grade", "method": "mode"},
    {"field": "flag", "method": "constant", "value": "0"}
  ]
}
Methods: mean | median | mode | constant | lod_half | lod_sqrt2.
Default applies_to: mean/median/mode/constant -> ["missing","not_detected"];
lod_half/lod_sqrt2 -> ["below_limit"]. Seed is null (all methods deterministic).
Exit 0 written; 2 spec/auth/input error; 3 unexpected.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

sys.dont_write_bytecode = True
METHODS = {"mean", "median", "mode", "constant", "lod_half", "lod_sqrt2"}
NUMERIC_METHODS = {"mean", "median", "lod_half", "lod_sqrt2"}
DEFAULT_APPLIES = "missing,not_detected"
DEFAULT_LOD_APPLIES = "below_limit"
KNOWN_STATUSES = {
    "valid", "valid_text", "true_zero", "missing", "not_detected", "below_limit", "above_limit",
    "invalid_storage", "invalid_unit", "not_applicable", "suspected_sentinel", "excluded_physical_violation",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_csv(path: Path):
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="raise", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({name: row.get(name, "") for name in fieldnames})
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(buffer.getvalue())


def dec(token: str):
    try:
        return Decimal(str(token).strip())
    except (InvalidOperation, ValueError):
        return None


def fmt(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Write authorized derived imputation columns (never edits cleaned.csv).")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--spec", required=True, type=Path)
    args = parser.parse_args(argv)
    out = args.output_dir
    try:
        spec = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"ERROR: cannot read spec: {exc}", file=sys.stderr)
        return 2
    auth = str(spec.get("authorization") or "").strip() if isinstance(spec, dict) else ""
    if not auth:
        print("ERROR: spec.authorization is required (workorder clause / dated human approval). Refusing to impute without explicit authority.", file=sys.stderr)
        return 2
    methods = spec.get("methods") if isinstance(spec, dict) else None
    if not isinstance(methods, list) or not methods:
        print("ERROR: spec.methods must be a non-empty list of {field, method}", file=sys.stderr)
        return 2
    try:
        cleaned_path = out / "cleaned.csv"
        obs_path = out / "observations.csv"
        header, cleaned = read_csv(cleaned_path)
        _, observations = read_csv(obs_path)
        obs_by_cell = {(o["source_row"], o["field"]): o for o in observations}
        cleaned_by_row = {str(r.get("__source_row", "")): r for r in cleaned}
        new_columns = []
        report_methods = []
        seen_fields = set()
        for entry in methods:
            if not isinstance(entry, dict):
                print("ERROR: each method entry must be an object", file=sys.stderr)
                return 2
            field = str(entry.get("field") or "")
            method = str(entry.get("method") or "").lower()
            if field not in cleaned[0] or field in seen_fields or method not in METHODS:
                print(f"ERROR: invalid field/method entry: {entry!r}", file=sys.stderr)
                return 2
            seen_fields.add(field)
            applies = entry.get("applies_to")
            if applies is None:
                applies = DEFAULT_LOD_APPLIES if method in {"lod_half", "lod_sqrt2"} else DEFAULT_APPLIES
            if isinstance(applies, str):
                applies = [x.strip() for x in applies.split(",") if x.strip()]
            if not isinstance(applies, list) or not all(isinstance(x, str) for x in applies):
                print(f"ERROR: applies_to for {field} must be a string list", file=sys.stderr)
                return 2
            unknown_applies = [x for x in applies if x not in KNOWN_STATUSES]
            if unknown_applies:
                print(f"ERROR: applies_to for {field} names unknown status(es): {unknown_applies}; valid: {sorted(KNOWN_STATUSES)}", file=sys.stderr)
                return 2
            rows_for_field = [o for o in observations if o["field"] == field and o.get("retained") == "true"]
            numeric_tokens = []
            text_tokens = []
            for o in rows_for_field:
                status = o.get("cleaned_status")
                if method in NUMERIC_METHODS:
                    if status in {"valid", "true_zero"}:
                        tok = (o.get("exact_value") or o.get("cleaned_value") or "").strip()
                        val = dec(tok)
                        if val is not None:
                            numeric_tokens.append(val)
                elif status in {"valid", "valid_text", "true_zero"}:
                    tok = (o.get("cleaned_value") or "").strip()
                    if tok:
                        text_tokens.append(tok)
            params = {"n_source_values": len(numeric_tokens) if method in NUMERIC_METHODS else len(text_tokens)}
            imputed_value = None
            if method == "mean":
                if not numeric_tokens:
                    print(f"ERROR: no valid numeric source values to compute mean for {field}", file=sys.stderr)
                    return 2
                with localcontext() as ctx:
                    ctx.prec = 40
                    imputed_value = sum(numeric_tokens, Decimal(0)) / Decimal(len(numeric_tokens))
                params["value"] = fmt(imputed_value)
            elif method == "median":
                if not numeric_tokens:
                    print(f"ERROR: no valid numeric source values to compute median for {field}", file=sys.stderr)
                    return 2
                vals = sorted(numeric_tokens)
                mid = len(vals) // 2
                with localcontext() as ctx:
                    ctx.prec = 40
                    imputed_value = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / Decimal(2)
                params["value"] = fmt(imputed_value)
            elif method == "mode":
                if not text_tokens:
                    print(f"ERROR: no non-empty values to compute mode for {field}", file=sys.stderr)
                    return 2
                counts = Counter(text_tokens)
                best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                imputed_value = best
                params["value"] = best
            elif method == "constant":
                if "value" not in entry:
                    print(f"ERROR: constant method for {field} requires 'value'", file=sys.stderr)
                    return 2
                imputed_value = str(entry["value"])
                params["value"] = imputed_value
            elif method in {"lod_half", "lod_sqrt2"}:
                with localcontext() as ctx:
                    ctx.prec = 40
                    divisor = Decimal(2) if method == "lod_half" else Decimal(2).sqrt()
                    limits = [dec(o.get("limit_value", "")) for o in rows_for_field if o.get("cleaned_status") == "below_limit"]
                    limits = [x for x in limits if x is not None]
                    if limits:
                        params["distinct_limits"] = sorted({fmt(x) for x in limits})
                        params["divisor"] = "2" if method == "lod_half" else "sqrt(2)"
                    else:
                        params["note"] = "no below_limit cells found; nothing to derive"
            col_name = field + "__imputed"
            method_col = field + "__imputation_method"
            new_columns += [col_name, method_col]
            n_imputed = 0
            n_blocked = 0
            per_row = {}
            for row in cleaned:
                srow = str(row.get("__source_row", ""))
                obs = obs_by_cell.get((srow, field), {})
                status = obs.get("cleaned_status", "")
                original = row.get(field, "")
                if original != "":
                    per_row[srow] = (original, "original")
                    continue
                if status in applies:
                    if imputed_value is not None:
                        value = str(imputed_value)
                    elif method in {"lod_half", "lod_sqrt2"} and status == "below_limit":
                        lim = dec(obs.get("limit_value", ""))
                        if lim is None:
                            per_row[srow] = ("", f"not_imputed:{status}:no_limit_value")
                            n_blocked += 1
                            continue
                        with localcontext() as ctx:
                            ctx.prec = 40
                            value = fmt(lim / (Decimal(2) if method == "lod_half" else Decimal(2).sqrt()))
                    else:
                        per_row[srow] = ("", f"not_imputed:{status}")
                        n_blocked += 1
                        continue
                    per_row[srow] = (value, method)
                    n_imputed += 1
                else:
                    per_row[srow] = ("", f"not_imputed:{status or 'empty'}")
                    n_blocked += 1
            for row in cleaned:
                srow = str(row.get("__source_row", ""))
                value, label = per_row.get(srow, ("", "not_imputed"))
                row[col_name] = value
                row[method_col] = label
            report_methods.append({
                "field": field, "method": method, "applies_to": applies, "parameters": params,
                "n_imputed": n_imputed, "n_left_unimputed": n_blocked, "seed": None,
                "risk": "derived column only; original cleaned.csv unchanged; report imputed counts and method assumptions with any use",
            })
        if not cleaned:
            print("ERROR: cleaned.csv has no retained rows; nothing to impute", file=sys.stderr)
            return 2
        derived_path = out / "imputed.csv"
        write_csv(derived_path, header + new_columns, cleaned)
        report = {
            "schema_version": "1.0", "authorization": auth, "derived_table": "imputed.csv",
            "source_table": "cleaned.csv", "source_sha256": sha256_file(cleaned_path),
            "derived_sha256": sha256_file(derived_path), "seed": None, "deterministic": True,
            "methods": report_methods,
            "disclaimer": "cleaned.csv is untouched; imputed values appear only in separate <field>__imputed columns; no imputation is valid without the recorded authorization and stated assumptions.",
        }
        report_path = out / "imputation_report.json"
        with report_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"status": "imputed_derived_written", "derived_table": str(derived_path),
                          "methods": [m["field"] + ":" + m["method"] for m in report_methods],
                          "authorization": auth[:120]}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover
        print(f"ERROR: unexpected: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
