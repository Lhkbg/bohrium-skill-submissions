# Honest chart and encoding selection

Start with the data structure and analytical purpose, not a preferred chart. Read the dictionary, units, measurement limits, replicate structure, censoring flags and source query. Record what each row and independent unit represent.

| Purpose / structure | Useful encoding | Cautions |
|---|---|---|
| Two numeric variables, relationship or anomaly inspection | Scatter: x/y position; redundant color + marker for group | Show uncertainty when supplied and defined; do not imply causation or add an unjustified trend. |
| Ordered numeric/date x, repeated trajectory | Line + points, grouped by redundant color/marker/linestyle | Sort within group; lines are inappropriate for unrelated categories or across missing/censored intervals. |
| Category comparison with a quantitative summary | Zero-baseline bar, grouped with color + hatch; show n and defined error | Bars encode length from zero. Means need dispersion/CI and enough replication; counts need a clear denominator. |
| Distribution across categories | Boxplot plus actual points | Show n; boxplot quartiles can hide multimodality and tiny-n instability. Censored values are not exact observations. |
| One numeric distribution | Histogram with outlined, redundant group styles | State bin count/boundaries and sample size; bin choices affect appearance. Avoid stacked opacity that becomes unreadable. |
| Several outcomes, units or scales | Aligned, clearly labeled small multiples | Prefer panels to dual axes. Shared scales aid comparison; independent scales must be explicit. |
| One value per row–column pair (correlation/agreement matrix) | Heatmap: position for identity, luminance-varying color for value, every cell annotated | Diverging norm centered at 0 only when data span zero; cells are native vector rectangles, never imshow raster; one observed value per cell (duplicates fail). |
| Part-of-whole composition across categories | Stacked bar from zero with part hatches and explicit stack totals | Parts must be exact nonnegative values; no error bars on stacks; few parts only. |

## Research-scenario coverage

| Scenario | CLI encoding | Notes |
|---|---|---|
| 对比 comparison | bar (zero baseline + n + defined uncertainty) / box | box when distribution shape matters |
| 趋势 trend | line + points, broken at recorded gaps | ordered/date x only |
| 分布 distribution | histogram (explicit bins) / box + points | state bins and n |
| 相关 correlation | scatter (two-position) / heatmap (matrix) | no unjustified trend surface |
| 组成 composition | stacked_bar with totals | part-of-whole; pie rejected for comparison |
| 多变量 multivariate | panels + redundant group color/marker; heatmap for correlation matrix | scatter-matrix/parallel-coordinates via reviewed custom path |
| 地理 geographic | **outside CLI** | requires licensed basemap/geometry; reviewed custom path, never a fabricated map |

## Exploratory vs publication mode

`mode: "publication"` (default) enforces journal canvas, typography floors, 300 dpi, vector masters, grayscale proof, and a mandatory `selection_rationale` (chosen_reason + rejected alternatives). `mode: "exploratory"` relaxes canvas/typography enforcement for fast iteration but **labels the caption EXPLORATORY and never claims publication-ready**; honesty invariants (three data states, zero baseline, no dual axes, source lineage) still hold. Re-render in publication mode and re-inspect before submission.

## Data shape

- **Long:** map existing columns to x, y, group, panel and uncertainty. Stable row IDs preserve source lineage.
- **Wide:** explicitly list value columns and melt to named condition/value fields. Retain all ID columns. Verify row multiplication is exactly expected. Do not guess which columns are measures from dtype alone.
- **Mixed fields:** numeric parsing accepts finite decimal/scientific values. Unexpected text is an error, not missing. Dates require an explicit `date_fields` declaration and strict parsing. Time zones are removed only after successful pandas parsing; disclose this if scientifically relevant and normalize time zones upstream when needed.
- **Categories:** declare category and group order when order matters. The CLI rejects unlisted or absent requested labels rather than silently losing a group.

## Missing, zero and censored values

These are different states:

- Numeric zero is an observed value and remains plotted. It is invalid on a log scale; the CLI fails instead of dropping it.
- Only declared `missing_tokens` (explicit default `["", "NA", "ND", "<LOD"]`) and rows explicitly flagged missing go to `excluded_rows.csv` with raw literals and source-row reasons. CSV uses `keep_default_na=False`/`na_filter=False`; pandas never supplies an implicit NA vocabulary. Missing values are not zero and are not imputed.
- Strings such as `<0.5` and `>20` are parsed as left/right-censored **thresholds**, with status retained. For scatter/line, open downward/upward triangles mark the threshold. They are not connected as exact observations or included in bar/box/histogram summaries. An external status field can provide the same distinction and conflicts are errors.
- Detection-limit substitution, imputation and survival/censoring models are separate analytical decisions. Do not hide them in a plotting script.

## Labels, uncertainty and accessibility

Every axis needs a quantity and explicit unit (`unitless` is acceptable). Legends and panel titles show observed n; censored counts are separate. Shared CLI legend counts are labeled `overall` across panels, while panel titles and mapping rows are panel-specific. Define SD, SE, CI and multiplier in prose, not merely “error bars.” State transformations and whether they affect axis display or source values. The CLI changes only axis scale; values in `plot_data.csv` stay unchanged.

Use the Okabe–Ito color sequence with marker, linestyle or hatch redundancy, dark edges and adequate size. Do not rely on red/green alone. Keep text concise and readable. Technical export checks do not establish WCAG compliance or scientific adequacy.

## Avoid misleading choices

No truncated bar baseline, log bars, 3-D/area distortion, decorative area encoding or dual y-axes. Use panels for different units. Do not generatively redraw quantitative evidence. Do not overplot a smooth model or causal arrow unless separately justified and reproducibly computed. A figure caption should state what was actually drawn, exclusions, censoring, n, uncertainty, scales, panels and limitations.

Record why rejected chart types were rejected, not only why the chosen one fits:

- **Pie/donut for category comparison:** angle and area are the least accurate encodings (Cleveland–McGill ranking: position > length > angle/area > color); unordered categories compare worse than zero-baseline bars. Acceptable only for a genuine part-of-whole with few slices and explicit percentages.
- **Bars for an ordered/time trajectory:** bars encode magnitude-from-zero per discrete category; they hide continuity and imply independent categories. Use line + points for trajectories.
- **Dual y-axes:** the crossing point and relative slopes are arbitrary consequences of two independent scales; use aligned panels with explicit units.
- **Truncated bar baseline:** bar length must encode value from zero; a truncated axis exaggerates differences. If focus on small deviations is needed, use a point/line display with an explicit axis range instead.
- **Area/volume encodings of a single quantity:** perceived area scales nonlinearly and exaggerates ratios; prefer position or length.
- **Too many categories in one panel:** beyond roughly 8–10 series, redundant color/marker cycles become unreadable; facet, aggregate with disclosed rules, or show a ranked summary instead of cramming.
