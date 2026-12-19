# Rule and artifact contract (version 1.0)

## Rule-first semantics

`clean_csv.py` is a deterministic standard-library CSV engine. It does not know any official dataset and never infers units, keys, token meanings, or population properties. Compile rules only after reading the actual workorder, data dictionary, field semantics, per-metric units, QC limits, replicate/aggregate structure, and output contract. `assets/rules.template.json` is readable, valid JSON; `assets/data_dictionary.template.csv` records why each rule is justified. Both are explicitly synthetic templates.

The fixed workorder is:

`decode → parse → normalize → classify → convert_units → precision → qc → duplicates → export`

A rule file must state this exact sequence in `workorder`; the engine rejects reordered/unknown phases rather than silently doing something else. Input bytes and rule bytes are SHA-256 hashed before processing. Source CSV and rules are never edited.

## CSV decoding and malformed input

- `input.encoding` defaults to `utf-8-sig`; decoding is always strict. `auto` tries `encoding_candidates` in listed order and records the selected candidate. Successful decoding is not proof against mojibake; inspect suspicious text. Use a declared legacy encoding only with evidence.
- `input.delimiter` is one character or `auto`. Auto detection is restricted to comma, tab, semicolon, and pipe and is recorded. Specify it when the workorder does.
- A header is required. Empty/duplicate header names and absent mapped source/unit columns are fatal.
- `malformed_rows: "error"` (default) rejects inconsistent row widths. `"pad"` explicitly pads short rows with missing cells and creates `__extra_N` columns for overflow, with warnings; it never fabricates values.
- A header-only CSV is valid and exports a header-only cleaned table plus an `empty_cleaned_table` warning. A zero-byte file is fatal because it has no header.
- I/O, permission, JSON, encoding, and CSV parser failures return nonzero and, when the output directory is writable, leave an honest `result.json` with `status: "failed"`.

## Fields and tokens

`fields` is an insertion-ordered object keyed by output name. Output names may use Unicode letters/digits/`_`/`.`/`-` (e.g. `编号`, `结果`), must start with a letter, be at most 64 chars, and contain no spaces or leading underscore; generated suffixes (`__qc_status`, `__qualifier`, `__limit_value`, numeric `__exact`) and reserved columns (`__source_row`, `__analysis_include`, `__analysis_reason_code`) cannot be shadowed. Unmapped input columns that collide with any generated output name are rejected (exit 2); map them or set `extra_fields: "drop"`.

Each field supports:

| Key | Meaning |
|---|---|
| `source` | Exact input header; defaults to output name. Each source can be mapped once. |
| `type` | `decimal`, `integer`, `string`, `categorical`, or `datetime`. |
| `datetime_format` | Required for `datetime`: a strict `strptime` pattern from the dictionary. |
| `source_timezone` | IANA zone attached to naive parsed datetimes; validated at rule compile time. |
| `target_timezone` | IANA zone for explicit conversion; output is ISO 8601. |
| `description`, `semantic_role` | Human audit semantics; not executable instructions. |
| `required`, `trim` | Booleans. Required missing values are errors, never imputed. |
| `unicode_normalize` | `null`, `NFC`, or `NFKC`; raw text is still preserved. NFKC can change meaning, so use only when declared. |
| `tokens` | Additional field-specific token arrays, combined with global `tokens`. |
| `allowed_values`, `casefold` | Categorical domain and case-insensitive membership. Invalid categories become `invalid_storage`. |
| `decimal_separator`, `thousands_separator` | Explicit `.`/`,` numeric storage conventions; distinct and applied before strict numeric parsing. |

Global token categories are `missing_tokens`, `not_detected_tokens`, `below_limit_tokens`, `above_limit_tokens`, `invalid_tokens`, `not_applicable_tokens`, and `suspected_sentinel_tokens` (default `-999`, `-9999`, `9999`, `-99999`, `99999`). Matching is exact after trimming and Unicode case folding. Ambiguous tokens in two categories are rejected. Defaults are examples of common storage conventions, not universal scientific semantics: override them when the dictionary says otherwise. In particular, do not treat `NA`, zero, blank, `ND`, and `<LOD` as interchangeable. `suspected_sentinel_tokens` is a safety net, not a declaration: matching cells become status `suspected_sentinel` (empty, error issue, `needs_review`); declare them in `missing_tokens` to make the meaning authoritative, or set `suspected_sentinel_tokens: []` if the literal is a real value. Whitespace-only cells are trimmed to empty and classified `missing` (profiling reports `whitespace_only_cells`).

