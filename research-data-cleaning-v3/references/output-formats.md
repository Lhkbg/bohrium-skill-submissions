# 输出格式、学术规范与答复模板（research-data-cleaning v3）

本文件是 SKILL 核心手册的展开细则；所有声明的产物均由 `clean_csv.py`/`make_report.py`/`downstream_readiness.py` 等实际写出，数字由实际表重算。

## 1. 核心产物（`/app/output`，UTF-8；CSV 用 LF、JSON 稳定键序）

| 文件 | 关键列/字段 | 说明 |
|---|---|---|
| `cleaned.csv` | `__source_row, __analysis_include, __analysis_reason_code` + 每字段 `值, __qc_status, __qualifier, __limit_value` + 数值字段 `__exact`；`extra_fields=preserve` 的未映射列 | 主结果；`__analysis_include=false` 标记需复核行（不删行）；`__exact` 为未舍入 Decimal 字符串 |
| `raw_values.csv` | `source_row, source_line, field, raw_value` | 每个原始单元格（含未映射、被折叠行、非法值）的值 |
| `observations.csv` | `source_row, source_line, field, source_field, raw_value, raw_status, cleaned_value, cleaned_status, qualifier, limit_value, exact_value, source_unit, target_unit, conversion_factor, conversion_offset, datetime_format, timezone_from, timezone_to, retained, duplicate_group_id` | 逐格 before/after 与换算/时区证据 |
| `change_log.csv` | `change_id, source_row, source_line, field, change_type, raw_value, cleaned_value, unit_from, unit_to, rule, detail, decision_id` | 每个改动挂 `decision_id`；`field="*"` 为整行重复移除 |
| `issues.csv` | `issue_id, severity, scope, source_row, field, code, message, raw_value, evidence_json, resolution, decision_id, resolution_class` | 问题与分诊 |
| `duplicates.csv` | `duplicate_group_id, kind, key_json, member_source_rows, retained_source_rows, dropped_source_rows, conflict_fields, evidence_json, retention_reason` | 精确/近似重复；`key_json` 为规范化后的键；`retention_reason` 记录保留依据 |
| `decisions.csv` | `decision_id, origin, problem, category, codes_json, change_types_json, fields_json, action, authority, authority_type, resolution_class, evidence_refs_json, rationale` | 显式 + 合成的决策台账 |
| `review_queue.csv` | `queue_id, issue_id, decision_id, severity, resolution_class, source_row, field, code, message, raw_value, conservative_action, options_json, required_evidence, status` | 恰好覆盖 `needs_review`/`blocked` 议题 |
| `quality_report.json` | `input_rows, output_rows, raw_value_cells, status_counts, change_count, issue_count, issue_severity_counts, issue_resolution_class_counts, review_queue_count, duplicate_group_count, field_metrics,...` | 从实际导出重算的描述计数；无总体推断 |
| `manifest.json` | 输入/规则/脚本哈希、编码/分隔符、workorder、复现命令、Python 版本、`random_seed`（实测为 null，无随机步骤） | 复跑/来源证据 |
| `result.json` | 见 §4 | 平台/上级 Agent 的结构化索引；可映射到 `output_contract` |
| `cleaning_report.md` + `before_after.csv` | 问题发现 → 处理决策与授权链 → 字段影响（显式分母）→ 确认队列 → 复现 | `make_report.py` 生成；与 `quality_report.json` 不一致 exit 1 |
| `replay_cleaning.py` + `replay_report.json` | 9 个核心产物逐字节检查；`verified` 布尔 | 只在实跑后报告已验证 |

## 2. 状态与枚举

- 单元格状态（`__qc_status`/`cleaned_status`）：`valid`, `valid_text`, `true_zero`, `missing`, `not_detected`, `below_limit`, `above_limit`, `invalid_storage`, `invalid_unit`, `not_applicable`, `suspected_sentinel`, `excluded_physical_violation`。
- `severity`：`info`/`warning`/`error`；`result.status`：`completed`/`completed_with_warnings`/`completed_with_errors`/`failed`。
- `resolution_class`：`auto_applied`（有授权、确定性）/`needs_review`（保守处置并入队列）/`blocked`（仅显式决策声明）。
- 授权类型 `authority_type`：`workorder`/`dictionary`/`human_confirmation`/`default_policy`/`standard`。
- `duplicates.retention`：`keep_all`（默认）/`first`/`last`/`most_complete`。

## 3. 学术与报告规范红线

