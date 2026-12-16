#!/usr/bin/env python3
"""Analyze data structure FIRST, then recommend a chart with rationale and rejections.

Profiles variable types/distributions (observe-only), applies a documented
purpose+structure decision table, and emits chart_recommendation.json/.md plus a
recommended_spec.json skeleton (purpose and selection_rationale pre-filled).
The recommendation is a proposal: the agent must verify it against the dictionary
and research question before plotting. Requires pandas/numpy (skill dependencies).
Exit 0: recommendation written; 2: input/structure failure; 3: unexpected.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd

MISSING_DEFAULT = ["", "NA", "ND", "<LOD"]

REJECTIONS = {
    "scatter": [{"chart": "pie", "reason": "no part-of-whole; angle/area are low-accuracy encodings"},
                {"chart": "bar", "reason": "bars imply discrete categories, not a continuous x/y relationship"}],
    "line": [{"chart": "bar", "reason": "bars break continuity and imply independent categories for an ordered trajectory"},
             {"chart": "pie", "reason": "no part-of-whole over time"}],
    "bar": [{"chart": "pie", "reason": "angle/area compare categories worse than zero-baseline length"},
            {"chart": "line", "reason": "categories are unordered; connecting them implies a trajectory"}],
    "box": [{"chart": "bar", "reason": "mean bars hide distribution shape, multimodality and outliers"},
            {"chart": "pie", "reason": "no part-of-whole in a distribution"}],
    "histogram": [{"chart": "pie", "reason": "bins are not parts of a meaningful whole"},
                  {"chart": "line", "reason": "bin counts are not an ordered trajectory"}],
    "heatmap": [{"chart": "scatter", "reason": "cells are a row-column matrix, not a continuous relationship"},
                {"chart": "bar", "reason": "would lose the two-way matrix structure"}],
    "stacked_bar": [{"chart": "pie", "reason": "angle/area are low-accuracy and cross-group comparison is poor"},
                    {"chart": "bar", "reason": "grouped bars do not show the part-of-whole constraint"}],
}


def profile_column(series: pd.Series, missing_tokens):
    raw = series.astype("string")
    stripped = raw.str.strip()
    blank = stripped.isin(missing_tokens) | raw.isna()
    nums = pd.to_numeric(stripped.where(~blank), errors="coerce")
    numeric_rate = float(nums.notna().mean()) if len(nums) else 0.0
    info = {"cells": int(len(raw)), "blank_rate": round(float(blank.mean()), 6) if len(raw) else None,
            "distinct_count": int(raw.nunique(dropna=True)), "numeric_parse_rate": round(numeric_rate, 6),
            "inferred_type": "numeric" if numeric_rate >= 0.9 else ("categorical" if raw.nunique(dropna=True) <= max(12, 0.2 * len(raw)) else "text/high-cardinality")}
    if numeric_rate >= 0.9:
        vals = nums.dropna().to_numpy(float)
        if len(vals):
            info["numeric_summary_descriptive"] = {"n": int(len(vals)), "min": float(vals.min()),
                "q1": float(np.quantile(vals, 0.25)), "median": float(np.median(vals)),
                "q3": float(np.quantile(vals, 0.75)), "max": float(vals.max()),
                "zero_count": int((vals == 0).sum()), "negative_count": int((vals < 0).sum())}
    return info


def recommend(purpose: str, profile: dict, hints: dict):
    p = purpose.lower()
    numeric = [c for c, i in profile.items() if i["inferred_type"] == "numeric"]
    categorical = [c for c, i in profile.items() if i["inferred_type"] == "categorical"]
    x, y, group, panel = hints.get("x"), hints.get("y"), hints.get("group"), hints.get("panel")
    has = lambda kw: any(k in p for k in kw)
    if has(["地理", "地图", "geograph", "map", "spatial map"]):
        return None, "Geographic mapping requires basemap/geometry assets outside this CLI; use the reviewed custom-script path with licensed map data, never a fabricated map.", []
    if has(["相关矩阵", "correlation matrix", "heatmap", "热图", "matrix of", "agreement matrix"]):
        return "heatmap", "One value per row-column pair; position encodes identity and annotated luminance-varying color encodes value.", numeric + categorical
    if has(["组成", "占比", "part-of-whole", "composition", "percentage of", "fraction of", "share of"]):
        return "stacked_bar", "Part-of-whole with explicit totals; stacked lengths from zero keep comparisons accurate.", numeric + categorical
    if has(["趋势", "时间序列", "trajectory", "trend", "over time", "time course", "随时间"]):
        return "line", "Ordered trajectory; position + connecting line broken at recorded gaps.", numeric + categorical
    if has(["分布", "distribution", "spread", "histogram", "直方"]):
        if categorical or group:
            return "box", "Distribution across categories; quartile positions with actual points and n.", numeric + categorical
        return "histogram", "Single-numeric distribution; frequency length with explicit bins.", numeric
    if has(["对比", "比较", "comparison", "difference", "group mean", "组间"]):
        return "bar", "Category comparison; zero-baseline length with n and a defined uncertainty.", numeric + categorical
    if has(["相关", "关系", "correlat", "relationship", "association", "scatter"]):
        return "scatter", "Two-numeric relationship; position on both axes is the highest-accuracy encoding.", numeric
    # Structure fallback when purpose is generic.
    if len(numeric) >= 2:
        return "scatter", "Two or more numeric variables with no stated narrower purpose; relationship inspection via position.", numeric
    if numeric and categorical:
        return "box", "Numeric outcome across categories; distribution-preserving comparison.", numeric + categorical
    if numeric:
        return "histogram", "Single numeric variable; distribution via explicit bins.", numeric
    return None, "No numeric variable detected; cannot recommend a quantitative chart without clarifying the outcome.", []


def main(argv=None):
    parser = argparse.ArgumentParser(description="Profile then recommend a chart with rationale; observe-only.")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--purpose", help="the research question / what the figure must show")
    parser.add_argument("--purpose-from-spec", type=Path, help="read purpose from a chart spec JSON instead of --purpose")
    parser.add_argument("--x"); parser.add_argument("--y"); parser.add_argument("--group"); parser.add_argument("--panel")
    parser.add_argument("--query"); parser.add_argument("--table")
    parser.add_argument("--case-id", default=None)
    args = parser.parse_args(argv)
    try:
        purpose = args.purpose
        if args.purpose_from_spec:
            purpose = json.loads(args.purpose_from_spec.read_text(encoding="utf-8")).get("purpose")
        if not purpose or not str(purpose).strip():
            raise ValueError("provide --purpose or --purpose-from-spec with a nonempty purpose")
        args.purpose = str(purpose)
        path = args.input.resolve(strict=True)
        if path.suffix.lower() == ".csv":
            df = pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False)
        elif path.suffix.lower() in {".sqlite", ".sqlite3", ".db"}:
            if bool(args.query) == bool(args.table):
                raise ValueError("SQLite requires exactly one of --query or --table")
            query = args.query or f'SELECT * FROM "{args.table}"'
            con = sqlite3.connect("file:" + quote(str(path), safe="/") + "?mode=ro", uri=True)
            try:
                df = pd.read_sql_query(query, con)
            finally:
                con.close()
            df = df.astype(str)
        else:
            raise ValueError("input must be .csv or SQLite")
        if df.empty:
            raise ValueError("source returned zero rows")
        profile = {c: profile_column(df[c], MISSING_DEFAULT) for c in df.columns}
        hints = {"x": args.x, "y": args.y, "group": args.group, "panel": args.panel}
        chart, reason, candidates = recommend(args.purpose, profile, hints)
        rejected = REJECTIONS.get(chart, []) if chart else []
        rec = {"case_id": args.case_id, "purpose": args.purpose, "input_sha256": __import__("hashlib").sha256(path.read_bytes()).hexdigest(),
               "rows": int(len(df)), "columns_profiled": profile,
               "recommended_chart": chart, "chosen_reason": reason,
               "rejected": rejected, "candidate_fields": candidates, "hints": hints,
               "policy": "proposal only; verify against the dictionary and research question before plotting; geographic mapping is outside the CLI"}
        skeleton = None
        if chart:
            skeleton = {"chart": chart, "mode": "publication", "purpose": args.purpose,
                        "selection_rationale": {"chosen_reason": reason, "rejected": rejected},
                        "fields": {k: v for k, v in hints.items() if v},
                        "axes": {"x_label": "REPLACE", "x_unit": "REPLACE", "y_label": "REPLACE", "y_unit": "REPLACE", "x_scale": "linear", "y_scale": "linear"},
                        "title": "REPLACE"}
            if chart == "heatmap":
                skeleton["heatmap"] = {"row_field": "REPLACE_ROW_CATEGORY"}
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / "chart_recommendation.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if skeleton:
            (args.output_dir / "recommended_spec.json").write_text(json.dumps(skeleton, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        lines = [f"# Chart recommendation (analyze-first)", "", f"Purpose: {args.purpose}", "",
                 f"Recommended: **{chart or 'NONE'}** — {reason}", ""]
        if rejected:
            lines += ["Rejected alternatives:"] + [f"- {r['chart']}: {r['reason']}" for r in rejected] + [""]
        lines += ["| column | inferred type | numeric parse% | blank% | distinct |", "|---|---|---|---|---|"]
        for c, i in profile.items():
            lines.append(f"| {c} | {i['inferred_type']} | {i['numeric_parse_rate']} | {i['blank_rate']} | {i['distinct_count']} |")
        lines += ["", "This is a proposal from a documented purpose+structure decision table; confirm variable semantics, units and the research question before plotting. recommended_spec.json is a skeleton to complete, not a final spec."]
        (args.output_dir / "chart_recommendation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(json.dumps({"recommended_chart": chart, "reason": reason, "output_dir": str(args.output_dir)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: unexpected: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