For numeric cells, exact `<`, `<=`, `≤`, `>`, `>=`, and `≥` qualifiers followed by a finite decimal are parsed deterministically. The qualifier and threshold are stored separately. Censored values do not receive a substituted numeric measurement.

## Observation statuses and no-imputation invariant

Every mapped input cell receives one status:

- `valid`: finite numeric value, including a nonzero result after conversion;
- `valid_text`: valid string/category;
- `true_zero`: exact numeric zero with no qualifier that remains zero after conversion;
- `missing`: declared missing token or blank;
- `not_detected`: declared ND token;
- `below_limit` / `above_limit`: censored numeric threshold, with `qualifier` and `limit_value` retained;
- `invalid_storage`: malformed numeric/category, declared storage error, non-integer integer result, or precision failure;
- `invalid_unit`: absent or undeclared unit conversion;
- `not_applicable`: declared not-applicable token.

Missing, censored, invalid, and not-applicable cleaned measurement cells are empty, not zero, not the detection limit, and not an estimate. `raw_values.csv` stores every original cell, including unchanged and invalid cells. `observations.csv` retains raw/clean values and statuses for every mapped cell. True zero remains numeric zero and is counted separately.

## Units and precision

Numeric fields may declare one fixed `unit` or a `unit_field`, never both. `target_unit` activates conversion. `unit_conversions` maps exact source-unit strings to decimal-string parameters:

`target_value = source_value × factor + offset`

Use enough decimal digits for exact factors; calculations use `decimal.Decimal`, not binary floats. Units are NFKC-normalized and the micro sign U+00B5 folds to Greek mu U+03BC before lookup (`µg/mL` == `μg/mL`); other aliases (e.g. `ug/mL` without mu, `mg/L` vs `mg/kg` needing density) are NOT guessed: declare them in `unit_conversions` (factor `1` for physical identity) or they produce `invalid_unit`. Unknown, blank, or unmapped units produce `invalid_unit`, an error issue, and an empty cleaned value.

Choose one output precision rule per numeric field:

- `decimal_places`: integer 0–30, fixed decimal places;
- `significant_figures`: integer 1–30, or `"preserve"` (round the converted value to the significant figures of the source literal; recommended for unit conversions so precision is not silently lost);
- neither: canonical non-exponential decimal formatting without significant-digit rounding.

Every numeric field also emits `<field>__exact` (and `observations.csv` column `exact_value`): the unrounded Decimal conversion result as a plain decimal string. `cleaned` keeps the declared precision; consumers needing full precision use `__exact`/`exact_value`. The validator independently checks `raw × factor + offset == exact_value` and `cleaned == round(exact_value)` when `--input/--rules` are supplied. Example: `1.2345 mg/kg` with factor `0.001` gives exact `0.0012345`; `significant_figures: "preserve"` keeps `0.0012345` (5 sig figs) instead of rounding to `0.0012`. The data dictionary decides the rounding mode (e.g. Chinese lab standards may require `ROUND_HALF_UP` instead of the default `ROUND_HALF_EVEN`).

`rounding` defaults to `ROUND_HALF_EVEN`; all supported Decimal rounding modes are listed in the script validation. Explicit precision preserves trailing zeros. Limits are converted with the same factor/offset but are **not rounded to measurement precision**, preventing a small nonzero LOD from becoming a displayed zero. Their raw qualified cell also remains available.

Optional `min` and `max` are inclusive QC bounds applied to the converted, rounded value. `out_of_range_severity` is `warning` or `error`. `out_of_range_action` is `flag` (default: value retained and flagged) or `exclude` (only where the workorder authorizes exclusion as a hard physical/QC bound): with `exclude` the cleaned cell is emptied with status `excluded_physical_violation`, exact value/limit/raw stay in logs, and the issue remains `needs_review`. No value is ever clipped/capped by a bound.

`authority_type` may be `"standard"` for physical-identity normalizations that do not change meaning (trim, NFKC, full-width digits, Unicode minus, micro-sign folding, declared unit identity). Standard-authority decisions still need a truthful `authority` text (e.g. "SI unit identity; ISO 8601").

## Datetime normalization

`datetime` fields parse with the declared `datetime_format` (a single strict strptime pattern) or `datetime_formats` (ordered list of declared patterns; first match wins and the chosen pattern is recorded in `observations.csv.datetime_format`). A value matching none is `invalid_storage` (`invalid_datetime_storage`), never a guess. Ambiguous day/month order is not auto-detected; declare the pattern. A naive parsed value receives `source_timezone` when declared. Converting a naive value to `target_timezone` without a declared `source_timezone` (or `%z` in the pattern) is `invalid_storage` (`ambiguous_timezone`), because the intended instant is unknown. Aware values convert with `zoneinfo` (DST-aware). Output is `datetime.isoformat()` (ISO 8601); the raw string, format, and zone pair remain in `observations.csv` (`datetime_format`, `timezone_from`, `timezone_to`) and the change log. No date is inferred from dtype or locale.

