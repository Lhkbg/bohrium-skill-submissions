#!/usr/bin/env python3
"""P1 data profiling for research-data-cleaning: observe only, never modify.

Produces profile.json (machine-readable) and profile.md (human-readable) BEFORE
any cleaning rule is compiled. Profiling emits observations and candidate
hypotheses, not processing decisions. Standard library only.
Exit 0: profile written; 2: input/IO failure; 3: unexpected failure.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True


def load_engine():
    path = Path(__file__).with_name("clean_csv.py")
    spec = importlib.util.spec_from_file_location("rdc_engine_for_profile", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def quantile(sorted_vals, fraction):
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return str(sorted_vals[0])
    position = (len(sorted_vals) - 1) * fraction
    lower = int(position)
    if lower + 1 >= len(sorted_vals):
        return str(sorted_vals[-1])
    remainder = position - lower
    return str(sorted_vals[lower] + remainder * (sorted_vals[lower + 1] - sorted_vals[lower]))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Profile a research CSV without modifying it; observations only, no decisions.")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--case-id", default=None)
    parser.add_argument("--max-literals", type=int, default=50, help="cap distinct literal inventory per column")
    args = parser.parse_args(argv)
    engine = load_engine()
    try:
        source = args.input.resolve(strict=True)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        input_hash = engine.sha256_file(source)
        inp = {"encoding": "auto", "encoding_candidates": ["utf-8-sig", "utf-8", "gb18030"], "delimiter": "auto", "malformed_rows": "pad"}
        dataset_issues = []
        text, encoding = engine.decode_input(source, inp)
        header, records, delimiter = engine.parse_csv(text, inp, dataset_issues)
        columns = {}
        for name in header:
            literals = [record["raw"].get(name, "") for record in records]
            n = len(literals)
            blanks = sum(1 for v in literals if v.strip() == "")
            parsed, numbers = 0, []
            for v in literals:
                t = v.strip()
                match = engine.QUALIFIER_PREFIX_RE.match(t)
                if match:
                    t = match.group(2).strip()
                if engine.NUMBER_RE.match(t):
                    try:
                        value = Decimal(t)
                        if value.is_finite():
                            parsed += 1
                            numbers.append(value)
                    except Exception:
                        pass
            numbers.sort()
            inventory = Counter(literals)
            nonnumeric = Counter(v for v in literals if not engine.NUMBER_RE.match(v.strip()))
            col = {
                "cells": n,
                "blank_count": blanks,
                "blank_rate": round(blanks / n, 6) if n else None,
                "whitespace_only_cells": sum(1 for v in literals if v != "" and v.strip() == ""),
                "distinct_count": len(inventory),
                "uniqueness_ratio": round(len(inventory) / n, 6) if n else None,
                "numeric_parse_rate": round(parsed / n, 6) if n else None,
                "numeric_parse_count": parsed,
                "max_length": max((len(v) for v in literals), default=0),
                "non_ascii_cells": sum(1 for v in literals if any(ord(c) > 127 for c in v)),
                "literal_inventory_top": [{"literal": v, "count": c} for v, c in inventory.most_common(args.max_literals)],
                "nonnumeric_literals_top": [{"literal": v, "count": c} for v, c in nonnumeric.most_common(args.max_literals)],
                "candidate_missing_tokens": sorted({v.strip() for v in literals if v.strip().casefold() in {"na", "n/a", "null", "none", "nan", "-", ""}}),
                "candidate_censoring_literals": sorted({v.strip() for v in literals if v.strip().casefold() in {"nd", "n.d.", "not detected", "<lod", "<loq", "bd", "below limit", ">uloq", "above limit"} or v.strip().startswith(("<", ">", "≤", "≥"))}),
                "candidate_sentinel_literals": sorted({v.strip() for v in literals if v.strip() in {"-999", "-9999", "9999", "-99999", "99999"}}),
            }
            if numbers:
                q1, q3 = quantile(numbers, Decimal("0.25")), quantile(numbers, Decimal("0.75"))
                spread = Decimal(q3) - Decimal(q1)
                col["numeric_summary_descriptive"] = {
                    "n": len(numbers), "min": str(numbers[0]), "q1": q1,
                    "median": quantile(numbers, Decimal("0.5")), "q3": q3, "max": str(numbers[-1]),
                    "iqr_lower_fence_k1.5": str(Decimal(q1) - Decimal("1.5") * spread),
                    "iqr_upper_fence_k1.5": str(Decimal(q3) + Decimal("1.5") * spread),
                    "zero_count": sum(1 for v in numbers if v == 0),
                    "negative_count": sum(1 for v in numbers if v < 0),
                    "note": "descriptive sample summary for rule compilation; not population inference and not a cleaning decision",
                }
            columns[name] = col
        full_rows = Counter(tuple(record["raw"].get(h, "") for h in header) for record in records)
        exact_dup_groups = [{"row_values": list(k), "count": c} for k, c in full_rows.items() if c > 1]
        # Candidate-key inference (observations only): single columns and pairs that are unique
        # and blank-free on the raw literals; the declared key must still come from the workorder.
        key_candidates = []
        if 0 < len(records) <= 2000 and header:
            candidate_cols = [h for h in header if columns[h]["distinct_count"] > 1][:12]

            def _unique(names):
                seen = set()
                blanks_here = 0
                for rec in records:
                    vals = tuple(rec["raw"].get(n, "").strip() for n in names)
                    if any(v == "" for v in vals):
                        blanks_here += 1
                    seen.add(vals)
                return len(seen) == len(records) and blanks_here == 0

            for name in candidate_cols:
                if _unique([name]):
                    key_candidates.append({"fields": [name], "kind": "single_raw_unique"})
            for i, left in enumerate(candidate_cols):
                for right in candidate_cols[i + 1:]:
                    if len(key_candidates) >= 20:
                        break
                    if _unique([left, right]):
                        key_candidates.append({"fields": [left, right], "kind": "pair_raw_unique"})
        profile = {
            "schema_version": "1.0",
            "case_id": args.case_id,
            "stage": "P1_profiling",
            "policy": "observe only; zero modifications; observations and candidate hypotheses, not decisions",
            "input": {"path": str(source), "sha256": input_hash, "bytes": source.stat().st_size,
                      "encoding_selected": encoding, "encoding_candidates_tried": inp["encoding_candidates"],
                      "delimiter_selected": delimiter, "rows": len(records), "columns": len(header),
                      "header": header},
            "header_anomalies": {"empty_names": sum(1 for h in header if h == ""), "duplicate_names": len(header) - len(set(header)),
                                 "ragged_rows_padded": sum(1 for i in dataset_issues if i["code"] == "malformed_row_padded")},
            "columns": columns,
            "key_candidates": key_candidates,
            "exact_full_row_duplicate_groups": exact_dup_groups,
            "dataset_issues_observed": dataset_issues,
            "engine_script_sha256": engine.sha256_file(Path(engine.__file__)),
        }
        engine.write_json(args.output_dir / "profile.json", profile)
        lines = [f"# Data profile (P1, observe-only)", "",
                 f"Input `{source.name}` sha256 `{input_hash[:16]}…`; {len(records)} rows × {len(header)} columns; encoding `{encoding}`, delimiter `{delimiter!r}`.",
                 "", "Profiling makes no modifications and no processing decisions; every rule compiled later must cite this evidence or the dictionary/workorder.", "",
                 "| column | cells | blank% | numeric parse% | distinct | zeros | candidate missing | candidate censoring |",
                 "|---|---|---|---|---|---|---|---|"]
        for name, col in columns.items():
            ns = col.get("numeric_summary_descriptive", {})
            lines.append(f"| {name} | {col['cells']} | {col['blank_rate']} | {col['numeric_parse_rate']} | {col['distinct_count']} | {ns.get('zero_count', '')} | {', '.join(col['candidate_missing_tokens']) or '—'} | {', '.join(col['candidate_censoring_literals'][:6]) or '—'} |")
        lines += ["", f"Exact full-row duplicate groups: {len(exact_dup_groups)}.",
                  f"Header anomalies: {profile['header_anomalies']}.",
 "", "Numeric summaries (min/quartiles/max/IQR fences) are descriptive sample statistics in profile.json; they are hypotheses for QC bounds, not population claims."]
        (args.output_dir / "profile.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        if engine.sha256_file(source) != input_hash:
            raise RuntimeError("input changed during profiling; profiling must be read-only")
        print(json.dumps({"status": "profiled", "rows": len(records), "columns": len(header), "encoding": encoding, "output_dir": str(args.output_dir)}, ensure_ascii=False))
        return 0
    except (engine.CleanError, OSError, UnicodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: unexpected profiling failure: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
