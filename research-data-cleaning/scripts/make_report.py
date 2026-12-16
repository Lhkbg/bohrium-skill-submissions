#!/usr/bin/env python3
"""P4 structured cleaning report: problem finding -> decision -> impact assessment.

Reads only actual exported artifacts; every number is recomputed from the exported
tables and must equal quality_report.json (independent reconciliation gate).
Produces cleaning_report.md and before_after.csv. Standard library only.
Exit 0: report written and reconciled; 1: reconciliation failure; 2: cannot run.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.dont_write_bytecode = True


def load_engine():
    path = Path(__file__).with_name("clean_csv.py")
    spec = importlib.util.spec_from_file_location("rdc_engine_for_report", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Generate the audited cleaning report from actual outputs; numbers must reconcile.")
    parser.add_argument("--output-dir", required=True, type=Path, help="directory containing the cleaner's exported artifacts")
    parser.add_argument("--profile", type=Path, help="optional profile.json to cite as pre-cleaning evidence")
    args = parser.parse_args(argv)
    engine = load_engine()
    out = args.output_dir
    try:
        cleaned = engine.read_csv_dicts(out / "cleaned.csv")
        observations = engine.read_csv_dicts(out / "observations.csv")
        changes = engine.read_csv_dicts(out / "change_log.csv")
        issues = engine.read_csv_dicts(out / "issues.csv")
        decisions = engine.read_csv_dicts(out / "decisions.csv")
        queue = engine.read_csv_dicts(out / "review_queue.csv")
        quality = json.loads((out / "quality_report.json").read_text(encoding="utf-8"))
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError) as exc:
        print(f"ERROR: cannot read exported artifacts: {exc}", file=sys.stderr)
        return 2
    input_rows = quality["input_rows"]
    recomputed = engine.compute_quality(out, input_rows)
    if recomputed != quality:
        differing = [k for k in sorted(set(recomputed) | set(quality)) if recomputed.get(k) != quality.get(k)]
        print(f"RECONCILIATION_FAILED: quality_report differs from recomputation; keys: {differing}", file=sys.stderr)
        return 1
    decision_by_id = {d["decision_id"]: d for d in decisions}
    # Per-field before/after from the actual change log and observations.
    changed_rows_by_field = defaultdict(set)
    for change in changes:
        if change["field"] != "*":
            changed_rows_by_field[change["field"]].add(change["source_row"])
    ba_fields = ["field", "input_rows", "changed_rows", "changed_ratio", "status_counts_json", "example_raw", "example_cleaned", "actions_json"]
    ba_rows = []
    fields = sorted({o["field"] for o in observations})
    for name in fields:
        obs = [o for o in observations if o["field"] == name]
        statuses = Counter(o["cleaned_status"] for o in obs if o["retained"] == "true")
        example = next((o for o in obs if o["raw_value"] != o["cleaned_value"]), obs[0] if obs else None)
        actions = Counter(t for c in changes if c["field"] == name for t in c["change_type"].split(";") if t)
        changed = len(changed_rows_by_field.get(name, set()))
        ba_rows.append({"field": name, "input_rows": input_rows, "changed_rows": changed,
                        "changed_ratio": round(changed / input_rows, 6) if input_rows else "",
                        "status_counts_json": json.dumps(dict(sorted(statuses.items())), ensure_ascii=False),
                        "example_raw": example["raw_value"] if example else "", "example_cleaned": example["cleaned_value"] if example else "",
                        "actions_json": json.dumps(dict(sorted(actions.items())), ensure_ascii=False)})
    engine.write_csv(out / "before_after.csv", ba_fields, ba_rows)
    # Group issues by decision for the problem -> decision -> impact narrative.
    issues_by_decision = defaultdict(list)
    for issue in issues:
        issues_by_decision[issue["decision_id"]].append(issue)
    profile_cite = ""
    if args.profile and args.profile.is_file():
        profile = json.loads(args.profile.read_text(encoding="utf-8"))
        profile_cite = f" Pre-cleaning evidence: profile.json sha256 `{engine.sha256_file(args.profile)[:16]}…` ({profile['input']['rows']} rows profiled, observe-only)."
    lines = [
        "# Cleaning report: problem finding → decision → impact", "",
        f"Case `{manifest.get('case_id')}`. Input `{Path(manifest['input']['path']).name}` sha256 `{manifest['input']['sha256']}`; rules sha256 `{manifest['rules']['sha256']}`; engine sha256 `{manifest['software']['script_sha256'][:16]}…`.{profile_cite}",
        f"Rows: input {input_rows}, retained output {quality['output_rows']}, removed conflict-free duplicates {quality['removed_duplicate_rows']}. Changes: {quality['change_count']}. Issues: {quality['issue_count']} "
        f"(auto_applied {quality['issue_resolution_class_counts']['auto_applied']}, needs_review {quality['issue_resolution_class_counts']['needs_review']}, blocked {quality['issue_resolution_class_counts']['blocked']}).",
        f"All ratios use input rows ({input_rows}) as denominator unless stated. Every number below is recomputed from the exported tables and reconciled with quality_report.json.", "",
        "## 1. Problem finding", "",
        "| code | count | severity | resolution class |", "|---|---|---|---|",
    ]
    code_counts = Counter(i["code"] for i in issues)
    for code, count in sorted(code_counts.items()):
        sample = next(i for i in issues if i["code"] == code)
        lines.append(f"| {code} | {count} | {sample['severity']} | {sample['resolution_class']} |")
    lines += ["", "## 2. Processing decisions (authority chain)", "",
              "Each decision links workorder/dictionary authority → decision_id → change_log/issue records → cells. Synthesized defaults cite the hashed rules file and the documented default triage policy.", ""]
    for decision in decisions:
        did = decision["decision_id"]
        linked = issues_by_decision.get(did, [])
        linked_changes = [c for c in changes if did in c["decision_id"].split(";")]
        rows_affected = sorted({c["source_row"] for c in linked_changes if c["source_row"]})
        lines += [f"### {did} ({decision['origin']}, {decision['resolution_class']})", "",
                  f"- Problem: {decision['problem']}",
                  f"- Action: {decision['action']}",
                  f"- Authority: {decision['authority']} (type: {decision['authority_type']})",
                  f"- Evidence refs: {decision['evidence_refs_json']}",
                  f"- Impact: {len(linked_changes)} change records on {len(rows_affected)} source rows; {len(linked)} issue records.", ""]
    lines += ["## 3. Impact assessment (per field, before → after)", "",
              "| field | changed rows | ratio | status counts (retained) |", "|---|---|---|---|"]
    for row in ba_rows:
        lines.append(f"| {row['field']} | {row['changed_rows']} | {row['changed_ratio']} | {row['status_counts_json']} |")
    lines += ["", "Full cell-level before/after: observations.csv; every modification with decision linkage: change_log.csv; untouched originals: raw_values.csv.", "",
              "## 4. Human confirmation queue", ""]
    if queue:
        lines += [f"{len(queue)} issue(s) need confirmation; conservative dispositions applied, no semantics guessed.", "",
                  "| queue | issue | code | field/row | conservative action |", "|---|---|---|---|---|"]
        for q in queue:
            lines.append(f"| {q['queue_id']} | {q['issue_id']} | {q['code']} | {q['field'] or q['source_row']} | {q['conservative_action']} |")
    else:
        lines.append("No issues require human confirmation in this run.")
    lines += ["", "## 5. Reproduction", "",
              f"Workorder: {' → '.join(manifest['workorder'])}. One-command rerun: run_all.sh; hash-verified replay: replay_cleaning.py (see manifest.json).",
              "", f"Reconciliation: PASS — report numbers equal independent recomputation from exported artifacts (quality_report.json sha256 `{engine.sha256_file(out / 'quality_report.json')[:16]}…`).",
              "Technical reconciliation is not scientific certification; semantic encoding correctness and source fidelity still require domain review."]
    (out / "cleaning_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"status": "reported", "reconciled": True, "decisions": len(decisions), "review_queue": len(queue), "output_dir": str(out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