## Distribution diagnostics (flag-only)

Optional `diagnostics.iqr` declares numeric `fields`, a fence multiplier `k` (decimal string, default `"1.5"`), and `min_n` (default 4). After duplicate retention, the engine computes Q1/Q3 by linear interpolation (R type-7) in exact Decimal arithmetic over retained `valid`/`true_zero` cleaned values, and flags values outside `[Q1 − k·IQR, Q3 + k·IQR]` as warning issues (`iqr_outlier_flag`) with full fence evidence; `iqr_fence_summary` records n, quartiles, fences and flagged rows. This is a descriptive sample summary of the cleaned table, not population inference. **No value is ever edited, removed, capped, or imputed by a diagnostic.** A keep/drop/cap decision requires explicit workorder authority plus physical-bound and source justification, recorded separately. Fields with fewer than `min_n` valid values receive `iqr_diagnostic_skipped` and no flags.

## Duplicate and conflict rules

`keys.primary` lists mapped fields forming the declared key. Optional `keys.normalize` (ordered list from `strip`, `nfkc`, `casefold`, `collapse_ws`, `strip_zero_width`) normalizes each key component before grouping; the normalized key is written to `duplicates.csv.key_json` and records remain in evidence. Blank key components (before or after normalization) are errors and are not grouped. Duplicate grouping runs AFTER unit conversion and precision normalization, so `5 mg/L` and `5 µg/mL` that convert to the same target value are grouped. Exact-key groups compare all mapped fields (key fields excluded from conflict detection; generated `__` columns excluded):

- `duplicates.retention: "keep_all"` flags and retains every row;
- `"first"` / `"last"` collapses only a group with **no cleaned-field conflicts**;
- any conflicting exact-key group is an error and all its rows are retained, regardless of retention;
- removed rows remain in `raw_values.csv` and `observations.csv` with `retained=false`, and receive a row-level `duplicate_remove` change record.

`duplicates.near` optionally declares `keys`, `compare_fields`, per-numeric-field `numeric_tolerances` (absolute differences in cleaned target units), `text_casefold`, and `match_missing`. A near match requires nonblank near keys and equivalence in every comparison field. Near duplicates are pairwise flagged with evidence and **never automatically removed**. Blank near keys are not evidence of similarity. With `match_missing=false` (default), nonvalue cells do not match.

`duplicates.csv` records group/pair kind, key JSON, member/retained/dropped source rows, conflicting fields, and raw-plus-clean evidence. Source rows are 1-based data records excluding the header; `source_line` records the CSV parser line for traceability.

## Decisions, triage, and the review queue

Optional `decisions` (see [audit-and-replay.md](audit-and-replay.md) and `assets/decision_plan.template.json`) records the authorized processing decisions: problem, linked issue `codes` / `change_types`, optional field scope, action, **authority** (workorder clause / dictionary row / dated human confirmation) with `authority_type`, `resolution_class`, evidence refs and rationale. Field-scoped decisions beat global ones; an ambiguous tie is a hard error. Uncovered keys receive synthesized `AUTO_*` default-policy decisions citing the hashed rules file.

Default triage (overridable only by an explicit decision, never the no-imputation invariant): deterministic rule-authorized classifications/conversions/retention are `auto_applied`; anything implying lost, conflicting or judgment-dependent information — invalid storage/unit/category/datetime, ambiguous timezone, required missing, key conflicts/missing keys, near duplicates, QC-range and IQR flags — is `needs_review`. `blocked` exists only when a decision declares it. `review_queue.csv` lists exactly the `needs_review`/`blocked` issues with conservative action, candidate options and required evidence; the validator enforces this coverage and that every `auto_applied` decision carries an authority.

## Exported artifacts

