#!/usr/bin/env python3
"""Deterministic self-test for research-data-visualization.

Run from anywhere: python3 tests/selftest.py
Requires matplotlib/pandas/numpy (the CLI's documented dependencies).
Uses only the explicitly synthetic assets; contains no official case data or answers.
Exit 0: all checks passed; 1: at least one check failed; 2: test harness failure.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
RESULTS: list[tuple[str, bool]] = []


def check(name: str, condition: bool) -> None:
    RESULTS.append((name, bool(condition)))
    print(("PASS " if condition else "FAIL ") + name)


def run(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "plot.py"), *map(str, args)],
                          capture_output=True, text=True, env=ENV)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    csv_path = ROOT / "assets" / "synthetic_measurements.csv"
    journal_spec = ROOT / "assets" / "plot-spec.journal.example.json"
    with tempfile.TemporaryDirectory(prefix="rdv-selftest-") as tmp:
        tmp = Path(tmp)
        out = tmp / "journal"
        proc = run("--input", csv_path, "--spec", journal_spec, "--output-dir", out, "--case-id", "selftest")
        check("journal-preset run exits 0", proc.returncode == 0)
        if proc.returncode != 0:
            print(proc.stderr)
            return 2
        validation = json.loads((out / "validation.json").read_text(encoding="utf-8"))
        check("all technical checks pass", all(validation["checks"].values()))
        check("PNG raster is 300 dpi at 183 mm width", validation["artifacts"]["png"]["dpi"] == 300
              and abs(validation["artifacts"]["png"]["pixel_shape"][1] - round(183 / 25.4 * 300)) <= 2)
        check("typography audit measured real artists", validation["typography"]["min_rendered_font_pt"] >= 5.0
              and validation["typography"]["text_artists_measured"] > 0)
        check("grayscale proof exported", (out / "figure_grayscale.png").is_file()
              and validation["accessibility"]["grayscale_preview"] == "figure_grayscale.png")
        check("SVG keeps editable text, no embedded raster", validation["checks"]["svg_text_remains_text"]
              and validation["artifacts"]["svg"]["embedded_images"] == 0)
        check("PDF embeds TrueType (fonttype 42)", validation["font"]["pdf_fonttype"] == 42)
        caption = (out / "caption.md").read_text(encoding="utf-8")
        check("caption labels synthetic example and canvas", "SYNTHETIC" in caption and "nature_double" in caption)
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        check("result references existing relative artifacts", all((out / rel).is_file() for rel in result["artifacts"].values()))
        # Reproducibility: identical inputs and library versions must give byte-identical figures.
        out2 = tmp / "journal-repeat"
        proc = run("--input", csv_path, "--spec", journal_spec, "--output-dir", out2, "--case-id", "selftest")
        check("rerun exits 0", proc.returncode == 0)
        check("PDF/SVG/PNG byte-identical across runs", all(sha(out / f"figure.{e}") == sha(out2 / f"figure.{e}") for e in ("pdf", "svg", "png")))
        mapping = json.loads((out / "mapping.json").read_text(encoding="utf-8"))
        check("mapping carries mode, selection rationale and encoding explanation", mapping["mode"] == "publication"
              and mapping["selection_rationale"]["chosen_reason"] and mapping["encoding_explanation"])
        # New chart types: heatmap (vector cells) and stacked_bar (composition).
        hm = tmp / "heatmap"
        proc = run("--input", ROOT / "assets/synthetic_matrix.csv", "--spec", ROOT / "assets/plot-spec.heatmap.example.json", "--output-dir", hm, "--case-id", "selftest-hm")
        hv = json.loads((hm / "validation.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("heatmap runs and stays fully vector (no embedded raster)", proc.returncode == 0 and hv.get("artifacts", {}).get("svg", {}).get("embedded_images") == 0 and all(hv.get("checks", {}).values()))
        sb = tmp / "stacked"
        proc = run("--input", ROOT / "assets/synthetic_composition.csv", "--spec", ROOT / "assets/plot-spec.stacked.example.json", "--output-dir", sb, "--case-id", "selftest-sb")
        sv = json.loads((sb / "validation.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("stacked_bar runs with zero baseline and all checks", proc.returncode == 0 and sv.get("checks", {}).get("bar_zero_baseline") and all(sv.get("checks", {}).values()))
        # Analyze-first recommendation.
        rec_dir = tmp / "rec"
        proc = subprocess.run([sys.executable, str(ROOT / "scripts/analyze_and_recommend.py"), "--input", str(ROOT / "assets/synthetic_matrix.csv"),
                               "--output-dir", str(rec_dir), "--purpose", "show the correlation matrix across method-metric pairs", "--case-id", "selftest-rec"],
                              capture_output=True, text=True, env=ENV)
        rec = json.loads((rec_dir / "chart_recommendation.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("analyze-first recommends heatmap with rejections", proc.returncode == 0 and rec.get("recommended_chart") == "heatmap" and rec.get("rejected") and (rec_dir / "recommended_spec.json").is_file())
        # Reproducible plotting kit.
        gen = subprocess.run([sys.executable, str(ROOT / "scripts/gen_replay.py"), "--output-dir", str(hm)], capture_output=True, text=True, env=ENV)
        rep = subprocess.run([sys.executable, str(hm / "reproduce_figure.py"), "--input", str(ROOT / "assets/synthetic_matrix.csv"),
                              "--plot-script", str(ROOT / "scripts/plot.py"), "--output-dir", str(tmp / "hm-replay")],
                             capture_output=True, text=True, env=ENV) if gen.returncode == 0 else None
        rep_report = json.loads((tmp / "hm-replay" / "replay_report.json").read_text(encoding="utf-8")) if rep and rep.returncode == 0 else {}
        check("reproduce_figure regenerates byte-identical figures", gen.returncode == 0 and rep_report.get("verified") is True and len(rep_report.get("checks", {})) == 6)
        # Exploratory mode: labeled, floors not enforced, still honest success.
        espec = json.loads(journal_spec.read_text(encoding="utf-8"))
        espec["mode"] = "exploratory"
        espec.pop("selection_rationale", None)
        ep = tmp / "exploratory.json"; ep.write_text(json.dumps(espec), encoding="utf-8")
        eo = tmp / "exploratory-out"
        proc = run("--input", csv_path, "--spec", ep, "--output-dir", eo, "--case-id", "selftest-exp")
        ecap = (eo / "caption.md").read_text(encoding="utf-8") if proc.returncode == 0 else ""
        ev = json.loads((eo / "validation.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {}
        check("exploratory mode labeled and floors not enforced", proc.returncode == 0 and "EXPLORATORY" in ecap
              and ev.get("mode") == "exploratory" and "min_font_pt_floor" not in ev.get("checks", {}))
        # Failure case 1: log scale with an observed zero must fail loudly, not drop the zero.
        spec = json.loads(journal_spec.read_text(encoding="utf-8"))
        spec["axes"]["y_scale"] = "log"
        log_spec = tmp / "log.json"
        log_spec.write_text(json.dumps(spec), encoding="utf-8")
        proc = run("--input", csv_path, "--spec", log_spec, "--output-dir", tmp / "log-out", "--case-id", "selftest-log")
        check("zero on log scale exits 2", proc.returncode == 2 and "zero" in proc.stderr.lower())
        # Failure case 2: journal preset and explicit figsize conflict.
        spec = json.loads(journal_spec.read_text(encoding="utf-8"))
        spec["figsize"] = [10, 4]
        conflict = tmp / "conflict.json"
        conflict.write_text(json.dumps(spec), encoding="utf-8")
        proc = run("--input", csv_path, "--spec", conflict, "--output-dir", tmp / "conflict-out", "--case-id", "selftest-conflict")
        check("journal+figsize conflict exits 2", proc.returncode == 2)
        # Failure case 3: impossible typography floor must fail the audit, not pass silently.
        spec = json.loads(journal_spec.read_text(encoding="utf-8"))
        spec["export"]["min_font_pt"] = 30
        floor = tmp / "floor.json"
        floor.write_text(json.dumps(spec), encoding="utf-8")
        proc = run("--input", csv_path, "--spec", floor, "--output-dir", tmp / "floor-out", "--case-id", "selftest-floor")
        check("typography floor violation exits 2", proc.returncode == 2 and "typography" in proc.stderr.lower())
        # Failure case 4: unsupported chart type.
        spec = json.loads(journal_spec.read_text(encoding="utf-8"))
        spec["chart"] = "pie"
        pie = tmp / "pie.json"
        pie.write_text(json.dumps(spec), encoding="utf-8")
        proc = run("--input", csv_path, "--spec", pie, "--output-dir", tmp / "pie-out", "--case-id", "selftest-pie")
        check("unsupported chart exits 2", proc.returncode == 2)
        # Failure case 5: publication mode without selection_rationale must fail.
        spec = json.loads(journal_spec.read_text(encoding="utf-8"))
        spec.pop("selection_rationale", None)
        nr = tmp / "norationale.json"; nr.write_text(json.dumps(spec), encoding="utf-8")
        proc = run("--input", csv_path, "--spec", nr, "--output-dir", tmp / "nr-out", "--case-id", "selftest-nr")
        check("publication without selection_rationale exits 2", proc.returncode == 2)
        # Failure case 6: duplicated heatmap cell must fail, not silently aggregate.
        dup_csv = tmp / "dup.csv"
        dup_csv.write_text("method,metric,r\nA,m1,0.5\nA,m1,0.7\n", encoding="utf-8")
        dspec = json.loads((ROOT / "assets/plot-spec.heatmap.example.json").read_text(encoding="utf-8"))
        dp = tmp / "dup.json"; dp.write_text(json.dumps(dspec), encoding="utf-8")
        proc = run("--input", dup_csv, "--spec", dp, "--output-dir", tmp / "dup-out", "--case-id", "selftest-dup")
        check("duplicated heatmap cell exits 2", proc.returncode == 2 and "duplicated" in proc.stderr)
        # Failure case 7: negative stacked part must fail.
        neg_csv = tmp / "neg.csv"
        neg_csv.write_text("site,part,percent\ns1,a,60\ns1,b,-10\n", encoding="utf-8")
        ns = tmp / "neg.json"; ns.write_text(json.dumps(json.loads((ROOT / "assets/plot-spec.stacked.example.json").read_text(encoding="utf-8"))), encoding="utf-8")
        proc = run("--input", neg_csv, "--spec", ns, "--output-dir", tmp / "neg-out", "--case-id", "selftest-neg")
        check("negative stacked part exits 2", proc.returncode == 2)
        # Failure case 8: geographic purpose is declared outside the CLI, not fabricated.
        geo = subprocess.run([sys.executable, str(ROOT / "scripts/analyze_and_recommend.py"), "--input", str(csv_path),
                              "--output-dir", str(tmp / "geo"), "--purpose", "plot a geographic map of sites", "--case-id", "selftest-geo"],
                             capture_output=True, text=True, env=ENV)
        geo_rec = json.loads((tmp / "geo" / "chart_recommendation.json").read_text(encoding="utf-8")) if geo.returncode == 0 else {}
        check("geographic purpose returns no CLI chart (boundary declared)", geo.returncode == 0 and geo_rec.get("recommended_chart") is None)
    failed = [name for name, ok_flag in RESULTS if not ok_flag]
    print(json.dumps({"checks": len(RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
