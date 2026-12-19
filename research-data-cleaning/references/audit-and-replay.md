# Profiling, structured report, and hash-verified replay

## P1 profiling (`scripts/profile_csv.py`)

Observe-only; runs before any rule is compiled and never modifies the input (the
script re-hashes the source after profiling and fails if it changed).

```bash
python3 scripts/profile_csv.py --input SRC.csv --output-dir WORK/profile --case-id CASE
```

`profile.json` / `profile.md` record: encoding candidates tried and the selected
candidate, delimiter detection, header anomalies, ragged-row count; per column the
cell/blank/distinct counts, numeric parse rate, literal inventory (capped), candidate
missing/censoring tokens, and descriptive numeric summaries (min/quartiles/max/IQR
fences, zero/negative counts). Full-row exact duplicate groups are previewed.
Profiling emits **observations and candidate hypotheses, not decisions**: every rule
compiled later must cite profile evidence or the dictionary/workorder. Quartiles are
descriptive sample statistics, never population claims. Exit 0/2/3 as the engine.

## P2 decisions and triage

The `decisions` block of `rules.json` (template: `assets/decision_plan.template.json`)
is the decision plan. Each record: `problem`, `codes` (issue linkage) and/or
`change_types` (change-log token linkage), optional `fields` scope, `action`,
`authority` + `authority_type` (workorder / dictionary / default_policy /
human_confirmation), `resolution_class`, `evidence_refs`, `rationale`.

Linkage rules: field-scoped decisions beat global ones; two equally specific matches
for one key are a hard error (exit 2), never a silent pick. Keys without an explicit
decision receive a synthesized `AUTO_*` decision whose authority is the hashed rules
file plus the default triage table in `rules.md`. The executed ledger is
`decisions.csv` (explicit + synthesized, with origin).

Triage classes: `auto_applied` (deterministic, authorized), `needs_review` (conservative
disposition applied, queued), `blocked` (field-level downstream block only when the
workorder declares it). **Unattended default:** needs_review items keep raw values,
leave affected cleaned cells empty or flagged, and the pipeline still delivers honest
partial results with `review_queue.csv` — semantics are never guessed to make a run
"pass". Human confirmation enters as a new decision record (authority_type
`human_confirmation` with the dated record location) and a rerun, never a hand-edit.

## P4 structured report (`scripts/make_report.py`)

```bash
python3 scripts/make_report.py --output-dir OUT [--profile WORK/profile/profile.json]
```

Reads only actual exported artifacts. Recomputes all counts via the engine's
`compute_quality` and **fails exit 1 if they differ from `quality_report.json`**.
Produces:

- `cleaning_report.md`: (1) problem finding table (code × count × severity ×
  resolution class); (2) processing decisions with the authority chain
  (authority → decision_id → change/issue records → cells) and per-decision impact;
  (3) per-field impact assessment (changed rows, ratio with explicit denominator,
  retained status counts); (4) human confirmation queue; (5) reproduction pointers.
- `before_after.csv`: per field changed rows/ratio, status counts, example raw →
  cleaned, action counts. Cell-level detail stays in `observations.csv` /
  `change_log.csv`.

The validator independently reconciles `before_after.csv` changed-row counts against
the change log. Report numbers are recomputed, not transcribed.

## P5 replay kit (`scripts/gen_replay.py`)

```bash
python3 scripts/gen_replay.py --output-dir OUT
```

Refuses (exit 1) if the rules file or any core artifact hash differs from the manifest
— a tampered run is never packaged. Otherwise writes into OUT:

- `replay_cleaning.py`: self-contained; embeds the frozen rules JSON, input/engine
  SHA-256 and expected hashes of the nine core artifacts. The frozen rules are written
  back as exact UTF-8 bytes (not text mode) so a Windows LF→CRLF newline translation
  cannot change the rules sha256 cited in `decisions.csv` and break byte-replay.
  Reruns the engine and compares every core artifact byte-for-byte; writes
  `replay_report.json` (`verified`, per-file checks, mismatches). Exit 0 verified /
  1 mismatch / 2 cannot run. `manifest.json`/`result.json` are excluded from comparison
  because they carry absolute provenance paths; the nine core artifacts are
  path-independent.
- `run_all.sh`: one command for profile → clean → validate → report → replay:
  `bash run_all.sh [OUT_DIR] [SKILL_SCRIPTS_DIR]` (defaults embedded at generation).

Replay verification is optional under tight budgets; when skipped, record it as
unknown, never as passed.


## v3 notes

- `profile_csv.py` additionally reports `whitespace_only_cells`, `candidate_sentinel_literals` per column and top-level `key_candidates` (raw-unique single columns/pairs) — all observations, never decisions.
- `cleaned.csv` carries `__analysis_include`/`__analysis_reason_code` and numeric `__exact` columns; `observations.csv` carries `exact_value`; `duplicates.csv` carries `retention_reason`. The validator checks `raw × factor + offset == exact_value` and `cleaned == round(exact_value)` when `--input/--rules` are supplied, and compares `__exact` between observations and wide rows.
- `profile.json` records `input.header` (original column order) so `draft_rules.py` keeps input order even though JSON keys are sorted.
- The validator recomputes `__analysis_include` / `__analysis_reason_code` from exported issues (key conflicts, missing key) plus blocking observation statuses (invalid_storage/invalid_unit/suspected_sentinel/excluded_physical_violation), so the non-destructive filter flag cannot drift from the evidence.
- Replay hashes still cover the same 9 core files (their content now includes the new columns). Companion files (`field_issue_list.csv`, `downstream_readiness.*`, `chart_recommendations.csv`, `imputation_policy.csv`, `outlier_decisions.csv`, `accounting_waterfall.*`, `cleaned.schema.json`, `pipeline_summary.json`, `imputed.csv`) are advisory and intentionally outside the replay hash set.
