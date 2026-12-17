#!/usr/bin/env python3
"""P5 replay package generator: freeze rules + hashes into a one-command rerun kit.

Reads the run's manifest.json, verifies current artifact hashes, then writes:
- replay_cleaning.py: self-contained rerun that checks input/engine hashes, runs the
  frozen rules, and compares every core artifact byte-for-byte with the first run;
- run_all.sh: profile -> clean -> validate -> report -> replay, one command.
Standard library only. Exit 0: kit written; 1: hash mismatch (refuse to package);
2: cannot run.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True


def load_engine():
    path = Path(__file__).with_name("clean_csv.py")
    spec = importlib.util.spec_from_file_location("rdc_engine_for_replay", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REPLAY_TEMPLATE = '''#!/usr/bin/env python3
"""Generated hash-verified replay of a research-data-cleaning run.

Reruns the frozen rules against the original input and compares every core
artifact with the first run. Path-independent artifacts only; manifest/result
contain absolute provenance paths and are intentionally excluded.
Exit 0: replay verified; 1: mismatch; 2: cannot run.
"""
import hashlib, json, subprocess, sys, tempfile
from pathlib import Path

CASE_ID = {case_id!r}
INPUT_SHA256 = {input_sha!r}
ENGINE_SHA256 = {engine_sha!r}
EXPECTED = {expected!r}
RULES_JSON = {rules_json!r}
CORE = {core!r}

def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()

def main():
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--engine", required=True, type=Path, help="path to clean_csv.py")
    p.add_argument("--output-dir", required=True, type=Path)
    a = p.parse_args()
    report = {{"case_id": CASE_ID, "verified": False, "checks": {{}}, "mismatches": []}}
    try:
        if sha(a.input) != INPUT_SHA256:
            report["mismatches"].append("input sha256 differs from frozen run")
        if sha(a.engine) != ENGINE_SHA256:
            report["mismatches"].append("engine sha256 differs from frozen run")
        if report["mismatches"]:
            raise RuntimeError("; ".join(report["mismatches"]))
        a.output_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "frozen_rules.json"
            # Write the frozen rules as exact UTF-8 bytes: text mode would translate LF to CRLF
            # on Windows, changing the rules sha256 cited in decisions.csv and breaking replay.
            rules.write_bytes(RULES_JSON.encode("utf-8"))
            proc = subprocess.run([sys.executable, str(a.engine), "--input", str(a.input),
                                   "--rules", str(rules), "--output-dir", str(a.output_dir),
                                   "--case-id", CASE_ID], capture_output=True, text=True)
            report["engine_exit"] = proc.returncode
            if proc.returncode not in (0, 5):
                raise RuntimeError(f"engine exit {{proc.returncode}}: {{proc.stderr.strip()}}")
        for name in CORE:
            actual = sha(a.output_dir / name)
            ok = actual == EXPECTED[name]
            report["checks"][name] = ok
            if not ok:
                report["mismatches"].append(f"{{name}}: expected {{EXPECTED[name]}}, got {{actual}}")
        report["verified"] = not report["mismatches"]
    except Exception as exc:
        report["error"] = str(exc)
    (a.output_dir / "replay_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    print(json.dumps({{"verified": report["verified"], "mismatches": report["mismatches"]}}, ensure_ascii=False))
    return 0 if report["verified"] else (1 if report["mismatches"] or report.get("engine_exit") not in (None, 0, 5) else 2)

if __name__ == "__main__":
    sys.exit(main())
'''


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Generate a hash-verified replay kit from a completed cleaning run.")
    parser.add_argument("--output-dir", required=True, type=Path, help="the run directory containing manifest.json and artifacts")
    args = parser.parse_args(argv)
    engine = load_engine()
    out = args.output_dir
    try:
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        rules_path = Path(manifest["rules"]["path"])
        rules_bytes = rules_path.read_bytes()
        if engine.sha256_file(rules_path) != manifest["rules"]["sha256"]:
            print("REFUSED: rules file changed since the run; rerun the cleaner instead of packaging stale rules", file=sys.stderr)
            return 1
        expected = {}
        for name in engine.CORE_FILES:
            actual = engine.sha256_file(out / name)
            if manifest["artifacts"].get(name) != actual:
                print(f"REFUSED: artifact {name} hash differs from manifest; cannot package a tampered run", file=sys.stderr)
                return 1
            expected[name] = actual
        engine_path = Path(__file__).with_name("clean_csv.py").resolve()
        script = REPLAY_TEMPLATE.format(case_id=manifest["case_id"], input_sha=manifest["input"]["sha256"],
                                        engine_sha=manifest["software"]["script_sha256"], expected=expected,
                                        rules_json=rules_bytes.decode("utf-8"), core=list(engine.CORE_FILES))
        (out / "replay_cleaning.py").write_text(script, encoding="utf-8")
        input_path, rules_orig = manifest["input"]["path"], manifest["rules"]["path"]
        scripts_dir = str(Path(__file__).resolve().parent)
        run_all = f"""#!/usr/bin/env bash
# One-command rerun: profile -> clean -> validate -> report -> hash-verified replay.
# Usage: bash run_all.sh [OUT_DIR] [SKILL_SCRIPTS_DIR]
set -euo pipefail
OUT="${{1:-replay_run}}"
SCRIPTS="${{2:-{scripts_dir}}}"
INPUT="{input_path}"
RULES="{rules_orig}"
CASE="{manifest['case_id']}"
mkdir -p "$OUT"
python3 "$SCRIPTS/profile_csv.py" --input "$INPUT" --output-dir "$OUT/profile" --case-id "$CASE"
python3 "$SCRIPTS/clean_csv.py" --input "$INPUT" --rules "$RULES" --output-dir "$OUT" --case-id "$CASE"
python3 "$SCRIPTS/validate_outputs.py" --output-dir "$OUT" --input "$INPUT" --rules "$RULES" --case-id "$CASE"
python3 "$SCRIPTS/make_report.py" --output-dir "$OUT" --profile "$OUT/profile/profile.json"
python3 "$(dirname "$0")/replay_cleaning.py" --input "$INPUT" --engine "$SCRIPTS/clean_csv.py" --output-dir "$OUT/replay_check"
echo "run_all complete: $OUT"
"""
        (out / "run_all.sh").write_bytes(run_all.encode("utf-8"))
        print(json.dumps({"status": "replay_kit_written", "core_artifacts_frozen": len(expected), "output_dir": str(out)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"ERROR: cannot generate replay kit: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
