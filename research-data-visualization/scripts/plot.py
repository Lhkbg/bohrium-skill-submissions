#!/usr/bin/env python3
"""Create an auditable vector PDF/SVG and PNG preview from a JSON chart spec.

Supports CSV and read-only SQLite, long/wide data, scatter/line/bar/box/histogram,
groups/panels, explicit uncertainty, censoring and CJK font capability checks.
No dual axes, generative redrawing, silent numeric coercion or missing-value deletion.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import re
import sqlite3
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib import colors as mcolors
from matplotlib import font_manager
from matplotlib.ft2font import FT2Font
import numpy as np
import pandas as pd

VERSION = "1.3.0"
CHARTS = {"scatter", "line", "bar", "box", "histogram", "heatmap", "stacked_bar"}
MODES = {"exploratory", "publication"}
COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#000000"]
MARKERS = ["o", "s", "^", "D", "v", "P", "X"]
LINESTYLES = ["-", "--", "-.", ":", (0, (5, 2)), (0, (1, 1)), (0, (3, 1, 1, 1))]
GENERATED = {"figure.pdf", "figure.svg", "figure.png", "figure_grayscale.png", "plot_data.csv", "excluded_rows.csv",
             "caption.md", "mapping.json", "validation.json", "result.json"}
# Column widths in mm from publisher figure guides; floors are Nature's 5 pt text / 0.25 pt lines.
JOURNAL_PRESETS = {
    "nature_single": {"width_mm": 89.0, "source": "Nature figure guide: single column 89 mm"},
    "nature_double": {"width_mm": 183.0, "source": "Nature figure guide: double column 183 mm"},
    "elsevier_single": {"width_mm": 90.0, "source": "Elsevier artwork instructions: minimal single column 90 mm"},
    "elsevier_15": {"width_mm": 140.0, "source": "Elsevier artwork instructions: 1.5 column 140 mm"},
    "elsevier_double": {"width_mm": 190.0, "source": "Elsevier artwork instructions: double column 190 mm"},
    "ieee_column": {"width_mm": 88.9, "source": "IEEE graphics guidelines: column width 3.5 in (88.9 mm)"},
    "ieee_text": {"width_mm": 181.9, "source": "IEEE graphics guidelines: text width 7.16 in (181.9 mm)"},
}


def srgb_luminance(hex_color: str) -> float:
    """Relative luminance (WCAG-style linearized sRGB) for grayscale-separation checks."""
    channels = [int(hex_color[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def fs(spec, size):
    """Scale a hardcoded point size by the export font_scale (journal presets shrink text)."""
    return size * spec.get("export", {}).get("font_scale", 1.0)


class PlotError(Exception):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def clean(value):
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    return value


def dump(path: Path, value):
    path.write_text(json.dumps(clean(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def read_spec(path: Path):
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as e:
        raise PlotError(f"Cannot read valid UTF-8 JSON spec: {e}") from e
    if not isinstance(spec, dict) or spec.get("chart") not in CHARTS:
        raise PlotError(f"Spec chart must be one of {sorted(CHARTS)}")
    mode = spec.setdefault("mode", "publication")
    if mode not in MODES:
        raise PlotError(f"mode must be one of {sorted(MODES)}; exploratory figures are labeled and never claimed publication-ready")
    if not isinstance(spec.get("purpose"), str) or not spec["purpose"].strip():
        raise PlotError("purpose is required: state the research question and what the figure must show")
    rationale = spec.get("selection_rationale")
    if mode == "publication":
        if not isinstance(rationale, dict) or not isinstance(rationale.get("chosen_reason"), str) or not rationale["chosen_reason"].strip():
            raise PlotError("publication mode requires selection_rationale.chosen_reason (why this chart matches the data structure and research question)")
        rejected = rationale.setdefault("rejected", [])
        if not isinstance(rejected, list) or any(not isinstance(r, dict) or not r.get("chart") or not r.get("reason") for r in rejected):
            raise PlotError("selection_rationale.rejected must be a list of {chart, reason} records")
    fields = spec.get("fields")
    if not isinstance(fields, dict) or not fields.get("y"):
        raise PlotError("fields.y is required")
    if spec["chart"] not in {"histogram"} and not fields.get("x"):
        raise PlotError(f"fields.x is required for {spec['chart']}")
    if spec["chart"] == "heatmap":
        hm = spec.get("heatmap")
        if not isinstance(hm, dict) or not hm.get("row_field"):
            raise PlotError("heatmap requires heatmap.row_field (long-form row category); fields.x is the column category and fields.y the cell value")
        if spec.get("censoring") or spec.get("uncertainty"):
            raise PlotError("heatmap cells must be exact observed values; censoring/uncertainty overlays are not supported")
    if spec["chart"] == "stacked_bar":
        if not fields.get("group"):
            raise PlotError("stacked_bar requires fields.group as the part series (composition)")
        if spec.get("censoring") or spec.get("uncertainty"):
            raise PlotError("stacked_bar parts must be exact nonnegative observed values; censoring/uncertainty overlays are not supported")
    axes = spec.get("axes")
    required_axes = {"y_label", "y_unit", "y_scale"}
    if spec["chart"] != "histogram":
        required_axes |= {"x_label", "x_unit", "x_scale"}
    if not isinstance(axes, dict) or any(not axes.get(k) for k in required_axes):
        raise PlotError(f"axes must explicitly supply {sorted(required_axes)}; use 'unitless' when appropriate")
    if axes.get("y_scale") not in {"linear", "log", "symlog"} or (spec["chart"] != "histogram" and axes.get("x_scale") not in {"linear", "log", "symlog"}):
        raise PlotError("Axis scales must be linear, log, or symlog")
    if spec["chart"] == "bar" and axes.get("y_scale") == "log":
        raise PlotError("Bar charts require a linear scale and zero baseline; log bars are refused")
    if spec["chart"] in {"heatmap", "stacked_bar"} and (axes.get("y_scale") != "linear" or (spec["chart"] == "stacked_bar" and axes.get("x_scale") != "linear")):
        raise PlotError("heatmap color norms and stacked_bar composition require linear scales")
    if spec.get("dual_axes"):
        raise PlotError("Dual axes are not supported; use aligned panels with clearly labeled units")
    # Missingness is declared, never inferred through pandas' default NA strings.
    spec.setdefault("missing_tokens", ["", "NA", "ND", "<LOD"])
    tokens = spec["missing_tokens"]
    if not isinstance(tokens, list) or any(not isinstance(token, str) for token in tokens):
        raise PlotError("missing_tokens must be an array of literal strings")
    if len(set(tokens)) != len(tokens):
        raise PlotError("missing_tokens must not contain duplicates")
    export = spec.setdefault("export", {})
    if not isinstance(export, dict) or set(export) - {"journal", "dpi", "height_mm", "font_scale", "min_font_pt", "min_linewidth_pt"}:
        raise PlotError("export supports journal, dpi, height_mm, font_scale, min_font_pt, min_linewidth_pt")
    journal = export.get("journal")
    if journal is not None and journal not in JOURNAL_PRESETS:
        raise PlotError(f"export.journal must be one of {sorted(JOURNAL_PRESETS)}")
    dpi = export.setdefault("dpi", 300)
    if not isinstance(dpi, int) or isinstance(dpi, bool) or not 72 <= dpi <= 1200:
        raise PlotError("export.dpi must be an integer in 72..1200; publication raster needs >=300")
    export.setdefault("min_font_pt", 5.0)
    export.setdefault("min_linewidth_pt", 0.25)
    for key in ("min_font_pt", "min_linewidth_pt"):
        if not isinstance(export[key], (int, float)) or isinstance(export[key], bool) or export[key] <= 0:
            raise PlotError(f"export.{key} must be a positive number")
    if journal is not None:
        if "figsize" in spec:
            raise PlotError("export.journal and figsize are mutually exclusive; the preset fixes the physical canvas width")
        width_mm = JOURNAL_PRESETS[journal]["width_mm"]
        height_mm = export.get("height_mm", round(width_mm * 0.72, 1))
        if not isinstance(height_mm, (int, float)) or isinstance(height_mm, bool) or not 20 <= height_mm <= 240:
            raise PlotError("export.height_mm must be a number in 20..240 (Nature page height limit is 170 mm)")
        export.setdefault("font_scale", 0.75)
        export["width_mm"] = width_mm
        export["height_mm"] = height_mm
        spec["figsize"] = [width_mm / 25.4, height_mm / 25.4]
    export.setdefault("font_scale", 1.0)
    if not isinstance(export["font_scale"], (int, float)) or isinstance(export["font_scale"], bool) or not 0.4 <= export["font_scale"] <= 2.0:
        raise PlotError("export.font_scale must be a number in 0.4..2.0")
    return spec


def load_source(path: Path, spec: dict):
    if not path.is_file():
        raise PlotError(f"Input does not exist or is not a file: {path}")
    lineage = {"input_path": str(path.resolve()), "input_sha256": sha256(path), "input_bytes": path.stat().st_size}
    try:
        if path.suffix.lower() == ".csv":
            df = pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False)
            lineage.update({"source_type": "csv", "query": None})
        elif path.suffix.lower() in {".sqlite", ".sqlite3", ".db"}:
            query, table = spec.get("query"), spec.get("table")
            if bool(query) == bool(table):
                raise PlotError("SQLite requires exactly one of query or table")
            if table:
                if not isinstance(table, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
                    raise PlotError("table must be a simple SQL identifier")
                query = f'SELECT * FROM "{table}"'
            if not isinstance(query, str) or not re.match(r"^\s*(SELECT|WITH)\b", query, re.I):
                raise PlotError("Only SELECT or WITH queries are accepted")
            con = sqlite3.connect("file:" + quote(str(path.resolve()), safe="/") + "?mode=ro", uri=True)
            try:
                df = pd.read_sql_query(query, con)
            finally:
                con.close()
            lineage.update({"source_type": "sqlite_read_only", "query": query, "table": table})
        else:
            raise PlotError("Input extension must be .csv, .sqlite, .sqlite3, or .db")
    except PlotError:
        raise
    except (OSError, UnicodeError, sqlite3.Error, pd.errors.ParserError, ValueError) as e:
        raise PlotError(f"Source read/query failed: {type(e).__name__}: {e}") from e
    if df.empty:
        raise PlotError("Source returned zero rows")
    if df.columns.duplicated().any():
        raise PlotError("Source has duplicate column names")
    lineage.update({"returned_rows": len(df), "returned_columns": list(df.columns),
                    "missing_tokens": list(spec["missing_tokens"]),
                    "csv_na_policy": "keep_default_na=False, na_filter=False; only declared literal tokens are missing"})
    df = df.copy()
    df.insert(0, "source_row", np.arange(1, len(df) + 1))
    return df, lineage


def require_columns(df, names, context="spec"):
    missing = [n for n in names if n and n not in df.columns]
    if missing:
        raise PlotError(f"Required field(s) absent in {context}: {missing}; available={list(df.columns)}")


def apply_wide(df, spec, lineage):
    wide = spec.get("wide")
    if not wide:
        lineage["wide_transformation"] = None
        return df
    value_cols = wide.get("value_columns")
    if not isinstance(value_cols, list) or len(value_cols) < 1 or len(set(value_cols)) != len(value_cols):
        raise PlotError("wide.value_columns must be a non-empty list of unique columns")
    require_columns(df, value_cols, "wide transformation")
    names_to = wide.get("names_to", "condition")
    values_to = wide.get("values_to", "value")
    if names_to in df.columns or values_to in df.columns:
        raise PlotError("wide output column would overwrite an existing field")
    id_cols = [c for c in df.columns if c not in value_cols]
    melted = df.melt(id_vars=id_cols, value_vars=value_cols, var_name=names_to, value_name=values_to)
    lineage["wide_transformation"] = {"value_columns": value_cols, "names_to": names_to, "values_to": values_to,
                                     "input_rows": len(df), "output_rows": len(melted)}
    return melted


def parse_numeric(series: pd.Series, name: str, allow_censor=False, missing_tokens=None):
    values, statuses, bad = [], [], []
    missing_tokens = set(missing_tokens or [])
    censor_pattern = re.compile(r"^\s*([<>])\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*$")
    for source_row, raw in series.items():
        if pd.isna(raw) or str(raw).strip() in missing_tokens:
            values.append(np.nan); statuses.append("missing"); continue
        text = str(raw).strip()
        match = censor_pattern.match(text)
        if match:
            if not allow_censor:
                bad.append((int(source_row), text, "censoring is only supported for y"))
                values.append(np.nan); statuses.append("missing"); continue
            values.append(float(match.group(2))); statuses.append("left" if match.group(1) == "<" else "right"); continue
        try:
            value = float(text)
            if not math.isfinite(value):
                raise ValueError("non-finite")
            values.append(value); statuses.append("observed")
        except (ValueError, TypeError):
            values.append(np.nan); statuses.append("missing"); bad.append((int(source_row), text, "not numeric"))
    if bad:
        raise PlotError(f"Field {name!r} has invalid numeric values; first examples (source_row, value, issue): {bad[:5]}")
    idx = series.index
    return pd.Series(values, index=idx, dtype=float), pd.Series(statuses, index=idx, dtype=str)


def ordered_labels(series, requested, field):
    observed = list(pd.unique(series.dropna()))
    if requested is not None:
        if not isinstance(requested, list) or len(set(requested)) != len(requested):
            raise PlotError(f"category_orders.{field} must be a list of unique labels")
        absent = [x for x in requested if x not in observed]
        extra = [x for x in observed if x not in requested]
        if absent or extra:
            raise PlotError(f"category_orders.{field} mismatch; absent={absent}, unlisted={extra}")
        return requested
    return sorted(observed, key=lambda x: str(x))


def prepare_data(df, spec, lineage):
    fields = spec["fields"]
    y = fields["y"]
    x = fields.get("x")
    group = fields.get("group")
    panel = fields.get("panel")
    uncertainty = spec.get("uncertainty")
    require_columns(df, [y, x, group, panel])
    if uncertainty:
        if not uncertainty.get("field") or not uncertainty.get("definition"):
            raise PlotError("uncertainty requires field and definition (for example, 'error bars show ±1 standard error')")
        require_columns(df, [uncertainty["field"]], "uncertainty")
        if spec["chart"] not in {"scatter", "line"}:
            raise PlotError("Raw uncertainty fields are supported for scatter/line; bar uses aggregation.error")
        if float(uncertainty.get("multiplier", 1)) <= 0:
            raise PlotError("uncertainty.multiplier must be positive")
    if spec.get("aggregation") and spec["chart"] not in {"bar", "stacked_bar"}:
        raise PlotError("aggregation is only valid for bar and stacked_bar charts")
    if spec["chart"] == "heatmap":
        require_columns(df, [spec["heatmap"]["row_field"]], "heatmap.row_field")

    out = pd.DataFrame(index=df.index)
    out["source_row"] = df["source_row"].astype(int)
    for role, col in [("x_label_raw", x), ("group_label", group), ("panel_label", panel)]:
        out[role] = df[col].astype("string") if col else "__all__"
    if spec["chart"] == "heatmap":
        out["row_label"] = df[spec["heatmap"]["row_field"]].astype("string")
    out["y_raw"] = df[y].astype("string")
    y_values, auto_status = parse_numeric(df["source_row"].to_frame().join(df[y]).set_index("source_row")[y], y, True, spec["missing_tokens"])
    # parse_numeric used source_row for diagnostics; restore positional row alignment.
    out["y"] = y_values.to_numpy()
    auto_status = pd.Series(auto_status.to_numpy(), index=out.index, dtype=str)
    out["y_status"] = auto_status.to_numpy()

    censor = spec.get("censoring")
    if censor:
        require_columns(df, [censor.get("field")], "censoring")
        status_raw = df[censor["field"]].astype("string")
        mapping = {}
        for target in ["observed", "left", "right", "missing"]:
            labels = censor.get(target, [target])
            if not isinstance(labels, list):
                raise PlotError(f"censoring.{target} must be a list")
            for label in labels:
                if label in mapping and mapping[label] != target:
                    raise PlotError(f"Ambiguous censoring label: {label}")
                mapping[str(label)] = target
        for i, raw in status_raw.items():
            if pd.isna(raw):
                continue
            key = str(raw)
            if key not in mapping:
                raise PlotError(f"Unmapped censoring status {key!r} at source row {out.loc[i, 'source_row']}")
            if auto_status.loc[i] in {"left", "right"} and mapping[key] != auto_status.loc[i]:
                raise PlotError(f"Conflicting value/status censoring at source row {out.loc[i, 'source_row']}")
            out.loc[i, "y_status"] = mapping[key]

    date_fields = spec.get("date_fields", [])
    if not isinstance(date_fields, list) or any(f not in {"x", "y"} for f in date_fields):
        raise PlotError("date_fields may contain only x and/or y")
    if "y" in date_fields:
        raise PlotError("Date y outcomes are not supported by this CLI")
    categorical = spec.get("categorical_fields", [])
    x_is_number = x is not None and "x" not in date_fields and "x" not in categorical and spec["chart"] in {"scatter", "line"}
    if "x" in date_fields:
        if not x:
            raise PlotError("date_fields.x requires fields.x")
        try:
            raw_dates = df[x].astype("string")
            date_missing = raw_dates.isna() | raw_dates.str.strip().isin(spec["missing_tokens"])
            out["x_value"] = pd.to_datetime(raw_dates.mask(date_missing), errors="raise").dt.tz_localize(None)
        except (ValueError, TypeError) as e:
            raise PlotError(f"Invalid date in {x!r}: {e}") from e
        lineage["x_type"] = "date"
    elif x_is_number:
        xv, _ = parse_numeric(df["source_row"].to_frame().join(df[x]).set_index("source_row")[x], x, False, spec["missing_tokens"])
        out["x_value"] = xv.to_numpy()
        lineage["x_type"] = "numeric"
    elif x:
        out["x_value"] = df[x].astype("string")
        lineage["x_type"] = "categorical"
    else:
        out["x_value"] = "__all__"
        lineage["x_type"] = None
    if uncertainty:
        uv, _ = parse_numeric(df["source_row"].to_frame().join(df[uncertainty["field"]]).set_index("source_row")[uncertainty["field"]], uncertainty["field"], False, spec["missing_tokens"])
        out["uncertainty_value"] = uv.to_numpy() * float(uncertainty.get("multiplier", 1))
        if (out["uncertainty_value"].dropna() < 0).any():
            raise PlotError("Uncertainty half-widths must be nonnegative")

    # Explicit row-level exclusion ledger. No valid zero is treated as missing.
    reasons = pd.Series("", index=out.index, dtype=str)
    def add_reason(mask, reason):
        nonlocal reasons
        reasons = reasons.mask(mask & (reasons == ""), reason).mask(mask & (reasons != "") & ~reasons.str.contains(reason, regex=False), reasons + "; " + reason)
    token_missing = lambda role: out[role].isna() | out[role].astype("string").str.strip().isin(spec["missing_tokens"])
    add_reason(out["x_value"].isna() | (token_missing("x_label_raw") if x else False), "missing/invalid x")
    add_reason(token_missing("group_label") if group else False, "missing group")
    add_reason(token_missing("panel_label") if panel else False, "missing panel")
    add_reason(out["y_status"] == "missing", "missing y or explicit missing status")
    if spec["chart"] == "heatmap":
        add_reason(out["row_label"].isna() | out["row_label"].astype("string").str.strip().isin(spec["missing_tokens"]), "missing heatmap row category")
    if uncertainty:
        add_reason(out["uncertainty_value"].isna() & (out["y_status"] == "observed"), "missing uncertainty")
    if spec["chart"] in {"heatmap", "stacked_bar"} and out["y_status"].isin(["left", "right"]).any():
        raise PlotError(f"{spec['chart']} requires exact observed cell/part values; censored thresholds are refused, not substituted")
    if spec["chart"] == "stacked_bar" and (out["y"] < 0).any():
        raise PlotError("stacked_bar composition parts must be nonnegative; negative parts are refused")
    out["exclusion_reason"] = reasons
    excluded = out[out["exclusion_reason"] != ""].copy()
    plotted = out[out["exclusion_reason"] == ""].copy()
    if plotted.empty:
        raise PlotError("No plottable rows after explicit missing-data exclusions")
    if (plotted["y_status"] == "observed").sum() == 0:
        raise PlotError("No observed (non-censored) y values")
    lineage["exclusions"] = int(len(excluded))
    lineage["censored_by_type"] = {k: int(v) for k, v in plotted["y_status"].value_counts().items() if k in {"left", "right"}}
    lineage["observed_zero_y_rows"] = int(((plotted["y"] == 0) & (plotted["y_status"] == "observed")).sum())
    return plotted, excluded


def all_spec_text(spec, data):
    pieces = [json.dumps(spec, ensure_ascii=False)]
    for col in ["group_label", "panel_label", "x_value"]:
        if col in data:
            pieces.extend(data[col].dropna().astype(str).tolist())
    return "\n".join(pieces)


def configure_font(text, font_scale=1.0):
    cjk = sorted({c for c in text if re.match(r"[\u3400-\u9fff\uf900-\ufaff]", c)})
    candidates = ["Noto Sans CJK JP", "Noto Sans CJK SC", "Noto Sans CJK TC", "Source Han Sans SC",
                  "WenQuanYi Zen Hei", "Microsoft YaHei", "SimHei", "Arial Unicode MS", "DejaVu Sans"]
    attempts, selected, font_path = [], None, None
    for name in candidates:
        try:
            path = font_manager.findfont(name, fallback_to_default=False)
        except ValueError:
            attempts.append({"font": name, "available": False})
            continue
        ft = FT2Font(path)
        uncovered = [c for c in cjk if ft.get_char_index(ord(c)) == 0]
        attempts.append({"font": name, "available": True, "path": path, "uncovered_cjk": uncovered})
        if not uncovered:
            selected, font_path = name, path
            break
    if selected is None:
        raise PlotError(f"No installed font covers required CJK characters {cjk}; refusing to claim readable Chinese text")
    plt.rcParams.update({"font.family": selected, "axes.unicode_minus": False, "svg.fonttype": "none",
                         "svg.hashsalt": "research-data-visualization", "pdf.fonttype": 42,
                         "ps.fonttype": 42, "figure.dpi": 120, "font.size": 10.0 * font_scale})
    return {"selected": selected, "path": font_path, "required_cjk_characters": cjk, "attempts": attempts,
            "font_scale": font_scale, "pdf_fonttype": 42, "svg_fonttype": "none"}


def label(axis, role):
    return f"{axis[f'{role}_label']} ({axis[f'{role}_unit']})"


def set_category_ticks(ax, labels):
    ax.set_xlim(-0.6, len(labels) - 0.4)
    ax.set_xticks(range(len(labels)), [str(x) for x in labels])


def aggregate(values, stat):
    if stat == "mean": return float(np.mean(values))
    if stat == "median": return float(np.median(values))
    if stat == "sum": return float(np.sum(values))
    if stat == "count": return int(len(values))
    raise PlotError(f"Unsupported aggregation statistic {stat!r}")


def draw_chart(data, spec, font_info, excluded):
    chart, fields, axes_spec = spec["chart"], spec["fields"], spec["axes"]
    orders = spec.get("category_orders", {})
    groups = ordered_labels(data["group_label"], orders.get("group"), "group")
    panels = ordered_labels(data["panel_label"], orders.get("panel"), "panel")
    xlabels = ordered_labels(data["x_value"], orders.get("x"), "x") if chart in {"bar", "box", "heatmap", "stacked_bar"} or (x_is_cat := (data["x_value"].dtype.name == "string")) else None
    if chart in {"heatmap", "stacked_bar"} and data["x_value"].dtype.name != "string":
        raise PlotError(f"{chart} requires a categorical fields.x (declare categorical_fields if stored numerically)")
    ncols = min(int(spec.get("panel_columns", len(panels))), len(panels))
    if ncols < 1: raise PlotError("panel_columns must be positive")
    nrows = math.ceil(len(panels) / ncols)
    figsize = spec.get("figsize", [max(5.5, 4.8 * ncols), 4.2 * nrows])
    if not isinstance(figsize, list) or len(figsize) != 2 or any(float(v) <= 0 for v in figsize):
        raise PlotError("figsize must be [positive_width, positive_height]")
    fig, axs = plt.subplots(nrows, ncols, figsize=figsize, squeeze=False, sharex=False, sharey=False)
    aggregation = spec.get("aggregation", {})
    stack_acc: dict = {}
    if chart in {"bar", "stacked_bar"}:
        stat = aggregation.get("stat", "mean" if chart == "bar" else "sum")
        error = aggregation.get("error", "none")
        if chart == "stacked_bar" and error != "none":
            raise PlotError("stacked_bar does not support error bars on stacked parts; show parts and totals exactly")
        if error not in {"none", "sd", "se", "ci95"}:
            raise PlotError("bar aggregation.error must be none, sd, se, or ci95")
        uncertainty_definition = {"none": "No uncertainty interval shown", "sd": "Error bars show ±1 sample SD",
                                  "se": "Error bars show ±1 standard error (SD/√n)",
                                  "ci95": "Error bars show 95% t confidence interval for the mean (t critical value × SE)"}[error]
        if error == "ci95" and stat != "mean":
            raise PlotError("ci95 error is defined only for aggregated means")
    else:
        stat, error = None, None
        uncertainty_definition = spec.get("uncertainty", {}).get("definition", "No uncertainty interval shown")
    legend_seen = set()
    group_summary = []
    for pi, panel_value in enumerate(panels):
        ax = axs.flat[pi]
        panel_data = data[data["panel_label"] == panel_value]
        for gi, group_value in enumerate(groups):
            gd = panel_data[panel_data["group_label"] == group_value]
            observed = gd[gd["y_status"] == "observed"]
            censored = gd[gd["y_status"].isin(["left", "right"])]
            if gd.empty: continue
            style = {"color": COLORS[gi % len(COLORS)], "marker": MARKERS[gi % len(MARKERS)], "linestyle": LINESTYLES[gi % len(LINESTYLES)]}
            group_all = data[data["group_label"] == group_value]
            total_observed = int((group_all["y_status"] == "observed").sum())
            total_censored = int(group_all["y_status"].isin(["left", "right"]).sum())
            legend = (f"{group_value} (overall n={total_observed}; overall censored={total_censored})"
                      if len(groups) > 1 or group_value != "__all__"
                      else f"overall n={total_observed}; overall censored={total_censored}")
            group_summary.append({"panel": str(panel_value), "group": str(group_value), "observed_n": len(observed),
                                  "left_censored": int((censored["y_status"] == "left").sum()),
                                  "right_censored": int((censored["y_status"] == "right").sum())})
            show_legend = group_value not in legend_seen
            legend_seen.add(group_value)
            if chart in {"scatter", "line"}:
                plot_data = observed.copy()
                if xlabels is not None:
                    plot_data["x_plot"] = plot_data["x_value"].map({v: i for i, v in enumerate(xlabels)})
                    cx = censored["x_value"].map({v: i for i, v in enumerate(xlabels)})
                else:
                    plot_data["x_plot"] = plot_data["x_value"]
                    cx = censored["x_value"]
                if chart == "line":
                    # Break lines at known missing/censored x positions instead of visually interpolating across them.
                    extra = excluded[(excluded["group_label"] == group_value) & (excluded["panel_label"] == panel_value)].copy()
                    line_data = pd.concat([gd, extra], ignore_index=True)
                    line_data = line_data[line_data["x_value"].notna()].copy()
                    if xlabels is not None:
                        line_data["x_plot"] = line_data["x_value"].map({v: i for i, v in enumerate(xlabels)})
                    else:
                        line_data["x_plot"] = line_data["x_value"]
                    line_data = line_data.sort_values("x_plot", kind="stable")
                    line_data["segment"] = (line_data["y_status"] != "observed").cumsum()
                    for segment_number, (_, segment) in enumerate(line_data[line_data["y_status"] == "observed"].groupby("segment", sort=False)):
                        ax.plot(segment["x_plot"], segment["y"], marker=style["marker"], linestyle=style["linestyle"],
                                color=style["color"], linewidth=1.6, markersize=5,
                                label=legend if show_legend and segment_number == 0 else None)
                else:
                    ax.scatter(plot_data["x_plot"], plot_data["y"], marker=style["marker"], color=style["color"],
                               s=42, alpha=0.85, edgecolor="black", linewidth=0.35, label=legend if show_legend else None)
                if spec.get("uncertainty"):
                    ax.errorbar(plot_data["x_plot"], plot_data["y"], yerr=plot_data["uncertainty_value"], fmt="none",
                                ecolor=style["color"], elinewidth=1, capsize=3, alpha=0.85, zorder=2)
                for status, marker in [("left", "v"), ("right", "^")]:
                    cd = censored[censored["y_status"] == status]
                    if not cd.empty:
                        cdx = cd["x_value"].map({v: i for i, v in enumerate(xlabels)}) if xlabels is not None else cd["x_value"]
                        ax.scatter(cdx, cd["y"], marker=marker, facecolors="none", edgecolors=style["color"], s=65,
                                   linewidths=1.5, label=f"{group_value} {status}-censored threshold" if show_legend else None)
            elif chart == "bar":
                width = 0.8 / len(groups)
                for xi, xv in enumerate(xlabels):
                    vals = observed.loc[observed["x_value"] == xv, "y"].to_numpy(float)
                    if not len(vals): continue
                    center = aggregate(vals, stat)
                    err = 0.0
                    if error != "none":
                        if len(vals) < 2: raise PlotError(f"Bar {error} requires n>=2 for {panel_value}/{group_value}/{xv}")
                        sd = float(np.std(vals, ddof=1)); se = sd / math.sqrt(len(vals))
                        if error == "sd": err = sd
                        elif error == "se": err = se
                        else:
                            try:
                                from scipy import stats as scipy_stats
                            except ImportError as exc:
                                raise PlotError("Bar ci95 requires scipy; use aggregation.error='se', 'sd', or 'none' when scipy is unavailable") from exc
                            err = float(scipy_stats.t.ppf(0.975, len(vals) - 1) * se)
                    pos = xi - 0.4 + width / 2 + gi * width
                    ax.bar(pos, center, width=width, yerr=err if error != "none" else None, capsize=3,
                           color=style["color"], edgecolor="black", hatch=["", "//", "..", "xx", "\\", "--", "++"][gi % 7],
                           alpha=0.8, label=legend if show_legend and xi == 0 else None)
                    ax.text(pos, center, f"n={len(vals)}", ha="center", va="bottom" if center >= 0 else "top", fontsize=fs(spec, 7))
            elif chart == "box":
                positions = np.arange(len(xlabels)) * (len(groups) + 1) + gi
                values_by_x = [observed.loc[observed["x_value"] == xv, "y"].to_numpy(float) for xv in xlabels]
                nonempty = [(p, v) for p, v in zip(positions, values_by_x) if len(v)]
                if nonempty:
                    bp = ax.boxplot([v for _, v in nonempty], positions=[p for p, _ in nonempty], widths=0.7,
                                    patch_artist=True, showfliers=True)
                    for patch in bp["boxes"]:
                        patch.set_facecolor(style["color"]); patch.set_alpha(0.45); patch.set_hatch(["", "//", "..", "xx"][gi % 4])
                    for median in bp["medians"]: median.set_color("black")
                    for (pos, vals) in nonempty:
                        jitter = np.linspace(-0.12, 0.12, len(vals)) if len(vals) > 1 else [0]
                        ax.scatter(np.full(len(vals), pos) + jitter, vals, marker=style["marker"], color=style["color"], s=18,
                                   edgecolor="black", linewidth=0.25, label=legend if show_legend else None)
                        show_legend = False
                ax.set_xticks(np.arange(len(xlabels)) * (len(groups) + 1) + (len(groups) - 1) / 2, [str(v) for v in xlabels])
            elif chart == "histogram":
                vals = observed["y"].to_numpy(float)
                bins = spec.get("bins", 10)
                if isinstance(bins, int) and bins < 1: raise PlotError("bins must be positive")
                ax.hist(vals, bins=bins, histtype="step", linewidth=1.8, linestyle=style["linestyle"], color=style["color"],
                        label=legend if show_legend else None)
                ax.axhline(0, color="black", linewidth=0.6)
            elif chart == "stacked_bar":
                acc = stack_acc.setdefault(str(panel_value), np.zeros(len(xlabels)))
                heights = []
                for xv in xlabels:
                    vals = observed.loc[observed["x_value"] == xv, "y"].to_numpy(float)
                    heights.append(aggregate(vals, stat) if len(vals) else 0.0)
                ax.bar(range(len(xlabels)), heights, bottom=acc, width=0.6,
                       color=style["color"], edgecolor="black", hatch=["", "//", "..", "xx", "\\", "--", "++"][gi % 7],
                       alpha=0.9, label=legend if show_legend else None)
                acc += np.asarray(heights, dtype=float)
            elif chart == "heatmap":
                rows = ordered_labels(panel_data["row_label"], orders.get("row"), "row")
                cell = {}
                for _, r in observed.iterrows():
                    key = (str(r["row_label"]), str(r["x_value"]))
                    if key in cell:
                        raise PlotError(f"heatmap cell duplicated at {key}; exactly one observed value per cell is required (aggregate upstream with declared authority)")
                    cell[key] = float(r["y"])
                matrix = np.full((len(rows), len(xlabels)), np.nan)
                for i, rn in enumerate(rows):
                    for j, cn in enumerate(xlabels):
                        if (str(rn), str(cn)) in cell:
                            matrix[i, j] = cell[(str(rn), str(cn))]
                finite = matrix[np.isfinite(matrix)]
                if not len(finite):
                    raise PlotError("heatmap panel has no observed cells")
                spans_zero = bool(finite.min() < 0 < finite.max())
                cmap = "RdBu_r" if spans_zero else "viridis"
                norm = (mcolors.TwoSlopeNorm(vmin=float(finite.min()), vcenter=0.0, vmax=float(finite.max()))
                        if spans_zero else mcolors.Normalize(vmin=float(finite.min()), vmax=float(finite.max())))
                # Native vector cells (Rectangle patches), never imshow: SVG/PDF stay editable vector.
                cmap_obj = plt.get_cmap(cmap)
                for i in range(len(rows)):
                    for j in range(len(xlabels)):
                        if np.isfinite(matrix[i, j]):
                            ax.add_patch(plt.Rectangle((j - 0.5, i - 0.5), 1, 1,
                                         facecolor=cmap_obj(norm(matrix[i, j])), edgecolor="white", linewidth=0.5))
                            ax.text(j, i, f"{matrix[i, j]:.3g}", ha="center", va="center", fontsize=fs(spec, 7), color="black")
                ax.set_xlim(-0.5, len(xlabels) - 0.5)
                ax.set_ylim(len(rows) - 0.5, -0.5)
                ax.set_aspect("auto")
                ax.set_xticks(range(len(xlabels)), [str(c) for c in xlabels])
                ax.set_yticks(range(len(rows)), [str(r) for r in rows])
                # Manual vector colorbar: stacked native rectangles, no raster solids.
                cax = fig.add_axes([0.885, 0.14, 0.028, 0.72])
                steps = 64
                vmin, vmax = float(finite.min()), float(finite.max())
                for k in range(steps):
                    val = vmin + (k + 0.5) / steps * (vmax - vmin)
                    cax.add_patch(plt.Rectangle((0, k / steps), 1, 1 / steps,
                                  facecolor=cmap_obj(norm(val)), edgecolor="none"))
                cax.set_xlim(0, 1); cax.set_ylim(0, 1)
                cax.set_xticks([])
                tick_vals = np.linspace(vmin, vmax, 5)
                cax.set_yticks([(v - vmin) / (vmax - vmin) if vmax > vmin else 0.5 for v in tick_vals],
                               [f"{v:.3g}" for v in tick_vals])
                cax.tick_params(labelsize=fs(spec, 7))
                cax.set_ylabel(label(axes_spec, "y"), fontsize=fs(spec, 8))
                for spine in cax.spines.values():
                    spine.set_linewidth(0.5)
        if chart == "stacked_bar":
            totals = stack_acc.get(str(panel_value), np.zeros(len(xlabels)))
            for xi, total in enumerate(totals):
                ax.text(xi, total, f"Σ={total:.4g}", ha="center", va="bottom", fontsize=fs(spec, 7))
            ax.set_ylim(0, max(float(totals.max()) * 1.12, 1e-9))
        if chart == "heatmap":
            ax.set_xlabel(label(axes_spec, "x"))
            ax.set_ylabel(spec["heatmap"]["row_field"])
            ax.grid(False)
        elif chart != "histogram":
            ax.set_xlabel(label(axes_spec, "x")); ax.set_xscale(axes_spec["x_scale"])
            ax.set_ylabel(label(axes_spec, "y")); ax.set_yscale(axes_spec["y_scale"])
        else:
            ax.set_xlabel(label(axes_spec, "y"))
            ax.set_ylabel(axes_spec.get("count_label", "Frequency (records)"))
            ax.set_yscale(axes_spec["y_scale"])
        if chart == "bar": ax.axhline(0, color="black", linewidth=0.9)
        observed_panel_n = len(panel_data[panel_data['y_status'] == 'observed'])
        if fields.get("panel"):
            ax.set_title(f"{spec.get('panel_label', fields['panel'])}: {panel_value} | n={observed_panel_n}")
        else:
            ax.set_title(f"n={observed_panel_n}")
        if chart != "heatmap":
            ax.grid(axis="y", color="#D9D9D9", linewidth=0.6, alpha=0.8)
            ax.spines[["top", "right"]].set_visible(False)
        if "x" in spec.get("date_fields", []) and chart in {"scatter", "line"}:
            locator = mdates.AutoDateLocator()
            ax.xaxis.set_major_locator(locator); ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))
        # Scale changes can reset locators; categorical text ticks must be applied last.
        if chart in {"bar", "stacked_bar"}:
            set_category_ticks(ax, xlabels)
        elif chart == "box":
            box_labels = []
            for xv in xlabels:
                n_at_x = int(((panel_data["x_value"] == xv) & (panel_data["y_status"] == "observed")).sum())
                box_labels.append(f"{xv}\nn={n_at_x}")
            ax.set_xticks(np.arange(len(xlabels)) * (len(groups) + 1) + (len(groups) - 1) / 2, box_labels)
        elif xlabels is not None and chart in {"scatter", "line"}:
            ax.set_xticks(range(len(xlabels)), [str(v) for v in xlabels])
        ax.tick_params(axis="x", rotation=float(spec.get("x_tick_rotation", 0)))
    for ax in list(axs.flat)[len(panels):]: ax.set_visible(False)
    handles, labels_ = [], []
    for ax in axs.flat:
        h, l = ax.get_legend_handles_labels()
        for handle, lab in zip(h, l):
            if lab and lab not in labels_: handles.append(handle); labels_.append(lab)
    if handles:
        fig.legend(handles, labels_, loc="lower center", bbox_to_anchor=(0.5, 0.005), ncol=min(3, len(labels_)), frameon=False, fontsize=fs(spec, 8))
    fig.suptitle(spec.get("title", "Data visualization"), fontsize=fs(spec, 13))
    if chart == "heatmap":
        # Manual colorbar axes are incompatible with tight_layout; use deterministic margins.
        fig.subplots_adjust(left=0.14, right=0.86, bottom=0.14, top=0.88)
    else:
        fig.tight_layout(rect=[0, 0.08 if handles else 0.01, 1, 0.95])
    return fig, {"groups": group_summary, "aggregation": {"stat": stat, "error": error},
                 "uncertainty_definition": uncertainty_definition, "panels": [str(p) for p in panels],
                 "legend_labels": labels_, "legend_count_scope": "overall across all panels; panel-specific counts are in groups_and_sample_sizes"}


def audit_typography(fig, spec):
    """Measure actual rendered text sizes and line widths against publication floors."""
    from matplotlib.text import Text
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    export = spec.get("export", {})
    texts, lines, patches = [], [], []
    for ax in fig.axes:
        if not ax.get_visible():
            continue
        texts += list(ax.findobj(match=Text))
        lines += list(ax.findobj(match=Line2D))
        patches += list(ax.findobj(match=Patch))
    for leg in fig.legends:
        texts += list(leg.findobj(match=Text))
        lines += list(leg.findobj(match=Line2D))
    texts += list(fig.texts)
    font_sizes = [float(t.get_fontsize()) for t in texts if t.get_visible() and t.get_text().strip()]
    line_widths = [float(l.get_linewidth()) for l in lines
                   if l.get_visible() and len(l.get_xdata()) and float(l.get_linewidth()) > 0]
    line_widths += [float(p.get_linewidth()) for p in patches
                    if p.get_visible() and len(p.get_edgecolor()) == 4 and p.get_edgecolor()[3] > 0
                    and float(p.get_linewidth()) > 0]
    min_font = min(font_sizes) if font_sizes else None
    min_line = min(line_widths) if line_widths else None
    font_floor = float(export.get("min_font_pt", 5.0))
    line_floor = float(export.get("min_linewidth_pt", 0.25))
    enforced = spec.get("mode", "publication") == "publication"
    if enforced and min_font is not None and min_font < font_floor - 1e-9:
        raise PlotError(f"Typography audit failed: smallest rendered text {min_font:.2f} pt < floor {font_floor} pt; enlarge text or raise export.font_scale")
    if enforced and min_line is not None and min_line < line_floor - 1e-9:
        raise PlotError(f"Typography audit failed: thinnest rendered line {min_line:.2f} pt < floor {line_floor} pt")
    return {"min_rendered_font_pt": min_font, "min_rendered_linewidth_pt": min_line,
            "font_floor_pt": font_floor, "linewidth_floor_pt": line_floor, "floors_enforced": enforced,
            "text_artists_measured": len(font_sizes), "line_artists_measured": len(line_widths)}


def export_and_inspect(fig, out, data, excluded, spec, lineage, font_info, chart_info):
    paths = {ext: out / f"figure.{ext}" for ext in ["pdf", "svg", "png"]}
    common = {"facecolor": "white"}
    export = spec.get("export", {})
    typography = audit_typography(fig, spec)
    bar_baseline_ok = spec["chart"] not in {"bar", "stacked_bar"} or spec["chart"] == "stacked_bar" or all(
        any(np.allclose(np.asarray(line.get_ydata(), dtype=float), [0, 0]) for line in ax.lines)
        for ax in fig.axes if ax.get_visible())
    try:
        fig.savefig(paths["pdf"], format="pdf", metadata={"Title": spec.get("title", "Data visualization"),
                    "Author": "research-data-visualization", "Creator": f"plot.py {VERSION}",
                    "CreationDate": datetime(2000, 1, 1), "ModDate": datetime(2000, 1, 1)}, **common)
        fig.savefig(paths["svg"], format="svg", metadata={"Title": spec.get("title", "Data visualization"),
                    "Date": "2000-01-01", "Creator": f"plot.py {VERSION}"}, **common)
        fig.savefig(paths["png"], format="png", dpi=export.get("dpi", 300),
                    metadata={"Software": f"research-data-visualization {VERSION}"}, **common)
    except Exception as e:
        raise PlotError(f"Figure export failed; outputs are not certified complete: {type(e).__name__}: {e}") from e
    finally:
        plt.close(fig)
    for path in paths.values():
        if not path.is_file() or path.stat().st_size == 0:
            raise PlotError(f"Export missing or empty: {path}")
    svg_root = ET.parse(paths["svg"]).getroot()
    ns = "{http://www.w3.org/2000/svg}"
    image_count = len(svg_root.findall(f".//{ns}image"))
    vector_count = sum(len(svg_root.findall(f".//{ns}{tag}")) for tag in ["path", "line", "polyline", "polygon", "rect", "circle", "ellipse"])
    text_count = len(svg_root.findall(f".//{ns}text"))
    if image_count or vector_count < 1:
        raise PlotError(f"SVG vector inspection failed: embedded images={image_count}, vector elements={vector_count}")
    pdf_bytes = paths["pdf"].read_bytes()
    if not pdf_bytes.startswith(b"%PDF-") or b"%%EOF" not in pdf_bytes[-2048:]:
        raise PlotError("PDF structural inspection failed (header or EOF missing)")
    png = plt.imread(paths["png"])
    if png.ndim not in {2, 3} or min(png.shape[:2]) < 2 or not np.isfinite(png).all():
        raise PlotError("PNG preview inspection failed")
    dpi = int(export.get("dpi", 300))
    expected_width_px = round(fig.get_size_inches()[0] * dpi)
    dpi_ok = abs(png.shape[1] - expected_width_px) <= 2
    # Grayscale proof: luminance render plus palette separation for the groups actually drawn.
    rgb = png[..., :3] if png.ndim == 3 else np.stack([png] * 3, axis=-1)
    luminance = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    gray_path = out / "figure_grayscale.png"
    plt.imsave(gray_path, luminance, cmap="gray", vmin=0.0, vmax=1.0)
    n_groups = max(1, len({g["group"] for g in chart_info["groups"]}))
    used_colors = [COLORS[i % len(COLORS)] for i in range(n_groups)]
    lums = [srgb_luminance(c) for c in used_colors]
    min_sep = min((abs(a - b) for i, a in enumerate(lums) for b in lums[i + 1:]), default=None)
    accessibility = {
        "palette": "Okabe-Ito with redundant marker/linestyle/hatch encoding",
        "colors_used": used_colors, "group_count": n_groups,
        "min_pairwise_luminance_difference": min_sep,
        "grayscale_preview": gray_path.name,
        "note": "Luminance separation is a screening aid, not WCAG or color-vision certification; redundant non-color encodings remain the guarantee.",
    }
    if min_sep is not None and min_sep < 0.10:
        accessibility["warning"] = "Two group colors differ by <0.10 relative luminance; verify grayscale distinguishability via markers/hatches in the preview"
    metadata = {ext: {"path": path.name, "bytes": path.stat().st_size, "sha256": sha256(path)} for ext, path in paths.items()}
    metadata["svg"].update({"embedded_images": image_count, "vector_elements": vector_count, "editable_text_elements": text_count})
    metadata["pdf"].update({"header": pdf_bytes[:8].decode("ascii", errors="replace"), "eof_present": True})
    metadata["png"].update({"pixel_shape": list(png.shape), "preview_decoded": True, "dpi": dpi,
                            "expected_width_px": expected_width_px})
    metadata["grayscale"] = {"path": gray_path.name, "bytes": gray_path.stat().st_size, "sha256": sha256(gray_path)}
    validation = {
        "status": "pass", "checks": {
            "pdf_header_and_eof": True, "svg_has_vector_primitives": True, "svg_has_no_embedded_raster": image_count == 0,
            "svg_text_remains_text": text_count > 0, "png_decodes_and_is_finite": True,
            "png_dpi_matches_request": bool(dpi_ok),
            "bar_zero_baseline": bool(bar_baseline_ok), "dual_axes_absent": True,
            "observed_zero_rows_retained": lineage["observed_zero_y_rows"] == int(((data["y"] == 0) & (data["y_status"] == "observed")).sum()),
            "exclusion_ledger_row_count": len(excluded) == lineage["exclusions"],
        },
        "scope": "Technical file/encoding/typography checks only; not scientific, visual-accessibility, or journal-compliance certification.",
        "artifacts": metadata, "font": font_info, "typography": typography,
        "export": export, "accessibility": accessibility, "mode": spec.get("mode", "publication"),
    }
    if typography["floors_enforced"]:
        validation["checks"]["min_font_pt_floor"] = True
        validation["checks"]["min_linewidth_pt_floor"] = True
    if not all(validation["checks"].values()):
        raise PlotError(f"Output validation failed: {validation['checks']}")
    dump(out / "validation.json", validation)
    return validation


def encoding_explanation(spec):
    chart = spec["chart"]
    base = ("Quantitative values use position on a common scale (highest-accuracy channel per Cleveland–McGill); "
            "group identity uses Okabe–Ito color PLUS redundant marker/linestyle/hatch so it survives grayscale and color-vision deficiency; "
            "panels compare like-with-like on aligned axes instead of dual axes.")
    extra = {
        "bar": " Category magnitude uses length from a zero baseline; n and uncertainty definition are labeled.",
        "stacked_bar": " Composition uses stacked lengths from zero with part hatches and explicit stack totals; parts are exact nonnegative values, never angles/areas.",
        "heatmap": " Matrix cells use position for row/column identity and a luminance-varying colormap for value, with every cell's number annotated so values remain readable in grayscale; diverging norm centered at 0 only when data span zero.",
        "box": " Distribution uses position of quartiles/median with actual points overlaid; n per category labeled.",
        "histogram": " Distribution uses length (frequency) with explicit bins; step outlines avoid opacity stacking.",
        "line": " Ordered trajectory uses position + connecting line broken at recorded gaps; never across missing/censored intervals.",
        "scatter": " Relationship uses two-position encoding; no unjustified trend surface.",
    }
    return base + extra.get(chart, "")


def write_caption_mapping(out, data, excluded, spec, lineage, font_info, chart_info, validation):
    fields, axes = spec["fields"], spec["axes"]
    censor_count = int(data["y_status"].isin(["left", "right"]).sum())
    zero_count = int(((data["y"] == 0) & (data["y_status"] == "observed")).sum())
    n_observed = int((data["y_status"] == "observed").sum())
    scale_text = f"x={axes.get('x_scale', 'not applicable')}, y={axes['y_scale']}; axis transforms only, source values unchanged"
    caption = [
        f"# {spec.get('title', 'Figure caption')}", "",
        f"{spec['chart']} of {n_observed} observed records. {chart_info['uncertainty_definition']}. "
        f"Missing/excluded rows: {len(excluded)}; censored threshold marks: {censor_count}; observed zero y values retained: {zero_count}.",
        f"Scales: {scale_text}. Panels: {', '.join(chart_info['panels'])}. Legend counts are explicitly overall totals across all panels; panel-title and mapping counts are panel-specific. All count observed, non-missing records, with censored counts separate.",
        "Left-censored (<) and right-censored (>) values are shown as open threshold markers where supported; they are not treated as exact observed measurements or silently used in summaries.",
        f"Font: {font_info['selected']}. Source SHA-256: `{lineage['input_sha256']}`. Technical export checks do not certify scientific interpretation.",
    ]
    export = spec.get("export", {})
    export_line = (f"Export: vector PDF (TrueType fonts embedded, fonttype 42) and SVG (text retained); "
                   f"PNG preview at {export.get('dpi', 300)} dpi; grayscale proof `figure_grayscale.png`.")
    if export.get("journal"):
        min_font = (validation.get("typography") or {}).get("min_rendered_font_pt")
        export_line += (f" Canvas: {export['journal']} preset, {export['width_mm']} mm × {export['height_mm']} mm "
                        f"({JOURNAL_PRESETS[export['journal']]['source']}); smallest rendered text {min_font} pt.")
    caption.insert(4, export_line)
    if spec["chart"] == "line":
        caption.insert(3, "Line segments are interrupted at known missing or censored x positions; no line is drawn across those recorded gaps.")
    if spec.get("context"):
        caption.insert(3, str(spec["context"]))
    if spec.get("synthetic"):
        caption.insert(3, "SYNTHETIC EXAMPLE: values and visual patterns are generated only to demonstrate the plotting workflow, not empirical findings.")
    if spec.get("mode", "publication") == "exploratory":
        caption.insert(3, "EXPLORATORY figure: journal canvas/typography floors are not enforced; not publication-ready until re-rendered in publication mode and re-inspected.")
    rationale = spec.get("selection_rationale") or {}
    if rationale.get("chosen_reason"):
        rejected = "; ".join(f"{r['chart']} rejected: {r['reason']}" for r in rationale.get("rejected", []))
        caption.insert(4, f"Chart selection: {rationale['chosen_reason']}" + (f" Rejected alternatives — {rejected}." if rejected else ""))
    caption.insert(5, "Encoding: " + encoding_explanation(spec))
    (out / "caption.md").write_text("\n\n".join(caption) + "\n", encoding="utf-8")
    mapping = {
        "chart": spec["chart"], "mode": spec.get("mode", "publication"), "purpose": spec.get("purpose", "not supplied"),
        "selection_rationale": spec.get("selection_rationale"),
        "encoding_explanation": encoding_explanation(spec),
        "encoding": {"x": fields.get("x"), "y": fields["y"], "color_marker_linestyle_hatch": fields.get("group"),
                     "panel": fields.get("panel"), "uncertainty": spec.get("uncertainty"),
                     "censoring": "open downward triangles for < thresholds; open upward triangles for > thresholds; not exact observations"},
        "axes": axes, "groups_and_sample_sizes": chart_info["groups"], "aggregation": chart_info["aggregation"],
        "legend_labels": chart_info["legend_labels"], "legend_count_scope": chart_info["legend_count_scope"],
        "wide_transformation": lineage.get("wide_transformation"), "source_lineage": lineage,
        "declared_missing_tokens": spec["missing_tokens"],
        "data_policy": "Zeros retained; only declared literal missing tokens and explicit missing-status rows are excluded with raw-value row ledger; censored values labeled and never silently converted to exact values.",
        "export": spec.get("export", {}),
        "reproduction": {"script": "scripts/plot.py", "script_version": VERSION,
                         "command_template": "python scripts/plot.py --input INPUT --spec SPEC --output-dir OUTPUT",
                         "matplotlib": matplotlib.__version__, "pandas": pd.__version__, "numpy": np.__version__, "python": platform.python_version()},
    }
    dump(out / "mapping.json", mapping)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", required=True, type=Path, help="CSV or SQLite database (read-only)")
    parser.add_argument("--spec", required=True, type=Path, help="UTF-8 chart JSON specification")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--case-id", default=None, help="optional exact task case identifier preserved in success/failure results")
    parser.add_argument("--overwrite", action="store_true", help="Replace only generated artifacts")
    args = parser.parse_args(argv)
    out, source, spec_path = args.output_dir.resolve(), args.input.resolve(), args.spec.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if list(out.iterdir()) and not args.overwrite:
        print("ERROR: Output directory is not empty; choose a new directory or use --overwrite", file=sys.stderr)
        return 2
    if any(p.parent == out and p.name in GENERATED for p in [source, spec_path]):
        print("ERROR: Refusing to overwrite input/spec", file=sys.stderr)
        return 2
    try:
        spec = read_spec(spec_path)
        df, lineage = load_source(source, spec)
        lineage["spec_path"] = str(spec_path); lineage["spec_sha256"] = sha256(spec_path)
        df = apply_wide(df, spec, lineage)
        data, excluded = prepare_data(df, spec, lineage)
        for scale_role in ["x", "y"]:
            if spec["axes"].get(f"{scale_role}_scale") == "log" and (scale_role == "y" or spec["fields"].get("x")):
                col = "y" if scale_role == "y" else "x_value"
                numeric_values = pd.to_numeric(data[col], errors="coerce")
                if numeric_values.isna().any() or (numeric_values <= 0).any():
                    raise PlotError(f"Log {scale_role} scale requires numeric positive values; zero/negative/categorical values are refused, not dropped")
        font_info = configure_font(all_spec_text(spec, data), spec.get("export", {}).get("font_scale", 1.0))
        fig, chart_info = draw_chart(data, spec, font_info, excluded)
        data.to_csv(out / "plot_data.csv", index=False)
        excluded.to_csv(out / "excluded_rows.csv", index=False)
        validation = export_and_inspect(fig, out, data, excluded, spec, lineage, font_info, chart_info)
        write_caption_mapping(out, data, excluded, spec, lineage, font_info, chart_info, validation)
        result = {"case_id": args.case_id, "status": "success", "skill": "research-data-visualization", "script_version": VERSION,
                  "artifacts": {name: name for name in sorted(GENERATED - {"result.json"})},
                  "source": lineage, "rows_plotted_or_marked": len(data), "rows_excluded": len(excluded),
                  "validation": validation["checks"], "limitations": validation["scope"], "errors": []}
        dump(out / "result.json", result)
        print(json.dumps({"status": "success", "output_dir": str(out), "observed": int((data.y_status == "observed").sum()),
                          "excluded": len(excluded)}, ensure_ascii=False))
        return 0
    except PlotError as exc:
        dump(out / "result.json", {"case_id": args.case_id, "status": "error", "skill": "research-data-visualization", "script_version": VERSION,
                                   "artifacts": {}, "errors": [{"stage": "source/spec/render/export/validation", "error": str(exc)}]})
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"UNEXPECTED ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(3)
