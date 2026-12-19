#!/usr/bin/env python3
"""Draft rules.json from P1 profile + data dictionary (stdlib only).

Produces a VALID starting rules.json plus a sidecar meta file listing confidence,
evidence_refs and unresolved questions. It never invents unit conversion factors or
semantics: anything not explicit in the dictionary is left out and listed as unresolved.
Dictionary headers may be English template columns (source_field/output_field/...),
common aliases, or Chinese labels (字段名/输出字段/数据类型/说明/...).

Usage:
  python3 scripts/draft_rules.py --profile WORK/profile/profile.json \
      [--dictionary data_dictionary.csv] --output-dir /app/work
Outputs: draft_rules.json, draft_rules.meta.json
Exit 0 draft written; 2 input/schema error (or draft not valid for the engine); 3 unexpected.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True

# canonical dictionary column -> accepted header labels (normalized: casefold, spaces/underscores removed)
HEADER_ALIASES = {
    "source_field": ("source_field", "source", "source_column", "input_field", "字段名", "字段名称", "源字段", "原字段", "原始字段", "输入字段", "列名", "列"),
    "output_field": ("output_field", "target_field", "output", "output_name", "输出字段", "目标字段", "清洗字段", "标准字段"),
    "semantic_role": ("semantic_role", "role", "语义", "语义角色", "含义"),
    "data_type": ("data_type", "type", "dtype", "数据类型", "类型"),
    "description": ("description", "desc", "说明", "描述", "备注", "字段说明"),
    "source_unit": ("source_unit", "unit", "源单位", "原始单位", "单位"),
    "target_unit": ("target_unit", "标准单位", "目标单位", "统一单位"),
    "required": ("required", "必填", "是否必填", "是否必需"),
    "declared_key": ("declared_key", "primary_key", "key", "主键", "是否主键", "唯一键"),
    "missing_tokens": ("missing_tokens", "missing", "缺失令牌", "缺失值", "缺失标记", "缺失编码"),
    "not_detected_tokens": ("not_detected_tokens", "not_detected", "未检出", "未检出令牌", "未检出标记"),
    "below_limit_tokens": ("below_limit_tokens", "below_limit", "低于检出限", "低于检出限令牌", "检出限以下"),
    "above_limit_tokens": ("above_limit_tokens", "above_limit", "高于定量限", "高于上限", "定量限以上"),
    "invalid_tokens": ("invalid_tokens", "invalid", "无效令牌", "错误值"),
    "not_applicable_tokens": ("not_applicable_tokens", "not_applicable", "不适用", "不适用令牌"),
    "suspected_sentinel_tokens": ("suspected_sentinel_tokens", "suspected_sentinel", "疑似哨兵", "哨兵值", "异常编码"),
    "precision_rule": ("precision_rule", "precision", "精度", "精度规则", "精度与舍入", "舍入规则"),
    "qc_range": ("qc_range", "range", "范围", "质控范围", "有效范围", "量程"),
    "allowed_values": ("allowed_values", "allowed", "可选值", "允许值", "分类值", "枚举", "枚举值"),
    "source_location": ("source_location", "location", "来源位置", "证据位置", "位置"),
}
TOKEN_COLUMNS = ("missing_tokens", "not_detected_tokens", "below_limit_tokens", "above_limit_tokens",
                 "invalid_tokens", "not_applicable_tokens", "suspected_sentinel_tokens")
UNIT_COLUMN_CANDIDATES = ("unit", "units", "uom", "unit_name", "单位")


def load_engine():
    path = Path(__file__).with_name("clean_csv.py")
    spec = importlib.util.spec_from_file_location("rdc_engine_for_draft", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def norm_header(value) -> str:
    return re.sub(r"[\s_]+", "", str(value or "").strip().casefold())


def canonical_map(fieldnames) -> dict:
    lookup = {}
    for canonical, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            lookup[norm_header(alias)] = canonical
    mapping = {}
    for header in fieldnames or []:
        canonical = lookup.get(norm_header(header))
        if canonical:
            mapping[header] = canonical
    return mapping


def parse_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "y", "是", "必填", "主键"}


def infer_type(data_type: str):
    low = (data_type or "").strip().lower()
    if not low:
        return None, "data_type missing"
    if any(k in low for k in ("datetime", "timestamp", "date", "时间", "日期")):
        return "datetime", None
    if any(k in low for k in ("bool", "布尔")):
        return "categorical", None
    if any(k in low for k in ("int", "整数")):
        return "integer", None
    if any(k in low for k in ("decimal", "float", "double", "number", "numeric", "real", "数值", "小数")):
        return "decimal", None
    if any(k in low for k in ("category", "categorical", "分类", "类别")):
        return "categorical", None
    if any(k in low for k in ("char", "string", "text", "str", "字符串", "文本", "字符", "标识", "编号")) or low in {"id", "code"}:
        return "string", None
    return None, f"unmapped data_type {data_type!r}"


def parse_precision(rule: str):
    out = {}
    low = (rule or "").casefold()
    m = re.search(r"(\d+)\s*(?:decimal\s*places?|dp|位小数)", low)
    if not m:
        m = re.search(r"小数(?:点后|数位)?\s*[:：]?\s*(\d+)\s*位?", low)
    if m:
        out["decimal_places"] = int(m.group(1))
    m = re.search(r"significant\s*figure[s]?\s*[:：=]?\s*(\d+)", low)
    if not m:
        m = re.search(r"(\d+)\s*位?\s*有效数字", low)
    if not m:
        m = re.search(r"有效数字\s*[:：]?\s*(\d+)", low)
    significant = int(m.group(1)) if m else None
    if significant is None and ("preserve" in low or "保留有效数字" in low or "保留全部有效数字" in low):
        significant = "preserve"
    if significant is not None and "decimal_places" not in out:
        out["significant_figures"] = significant
    m = re.search(r"round_[a-z_]+", low)
    if m:
        out["rounding"] = m.group(0).upper()
    return out


def parse_range(text: str):
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:\.\.|to|~|～|—|–|-|到|至)\s*(-?\d+(?:\.\d+)?)", text or "", re.I)
    if m:
        try:
            if Decimal(m.group(1)) <= Decimal(m.group(2)):
                return m.group(1), m.group(2)
        except Exception:
            return None, None
    return None, None


def clean_tokens(value: str):
    out = []
    for piece in re.split(r"[|;]", str(value or "")):
        tok = piece.strip()
        if tok and len(tok) <= 24 and "qualifier" not in tok.lower():
            out.append(tok)
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Draft rules.json from profile.json and a data dictionary CSV.")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--dictionary", type=Path, default=None)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        engine = load_engine()
        profile = json.loads(args.profile.read_text(encoding="utf-8-sig"))
        columns = profile.get("columns") or {}
        header_order = list((profile.get("input") or {}).get("header") or columns.keys())
        dictionary_rows = []
        dict_sha = None
        fields = {}
        key_fields = []
        unresolved = []
        confidence = {}
        evidence = {}
        notes = []
        dict_usable = False
        if args.dictionary:
            dict_sha = engine.sha256_file(args.dictionary)
            with args.dictionary.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                mapping = canonical_map(reader.fieldnames or [])
                for raw in reader:
                    row = {}
                    for key, value in raw.items():
                        canonical = mapping.get(key)
                        if canonical and not row.get(canonical):
                            row[canonical] = value.strip() if isinstance(value, str) else value
                    if row.get("source_field") or row.get("output_field"):
                        dictionary_rows.append(row)
            dict_usable = bool(dictionary_rows)
            if not dict_usable:
                unresolved.append({"field": "*", "issue": "dictionary headers/rows not recognised (need source_field/output_field or 字段名/输出字段); falling back to profile-only draft", "source": str(args.dictionary)})
        if dict_usable:
            for idx, row in enumerate(dictionary_rows, 2):
                source = (row.get("source_field") or "").strip()
                outname = (row.get("output_field") or source).strip()
                if not outname:
                    continue
                loc = (row.get("source_location") or f"dictionary row {idx}").strip()
                reasons = []
                if not engine.valid_output_name(outname):
                    unresolved.append({"field": outname, "issue": "invalid output_field name (start with a letter; letters/digits/._-, no spaces; max 64)", "source": loc})
                    continue
                if not source:
                    source = outname
                if columns and source not in columns:
                    unresolved.append({"field": outname, "issue": f"source column {source!r} is not present in profile header; field not drafted from this dictionary row", "source": loc})
                    continue
                ftype, why = infer_type(row.get("data_type", ""))
                if ftype is None:
                    numeric_rate = (columns.get(source) or {}).get("numeric_parse_rate")
                    ftype = "decimal" if (numeric_rate or 0) >= 0.8 else "string"
                    reasons.append(f"{why}; inferred type {ftype} from profile numeric_parse_rate")
                field = {"source": source, "type": ftype}
                for key in ("semantic_role", "description"):
                    val = (row.get(key) or "").strip()
                    if val:
                        field[key] = val
                if parse_bool(row.get("required")):
                    field["required"] = True
                declared_key = parse_bool(row.get("declared_key"))
                tokens = {}
                for category in TOKEN_COLUMNS:
                    toks = clean_tokens(row.get(category, ""))
                    if toks:
                        tokens[category] = toks
                if tokens:
                    field["tokens"] = tokens
                if ftype in {"decimal", "integer"}:
                    prec = parse_precision(row.get("precision_rule", ""))
                    field.update(prec)
                    if not prec:
                        reasons.append("precision_rule not parsed; no rounding declared (engine keeps canonical decimal)")
                    lo, hi = parse_range(row.get("qc_range", ""))
                    if lo is not None:
                        field["min"], field["max"] = lo, hi
                    source_unit = (row.get("source_unit") or "").strip()
                    target_unit = (row.get("target_unit") or "").strip()
                    if source_unit and target_unit and source_unit != target_unit:
                        unit_col = next((col for col in UNIT_COLUMN_CANDIDATES if col in columns), None)
                        if unit_col:
                            field["unit_field"] = unit_col
                            notes.append({"field": outname, "issue": f"unit conversion {source_unit} -> {target_unit} not drafted (factor must be declared in workorder/dictionary); target_unit omitted"})
                        else:
                            notes.append({"field": outname, "issue": "unit column not found in profile header; target unit conversion omitted"})
                elif ftype == "datetime":
                    desc = " ".join([(row.get("description") or ""), (row.get("precision_rule") or "")])
                    fmt = re.search(r"%[A-Za-z](?:[^,;|]*)", desc)
                    if fmt:
                        field["datetime_format"] = fmt.group(0).strip().rstrip(".;")
                    else:
                        reasons.append("datetime_format not found in dictionary description; kept as string pending dictionary")
                        field["type"] = "string"
                    tz = re.findall(r"\b(?:Asia|America|Europe|Africa|Australia|Pacific|Etc|US)/[A-Za-z0-9_+\-]+|\bUTC\b", desc)
                    if tz:
                        field["source_timezone"] = tz[0]
                        if re.search(r"to\s+UTC|→\s*UTC|->\s*UTC|target\s*[:=]\s*UTC", desc, re.I):
                            field["target_timezone"] = "UTC"
                    else:
                        reasons.append("source_timezone not found; naive->target conversion would be ambiguous_timezone")
                elif ftype == "categorical":
                    allowed = [x.strip() for x in re.split(r"[|;,/]", row.get("allowed_values", "")) if x.strip()]
                    if allowed:
                        field["allowed_values"] = allowed
                    else:
                        reasons.append("categorical allowed_values not declared; kept as string")
                        field["type"] = "string"
                fields[outname] = field
                if declared_key:
                    key_fields.append(outname)
                evidence[outname] = [f"profile.json#columns.{source}", f"dictionary:{loc}"]
                confidence[outname] = "high" if not reasons else ("medium" if len(reasons) <= 1 else "low")
                for reason in reasons:
                    unresolved.append({"field": outname, "issue": reason, "source": loc})
            covered = {(row.get("source_field") or row.get("output_field") or "").strip() for row in dictionary_rows}
            for col in header_order:
                if col not in covered:
                    notes.append({"field": col, "issue": "column not in dictionary; left unmapped (extra_fields=preserve) and kept as text"})
        if not dict_usable or not fields:
            if dict_usable and not fields:
                unresolved.append({"field": "*", "issue": "dictionary produced zero usable fields; fell back to profile-only draft", "source": str(args.dictionary)})
            for name in header_order:
                if name in fields:
                    continue
                col = columns.get(name) or {}
                ftype = "decimal" if (col.get("numeric_parse_rate") or 0) >= 0.8 else "string"
                fields[name] = {"source": name, "type": ftype}
                confidence[name] = "low"
                evidence[name] = [f"profile.json#columns.{name}"]
                unresolved.append({"field": name, "issue": "no usable dictionary row: type inferred from numeric_parse_rate; semantics/units/precision unresolved", "source": "profile only"})
        rules = {
            "schema_version": "1.0",
            "description": "DRAFT generated from P1 profile + data dictionary. Review draft_rules.meta.json unresolved items and cite workorder/dictionary authorities before cleaning; this is not an official answer.",
            "workorder": ["decode", "parse", "normalize", "classify", "convert_units", "precision", "qc", "duplicates", "export"],
            "input": {"encoding": (profile.get("input") or {}).get("encoding_selected") or "utf-8-sig",
                      "delimiter": (profile.get("input") or {}).get("delimiter_selected") or ",",
                      "malformed_rows": "error"},
            "keys": {"primary": key_fields},
            "duplicates": {"retention": "keep_all"},
            "fields": fields,
            "diagnostics": {"iqr": {"fields": [], "k": "1.5", "min_n": 4}},
            "extra_fields": "preserve",
        }
        if not fields:
            unresolved.append({"field": "*", "issue": "draft produced no fields (empty profile columns and/or dictionary)", "source": "validate_rules"})
            valid = False
        else:
            try:
                engine.validate_rules(rules)
                valid = True
            except engine.CleanError as exc:
                valid = False
                unresolved.append({"field": "*", "issue": f"draft failed engine rule validation: {exc}", "source": "validate_rules"})
        args.output_dir.mkdir(parents=True, exist_ok=True)
        with (args.output_dir / "draft_rules.json").open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(rules, ensure_ascii=False, indent=2, sort_keys=False) + "\n")
        meta = {
            "schema_version": "1.0", "draft_valid_for_engine": valid,
            "profile": str(args.profile), "dictionary": str(args.dictionary) if args.dictionary else None,
            "dictionary_sha256": dict_sha, "dictionary_headers_recognised": dict_usable,
            "field_confidence": confidence, "evidence_refs": evidence,
            "unresolved": unresolved, "notes": notes,
            "suggested_next_steps": [
                "Resolve every unresolved item from the actual workorder/dictionary; do not guess units, keys, or datetime formats.",
                "If profiling shows inconsistent key casing/spacing, consider keys.normalize (e.g. strip, casefold) and re-profile candidates.",
                "Add unit_conversions factors only from declared tables; add diagnostics.iqr fields only if descriptive outlier flags are wanted.",
                "After a cleaning run, review issues.csv, review_queue.csv and downstream readiness before claiming fitness for use.",
            ],
            "not_official": True,
        }
        with (args.output_dir / "draft_rules.meta.json").open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"status": "draft_written", "fields": len(fields), "valid": valid,
                          "unresolved": len(unresolved), "draft": str(args.output_dir / "draft_rules.json")}, ensure_ascii=False))
        return 0 if valid else 2
    except (OSError, ValueError, csv.Error) as exc:
        print(f"ERROR: draft_rules failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover
        print(f"ERROR: unexpected: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
