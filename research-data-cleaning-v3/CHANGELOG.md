# Changelog — research-data-cleaning

## v3.1 hardened (2026-12-19)

- Fixed: `run_pipeline.py` relative `--input/--rules/--output-dir/--work-dir/--contract` resolved against invocation cwd before children run with cwd=work-dir (previously relative paths failed or nested under work-dir and skipped replay); removes stale `imputed.csv`/`imputation_report.json` at start; default input skips dictionary/rules-like CSVs.
- Fixed: `sqlite_catalog.py` now builds `mode=ro` URI via `Path.as_uri()` (spaces/`#`/CJK safe), verifies `PRAGMA database_list` matches `--db`, and exits 2 for non-database files instead of reporting 0 tables.
- Added: Unicode output field names (letters/digits/._-, no leading underscore/space); rejects unmapped columns colliding with generated output columns (exit 2); `malformed_rows=pad` logs dataset-level overflow warning; integer fields always render as integers.
- Added: `manifest.json` and `result.json.reproducibility` record `random_seed: null`; validator recomputes `__analysis_include`/`__analysis_reason_code` from issues + observations.
- Added: `draft_rules.py` accepts Chinese/alias dictionary headers, parses `保留N位有效数字`, records `dictionary_headers_recognised`, skips rows whose source column is absent from the profile, falls back to a profile-only draft with unresolved notes; profile records `input.header`.
- Added: `apply_imputation.py` validates `applies_to` against known cell statuses.
- Tests: 44 → 51 deterministic checks; all pass (Python 3.14.7 / Windows).

## v3 (2026-12-19)

- Added: `significant_figures: "preserve"` + numeric `<field>__exact` / `observations.exact_value`; validator round-trip (`raw*factor+offset == exact`, `cleaned == round(exact)`).
- Added: `suspected_sentinel_tokens` (default -999/-9999/9999/-99999/99999) → status `suspected_sentinel`, empty cell, error issue, `needs_review`; profile reports candidate sentinel literals and whitespace-only cells, plus `key_candidates`.
- Added: `authority_type: "standard"`; numeric literals accept full-width digits/separators and Unicode minus via NFKC; unit lookup folds NFKC + micro sign µ→μ.
- Added: `out_of_range_action: "flag"|"exclude"` (excluded cells become `excluded_physical_violation`, raw/exact retained); `outlier_decisions.csv` tiering.
- Added: `keys.normalize` (strip/nfkc/casefold/collapse_ws/strip_zero_width); `duplicates.retention: "most_complete"`; `duplicates.csv.retention_reason`; conflict detection ignores key columns and generated columns.
- Added: `datetime_formats` (ordered list, first match recorded); `cleaned.csv` columns `__analysis_include` / `__analysis_reason_code`.
- Added scripts: `run_pipeline.py`, `downstream_readiness.py`, `apply_imputation.py`, `align_tables.py`, `sqlite_catalog.py`, `draft_rules.py` (stdlib only; boundaries documented).
- Added companions: `field_issue_list.csv`, `downstream_readiness.json/.md`, `chart_recommendations.csv` (hints only, no charts/SVG), `imputation_policy.csv`, `outlier_decisions.csv`, `accounting_waterfall.json/.csv`, `cleaned.schema.json`; authorized `imputed.csv`/`imputation_report.json` only.
- Docs: rewrote SKILL.md as a trimmed runbook; added `references/output-formats.md`, `references/error-playbook.md`, README/CHANGELOG/LICENSE.md; updated rules/operations/audit/worked examples.
- Tests: 34 → 44 deterministic checks; all pass (Python 3.14.7 / Windows). Synthetic rule set switched to `significant_figures:"preserve"` (1.2345 mg/kg → 0.0012345 g/kg, max 1000 g/kg).

## v2 (2026-12-17)

- Removed unsupported `pytest.ini` (precheck format failure); fixed cross-platform replay by writing frozen rules as exact UTF-8 bytes; added worked-examples reference and 3 selftest checks (31→34); added submission doc updates.

## v1

- Initial deterministic pipeline: profile → configure rules/decisions → clean → validate/report → replay; 9 core artifacts; 31 selftests.
