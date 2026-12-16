# Reproducible export, font and inspection protocol

## Deterministic workflow

1. Freeze the source and spec; record SHA-256 hashes, SQL text/table, source rows and wide-to-long mapping.
2. Use `scripts/plot.py` with an empty output directory. The same input/spec and installed library versions produce deterministic labels and exports. PDF/SVG timestamps and SVG hash salt are fixed; no random jitter or network resource is used. Boxplot points use deterministic spacing.
3. The script always requests actual `figure.pdf`, `figure.svg` and `figure.png`. PDF/SVG contain vector primitives; SVG text remains text (`svg.fonttype=none`) rather than a raster wrapped in a vector container. PNG is a preview, not the editable master.
4. Inspect the actual PNG visually after creation (available image-reading tool, not only a successful exit code). Check clipping, overlap, font glyphs, marker/linestyle separation, panel labels, legend sample sizes, censoring marks, uncertainty and axis scales. Revise the spec and rerender if needed.
5. Rerun `validation.json` checks on actual outputs and verify every `result.json` artifact reference exists. Helper artifact and validation paths are run-relative so the output directory can move. Technical checks cannot certify scientific meaning, final accessibility or journal compliance.

## Reviewed custom Matplotlib scripts

When a scientifically required chart is outside the five CLI types, do not force it into an unsuitable supported type. Create and review a deterministic task-specific script under `/app/work` (or disclose why another available renderer is needed). Before delivery, require all of the following:

1. Read-only input, `keep_default_na=False`/`na_filter=False` for CSV, explicitly declared missing tokens, raw-value source rows and an exclusion/censoring ledger. Zero stays observed.
2. Source/spec/query hashes, exact command, seed, library versions and the custom script's SHA-256. Save a data-to-encoding map with actual panel/group/censored counts and clearly scoped legend counts.
3. Scientific labels, units, scales, uncertainty definitions, a factual caption and limitations. No generative replacement of quantitative evidence.
4. Real PDF/SVG vector masters and PNG preview when those formats are required. Keep SVG text editable where applicable; do not call raster wrapped in PDF/SVG editable vector.
5. Actual file/hash/header/EOF/SVG-vector/text/PNG-decode checks, relative existing result references, and visual inspection of the final PNG for clipping, glyphs, legend counts and scientific encoding. Record unperformed or infeasible checks as unknown/null, never as passes.

The custom script is a reviewed extension, not a `plot.py` CLI result. Preserve its code and provenance beside the task outputs and rerun all final checks after copying or renaming.

## Publication-grade export

The optional `export` block turns the helper into a journal-sized deliverable:

| Option | Meaning | Default |
|---|---|---|
| `journal` | Column-width preset: `nature_single` 89 mm, `nature_double` 183 mm, `elsevier_single` 90 mm, `elsevier_15` 140 mm, `elsevier_double` 190 mm, `ieee_column` 88.9 mm, `ieee_text` 181.9 mm. Mutually exclusive with `figsize`. | none |
| `height_mm` | Canvas height with a journal preset (20–240 mm; Nature page height limit 170 mm). | width × 0.72 |
| `font_scale` | Multiplies all text sizes; presets default to 0.75 so labels land near 5–7 pt at final column width. | 1.0 (0.75 with preset) |
| `dpi` | PNG preview resolution, 72–1200. Publication raster requires ≥300. | 300 |
| `min_font_pt` / `min_linewidth_pt` | Hard floors checked against actually rendered artists before export. | 5 / 0.25 |

Typography audit: every visible non-empty Text artist and every visible drawn line/patch edge on visible axes and legends is measured; the minimum font size and line width are recorded in `validation.json` (`typography`). Falling below a floor exits 2 with the measured value — the figure is not exported as "publication-ready" with 3 pt text.