| File | Contract |
|---|---|
| `cleaned.csv` | Retained wide rows; `__source_row`, `__analysis_include` (`true`/`false`), `__analysis_reason_code` (`ok` or blocking codes), cleaned values, per-field `__qc_status`, `__qualifier`, `__limit_value`, and (numeric fields) `__exact`. Unmapped source fields are preserved by default. `__analysis_include=false` marks rows needing review (invalid/sentinel/excluded values or key conflict) without deleting them. |
| `raw_values.csv` | Long representation of every original source cell. |
| `observations.csv` | Long mapped-cell provenance, statuses, units, conversion parameters, unrounded `exact_value`, datetime format/timezone pair, retention, duplicate groups. |
| `change_log.csv` | Deterministic `change_id`, row/field, raw/clean values, conversion, rule path, detail, and `decision_id` linkage (semicolon-joined per change-type token). `field="*"` denotes row-level duplicate removal. |
| `issues.csv` | Deterministic `issue_id`, severity, dataset/row/field scope, code, raw evidence JSON, resolution, `decision_id`, and `resolution_class`. |
| `duplicates.csv` | Exact/near groups, conflict/retention evidence and `retention_reason`. |
| `decisions.csv` | Executed decision ledger: explicit + synthesized defaults, origin, authority chain, resolution class. |
| `review_queue.csv` | Exactly the needs_review/blocked issues; conservative action, options, required evidence, status open. |
| `quality_report.json` | Counts recomputed by reading actual exported cleaned data and logs, including resolution-class, decision and review-queue counts; no means, population variance, experimental uncertainty, or other inference from aggregate transcriptions. |
| `manifest.json` | Input/rule/output hashes, selected encoding/delimiter, script hash, Python version, workorder, and placeholder-based reproduction command. |
| `result.json` | Exact supplied `case_id`, honest status, summaries (incl. needs_review/blocked counts), sources, errors/warnings, uncertainty, artifact references, and hashes. It is a baseline to reconcile with the current case output contract, not a universal official schema. |

Optional downstream artifacts (separate scripts, same reconciliation discipline): `profile.json`/`profile.md` (P1), `cleaning_report.md`/`before_after.csv` (P4), `replay_cleaning.py`/`run_all.sh`/`replay_report.json` (P5). See [audit-and-replay.md](audit-and-replay.md).

CSV exports are UTF-8 with LF newlines; JSON is UTF-8, sorted-key, indented JSON. File writes use atomic replacement. Deterministic IDs and ordering make repeated runs on unchanged paths/bytes reproducible. Absolute source paths in the manifest are provenance, not dependencies.

## CLI

```bash
python3 scripts/clean_csv.py \
  --input /path/source.csv --rules /path/rules.json \
  --output-dir /path/run --case-id 'exact-case-id'
```

Add `--fail-on-error` to return 5 after writing all artifacts if error-severity QC issues exist. Exit 0 means the cleaning process completed, **not** that the data are issue-free; inspect `result.json` and `issues.csv`. Exit 2 denotes input/rule/I/O failure; exit 3 denotes unexpected processing failure.

```bash
python3 scripts/validate_outputs.py --output-dir /path/run \
  --input /path/source.csv --rules /path/rules.json --case-id 'exact-case-id'
```

The validator checks artifact references, output/source hashes, every raw cell when `--input` is supplied, observation/wide-table consistency (including `exact_value`/`__exact`), recomputed `__analysis_include`/`__analysis_reason_code`, duplicate accounting, and recomputed quality counts. It exits 0 for valid artifacts, 1 for validation failures, and 2 when validation cannot complete. `--fail-on-severity error|warning` additionally enforces QC severity. `--result-contract` accepts a JSON string array, `{ "fields": [...] }`, or JSON Schema `{ "required": [...] }` and checks required top-level result fields; map more complex case-specific contracts in the runtime agent.


## v3 additions quick reference

- **Statuses added**: `suspected_sentinel` (token matched; empty; error issue, `needs_review`), `excluded_physical_violation` (`out_of_range_action: "exclude"` and bound violated).
- **Rule keys added**: `keys.normalize`; `duplicates.retention: "most_complete"`; `out_of_range_action: "flag"|"exclude"`; `significant_figures: "preserve"`; `datetime_formats: [...]`; token category `suspected_sentinel_tokens`; `authority_type: "standard"`.
- **Numeric parsing**: NFKC full-width digits/separators and Unicode minus U+2212 accepted in numeric literals; raw text is never altered.
- **Review-queue additions**: `suspected_sentinel` has explicit conservative options; out-of-range issues keep `needs_review` unless an explicit decision is declared.
- **Companion artifacts (separate scripts, not core hashed files)**: `field_issue_list.csv`, `chart_recommendations.csv`, `imputation_policy.csv`, `outlier_decisions.csv`, `downstream_readiness.json/.md`, `accounting_waterfall.json/.csv`, `cleaned.schema.json` (P4 companion `downstream_readiness.py`); optional authorized `imputed.csv`/`imputation_report.json` (`apply_imputation.py`); `crosstable_key_map.csv`/`crosstable_alignment.json` (`align_tables.py`, alignment only); `db_field_catalog.csv`/`db_schema.json` (`sqlite_catalog.py`, read-only); `draft_rules.json`/`draft_rules.meta.json` (`draft_rules.py`).
