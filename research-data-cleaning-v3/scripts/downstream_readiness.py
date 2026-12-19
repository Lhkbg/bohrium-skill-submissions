#!/usr/bin/env python3
"""Downstream readiness, field issue list, chart recommendations, imputation policy,
outlier decisions and accounting waterfall computed from actual cleaner outputs.

Advisory only: writes companion files; never edits cleaned.csv/observations.csv, never
generates charts, never imputes values. Standard library only.
Usage: python3 scripts/downstream_readiness.py --output-dir OUT [--profile profile.json] [--rules rules.json]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter, OrderedDict
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.dont_write_bytecode = True


def read_csv(path: Path):
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_json(path: Path, value) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    lines = []
    import io
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="raise", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({name: row.get(name, "") for name in fieldnames})
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(buffer.getvalue())


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def rate(n: int, d: int):
    return round(n / d, 6) if d else None


def skewness(values: list[float]):
    n = len(values)
    if n < 3:
        return None
    mean = sum(values) / n
    m2 = sum((x - mean) ** 2 for x in values) / n
    if m2 <= 0:
        return None
    m3 = sum((x - mean) ** 3 for x in values) / n
    return round(m3 / (m2 ** 1.5), 6)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Compute downstream readiness companions from cleaning outputs.")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--profile", type=Path, help="optional profile.json (P1 evidence)")
    parser.add_argument("--rules", type=Path, help="optional rules.json for field types")
    args = parser.parse_args(argv)
    out = args.output_dir
    try:
        cleaned = read_csv(out / "cleaned.csv")
        observations = read_csv(out / "observations.csv")
        issues = read_csv(out / "issues.csv")
        duplicates = read_csv(out / "duplicates.csv")
        changes = read_csv(out / "change_log.csv")
        quality = read_json(out / "quality_report.json", {}) or {}
        rules = read_json(args.rules, {}) if args.rules else {}
        spec_fields = rules.get("fields", {}) if isinstance(rules, dict) else {}
        # field order = first appearance in observations (mapped fields only)
        fields = list(OrderedDict.fromkeys(row["field"] for row in observations))
        retained_rows = {(row["__source_row"]): row for row in cleaned}
        input_rows = int(quality.get("input_rows") or 0)
        raw_cells = int(quality.get("raw_value_cells") or 0)
        nonvalue = {"missing", "not_detected", "below_limit", "above_limit", "invalid_storage", "invalid_unit", "not_applicable", "suspected_sentinel", "excluded_physical_violation"}

        issue_by_field = {}
        for issue in issues:
            issue_by_field.setdefault(issue.get("field", ""), []).append(issue)
        changed_rows_by_field = {}
        for change in changes:
            if change.get("field") and change.get("field") != "*":
                changed_rows_by_field.setdefault(change["field"], set()).add(change.get("source_row"))
        dup_by_field = {}
        for dup in duplicates:
            try:
                conflicts = json.loads(dup.get("conflict_fields") or "[]")
            except Exception:
                conflicts = []
            for name in conflicts:
                dup_by_field[name] = dup_by_field.get(name, 0) + 1

        field_issue_rows = []
        chart_rows = []
        policy_rows = []
        readiness_fields = {}

        for name in fields:
            rows = [obs for obs in observations if obs["field"] == name and obs.get("retained") == "true"]
            n = len(rows)
            counts = Counter(obs.get("cleaned_status", "") for obs in rows)
            valid_n = counts.get("valid", 0) + counts.get("true_zero", 0)
            nonvalue_n = sum(counts.get(st, 0) for st in nonvalue)
            fspec = spec_fields.get(name, {}) if isinstance(spec_fields, dict) else {}
            declared_type = fspec.get("type")
            nums = []
            for obs in rows:
                if obs.get("cleaned_status") in {"valid", "true_zero"}:
                    token = obs.get("exact_value") or obs.get("cleaned_value") or ""
                    try:
                        nums.append(float(Decimal(token)))
                    except (InvalidOperation, ValueError):
                        pass
            skew = skewness(nums)
            n_missing = counts.get("missing", 0)
            n_nd = counts.get("not_detected", 0)
            n_below = counts.get("below_limit", 0)
            n_above = counts.get("above_limit", 0)
            n_invalid = counts.get("invalid_storage", 0) + counts.get("invalid_unit", 0)
            n_sentinel = counts.get("suspected_sentinel", 0)
            n_excluded = counts.get("excluded_physical_violation", 0)
            n_zero = counts.get("true_zero", 0)
            censored = n_below + n_above
            censored_frac = rate(censored, n) or 0.0
            zero_frac = rate(n_zero, valid_n) or 0.0
            # infer type if no rules supplied
            if declared_type in {"decimal", "integer"}:
                inferred = "numeric"
            elif declared_type == "datetime":
                inferred = "datetime"
            elif declared_type == "categorical":
                inferred = "categorical"
            elif declared_type:
                inferred = "text_or_categorical"
            elif valid_n > 0 and n > 0 and valid_n / n >= 0.6:
                inferred = "numeric"
            else:
                inferred = "text_or_categorical"
            changed_n = len(changed_rows_by_field.get(name, set()))
            field_issues = issue_by_field.get(name, [])
            codes = Counter(i.get("code", "") for i in field_issues)
            top_code = codes.most_common(1)[0][0] if codes else ""
            if inferred == "numeric":
                if n == 0:
                    assumption = "no retained rows"
                elif censored_frac > 0.5:
                    assumption = ">50% censored: do not report a mean; report censoring fraction and use censored-data methods"
                elif valid_n < 5:
                    assumption = "too few valid values for distribution assumptions; report descriptively"
                elif skew is not None and abs(skew) > 1:
                    assumption = "skewed (|skew|>1): log/Box-Cox transform or non-parametric summary suggested"
                elif zero_frac > 0.3:
                    assumption = "zero-inflated: report zero fraction; consider two-part model"
                else:
                    assumption = "descriptive mean/SD possible; verify independence and censoring before inference"
            else:
                assumption = "categorical/text: report frequencies/percentages; no numeric distribution assumptions"
            issue_impact = ("denominators/means if used without handling; filter on __analysis_include or handle statuses explicitly"
                            if nonvalue_n or n_excluded or n_sentinel else "complete mapped column; no nonvalue/blocked cells")
            if censored:
                strategy, method, risk = "mark_only (censored retained)", "LOD/2, LOD/sqrt(2), ROS or Kaplan-Meier as a derived analysis column only", "imputing censored values biases means; never overwrite cleaned value"
            elif n_missing + n_nd:
                strategy, method, risk = "mark_only; derived column only if authorized", "median/mode/mean in a separate __imputed column (assumes MCAR; report n imputed)", "silent imputation distorts variance; seed/params must be recorded"
            elif n_invalid + n_sentinel:
                strategy, method, risk = "mark_only; resolve source before any derivation", "none until confirmed against source/dictionary", "never guess invalid/sentinel values"
            else:
                strategy, method, risk = "mark_only (nothing missing)", "none required", ""
            readiness_fields[name] = {
                "inferred_type": inferred, "declared_type": declared_type or "",
                "rows": n, "valid_n": valid_n,
                "missing_n": n_missing, "not_detected_n": n_nd, "below_limit_n": n_below, "above_limit_n": n_above,
                "invalid_n": n_invalid, "suspected_sentinel_n": n_sentinel, "excluded_physical_violation_n": n_excluded,
                "true_zero_n": n_zero,
                "pct_missing": rate(n_missing, n), "pct_censored": rate(censored, n), "pct_zero_of_valid": rate(n_zero, valid_n),
                "skewness": skew, "assumption_status": assumption,
                "changed_rows": changed_n, "change_rate": rate(changed_n, n),
                "issue_count": len(field_issues), "duplicate_groups_involved": dup_by_field.get(name, 0),
            }
            field_issue_rows.append({
                "field": name, "rows": n, "valid_n": valid_n,
                "missing_n": n_missing, "missing_rate": rate(n_missing, n),
                "not_detected_n": n_nd, "not_detected_rate": rate(n_nd, n),
                "below_limit_n": n_below, "below_limit_rate": rate(n_below, n),
                "above_limit_n": n_above, "above_limit_rate": rate(n_above, n),
                "invalid_storage_or_unit_n": n_invalid, "invalid_rate": rate(n_invalid, n),
                "suspected_sentinel_n": n_sentinel, "excluded_physical_violation_n": n_excluded,
                "true_zero_n": n_zero, "changed_cells": changed_n, "change_rate": rate(changed_n, n),
                "issue_count": len(field_issues), "top_issue_code": top_code,
                "duplicate_groups_involved": dup_by_field.get(name, 0),
                "impact_scope": issue_impact, "suggested_missing_strategy": strategy,
            })
            if inferred == "numeric":
                chart = "histogram/boxplot (descriptive)" if valid_n >= 5 else "frequency table or dot/table only (n<5)"
                note = "plot <LOD/ND as distinct categories/markers, never as 0; state n valid and censored fraction"
            elif inferred == "datetime":
                chart, note = "timeline or table", "do not collapse timezone-offset timestamps into naive dates"
            elif inferred == "categorical":
                chart, note = "bar chart of field frequencies", "include missing/ND as separate categories when shown"
            else:
                chart, note = "frequency table (bar only if low cardinality)", "free text: inspect literal inventory before charting"
            chart_rows.append({"field": name, "inferred_type": inferred, "chart_suggestion": chart,
                               "handling_notes": note, "n_valid": valid_n, "n_censored": censored,
                               "pct_censored": rate(censored, n)})
            policy_rows.append({"field": name, "policy": "default_no_imputation_in_cleaned",
                                "candidate_strategy": strategy, "suggested_method_if_authorized": method,
                                "default_allowed": "false", "authorization_required": "true",
                                "risk_note": risk, "derived_columns_required": "true"})

        write_csv(out / "field_issue_list.csv",
                  ["field", "rows", "valid_n", "missing_n", "missing_rate", "not_detected_n", "not_detected_rate",
                   "below_limit_n", "below_limit_rate", "above_limit_n", "above_limit_rate", "invalid_storage_or_unit_n",
                   "invalid_rate", "suspected_sentinel_n", "excluded_physical_violation_n", "true_zero_n",
                   "changed_cells", "change_rate", "issue_count", "top_issue_code", "duplicate_groups_involved",
                   "impact_scope", "suggested_missing_strategy"], field_issue_rows)
        write_csv(out / "chart_recommendations.csv",
                  ["field", "inferred_type", "chart_suggestion", "handling_notes", "n_valid", "n_censored", "pct_censored"],
                  chart_rows)
        write_csv(out / "imputation_policy.csv",
                  ["field", "policy", "candidate_strategy", "suggested_method_if_authorized", "default_allowed",
                   "authorization_required", "risk_note", "derived_columns_required"], policy_rows)

        # Outlier / sentinel triage decisions from issues (advisory + actual disposition).
        obs_lookup = {(obs["source_row"], obs["field"]): obs for obs in observations}
        outlier_rows = []
        tier_map = {"iqr_outlier_flag": "B_statistical_extreme", "below_qc_range": "A_physical_or_QC_bound",
                    "above_qc_range": "A_physical_or_QC_bound", "suspected_sentinel": "missing_sentinel"}
        for issue in issues:
            code = issue.get("code", "")
            if code not in tier_map:
                continue
            obs = obs_lookup.get((issue.get("source_row", ""), issue.get("field", "")), {})
            tier = tier_map[code]
            if tier == "A_physical_or_QC_bound":
                disposition = obs.get("cleaned_status", "") + ":" + (obs.get("cleaned_value", "") or "empty")
                recommendation = "confirm declared physical bound and source; retain/flag by default, exclude only via out_of_range_action=exclude with workorder authority"
            elif tier == "B_statistical_extreme":
                disposition = "retained:" + (obs.get("cleaned_value", "") or "")
                recommendation = "retain and flag (analysis_include stays true); inspect source; any drop/cap needs explicit authority"
            else:
                disposition = obs.get("cleaned_status", "") + ":empty"
                recommendation = "confirm whether literal is a missing-value sentinel in dictionary/workorder; declare it or supply true value"
            outlier_rows.append({"source_row": issue.get("source_row", ""), "field": issue.get("field", ""),
                                 "code": code, "tier": tier, "severity": issue.get("severity", ""),
                                 "raw_value": issue.get("raw_value", ""), "current_disposition": disposition,
                                 "resolution_class": issue.get("resolution_class", ""), "decision_id": issue.get("decision_id", ""),
                                 "recommended_action": recommendation})
        write_csv(out / "outlier_decisions.csv",
                  ["source_row", "field", "code", "tier", "severity", "raw_value", "current_disposition",
                   "resolution_class", "decision_id", "recommended_action"], outlier_rows)

        # Accounting waterfall (rows + cells) and field-level readiness.
        status_totals = Counter(obs.get("cleaned_status", "") for obs in observations if obs.get("retained") == "true")
        nonvalue_after = sum(status_totals.get(st, 0) for st in nonvalue)
        changed_cells = sum(1 for c in changes if c.get("field") != "*")
        waterfall = {
            "rows": {"input_rows": input_rows, "duplicate_rows_dropped": int(quality.get("removed_duplicate_rows") or 0),
                     "retained_output_rows": len(cleaned)},
            "cells": {"raw_value_cells_including_extras": raw_cells,
                      "mapped_cells_all": len(observations),
                      "mapped_cells_retained": sum(status_totals.values()),
                      "valid_or_true_zero_after": status_totals.get("valid", 0) + status_totals.get("true_zero", 0),
                      "nonvalue_after": nonvalue_after,
                      "changed_cell_records_non_row_level": changed_cells},
            "status_counts_retained": dict(sorted(status_totals.items())),
            "analysis_include_false_rows": sum(1 for row in cleaned if row.get("__analysis_include") == "false"),
            "note": "counts recomputed from exported artifacts; no source expectations or population inference",
        }
        write_json(out / "accounting_waterfall.json", waterfall)
        wf_rows = []
        for scope, key in (("rows", "input_rows"), ("rows", "duplicate_rows_dropped"), ("rows", "retained_output_rows")):
            wf_rows.append({"scope": scope, "metric": key, "value": waterfall["rows"][key]})
        for key, val in waterfall["cells"].items():
            wf_rows.append({"scope": "cells", "metric": key, "value": val})
        write_csv(out / "accounting_waterfall.csv", ["scope", "metric", "value"], wf_rows)

        readiness = {
            "schema_version": "1.0",
            "policy": "advisory only: no charts generated, no imputation applied to cleaned.csv; use scripts/apply_imputation.py only with explicit authorization for derived columns",
            "inputs_rows": input_rows, "output_rows": len(cleaned),
            "fields": readiness_fields,
            "notes": ["Chart type suggestions are field-level hints only, not publication figures.",
                      "Censored (<LOD/>UOQ) and ND cells must never be plotted/analyzed as 0.",
                      "Imputation is never applied by default; when authorized write separate <field>__imputed columns and record method/parameters."],
        }
        write_json(out / "downstream_readiness.json", readiness)
        md_lines = ["# Downstream readiness (descriptive, derived from actual outputs)", "",
                    f"Rows: input {input_rows} -> retained {len(cleaned)}. Valid/censored/missing per field:", "",
                    "| field | type | valid_n | missing | ND | <limit | >limit | zero | skew | assumption status |",
                    "|---|---|---|---|---|---|---|---|---|---|"]
        for name, rec in readiness_fields.items():
            md_lines.append(f"| {name} | {rec['inferred_type']} | {rec['valid_n']} | {rec['missing_n']} | {rec['not_detected_n']} | {rec['below_limit_n']} | {rec['above_limit_n']} | {rec['true_zero_n']} | {rec['skewness']} | {rec['assumption_status']} |")
        md_lines.append("")
        with (out / "downstream_readiness.md").open("w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(md_lines) + "\n")

        # Table-schema style description of cleaned.csv when rules are provided.
        if spec_fields and (out / "cleaned.csv").is_file():
            with (out / "cleaned.csv").open("r", encoding="utf-8", newline="") as handle:
                header = next(csv.reader(handle), [])
            schema_fields = []
            for col in header:
                rec = {"name": col}
                base = col[:-7] if col.endswith("__status") else col
                suffix = None
                for tail in ("__qc_status", "__qualifier", "__limit_value", "__exact"):
                    if col.endswith(tail):
                        base, suffix = col[:-len(tail)], tail
                if suffix in {"__qc_status", "__qualifier", "__limit_value", "__exact"}:
                    rec["type"] = "string"
                    rec["x-semantic"] = suffix.lstrip("_")
                elif col in spec_fields:
                    ftype = spec_fields[col].get("type", "string")
                    if ftype in {"decimal", "integer"}:
                        rec["type"] = "number"
                    elif ftype == "datetime":
                        rec["type"] = "datetime"
                        rec["x-format"] = "ISO 8601 with timezone offset"
                    elif ftype == "categorical":
                        rec["type"] = "string"
                        rec["constraints"] = {"enum": spec_fields[col].get("allowed_values", [])}
                    else:
                        rec["type"] = "string"
                elif col in {"__source_row"}:
                    rec["type"] = "integer"
                elif col in {"__analysis_include"}:
                    rec["type"] = "string"
                    rec["constraints"] = {"enum": ["true", "false"]}
                else:
                    rec["type"] = "string"
                    rec["x-description"] = "unmapped source field or derived column (preserve as text; leading zeros are meaningful)"
                schema_fields.append(rec)
            write_json(out / "cleaned.schema.json", {
                "$schema": "https://frictionlessdata.io/schemas/table-schema.json",
                "title": "cleaned.csv", "description": "Table Schema style schema emitted from rules; empty strings denote nonvalue cells whose status is in <field>__qc_status",
                "missingValues": [""], "fields": schema_fields,
            })
        print(json.dumps({"status": "downstream_ready", "fields": len(fields), "output_dir": str(out)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError, csv.Error) as exc:
        print(f"ERROR: downstream readiness failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
