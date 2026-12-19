#!/usr/bin/env python3
"""One-command P1->P5 runner for research-data-cleaning (stdlib only).

Runs: profile -> clean -> validate -> downstream readiness -> report -> replay kit (+ replay run).
Paths are resolved from flags (relative paths are resolved against this process's cwd
before children run with cwd=work_dir), environment variables (RDC_INPUT, RDC_RULES,
RDC_OUTPUT, RDC_WORK, RDC_CASE_ID, RDC_CONTRACT) or conventional /input, /app/work,
/app/output locations; helper scripts are located relative to this file, never via cwd.

Exit code: 0 complete; 1 validation/report/replay failed; 2 input/rules/I/O error;
3 unexpected failure; 5 clean finished but error-severity QC issues exist and --fail-on-error.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.dont_write_bytecode = True


def default_input() -> Path | None:
    env = os.environ.get("RDC_INPUT")
    if env:
        return Path(env)
    skip = ("dictionary", "dict", "codebook", "mapping", "lookup", "schema", "template", "readme", "rules", "metadata", "manifest")
    prefer = ("source", "input", "data", "raw", "table", "sample")
    for base in (Path("/input"), Path("/app/input")):
        if base.is_dir():
            csvs = sorted(p for p in base.glob("*.csv") if p.is_file())
            candidates = [p for p in csvs if not any(k in p.stem.casefold() for k in skip)] or csvs
            if not candidates:
                continue
            preferred = [p for p in candidates if any(k in p.stem.casefold() for k in prefer)]
            choice = (preferred or candidates)[0]
            if len(candidates) > 1:
                print(f"NOTE: multiple candidate CSVs in {base}: {[p.name for p in candidates]}; selecting {choice.name}. Pass --input (or RDC_INPUT) to override.", file=sys.stderr)
            return choice
    return None


def default_case_id() -> str:
    env = os.environ.get("RDC_CASE_ID")
    if env:
        return env
    for candidate in (Path("/input/case.json"), Path("/app/input/case.json")):
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict) and data.get("case_id"):
                    return str(data["case_id"])
            except Exception:
                pass
    return "unknown"


def run_step(name: str, cmd: list, cwd: Path) -> dict:
    proc = subprocess.run([sys.executable, *[str(x) for x in cmd]], capture_output=True, text=True, cwd=str(cwd))
    return {"name": name, "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip()[-3000:], "stderr": (proc.stderr or "").strip()[-3000:]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run research-data-cleaning P1->P5 in one call.")
    parser.add_argument("--input", type=Path, default=None, help="source CSV (default: RDC_INPUT or /input/*.csv)")
    parser.add_argument("--rules", type=Path, default=None, help="compiled rules.json (default: RDC_RULES or /app/work/rules.json)")
    parser.add_argument("--output-dir", type=Path, default=None, help="final output directory (default: RDC_OUTPUT or /app/output)")
    parser.add_argument("--work-dir", type=Path, default=None, help="intermediate directory (default: RDC_WORK or /app/work)")
    parser.add_argument("--case-id", default=None, help="exact case_id (default: RDC_CASE_ID or /input/case.json)")
    parser.add_argument("--contract", type=Path, default=None, help="optional contract fields JSON")
    parser.add_argument("--fail-on-error", action="store_true", help="propagate clean_csv exit 5 when error QC remains")
    parser.add_argument("--skip-replay", action="store_true", help="skip gen_replay/replay run (recorded as skipped)")
    parser.add_argument("--no-downstream", action="store_true", help="skip downstream_readiness artifacts")
    args = parser.parse_args(argv)

    input_path = args.input or default_input()
    rules_path = args.rules or (Path(os.environ["RDC_RULES"]) if os.environ.get("RDC_RULES") else Path("/app/work/rules.json"))
    output_dir = args.output_dir or Path(os.environ.get("RDC_OUTPUT") or "/app/output")
    work_dir = args.work_dir or Path(os.environ.get("RDC_WORK") or "/app/work")
    case_id = args.case_id or default_case_id()
    contract = args.contract or (Path(os.environ["RDC_CONTRACT"]) if os.environ.get("RDC_CONTRACT") else None)

    if input_path is None or not Path(input_path).is_file():
        print(f"ERROR: source CSV not found: {input_path!r}; pass --input or set RDC_INPUT", file=sys.stderr)
        return 2
    if not Path(rules_path).is_file():
        print(f"ERROR: rules.json not found: {rules_path}; compile it from profile + dictionary first", file=sys.stderr)
        return 2
    if contract is not None and not Path(contract).is_file():
        print(f"ERROR: contract JSON not found: {contract}", file=sys.stderr)
        return 2
    # Resolve flags relative to the invocation cwd once; every subprocess runs with
    # cwd=work_dir, so passing unresolved relative paths to children would silently
    # redirect inputs/outputs under work_dir.
    try:
        input_path = Path(input_path).resolve(strict=True)
        rules_path = Path(rules_path).resolve(strict=True)
        output_dir = Path(output_dir).resolve()
        work_dir = Path(work_dir).resolve()
        contract = Path(contract).resolve(strict=True) if contract is not None else None
    except OSError as exc:
        print(f"ERROR: cannot resolve path: {exc}", file=sys.stderr)
        return 2
    profile_dir = work_dir / "profile"
    profile_json = profile_dir / "profile.json"
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    # Derived artifacts from a previous run are invalidated by a new run; remove them
    # so a stale authorized imputation is never left beside a fresh cleaned.csv.
    for stale in ("imputed.csv", "imputation_report.json"):
        try:
            (output_dir / stale).unlink()
        except FileNotFoundError:
            pass

    steps = []
    steps.append(run_step("profile", [SCRIPTS / "profile_csv.py", "--input", input_path, "--output-dir", profile_dir, "--case-id", case_id], work_dir))
    if steps[-1]["returncode"] != 0:
        return finish(output_dir, case_id, steps, 2 if steps[-1]["returncode"] == 2 else 3)

    clean_cmd = [SCRIPTS / "clean_csv.py", "--input", input_path, "--rules", rules_path, "--output-dir", output_dir, "--case-id", case_id]
    if args.fail_on_error:
        clean_cmd.append("--fail-on-error")
    steps.append(run_step("clean", clean_cmd, work_dir))
    clean_rc = steps[-1]["returncode"]
    if clean_rc not in (0, 5):
        return finish(output_dir, case_id, steps, 2 if clean_rc == 2 else 3)

    if not args.no_downstream:
        steps.append(run_step("downstream", [SCRIPTS / "downstream_readiness.py", "--output-dir", output_dir,
                                             "--profile", profile_json, "--rules", rules_path], work_dir))

    val_cmd = [SCRIPTS / "validate_outputs.py", "--output-dir", output_dir, "--input", input_path,
               "--rules", rules_path, "--case-id", case_id]
    if contract:
        val_cmd += ["--result-contract", contract]
    if args.fail_on_error:
        val_cmd += ["--fail-on-severity", "error"]
    steps.append(run_step("validate", val_cmd, work_dir))

    steps.append(run_step("report", [SCRIPTS / "make_report.py", "--output-dir", output_dir, "--profile", profile_json], work_dir))

    replay_info = {"skipped": bool(args.skip_replay)}
    if not args.skip_replay:
        gen = run_step("gen_replay", [SCRIPTS / "gen_replay.py", "--output-dir", output_dir], work_dir)
        steps.append(gen)
        replay_dir = work_dir / "replay_check"
        if gen["returncode"] == 0 and (output_dir / "replay_cleaning.py").is_file():
            rep = run_step("replay", [output_dir / "replay_cleaning.py", "--input", input_path,
                                      "--engine", SCRIPTS / "clean_csv.py", "--output-dir", replay_dir], work_dir)
            steps.append(rep)
            report_path = replay_dir / "replay_report.json"
            try:
                replay_info["report"] = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
            except Exception:
                replay_info["report"] = {}
            replay_info["verified"] = bool(replay_info.get("report", {}).get("verified"))
        else:
            replay_info["verified"] = False

    # Return code precedence: clean failure handled above; validate 2 (cannot validate) wins
    # over 1; any advisory/validation/report/replay failure yields 1.
    rc = 0
    val_step = next((s for s in steps if s["name"] == "validate"), None)
    if val_step is not None and val_step["returncode"] == 2:
        rc = 2
    elif any(s["returncode"] != 0 for s in steps if s["name"] in {"validate", "downstream", "report", "gen_replay", "replay"}):
        rc = 1
    if args.fail_on_error and clean_rc == 5:
        rc = 5
    return finish(output_dir, case_id, steps, rc, replay_info)


def finish(output_dir: Path, case_id: str, steps: list, rc: int, replay_info: dict | None = None) -> int:
    summary = {"case_id": case_id, "output_dir": str(output_dir), "returncode": rc,
               "steps": [{"name": s["name"], "returncode": s["returncode"]} for s in steps],
               "replay": replay_info or {"skipped": True}}
    try:
        result = json.loads((output_dir / "result.json").read_text(encoding="utf-8")) if (output_dir / "result.json").is_file() else {}
        summary["status"] = result.get("status")
        summary["summary"] = result.get("summary", {})
    except Exception:
        pass
    try:
        (output_dir / "pipeline_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass
    print(json.dumps(summary, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
