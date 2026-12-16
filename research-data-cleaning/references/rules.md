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

`fields` is an insertion-ordered object keyed by output name. Each field supports:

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

Global token categories are `missing_tokens`, `not_detected_tokens`, `below_limit_tokens`, `above_limit_tokens`, `invalid_tokens`, and `not_applicable_tokens`. Matching is exact after trimming and Unicode case folding. Ambiguous tokens in two categories are rejected. Defaults are examples of common storage conventions, not universal scientific semantics: override them when the dictionary says otherwise. In particular, do not treat `NA`, zero, blank, `ND`, and `<LOD` as interchangeable.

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

Use enough decimal digits for exact factors; calculations use `decimal.Decimal`, not binary floats. Identity is implicit only when source and target strings are identical and no explicit mapping exists. Unknown, blank, or unmapped units produce `invalid_unit`, an error issue, and an empty cleaned value. Units are case-sensitive by design; declare aliases explicitly only when justified.

Choose one output precision rule per numeric field:

- `decimal_places`: integer 0–30, fixed decimal places;
- `significant_figures`: integer 1–30;
- neither: canonical non-exponential decimal formatting without significant-digit rounding.

`rounding` defaults to `ROUND_HALF_EVEN`; all supported Decimal rounding modes are listed in the script validation. Explicit precision preserves trailing zeros. Limits are converted with the same factor/offset but are **not rounded to measurement precision**, preventing a small nonzero LOD from becoming a displayed zero. Their raw qualified cell also remains available.

Optional `min` and `max` are inclusive QC bounds applied to the converted, rounded value. `out_of_range_severity` is `warning` or `error`; out-of-range values are retained and flagged, not deleted or clipped.

## Datetime normalization

`datetime` fields parse with the declared `datetime_format` only; a mismatch is `invalid_storage` (`invalid_datetime_storage`), never a guess. A naive parsed value receives `source_timezone` when declared. Converting a naive value to `target_timezone` without a declared `source_timezone` (or `%z` in the pattern) is `invalid_storage` (`ambiguous_timezone`), because the intended instant is unknown. Aware values convert with `zoneinfo` (DST-aware). Output is `datetime.isoformat()` (ISO 8601); the raw string, format, and zone pair remain in `observations.csv` (`datetime_format`, `timezone_from`, `timezone_to`) and the change log. No date is inferred from dtype or locale.

## Distribution diagnostics (flag-only)

Optional `diagnostics.iqr` declares numeric `fields`, a fence multiplier `k` (decimal string, default `"1.5"`), and `min_n` (default 4). After duplicate retention, the engine computes Q1/Q3 by linear interpolation (R type-7) in exact Decimal arithmetic over retained `valid`/`true_zero` cleaned values, and flags values outside `[Q1 − k·IQR, Q3 + k·IQR]` as warning issues (`iqr_outlier_flag`) with full fence evidence; `iqr_fence_summary` records n, quartiles, fences and flagged rows. This is a descriptive sample summary of the cleaned table, not population inference. **No value is ever edited, removed, capped, or imputed by a diagnostic.** A keep/drop/cap decision requires explicit workorder authority plus physical-bound and source justification, recorded separately. Fields with fewer than `min_n` valid values receive `iqr_diagnostic_skipped` and no flags.

## Duplicate and conflict rules

`keys.primary` lists mapped fields forming the declared exact key. Blank key components are errors and are not grouped. Exact-key groups compare all cleaned output fields and generated QC fields:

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
| `cleaned.csv` | Retained wide rows; `__source_row`, cleaned values, per-field `__qc_status`, `__qualifier`, and `__limit_value`. Unmapped source fields are preserved by default. |
| `raw_values.csv` | Long representation of every original source cell. |
| `observations.csv` | Long mapped-cell provenance, statuses, units, exact conversion parameters, datetime format/timezone pair, retention, duplicate groups. |
| `change_log.csv` | Deterministic `change_id`, row/field, raw/clean values, conversion, rule path, detail, and `decision_id` linkage (semicolon-joined per change-type token). `field="*"` denotes row-level duplicate removal. |
| `issues.csv` | Deterministic `issue_id`, severity, dataset/row/field scope, code, raw evidence JSON, resolution, `decision_id`, and `resolution_class`. |
| `duplicates.csv` | Exact/near groups and conflict/retention evidence. |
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

The validator checks artifact references, output/source hashes, every raw cell when `--input` is supplied, observation/wide-table consistency, duplicate accounting, and recomputed quality counts. It exits 0 for valid artifacts, 1 for validation failures, and 2 when validation cannot complete. `--fail-on-severity error|warning` additionally enforces QC severity. `--result-contract` accepts a JSON string array, `{ "fields": [...] }`, or JSON Schema `{ "required": [...] }` and checks required top-level result fields; map more complex case-specific contracts in the runtime agent.