Grayscale proof: `figure_grayscale.png` is a luminance render of the actual PNG. `validation.json.accessibility` lists the Okabe–Ito colors used, their minimum pairwise relative-luminance difference, and a warning when it is <0.10. This screens grayscale printing; it does not certify color-vision accessibility. Redundant marker/linestyle/hatch encoding is the actual guarantee, and the final PNG must still be inspected visually.

## Analyze-first recommendation and reproducible code

- `scripts/analyze_and_recommend.py --input SRC --output-dir DIR --purpose "research question" [--x --y --group --panel | --purpose-from-spec SPEC]`: profiles variable types/distributions (observe-only), applies a documented purpose+structure decision table, and writes `chart_recommendation.json/.md` (recommended chart, chosen_reason, rejected alternatives, per-column profile) plus a `recommended_spec.json` skeleton with purpose/selection_rationale pre-filled. It is a **proposal**: verify semantics against the dictionary before plotting. Geographic purpose returns no CLI chart (boundary declared).
- `scripts/gen_replay.py --output-dir RUN`: freezes the spec + input hash + figure hashes into `reproduce_figure.py` (regenerates figure.pdf/svg/png/grayscale + data ledgers byte-for-byte on the same library versions, writes `replay_report.json`) and `run_all.sh` (recommend → plot → reproduce, one command). Refuses to package a failed or changed run.
- Mandatory publication outputs: chart-selection rationale (`selection_rationale` in spec, echoed to caption and mapping), encoding explanation (`encoding_explanation`), and reproducible code (`reproduce_figure.py`). `mapping.json` records mode, rationale, encoding explanation, source/query hashes and library versions.

## Metadata checks performed

- Nonempty PDF/SVG/PNG/grayscale and SHA-256/byte counts.
- PDF header and trailing EOF marker.
- SVG XML parsing, at least one vector primitive, no embedded raster image and text elements retained.
- PNG decode, finite pixels, dimensions and actual dpi versus the requested canvas width.
- Rendered minimum font size and line width versus the declared floors.
- Zero-valued observed y rows retained, exclusion ledger count, zero bar baseline policy and absence of dual axes.

The script does not parse every possible PDF object or claim full preflight compliance. External publisher checks may still be needed for page size, fonts, color profile, resolution and ink coverage.

## Chinese and fallback fonts

The script detects CJK characters in the spec and plotted category labels. It tries installed Noto/Source Han/WenQuanYi/YaHei/SimHei/Unicode candidates and verifies glyph coverage with FreeType before export. `validation.json` records the selected font, path and attempts. If no installed font covers the characters, it exits nonzero rather than accepting missing-glyph boxes. Inspect the PNG anyway: glyph presence does not guarantee good layout.

No font is downloaded. On another machine, install a licensed CJK font through the environment's normal process or change the spec's text. Font paths and available fallbacks are machine-specific and recorded, not assumed.

## Failure behavior and outputs

Expected source, spec, numeric/date, censoring, font, rendering, export or validation failures produce an error `result.json`, stderr message and exit 2; unexpected failures exit 3. Partial exports are never labeled successful. Use a new output directory or `--overwrite` only for generated artifacts. Inputs are never edited and SQLite is opened read-only.

Successful outputs:

- `figure.pdf`, `figure.svg`: editable vector masters; `figure.png`: raster preview.
- `plot_data.csv`: source-row-linked values/statuses actually plotted or marked, including thresholds.
- `excluded_rows.csv`: explicit exclusion ledger.
- `caption.md`: generated factual caption, with synthetic label when declared.
- `mapping.json`: data-to-encoding mapping, n, scales, transformations, lineage, command template and versions.
- `validation.json`: artifact metadata, font record and technical assertions.
- `result.json`: honest status, artifact references, row counts, errors/limitations.

Example:

```bash
python scripts/plot.py \
  --input assets/synthetic_measurements.csv \
  --spec assets/plot-spec.example.json \
  --output-dir /app/work/synthetic_figure
```

For the required runtime deliverable, copy/verify final artifacts under `/app/output` and inspect the preview there.