1. **零静默插补**：缺失/ND/删失/非法/疑似哨兵/排除格在 `cleaned.csv` 中为空，不得用均值、中位数、众数、0、LOD/2、上一观测或模型预测填充。授权插补只写独立 `<field>__imputed` 列到 `imputed.csv`（带 `imputation_report.json`：authorization、方法、参数、seed=null、风险），`cleaned.csv` 不变。
2. **语义保真**：`true_zero`（真 0）与 `missing`、`not_detected`、`below_limit`/`above_limit`、非法值、`suspected_sentinel`、`excluded_physical_violation` 不得混同；“检出限以下=0”的推断是错误。
3. **精确与可逆**：只用 Decimal；换算参数（factor/offset、源/目标单位）记录在 `observations.csv`/`change_log.csv`；`__exact` 保存未舍入结果；推荐 `significant_figures:"preserve"`，不得以过少小数位掩盖源精度；检出限/限量值不按测量精度舍入。
4. **精度口径显式**：每数值字段只用 `decimal_places` 或 `significant_figures` 之一；`rounding` 由数据字典决定（默认 `ROUND_HALF_EVEN`，标准可能要求 `ROUND_HALF_UP`）；报告位数与规则一致，不加未声明有效位。
5. **时间规范**：严格 `datetime_format`/`datetime_formats` + IANA 时区（`source_timezone`/`target_timezone`）；输出 ISO 8601 带偏移；无 `source_timezone` 的朴素时间转时区为 `ambiguous_timezone`，不猜；不自动猜 dd/mm、不解析 Excel 序列号（需先在规则中明确）。
6. **描述性≠推断性**：分位数、IQR 围栏、偏度、`downstream_readiness` 提示均为样本描述性信息，不是总体参数；不得报告总体均值/CI/p 值/因果/实验重复或机制结论。
7. **报告强对账**：`cleaning_report.md` 每个计数/比例由实际导出表重算并与 `quality_report.json` 一致（不一致 exit 1）；百分比写明分母（默认输入行数）；`accounting_waterfall` 展示 输入→去重→输出 与单元格变化口径。
8. **证据可定位**：每条实质结论附产物/行号/哈希或工单/字典条款；`authority` 写具体来源（如“工单 §2；字典第 12 行；2026-01-03 PI 确认”），不写“按惯例”。
9. **不确定性显式**：缺材料、语义未覆盖、时区/单位歧义、疑似哨兵、排除决定、契约缺字段都写入 `uncertainty` 与最终答复；不得用模糊措辞掩盖。
10. **不伪造未验证项**：未运行的校验/重放/导出写 `unknown`/`not_verified`（或 null+说明）；技术校验通过不等于科学结论正确或官方分数。

## 4. `result.json` 与 `output_contract` 映射

`clean_csv.py` 写出的 `result.json` 为基线，顶层键：
`case_id, status, summary, sources, artifacts, errors, warnings, uncertainty, reproducibility`。

当评测输入给出 `output_contract`：

1. `case_id` 逐字符复制当前 case 的值。
2. 读取当前 `output_contract`（字段数组 / `{fields:[...]}` / JSON Schema `{required:[...]}`）；把其声明的**全部字段**放到 `result.json` 顶层。
3. 能从真实产物映射的写真实值（如 `summary`→`result.summary`、`warnings`→`result.warnings`、`evidence_mapping` 可按字段问题清单与 observations 生成摘要）；无法映射的按契约允许的空值（null/空数组）填写，并在 `uncertainty` 写明“字段 X 无对应产物，原因 Y”，不得编造。
4. 保留基线字段与 truthful `status`；`artifacts` 用相对路径且文件必须存在。
5. 映射后必须再跑 `validate_outputs.py --output-dir OUT --case-id '<CASE_ID>' --result-contract contract_fields.json` 通过；`run_pipeline.py --contract ...` 会自动带上。

## 5. 伴生产物（`downstream_readiness.py`，可选，非核心哈希文件）

| 文件 | 字段/用途 |
|---|---|
| `field_issue_list.csv` | 字段级问题清单：`field, rows, valid_n, missing_n/rate, not_detected_n, below_limit_n/rate, above_limit_n, invalid_*, suspected_sentinel_n, excluded_physical_violation_n, true_zero_n, changed_cells, change_rate, issue_count, top_issue_code, duplicate_groups_involved, impact_scope, suggested_missing_strategy` |
| `downstream_readiness.json` / `.md` | 每字段：推断/声明类型、valid/censored/missing 计数与比例、偏度、零膨胀、`assumption_status`（如 >50% censored: 不建议报告均值；偏度>1 建议对数变换/非参数；n<5 仅描述） |
| `chart_recommendations.csv` | **仅字段级图表类型建议**（如 histogram/boxplot、bar），附注“ND/<LOD 作为独立类别/标记，不作为 0”；不生成任何图/SVG |
| `imputation_policy.csv` | 默认 `no_imputation_in_cleaned`；候选策略（mark_only / 仅授权派生列）、建议方法（LOD/2、LOD/√2、ROS、KM 或 median/mode/mean 派生）、风险与“需授权”标记；不执行插补 |
| `outlier_decisions.csv` | 由 issues 生成的异常分诊：`suspected_sentinel`、`below/above_qc_range`（Tier A/B）、`iqr_outlier_flag` → 当前处置、推荐动作、resolution_class/decision_id |
| `accounting_waterfall.json` / `.csv` | 行水位：input_rows → duplicate_rows_dropped → retained_output_rows；单元水位：raw cells、mapped cells、retained、valid/true_zero、nonvalue、changed；`analysis_include=false` 行数 |
| `cleaned.schema.json` | Table Schema 风格模式（数值 number、datetime 为 datetime、id 为 string 以保留前导零；空串表示非数值状态格；`__qc_status`/`__exact`/qualifier 为 string） |

## 6. 最终答复模板（固定格式，便于不同运行保持一致）

```
状态：<completed | completed_with_warnings | completed_with_errors | failed>；输入 N 行 → 输出 M 行（重复折叠 k 行；analysis_include=false x 行）
主要清洗决定：<字段→动作，1–3 条，各带依据（工单/字典/标准）>
问题摘要：error a / warning b；错误/警告代码：<code×n, ...>
待人工确认（review_queue 共 q 条，列前几条）：<source_row 字段 code → 保守处置与需提供的证据>
精度与单位：<目标单位/换算系数/小数位或有效数字来源；未换算的列及原因>
限制与未知：<缺失字典/单位/时区/契约字段/未验证项；重放：verified|unknown|failed>
产物：<result.json 路径；cleaned.csv；cleaning_report.md；downstream_readiness.md；可选 imputed.csv（仅授权时）>
```

不要只回“已完成/全部通过”；有 error/warning 必须报出；无法映射的契约字段要明说；不要把技术校验通过表述为科学结论或官方分数。
