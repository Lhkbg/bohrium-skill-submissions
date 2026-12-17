#!/usr/bin/env python3
"""Deterministic self-test for research-data-cleaning (standard library only).

Run from anywhere: python3 tests/selftest.py
Uses only the explicitly synthetic assets; contains no official case data or answers.
Exit 0: all checks passed; 1: at least one check failed; 2: test harness failure.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
RESULTS: list[tuple[str, bool]] = []


def check(name: str, condition: bool) -> None:
    RESULTS.append((name, bool(condition)))
    print(("PASS " if condition else "FAIL ") + name)


def run(script: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "scripts" / script), *map(str, args)],
                          capture_output=True, text=True, env=ENV)


def read_csv(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="rdc-selftest-") as tmp:
        tmp = Path(tmp)
        ok = tmp / "ok"
        proc = run("clean_csv.py", "--input", ROOT / "assets/synthetic_input.csv",
                   "--rules", ROOT / "assets/synthetic_rules.json", "--output-dir", ok,
                   "--case-id", "selftest")
        check("synthetic run exits 0", proc.returncode == 0)
        if proc.returncode != 0:
            print(proc.stderr)
            return 2
        cleaned = {row["__source_row"]: row for row in read_csv(ok / "cleaned.csv")}
        check("true zero retained as numeric zero", cleaned["4"]["value"] == "0.0000" and cleaned["4"]["value__qc_status"] == "true_zero")
        check("ND is empty, not zero", cleaned["2"]["value"] == "" and cleaned["2"]["value__qc_status"] == "not_detected")
        check("censored limit kept unrounded and separate", cleaned["3"]["value"] == "" and cleaned["3"]["value__qualifier"] == "<" and cleaned["3"]["value__limit_value"] == "0.000010")
        check("unit conversion mg/kg -> g/kg exact", cleaned["1"]["value"] == "0.0012")
        check("identity unit conversion does not rescale", cleaned["5"]["value"] == "2.0000")
        check("invalid datetime left empty with error status", cleaned["7"]["collected_at"] == "" and cleaned["7"]["collected_at__qc_status"] == "invalid_storage")
        check("datetime normalized to UTC ISO 8601", cleaned["1"]["collected_at"] == "2024-03-01T00:00:00+00:00")
        check("conflict-free exact duplicate collapsed", len(cleaned) == 8 and "6" not in cleaned)
        obs = read_csv(ok / "observations.csv")
        check("every source cell preserved in raw ledger", len(read_csv(ok / "raw_values.csv")) == 9 * 8)
        check("datetime provenance recorded", any(r["field"] == "collected_at" and r["timezone_from"] == "Asia/Shanghai" and r["timezone_to"] == "UTC" for r in obs))
        quality = json.loads((ok / "quality_report.json").read_text(encoding="utf-8"))
        check("IQR diagnostic flags the synthetic outlier only", quality["issue_code_counts"].get("iqr_outlier_flag") == 1)
        check("flagged outlier value retained unchanged", cleaned["9"]["value"] == "50.0000")
        issues = read_csv(ok / "issues.csv")
        check("near duplicate retained with evidence", any(r["code"] == "near_duplicate" for r in issues))
        val = run("validate_outputs.py", "--output-dir", ok, "--input", ROOT / "assets/synthetic_input.csv",
                  "--rules", ROOT / "assets/synthetic_rules.json", "--case-id", "selftest")
        check("validator passes on untouched outputs", val.returncode == 0)
        # P1 profiling: observe-only, precedes rules, input untouched.
        prof = run("profile_csv.py", "--input", ROOT / "assets/synthetic_input.csv", "--output-dir", tmp / "profile", "--case-id", "selftest")
        profile = json.loads((tmp / "profile" / "profile.json").read_text(encoding="utf-8")) if prof.returncode == 0 else {}
        check("profiling exits 0 and is observe-only", prof.returncode == 0 and profile.get("stage") == "P1_profiling"
              and sha256(ROOT / "assets/synthetic_input.csv") == profile["input"]["sha256"])
        check("profile reports numeric evidence and candidate tokens", "numeric_summary_descriptive" in profile["columns"]["result"]
              and "ND" in profile["columns"]["result"]["candidate_censoring_literals"])
        # Decision chain and triage.
        decisions = {r["decision_id"]: r for r in read_csv(ok / "decisions.csv")}
        changes = read_csv(ok / "change_log.csv")
        check("every change links an existing decision", all(all(t in decisions for t in c["decision_id"].split(";") if t) for c in changes))
        check("every auto_applied decision has authority", all(d["authority"].strip() for d in decisions.values() if d["resolution_class"] == "auto_applied"))
        check("explicit workorder decision governs the IQR flag", any(i["code"] == "iqr_outlier_flag" and i["decision_id"] == "D-OUTLIER" and i["resolution_class"] == "needs_review" for i in issues))
        queue = read_csv(ok / "review_queue.csv")
        review_issues = {i["issue_id"] for i in issues if i["resolution_class"] in {"needs_review", "blocked"}}
        check("review queue covers exactly the review issues", review_issues == {q["issue_id"] for q in queue} and len(queue) == 3)
        check("queue entries carry options and conservative action", all(q["options_json"] and q["conservative_action"] for q in queue))
        # Edge cases: unknown unit, conflicting primary key, output contract mapping.
        unit_csv = tmp / "edge_unit.csv"
        unit_csv.write_text("id,val,unit\n1,5.0,mg/kg\n2,7.0,ug/mL\n", encoding="utf-8")
        unit_rules = tmp / "edge_unit_rules.json"
        unit_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "workorder": ["decode", "parse", "normalize", "classify", "convert_units", "precision", "qc", "duplicates", "export"],
            "input": {"encoding": "utf-8", "delimiter": ","},
            "tokens": {"missing_tokens": ["", "NA"]},
            "keys": {"primary": ["id"]},
            "fields": {"id": {"type": "string", "required": True},
                       "val": {"source": "val", "type": "decimal", "unit_field": "unit", "target_unit": "g/kg",
                               "unit_conversions": {"mg/kg": {"factor": "0.000001", "offset": "0"}},
                               "decimal_places": 6, "rounding": "ROUND_HALF_EVEN"}},
            "duplicates": {"retention": "keep_all"},
            "extra_fields": "preserve",
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", unit_csv, "--rules", unit_rules,
                   "--output-dir", tmp / "edge_unit_out", "--case-id", "selftest-unit")
        unit_rows = {r["__source_row"]: r for r in read_csv(tmp / "edge_unit_out" / "cleaned.csv")} if proc.returncode == 0 else {}
        unit_issues = read_csv(tmp / "edge_unit_out" / "issues.csv") if proc.returncode == 0 else []
        unit_result = json.loads((tmp / "edge_unit_out" / "result.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("unknown unit stays empty with needs_review, not guessed",
              proc.returncode == 0 and unit_rows.get("2", {}).get("val") == ""
              and unit_rows.get("2", {}).get("val__qc_status") == "invalid_unit"
              and any(i["code"] == "unknown_unit" and i["resolution_class"] == "needs_review" for i in unit_issues)
              and unit_result.get("status") == "completed_with_errors")
        conf_csv = tmp / "edge_conflict.csv"
        conf_csv.write_text("id,val\n1,1.0\n1,2.0\n", encoding="utf-8")
        conf_rules = tmp / "edge_conflict_rules.json"
        conf_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "workorder": ["decode", "parse", "normalize", "classify", "convert_units", "precision", "qc", "duplicates", "export"],
            "input": {"encoding": "utf-8", "delimiter": ","},
            "tokens": {"missing_tokens": ["", "NA"]},
            "keys": {"primary": ["id"]},
            "fields": {"id": {"type": "string", "required": True},
                       "val": {"source": "val", "type": "decimal", "decimal_places": 2}},
            "duplicates": {"retention": "first"},
            "extra_fields": "preserve",
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", conf_csv, "--rules", conf_rules,
                   "--output-dir", tmp / "edge_conflict_out", "--case-id", "selftest-conflict")
        conf_rows = read_csv(tmp / "edge_conflict_out" / "cleaned.csv") if proc.returncode == 0 else []
        conf_issues = read_csv(tmp / "edge_conflict_out" / "issues.csv") if proc.returncode == 0 else []
        conf_dups = read_csv(tmp / "edge_conflict_out" / "duplicates.csv") if proc.returncode == 0 else []
        check("conflicting key duplicates retained, not silently collapsed",
              proc.returncode == 0 and len(conf_rows) == 2
              and any(i["code"] == "primary_key_conflict" and i["severity"] == "error" for i in conf_issues)
              and any(d.get("conflict_fields") == '["val"]' for d in conf_dups))
        contract_bad = tmp / "contract_missing.json"
        contract_bad.write_text(json.dumps({"fields": ["case_id", "status", "summary", "deliverable_not_present"]}), encoding="utf-8")
        val_bad = run("validate_outputs.py", "--output-dir", ok, "--case-id", "selftest", "--result-contract", contract_bad)
        contract_ok = tmp / "contract_ok.json"
        contract_ok.write_text(json.dumps({"fields": ["case_id", "status", "summary"]}), encoding="utf-8")
        val_ok = run("validate_outputs.py", "--output-dir", ok, "--case-id", "selftest", "--result-contract", contract_ok)
        check("result contract rejects missing fields and accepts present ones",
              val_bad.returncode == 1 and val_ok.returncode == 0)
        # P4 report reconciliation and P5 replay.
        rep = run("make_report.py", "--output-dir", ok, "--profile", tmp / "profile" / "profile.json")
        report_text = (ok / "cleaning_report.md").read_text(encoding="utf-8") if rep.returncode == 0 else ""
        check("report generates and reconciles", rep.returncode == 0 and "Problem finding" in report_text and "Processing decisions" in report_text and "Impact assessment" in report_text)
        val2 = run("validate_outputs.py", "--output-dir", ok, "--case-id", "selftest")
        check("validator accepts report artifacts (before_after reconciles)", val2.returncode == 0)
        gen = run("gen_replay.py", "--output-dir", ok)
        replay = subprocess.run([sys.executable, str(ok / "replay_cleaning.py"), "--input", str(ROOT / "assets/synthetic_input.csv"),
                                 "--engine", str(ROOT / "scripts/clean_csv.py"), "--output-dir", str(tmp / "replay")],
                                capture_output=True, text=True, env=ENV) if gen.returncode == 0 else None
        replay_report = json.loads((tmp / "replay" / "replay_report.json").read_text(encoding="utf-8")) if replay and replay.returncode == 0 else {}
        check("replay kit verifies byte-identical core artifacts", gen.returncode == 0 and replay_report.get("verified") is True and len(replay_report.get("checks", {})) == 9)
        # Failure case 1: malformed rules must fail nonzero, never silently clean.
        bad_rules = tmp / "bad_rules.json"
        bad_rules.write_text('{"schema_version": "9.9"}', encoding="utf-8")
        proc = run("clean_csv.py", "--input", ROOT / "assets/synthetic_input.csv", "--rules", bad_rules,
                   "--output-dir", tmp / "bad", "--case-id", "selftest-bad")
        check("invalid rules exit 2 with failed result", proc.returncode == 2 and json.loads((tmp / "bad" / "result.json").read_text())["status"] == "failed")
        # Failure case 2: tampered cleaned.csv must fail validation (hash gate).
        target = ok / "cleaned.csv"
        target.write_text(target.read_text(encoding="utf-8") + " ", encoding="utf-8")
        val = run("validate_outputs.py", "--output-dir", ok, "--case-id", "selftest")
        check("tampered output fails validator exit 1", val.returncode == 1)
        # Failure case 3: missing input file.
        proc = run("clean_csv.py", "--input", tmp / "absent.csv", "--rules", ROOT / "assets/synthetic_rules.json",
                   "--output-dir", tmp / "absent-out", "--case-id", "selftest-absent")
        check("missing input exits 2", proc.returncode == 2)
        # Failure case 4: naive datetime + target timezone without source zone is ambiguous, not guessed.
        amb_csv = tmp / "amb.csv"
        amb_csv.write_text("id,ts\n1,2024-03-01 08:00\n", encoding="utf-8")
        amb_rules = tmp / "amb_rules.json"
        amb_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "fields": {"id": {"type": "string"},
                       "ts": {"type": "datetime", "datetime_format": "%Y-%m-%d %H:%M", "target_timezone": "UTC"}},
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", amb_csv, "--rules", amb_rules, "--output-dir", tmp / "amb-out", "--case-id", "selftest-amb")
        amb_issues = read_csv(tmp / "amb-out" / "issues.csv") if proc.returncode == 0 else []
        check("ambiguous timezone refused, not guessed", proc.returncode == 0 and any(r["code"] == "ambiguous_timezone" for r in amb_issues))
        # Failure case 5: tampered quality_report must fail report reconciliation.
        tampered = tmp / "tamper-quality"
        subprocess.run(["cp", "-r", str(ok), str(tampered)], check=True)
        qpath = tampered / "quality_report.json"
        quality_bad = json.loads(qpath.read_text(encoding="utf-8"))
        quality_bad["issue_count"] = 999
        qpath.write_text(json.dumps(quality_bad), encoding="utf-8")
        proc = run("make_report.py", "--output-dir", tampered)
        check("tampered quality report fails reconciliation exit 1", proc.returncode == 1)
        # Failure case 6: two equally specific decisions for one code must fail, not silently pick.
        amb_rules = json.loads((ROOT / "assets/synthetic_rules.json").read_text(encoding="utf-8"))
        amb_rules["decisions"]["D-DUP"] = dict(amb_rules["decisions"]["D-OUTLIER"])
        amb_path = tmp / "amb_decisions.json"
        amb_path.write_text(json.dumps(amb_rules), encoding="utf-8")
        proc = run("clean_csv.py", "--input", ROOT / "assets/synthetic_input.csv", "--rules", amb_path, "--output-dir", tmp / "amb-dec-out", "--case-id", "selftest-ambdec")
        check("ambiguous decision linkage exits 2", proc.returncode == 2 and "ambiguous decision" in proc.stderr)
    failed = [name for name, ok_flag in RESULTS if not ok_flag]
    print(json.dumps({"checks": len(RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
