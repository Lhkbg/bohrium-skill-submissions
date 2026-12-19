#!/usr/bin/env python3
"""Validate research-data-cleaning outputs, hashes, raw preservation, and QC counts.

Exit 0: validation passed; 1: one or more validation assertions failed;
2: invocation or unreadable-input failure. Source QC errors do not fail this
validator unless --fail-on-severity is supplied.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import json
import sys
from collections import Counter
from pathlib import Path

CORE = (
    "cleaned.csv", "raw_values.csv", "observations.csv", "change_log.csv",
    "issues.csv", "duplicates.csv", "decisions.csv", "review_queue.csv",
    "quality_report.json", "manifest.json", "result.json",
)


def load_cleaner():
    sys.dont_write_bytecode = True
    path = Path(__file__).with_name("clean_csv.py")
    spec = importlib.util.spec_from_file_location("research_data_cleaning_clean_csv", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_csv(path: Path) -> tuple[list[str], list[dict]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        return list(reader.fieldnames or []), list(reader)


def read_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def contract_fields(value) -> list[str]:
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    if isinstance(value, dict):
        if isinstance(value.get("required"), list) and all(isinstance(item, str) for item in value["required"]):
            return value["required"]
        if isinstance(value.get("fields"), list) and all(isinstance(item, str) for item in value["fields"]):
            return value["fields"]
    raise ValueError("contract must be a JSON array of field names, an object with fields, or a JSON Schema object with required")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Validate actual cleaner artifacts without changing them.")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--input", type=Path, help="optional original CSV; verifies exact raw-cell preservation")
    parser.add_argument("--rules", type=Path, help="optional original rules JSON; verifies source hash")
    parser.add_argument("--case-id", help="expected exact result.json case_id")
    parser.add_argument("--result-contract", type=Path, help="JSON required-field array, {fields:[...]}, or JSON Schema {required:[...]} ")
    parser.add_argument("--fail-on-severity", choices=["warning", "error"], help="fail if exported issues contain this severity or higher")
    args = parser.parse_args(argv)
    failures = []
    try:
        output = args.output_dir.resolve(strict=True)
        if not output.is_dir():
            raise ValueError("output-dir is not a directory")
        for name in CORE:
            if not (output / name).is_file():
                failures.append(f"missing artifact: {name}")
        if failures:
            for failure in failures:
                print("FAIL", failure)
            return 1
        cleaner = load_cleaner()
        manifest = read_json(output / "manifest.json")
        result = read_json(output / "result.json")
        quality = read_json(output / "quality_report.json")
        tables = {name: read_csv(output / name) for name in CORE if name.endswith(".csv")}
        for name, expected in manifest.get("artifacts", {}).items():
            path = output / name
            if not path.is_file():
                failures.append(f"manifest artifact missing: {name}")
            else:
                actual = cleaner.sha256_file(path)
                if actual != expected:
                    failures.append(f"hash mismatch {name}: expected {expected}, got {actual}")
        for name, expected in result.get("reproducibility", {}).get("output_sha256", {}).items():
            path = output / name
            if not path.is_file():
                failures.append(f"result hash artifact missing: {name}")
            elif cleaner.sha256_file(path) != expected:
                failures.append(f"result hash mismatch: {name}")
        for label, relative in result.get("artifacts", {}).items():
            if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
                failures.append(f"unsafe or non-relative artifact reference {label}: {relative!r}")
            elif not (output / relative).is_file():
                failures.append(f"result artifact reference missing {label}: {relative}")
        if args.case_id is not None and result.get("case_id") != args.case_id:
            failures.append(f"case_id mismatch: expected {args.case_id!r}, got {result.get('case_id')!r}")
        if manifest.get("case_id") != result.get("case_id"):
            failures.append("manifest/result case_id mismatch")
        if result.get("status") == "failed" or manifest.get("status") == "failed":
            failures.append("run status is failed")
        if args.result_contract:
            required = contract_fields(read_json(args.result_contract))
            missing = [name for name in required if name not in result]
            if missing:
                failures.append(f"result.json lacks current output_contract fields: {missing}")
        if args.input:
            input_path = args.input.resolve(strict=True)
            if cleaner.sha256_file(input_path) != manifest["input"]["sha256"]:
                failures.append("original input SHA-256 differs from manifest")
            inp = {"encoding": manifest["input"]["encoding"], "encoding_candidates": [], "delimiter": manifest["input"]["delimiter"], "malformed_rows": "pad"}
            text, _ = cleaner.decode_input(input_path, inp)
            _, original_records, _ = cleaner.parse_csv(text, inp, [])
            original = {(str(row["source_row"]), field): row["raw"].get(field, "") for row in original_records for field in row["raw"]}
            exported = {(row["source_row"], row["field"]): row["raw_value"] for row in tables["raw_values.csv"][1]}
            if exported != original:
                missing = sorted(set(original) - set(exported))[:5]
                changed = sorted(key for key in set(original) & set(exported) if original[key] != exported[key])[:5]
                failures.append(f"raw_values does not exactly preserve input; missing={missing}, changed={changed}, extra={sorted(set(exported)-set(original))[:5]}")
            if quality.get("input_rows") != len(original_records):
                failures.append("quality input_rows differs from original CSV")
        rules = None
        if args.rules:
            if cleaner.sha256_file(args.rules.resolve(strict=True)) != manifest["rules"]["sha256"]:
                failures.append("rules SHA-256 differs from manifest")
            rules = cleaner.validate_rules(read_json(args.rules.resolve(strict=True)))
        # Every retained observation must agree with the actual wide cleaned row.
        raw_lookup = {(row["source_row"], row["field"]): row["raw_value"] for row in tables["raw_values.csv"][1]}
        if len(raw_lookup) != len(tables["raw_values.csv"][1]):
            failures.append("duplicate source_row/field cell in raw_values.csv")
        derived_input_rows = max((int(row["source_row"]) for row in tables["raw_values.csv"][1]), default=0)
        if derived_input_rows != quality.get("input_rows"):
            failures.append("quality input_rows does not match raw_values source rows")
        cleaned_rows = {row["__source_row"]: row for row in tables["cleaned.csv"][1]}
        if len(cleaned_rows) != len(tables["cleaned.csv"][1]):
            failures.append("duplicate __source_row in cleaned.csv")
        retained_obs = [row for row in tables["observations.csv"][1] if row["retained"] == "true"]
        for observation in tables["observations.csv"][1]:
            source_row = observation["source_row"]
            field = observation["field"]
            is_retained = observation["retained"] == "true"
            if is_retained and source_row not in cleaned_rows:
                failures.append(f"retained observation absent from cleaned.csv: row {source_row}, field {field}")
                continue
            if not is_retained and source_row in cleaned_rows:
                failures.append(f"nonretained observation still in cleaned.csv: row {source_row}")
            if is_retained:
                wide = cleaned_rows[source_row]
                pairs = [("cleaned_value", field), ("cleaned_status", field + "__qc_status"),
                         ("qualifier", field + "__qualifier"), ("limit_value", field + "__limit_value")]
                if (field + "__exact") in wide:
                    pairs.append(("exact_value", field + "__exact"))
                for obs_key, wide_key in pairs:
                    if wide.get(wide_key) != observation.get(obs_key, ""):
                        failures.append(f"observation/wide mismatch row {source_row}, field {field}, {obs_key}")
            if raw_lookup.get((source_row, observation["source_field"])) != observation["raw_value"]:
                failures.append(f"observation raw provenance mismatch row {source_row}, field {field}")
        # __analysis_include / __analysis_reason_code must be recomputable from the
        # exported issues and observations (non-destructive filter, never a delete).
        blocking_codes = {"primary_key_conflict", "missing_primary_key"}
        blocking_statuses = {"invalid_storage", "invalid_unit", "suspected_sentinel", "excluded_physical_violation"}
        row_blockers: dict[str, set] = {}
        for issue in tables["issues.csv"][1]:
            if issue.get("code") in blocking_codes:
                for token in str(issue.get("source_row", "")).split(";"):
                    if token.strip():
                        row_blockers.setdefault(token.strip(), set()).add(issue["code"])
        status_blockers: dict[str, set] = {}
        for observation in tables["observations.csv"][1]:
            if observation.get("retained") == "true" and observation.get("cleaned_status") in blocking_statuses:
                status_blockers.setdefault(observation["source_row"], set()).add(observation["cleaned_status"])
        for source_row, wide in cleaned_rows.items():
            expected = row_blockers.get(source_row, set()) | status_blockers.get(source_row, set())
            expected_include = "false" if expected else "true"
            actual_reason = wide.get("__analysis_reason_code", "")
            actual_reasons = set(actual_reason.split(";")) if actual_reason and actual_reason != "ok" else set()
            if wide.get("__analysis_include") != expected_include or actual_reasons != expected:
                failures.append(f"__analysis_include mismatch row {source_row}: flag={wide.get('__analysis_include')!r} reason={actual_reason!r}, expected flag={expected_include!r} reasons={sorted(expected)}")
        # Decimal round-trip check: raw literal x factor + offset must equal the exported
        # exact_value, and cleaned_value must equal the declared rounding of that exact value.
        if rules is not None:
            from decimal import Decimal, InvalidOperation, localcontext
            for observation in tables["observations.csv"][1]:
                field_name = observation["field"]
                spec = (rules.get("fields") or {}).get(field_name)
                if not spec or spec.get("type") not in {"decimal", "integer"}:
                    continue
                exact = observation.get("exact_value") or ""
                if not exact:
                    continue
                text = observation["raw_value"]
                match = cleaner.QUALIFIER_PREFIX_RE.match(text)
                if match:
                    text = match.group(2)
                norm_text = cleaner.normalize_number_text(text.strip(), spec)
                if not cleaner.NUMBER_RE.match(norm_text):
                    continue
                try:
                    raw_dec = Decimal(norm_text)
                    factor = Decimal(observation["conversion_factor"] or "1")
                    offset = Decimal(observation["conversion_offset"] or "0")
                    with localcontext() as context:
                        context.prec = 100
                        computed = raw_dec * factor + offset
                        exact_dec = Decimal(exact)
                        expected_clean = cleaner.format_decimal(cleaner.round_decimal(exact_dec, spec, source_text=norm_text))
                except (InvalidOperation, ValueError) as exc:
                    failures.append(f"round-trip check could not parse row {observation['source_row']} field {field_name}: {exc}")
                    continue
                if computed != exact_dec:
                    failures.append(f"round-trip mismatch row {observation['source_row']} field {field_name}: raw*factor+offset={computed}, exact_value={exact}")
                if observation.get("cleaned_value") and observation["cleaned_value"] != expected_clean:
                    failures.append(f"cleaned_value deviates from rounded exact_value row {observation['source_row']} field {field_name}: cleaned={observation['cleaned_value']!r}, expected={expected_clean!r}")
        recomputed = cleaner.compute_quality(output, derived_input_rows)
        if recomputed != quality:
            different = [key for key in sorted(set(recomputed) | set(quality)) if recomputed.get(key) != quality.get(key)]
            failures.append(f"quality_report not reproducible from actual outputs; differing keys: {different}")
        # Independent duplicate accounting and change-log ID checks.
        dropped = set()
        for row in tables["duplicates.csv"][1]:
            dropped.update(json.loads(row["dropped_source_rows"]))
        if len(dropped) != quality["input_rows"] - quality["output_rows"]:
            failures.append("duplicate dropped-row evidence does not reconcile input/output row counts")
        change_ids = [row["change_id"] for row in tables["change_log.csv"][1]]
        issue_ids = [row["issue_id"] for row in tables["issues.csv"][1]]
        if len(change_ids) != len(set(change_ids)) or len(issue_ids) != len(set(issue_ids)):
            failures.append("nonunique change_id or issue_id")
        # Decision-chain integrity: every change/issue links to an existing decision;
        # every auto_applied decision carries an authority; the review queue covers
        # exactly the needs_review/blocked issues.
        decision_ids = {row["decision_id"] for row in tables["decisions.csv"][1]}
        for row in tables["change_log.csv"][1]:
            for token in row.get("decision_id", "").split(";"):
                if token and token not in decision_ids:
                    failures.append(f"change {row['change_id']} links unknown decision {token}")
        for row in tables["issues.csv"][1]:
            if row.get("decision_id") not in decision_ids:
                failures.append(f"issue {row['issue_id']} links unknown decision {row.get('decision_id')!r}")
        for row in tables["decisions.csv"][1]:
            if row["resolution_class"] == "auto_applied" and not row["authority"].strip():
                failures.append(f"auto_applied decision {row['decision_id']} lacks authority")
        review_required = {row["issue_id"] for row in tables["issues.csv"][1] if row.get("resolution_class") in {"needs_review", "blocked"}}
        review_present = {row["issue_id"] for row in tables["review_queue.csv"][1]}
        if review_required != review_present:
            failures.append(f"review_queue does not cover exactly the needs_review/blocked issues; missing={sorted(review_required - review_present)}, extra={sorted(review_present - review_required)}")
        # Optional report artifacts must reconcile with the actual change log.
        if (output / "before_after.csv").is_file():
            _, ba_rows = read_csv(output / "before_after.csv")
            changed_actual = {}
            for row in tables["change_log.csv"][1]:
                if row["field"] != "*":
                    changed_actual.setdefault(row["field"], set()).add(row["source_row"])
            for row in ba_rows:
                if int(row["changed_rows"]) != len(changed_actual.get(row["field"], set())):
                    failures.append(f"before_after changed_rows mismatch for field {row['field']}")
        if (output / "cleaning_report.md").is_file() and not (output / "cleaning_report.md").read_text(encoding="utf-8").strip():
            failures.append("cleaning_report.md is empty")
        severity = Counter(row["severity"] for row in tables["issues.csv"][1])
        expected_status = "completed_with_errors" if severity["error"] else ("completed_with_warnings" if severity["warning"] else "completed")
        if result.get("status") != expected_status:
            failures.append(f"result status {result.get('status')!r} inconsistent with issues; expected {expected_status!r}")
        if args.fail_on_severity == "error" and severity["error"]:
            failures.append(f"error-severity QC issues present: {severity['error']}")
        if args.fail_on_severity == "warning" and (severity["warning"] or severity["error"]):
            failures.append(f"warning/error QC issues present: {severity['warning']}/{severity['error']}")
    except (OSError, ValueError, KeyError, json.JSONDecodeError, csv.Error, RuntimeError) as exc:
        print(f"ERROR: validator could not complete: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: unexpected validator failure: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if failures:
        for failure in failures:
            print("FAIL", failure)
        print(f"VALIDATION_FAILED: {len(failures)} problem(s)")
        return 1
    print(json.dumps({"status": "valid", "output_dir": str(output), "output_rows": quality["output_rows"], "issues": quality["issue_count"], "raw_preservation_checked": bool(args.input)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
