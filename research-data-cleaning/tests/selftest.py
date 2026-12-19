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
        check("true zero retained as numeric zero", cleaned["4"]["value"] == "0" and cleaned["4"]["value__qc_status"] == "true_zero")
        check("ND is empty, not zero", cleaned["2"]["value"] == "" and cleaned["2"]["value__qc_status"] == "not_detected")
        check("censored limit kept unrounded and separate", cleaned["3"]["value"] == "" and cleaned["3"]["value__qualifier"] == "<" and cleaned["3"]["value__limit_value"] == "0.000010")
        check("unit conversion mg/kg -> g/kg keeps all source significant figures", cleaned["1"]["value"] == "0.0012345" and cleaned["1"]["value__exact"] == "0.0012345")
        check("identity unit conversion does not rescale", cleaned["5"]["value"] == "2.000")
        check("invalid datetime left empty with error status", cleaned["7"]["collected_at"] == "" and cleaned["7"]["collected_at__qc_status"] == "invalid_storage")
        check("datetime normalized to UTC ISO 8601", cleaned["1"]["collected_at"] == "2024-03-01T00:00:00+00:00")
        check("conflict-free exact duplicate collapsed", len(cleaned) == 8 and "6" not in cleaned)
        obs = read_csv(ok / "observations.csv")
        check("every source cell preserved in raw ledger", len(read_csv(ok / "raw_values.csv")) == 9 * 8)
        check("datetime provenance recorded", any(r["field"] == "collected_at" and r["timezone_from"] == "Asia/Shanghai" and r["timezone_to"] == "UTC" for r in obs))
        quality = json.loads((ok / "quality_report.json").read_text(encoding="utf-8"))
        check("IQR diagnostic flags the synthetic outlier only", quality["issue_code_counts"].get("iqr_outlier_flag") == 1)
        check("flagged outlier value retained unchanged", cleaned["9"]["value"] == "50.0")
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
                               "unit_conversions": {"mg/kg": {"factor": "0.001", "offset": "0"}},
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
        # v3 edge cases: suspected sentinel, key normalization + most_complete, exclusion, datetime_formats.
        sent_csv = tmp / "sentinel.csv"
        sent_csv.write_text("id,val\n1,-999\n2,5.25\n3,NA\n", encoding="utf-8")
        sent_rules = tmp / "sentinel_rules.json"
        sent_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "workorder": ["decode", "parse", "normalize", "classify", "convert_units", "precision", "qc", "duplicates", "export"],
            "input": {"encoding": "utf-8", "delimiter": ","},
            "keys": {"primary": ["id"]},
            "fields": {"id": {"type": "string", "required": True},
                       "val": {"source": "val", "type": "decimal", "decimal_places": 2}},
            "duplicates": {"retention": "keep_all"},
            "extra_fields": "preserve",
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", sent_csv, "--rules", sent_rules,
                   "--output-dir", tmp / "sent_out", "--case-id", "selftest-sentinel")
        sent_rows = {r["__source_row"]: r for r in read_csv(tmp / "sent_out" / "cleaned.csv")} if proc.returncode == 0 else {}
        sent_issues = read_csv(tmp / "sent_out" / "issues.csv") if proc.returncode == 0 else []
        sent_queue = read_csv(tmp / "sent_out" / "review_queue.csv") if proc.returncode == 0 else []
        check("suspected sentinel -999 left empty and queued, not silently accepted",
              proc.returncode == 0 and sent_rows.get("1", {}).get("val") == ""
              and sent_rows.get("1", {}).get("val__qc_status") == "suspected_sentinel"
              and sent_rows.get("2", {}).get("val") == "5.25"
              and any(i["code"] == "suspected_sentinel" and i["resolution_class"] == "needs_review" for i in sent_issues)
              and any(q["code"] == "suspected_sentinel" for q in sent_queue))
        norm_csv = tmp / "keynorm.csv"
        norm_csv.write_text("id,val,note\n S01 ,1.0,\ns01,1.0,keep-me\n", encoding="utf-8")
        norm_rules = tmp / "keynorm_rules.json"
        norm_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "workorder": ["decode", "parse", "normalize", "classify", "convert_units", "precision", "qc", "duplicates", "export"],
            "input": {"encoding": "utf-8", "delimiter": ","},
            "keys": {"primary": ["id"], "normalize": ["strip", "casefold"]},
            "fields": {"id": {"type": "string", "required": True},
                       "val": {"source": "val", "type": "decimal", "decimal_places": 2},
                       "note": {"type": "string"}},
            "duplicates": {"retention": "most_complete"},
            "extra_fields": "preserve",
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", norm_csv, "--rules", norm_rules,
                   "--output-dir", tmp / "norm_out", "--case-id", "selftest-keynorm")
        norm_rows = read_csv(tmp / "norm_out" / "cleaned.csv") if proc.returncode == 0 else []
        norm_dups = read_csv(tmp / "norm_out" / "duplicates.csv") if proc.returncode == 0 else []
        check("normalized keys dedupe and most_complete keeps the complete row with reason",
              proc.returncode == 0 and len(norm_rows) == 1 and norm_rows[0]["note"] == "keep-me"
              and any(d["kind"] == "primary_exact" and "most_complete" in (d.get("retention_reason") or "") for d in norm_dups))
        range_csv = tmp / "range.csv"
        range_csv.write_text("id,val\n1,12.5\n2,5.0\n", encoding="utf-8")
        range_rules = tmp / "range_rules.json"
        range_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "workorder": ["decode", "parse", "normalize", "classify", "convert_units", "precision", "qc", "duplicates", "export"],
            "input": {"encoding": "utf-8", "delimiter": ","},
            "keys": {"primary": ["id"]},
            "fields": {"id": {"type": "string", "required": True},
                       "val": {"source": "val", "type": "decimal", "decimal_places": 2,
                               "min": "0", "max": "10", "out_of_range_action": "exclude"}},
            "duplicates": {"retention": "keep_all"},
            "extra_fields": "preserve",
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", range_csv, "--rules", range_rules,
                   "--output-dir", tmp / "range_out", "--case-id", "selftest-range")
        range_rows = {r["__source_row"]: r for r in read_csv(tmp / "range_out" / "cleaned.csv")} if proc.returncode == 0 else {}
        range_issues = read_csv(tmp / "range_out" / "issues.csv") if proc.returncode == 0 else []
        check("out_of_range_action=exclude empties only the violating cell and keeps exact evidence",
              proc.returncode == 0 and range_rows.get("1", {}).get("val") == ""
              and range_rows.get("1", {}).get("val__qc_status") == "excluded_physical_violation"
              and range_rows.get("1", {}).get("val__exact") == "12.5"
              and range_rows.get("2", {}).get("val") == "5.00"
              and any(i["code"] == "above_qc_range" for i in range_issues))
        dt_csv = tmp / "dtfmt.csv"
        dt_csv.write_text("id,ts\n1,2024-03-01 08:00\n2,2024/03/02 08:00\n3,bad\n", encoding="utf-8")
        dt_rules = tmp / "dtfmt_rules.json"
        dt_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "workorder": ["decode", "parse", "normalize", "classify", "convert_units", "precision", "qc", "duplicates", "export"],
            "input": {"encoding": "utf-8", "delimiter": ","},
            "keys": {"primary": ["id"]},
            "fields": {"id": {"type": "string", "required": True},
                       "ts": {"source": "ts", "type": "datetime",
                              "datetime_formats": ["%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"],
                              "source_timezone": "UTC", "target_timezone": "UTC"}},
            "duplicates": {"retention": "keep_all"},
            "extra_fields": "preserve",
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", dt_csv, "--rules", dt_rules,
                   "--output-dir", tmp / "dt_out", "--case-id", "selftest-dtfmt")
        dt_rows = {r["__source_row"]: r for r in read_csv(tmp / "dt_out" / "cleaned.csv")} if proc.returncode == 0 else {}
        check("datetime_formats accepts declared alternate formats and rejects undeclared ones",
              proc.returncode == 0 and dt_rows.get("1", {}).get("ts") == "2024-03-01T08:00:00+00:00"
              and dt_rows.get("2", {}).get("ts") == "2024-03-02T08:00:00+00:00"
              and dt_rows.get("3", {}).get("ts") == ""
              and dt_rows.get("3", {}).get("ts__qc_status") == "invalid_storage")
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
        # v3 companions: downstream readiness, alignment, sqlite catalog, authorized imputation, draft rules.
        proc = run("downstream_readiness.py", "--output-dir", ok, "--profile", tmp / "profile" / "profile.json",
                   "--rules", ROOT / "assets/synthetic_rules.json")
        fi = read_csv(ok / "field_issue_list.csv") if proc.returncode == 0 else []
        od = read_csv(ok / "outlier_decisions.csv") if proc.returncode == 0 else []
        ready = json.loads((ok / "downstream_readiness.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("downstream readiness, field issue list, chart hints and outlier triage written",
              proc.returncode == 0 and any(r["field"] == "value" and r["below_limit_n"] == "1" for r in fi)
              and any(r["code"] == "iqr_outlier_flag" for r in od) and "value" in ready.get("fields", {})
              and (ok / "chart_recommendations.csv").is_file() and (ok / "imputation_policy.csv").is_file())
        al_a, al_b = tmp / "align_a.csv", tmp / "align_b.csv"
        al_a.write_text("sample_id,val\n S01 ,1\nS-02,2\n", encoding="utf-8")
        al_b.write_text("sample_id,val\nS01,9\nS03,4\n", encoding="utf-8")
        proc = run("align_tables.py", "--table", f"a={al_a}", "--table", f"b={al_b}", "--key", "sample_id",
                   "--normalize", "strip,casefold", "--out-dir", tmp / "align_out")
        align = json.loads((tmp / "align_out" / "crosstable_alignment.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("multi-table alignment reports shared and orphan keys without merging",
              proc.returncode == 0 and align.get("key_counts", {}).get("in_all_tables") == 1
              and align.get("orphans", {}).get("a", {}).get("orphan_key_count") == 1
              and align.get("orphans", {}).get("b", {}).get("orphan_key_count") == 1)
        import sqlite3
        db = tmp / "cat.sqlite"
        con = sqlite3.connect(str(db))
        con.executescript("CREATE TABLE samples(id TEXT PRIMARY KEY, site TEXT NOT NULL);CREATE TABLE reads(id INTEGER PRIMARY KEY, sample_id TEXT REFERENCES samples(id), value REAL);")
        con.close()
        proc = run("sqlite_catalog.py", "--db", db, "--out-dir", tmp / "dbcat")
        cats = read_csv(tmp / "dbcat" / "db_field_catalog.csv") if proc.returncode == 0 else []
        check("sqlite catalog is read-only and captures columns/foreign keys",
              proc.returncode == 0 and len(cats) == 5 and any(r["foreign_key_ref"] == "samples(id)" for r in cats))
        spec = tmp / "impute_spec.json"
        spec.write_text(json.dumps({"authorization": "selftest synthetic workorder clause", "methods": [{"field": "value", "method": "median"}]}), encoding="utf-8")
        before = sha256(ok / "cleaned.csv")
        proc = run("apply_imputation.py", "--output-dir", ok, "--spec", spec)
        imp_rows = read_csv(ok / "imputed.csv") if proc.returncode == 0 else []
        imp_report = json.loads((ok / "imputation_report.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("authorized imputation writes only derived columns and leaves cleaned.csv untouched",
              proc.returncode == 0 and sha256(ok / "cleaned.csv") == before
              and any(r.get("value__imputation_method") == "median" for r in imp_rows)
              and imp_report.get("seed") is None and imp_report.get("source_sha256") == before)
        proc = run("draft_rules.py", "--profile", tmp / "profile" / "profile.json",
                   "--dictionary", ROOT / "assets/data_dictionary.template.csv", "--output-dir", tmp / "draft")
        draft_meta = json.loads((tmp / "draft" / "draft_rules.meta.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("draft_rules produces a valid starting rules file with confidence and unresolved list",
              proc.returncode == 0 and draft_meta.get("draft_valid_for_engine") is True
              and "value" in draft_meta.get("field_confidence", {}) and isinstance(draft_meta.get("unresolved"), list))
        ua_csv = tmp / "unit_alias.csv"
        ua_csv.write_text("id,val,unit\n1,2.5,\u00b5g/mL\n", encoding="utf-8")
        ua_rules = tmp / "unit_alias_rules.json"
        ua_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "workorder": ["decode", "parse", "normalize", "classify", "convert_units", "precision", "qc", "duplicates", "export"],
            "input": {"encoding": "utf-8", "delimiter": ","},
            "keys": {"primary": ["id"]},
            "fields": {"id": {"type": "string", "required": True},
                       "val": {"source": "val", "type": "decimal", "unit_field": "unit", "target_unit": "mg/mL",
                               "unit_conversions": {"\u03bcg/mL": {"factor": "0.001", "offset": "0"}},
                               "significant_figures": "preserve"}},
            "duplicates": {"retention": "keep_all"},
            "extra_fields": "preserve",
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", ua_csv, "--rules", ua_rules,
                   "--output-dir", tmp / "ua_out", "--case-id", "selftest-unit-alias")
        ua_rows = read_csv(tmp / "ua_out" / "cleaned.csv") if proc.returncode == 0 else []
        check("unit alias folds micro sign to Greek mu and converts exactly",
              proc.returncode == 0 and len(ua_rows) == 1 and ua_rows[0]["val"] == "0.0025"
              and ua_rows[0]["val__qc_status"] == "valid")
        manifest_data = json.loads((ok / "manifest.json").read_text(encoding="utf-8"))
        result_data = json.loads((ok / "result.json").read_text(encoding="utf-8"))
        check("manifest/result record random_seed=null and analysis_include flags invalid rows",
              "random_seed" in manifest_data and manifest_data["random_seed"] is None
              and result_data.get("reproducibility", {}).get("random_seed", "missing") is None
              and any(r["__analysis_include"] == "false" and r["__analysis_reason_code"] == "invalid_storage" for r in cleaned.values()))
        # v3 final hardening: overflow pad warning, special-path SQLite, CJK dict/columns, relative pipeline.
        ragged = tmp / "ragged.csv"
        ragged.write_text("id,val\n1,2,3\n2\n", encoding="utf-8")
        ragged_rules = tmp / "ragged_rules.json"
        ragged_rules.write_text(json.dumps({
            "schema_version": "1.0", "input": {"malformed_rows": "pad"},
            "fields": {"id": {"source": "id", "type": "string"}, "val": {"source": "val", "type": "string"}},
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", ragged, "--rules", ragged_rules,
                   "--output-dir", tmp / "ragged_out", "--case-id", "selftest-ragged")
        ragged_issues = read_csv(tmp / "ragged_out" / "issues.csv") if proc.returncode == 0 else []
        ragged_header = next(csv.reader((tmp / "ragged_out" / "cleaned.csv").open(encoding="utf-8", newline=""))) if proc.returncode == 0 else []
        check("pad mode logs overflow columns as dataset warning and preserves __extra_N",
              proc.returncode == 0 and "__extra_1" in ragged_header
              and any(r["code"] == "malformed_row_padded" and r["scope"] == "dataset" for r in ragged_issues))
        spdir = tmp / "中文 目录 #1"
        spdir.mkdir()
        spdb = spdir / "my db #1.sqlite"
        con = sqlite3.connect(str(spdb))
        con.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, name TEXT)")
        con.commit()
        con.close()
        proc = run("sqlite_catalog.py", "--db", spdb, "--out-dir", tmp / "sp_cat")
        sp_cat = read_csv(tmp / "sp_cat" / "db_field_catalog.csv") if proc.returncode == 0 else []
        notdb = tmp / "notdb.sqlite"
        notdb.write_bytes(b"not a sqlite file " * 8)
        proc_bad = run("sqlite_catalog.py", "--db", notdb, "--out-dir", tmp / "notdb_cat")
        check("sqlite catalog handles spaces/#/CJK paths and rejects non-database files",
              proc.returncode == 0 and any(r["column"] == "name" and r["table"] == "t" for r in sp_cat)
              and proc_bad.returncode == 2 and not (tmp / "notdb_cat" / "db_schema.json").exists())
        cn_dict = tmp / "dict_cn.csv"
        cn_dict.write_text("字段名,输出字段,数据类型,说明,缺失令牌,精度规则,范围,是否必填,主键\n"
                           "result,结果,decimal,汇总值,NA|缺失,保留3位有效数字|ROUND_HALF_UP,-1..5000,否,否\n"
                           "sample_id,编号,字符串,样本编号,NA|缺失,,,是,是\n", encoding="utf-8")
        proc = run("draft_rules.py", "--profile", tmp / "profile" / "profile.json",
                   "--dictionary", cn_dict, "--output-dir", tmp / "draft_cn")
        cn_draft = json.loads((tmp / "draft_cn" / "draft_rules.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        cn_meta = json.loads((tmp / "draft_cn" / "draft_rules.meta.json").read_text(encoding="utf-8")) if (tmp / "draft_cn" / "draft_rules.meta.json").is_file() else {}
        cn_field = (cn_draft.get("fields") or {}).get("结果", {})
        check("draft_rules accepts Chinese dictionary headers and parses 保留3位有效数字/ROUND_HALF_UP",
              proc.returncode == 0 and cn_meta.get("draft_valid_for_engine") is True
              and cn_field.get("significant_figures") == 3 and cn_field.get("rounding") == "ROUND_HALF_UP"
              and cn_field.get("min") == "-1" and cn_field.get("max") == "5000"
              and cn_draft.get("keys", {}).get("primary") == ["编号"])
        cn_name_rules = tmp / "cn_names_rules.json"
        cn_name_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "fields": {"编号": {"source": "sample_id", "type": "string"},
                       "结果": {"source": "result", "type": "decimal", "unit_field": "unit", "target_unit": "g/kg",
                               "unit_conversions": {"mg/kg": {"factor": "0.001", "offset": "0"}},
                               "significant_figures": "preserve"}},
        }, ensure_ascii=False), encoding="utf-8")
        proc = run("clean_csv.py", "--input", ROOT / "assets/synthetic_input.csv", "--rules", cn_name_rules,
                   "--output-dir", tmp / "cn_names_out", "--case-id", "selftest-cn")
        cn_name_rows = read_csv(tmp / "cn_names_out" / "cleaned.csv") if proc.returncode == 0 else []
        check("Unicode output field names work end-to-end",
              proc.returncode == 0 and len(cn_name_rows) == 9 and cn_name_rows[0].get("结果") == "0.0012345"
              and cn_name_rows[0].get("编号") == "S01")
        col_in = tmp / "col_in.csv"
        col_in.write_text("id,raw,val\n1,5,9\n", encoding="utf-8")
        col_rules = tmp / "col_rules.json"
        col_rules.write_text(json.dumps({
            "schema_version": "1.0",
            "fields": {"id": {"source": "id", "type": "string"}, "val": {"source": "raw", "type": "integer"}},
        }), encoding="utf-8")
        proc = run("clean_csv.py", "--input", col_in, "--rules", col_rules,
                   "--output-dir", tmp / "col_out", "--case-id", "selftest-col")
        col_status = json.loads((tmp / "col_out" / "result.json").read_text(encoding="utf-8")).get("status") if (tmp / "col_out" / "result.json").is_file() else None
        check("unmapped column colliding with generated output name is rejected (exit 2)",
              proc.returncode == 2 and "collide" in proc.stderr and col_status == "failed")
        rel_dir = tmp / "rel_run"
        rel_dir.mkdir()
        (rel_dir / "in.csv").write_bytes((ROOT / "assets/synthetic_input.csv").read_bytes())
        (rel_dir / "rules.json").write_bytes((ROOT / "assets/synthetic_rules.json").read_bytes())
        proc = subprocess.run([sys.executable, str(ROOT / "scripts/run_pipeline.py"),
                               "--input", "in.csv", "--rules", "rules.json",
                               "--output-dir", "out", "--work-dir", "work", "--case-id", "selftest-rel"],
                              capture_output=True, text=True, env=ENV, cwd=str(rel_dir))
        rel_summary = json.loads((rel_dir / "out" / "pipeline_summary.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("run_pipeline resolves relative input/output/work paths against invocation cwd with verified replay",
              proc.returncode == 0 and rel_summary.get("returncode") == 0
              and rel_summary.get("replay", {}).get("verified") is True
              and (rel_dir / "out" / "cleaned.csv").is_file() and not (rel_dir / "work" / "out").exists())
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
