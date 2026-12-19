---
name: research-data-cleaning
description: "科研汇总表 CSV 的可审计清洗：先只读画像（编码/分隔符/解析率/疑似哨兵/候选键），再用外置规则按 decode→parse→normalize→classify→convert_units→precision→qc→duplicates→export 执行；逐格保留原值、before/after、__exact 未舍入值与授权决策链，区分 missing/not_detected/below_limit/true_zero/suspected_sentinel，精确单位换算与 ISO 8601 时区规范化，冲突重复保留并记录 retention_reason，不确定项进入 review_queue.csv，并以 __analysis_include 标记可直接分析的记录；输出 cleaned/raw_values/observations/change_log/issues/duplicates/decisions/review_queue/quality_report/cleaning_report 与可复跑 replay，附下游就绪、字段级问题清单、图表类型建议、插补策略、SQLite schema 探查、多表简单键对齐与草拟规则。适用于科研表格清洗、缺失/异常/重复/单位/日期格式处理、数据质量报告与可复现流水线（含 /input/case.json + output_contract 评测任务）。不用于统计建模、假设检验、因果推断、发表级绘图；默认禁止插补（仅明确授权时写入独立 __imputed 派生列）；XLSX/PDF 须先确定性抽取为 CSV。"
---

# 科研数据清洗与处理（Research Data Cleaning）v3

**画像 → 决策 → 执行 → 对账 → 重放** 的确定性流水线：规则外置、逐格留证、报告数字从结果表重算、同输入字节级复跑。仅用 Python ≥3.9 标准库，无网络、无 API Key。

> 唯一事实来源：`/input/case.json`、`/input/task.md`、工单/数据字典、`environment/resources.yaml` 与实际 CSV。本文件数字均为**合成示例**，不是正式答案或官方分数。

## 0. 60 秒上手（一键运行）

```bash
# 脚本路径相对 Skill 根目录；任何 cwd 都可用绝对路径调用
python3 scripts/run_pipeline.py \
  --input /input/source.csv --rules /app/work/rules.json \
  --output-dir /app/output --work-dir /app/work --case-id '<COPY_EXACT_CASE_ID>'
```

`run_pipeline.py` 依次执行：画像 → 清洗 → 下游就绪伴生产物 → 校验 → 报告 → 生成重放包并实跑重放；默认值可由 `RDC_INPUT/RDC_RULES/RDC_OUTPUT/RDC_WORK/RDC_CASE_ID/RDC_CONTRACT` 或 `/input`、`/app/work`、`/app/output` 推导。只编译一次 `rules.json`，再跑这一条命令；详细分步命令见 `references/operations.md`，退出码见 §4。

没有 `rules.json` 时先运行 `scripts/draft_rules.py --profile WORK/profile/profile.json --dictionary <字典.csv> --output-dir /app/work` 得到**草稿** `draft_rules.json` + `draft_rules.meta.json`（含 unresolved 列表；字典表头可用模板英文列或 `字段名/输出字段/数据类型/说明/精度规则` 等中文列），按 §3 核对后再用；草稿不是答案。

路径：`run_pipeline.py` 会先把相对的 `--input/--rules/--output-dir/--work-dir/--contract` 按调用时 cwd 解析成绝对路径再交给子步骤（子步骤固定以 work-dir 为 cwd），每次运行开始会删除旧的 `imputed.csv`/`imputation_report.json` 以免陈旧派生列残留。`--contract` 只把契约字段列表透传给校验器做存在性检查，**不会代填** `result.json`——先按 §4 映射再校验。

## 1. 触发与不触发

| 应当使用 | 不要使用（越界） |
|---|---|
| 清洗科研 CSV；处理缺失/ND/<LOD/真实 0/`-999` 等疑点 | 统计建模、回归/检验、因果推断、写论文 |
| 去重/主键冲突/近似重复；单位/时区/日期格式转换 | 无授权时做任何插补（有授权只写独立派生列，见 §6） |
| 生成数据质量/清洗报告，要求数字与清洗表对得上 | 生成正式图表、SVG 或可视化（只给字段级 chart 建议） |
| 可复现清洗流程、逐字段核对、重跑与增量更新 | 只清洗零星单值、没有 CSV/规则语义的请求 |
| 评测任务给了 `/input/case.json`、`task.md`、`output_contract` | 仅 XLSX/PDF 且无可用表格文本（先确定性抽取为 CSV 再回来） |

**支持**：CSV（UTF-8/UTF-8-SIG/GB18030 等）、显式规则、精确 Decimal 单位换算（`unit_conversions`）、多日期格式、重复/冲突/近似重复、描述性 IQR 标记、字段级异常分级、SQLite 只读 schema 探查、多文件简单键对齐、字段级下游就绪建议与图表建议、授权派生插补（独立列）。
**边界**：只做 CSV 清洗与证据链；不做 XLSX 原生解析、不合并多表（只做键对齐报告）、不做 ROS/多重插补、不做正式绘图、不做任意 SQL 查询/写库、不做总体统计推断。

## 2. P0：读输入与契约（勿先写规则）

```python
import json, pathlib
c = json.loads(pathlib.Path('/input/case.json').read_text(encoding='utf-8-sig'))
print('case_id =', repr(c.get('case_id')))                       # 逐字符复制
print('keys =', list(c.keys()))
print('output_contract =', json.dumps(c.get('output_contract'), ensure_ascii=False, indent=1))
print([str(p.relative_to('/input')) for p in pathlib.Path('/input').rglob('*') if p.is_file()][:40])
```

然后读 `/input/task.md` 全文、`/app/work` 里的工单/数据字典/单位表/QC 规则、`environment/resources.yaml`。

| 材料 | 找不到时 |
|---|---|
| 源 CSV | 停止并报告缺失；不造表（`clean_csv` 会 exit 2） |
| 工单 workorder/语义 | 不自创语义；只做编码/空白/声明 token 等存储层处理，`uncertainty` 记录缺失 |
| 数据字典/单位表/精度/保留规则 | 未声明的换算、精度、主键、删除/合并一律不做；对应问题标 `needs_review` 并列入报告“开放问题” |
| `output_contract` | 无契约交基线 `result.json`；有契约时逐字段覆盖并在映射后重跑校验 |

硬约束：输入只读；产物在 `/app/output`、中间件在 `/app/work`；任何改动必须挂 `decision_id`；没有授权来源不得 `auto_applied`；预算（若题面给出）内先产出可用部分再迭代。

## 3. P1 画像 → P2 编译规则（唯一需要判断的一步）

```bash
python3 scripts/profile_csv.py --input /input/source.csv --output-dir /app/work/profile --case-id '<CASE_ID>'
```

只读画像：`encoding_selected/delimiter_selected`、每列 `numeric_parse_rate`、`literal_inventory_top`、`whitespace_only_cells`、`candidate_missing_tokens`、`candidate_censoring_literals`、`candidate_sentinel_literals`、`numeric_summary_descriptive`、`exact_full_row_duplicate_groups`、`key_candidates`。画像只给观察/候选，不是决策；源文件会被前后重哈希，被改动即失败。

`rules.json` 从 `assets/rules.template.json` 复制修改；字段语义填 `assets/data_dictionary.template.csv`；决策块参考 `assets/decision_plan.template.json`。完整字段见 `references/rules.md`。**最小可用规则骨架**（合法 JSON；占位必须按实际工单/字典替换）：

```json
{
  "schema_version": "1.0",
  "workorder": ["decode", "parse", "normalize", "classify", "convert_units", "precision", "qc", "duplicates", "export"],
  "input": {"encoding": "utf-8-sig", "encoding_candidates": ["utf-8-sig", "utf-8", "gb18030"],
            "delimiter": "auto", "malformed_rows": "error"},
  "tokens": {
    "missing_tokens": ["", "NA", "N/A", "null"],
    "not_detected_tokens": ["ND", "N.D.", "not detected"],
    "below_limit_tokens": ["<LOD", "<LOQ", "BD", "below limit"],
    "above_limit_tokens": [">ULOQ", "above limit"],
    "invalid_tokens": ["#VALUE!", "#REF!", "#DIV/0!"],
    "not_applicable_tokens": ["not applicable"],
    "suspected_sentinel_tokens": ["-999", "-9999", "9999", "-99999", "99999"]
  },
  "keys": {"primary": ["sample_id"], "normalize": ["strip", "casefold"]},
  "duplicates": {"retention": "keep_all"},
  "fields": {
    "sample_id": {"source": "sample_id", "type": "string", "required": true, "trim": true},
    "value": {"source": "result", "type": "decimal", "unit_field": "unit", "target_unit": "g/kg",
              "unit_conversions": {"mg/kg": {"factor": "0.001", "offset": "0"}, "g/kg": {"factor": "1", "offset": "0"}},
              "significant_figures": "preserve", "rounding": "ROUND_HALF_EVEN",
              "min": "0", "max": "1000", "out_of_range_action": "flag"},
    "collected_at": {"source": "collected_at", "type": "datetime",
                     "datetime_format": "%Y-%m-%d %H:%M",
                     "source_timezone": "Asia/Shanghai", "target_timezone": "UTC"}
  },
  "diagnostics": {"iqr": {"fields": ["value"], "k": "1.5", "min_n": 4}},
  "extra_fields": "preserve"
}
```

决策块示例（可放 `rules.json` 顶层 `"decisions": {...}`；没有显式决策时代码会生成 `AUTO_*` 默认决策）：

```json
"decisions": {
  "D-MISSING-SEMANTICS": {
    "problem": "结果列混写缺失、未检出、删失、真实 0",
    "category": "missing_semantics",
    "codes": ["missing_value", "classified_not_detected", "classified_below_limit", "classified_above_limit"],
    "fields": ["value"],
    "action": "按声明 token 分类；非数值清洗格留空；限定符/检出限单独保留",
    "authority": "工单第 1 节 + 数据字典 result 行",
    "authority_type": "workorder",
    "resolution_class": "auto_applied",
    "evidence_refs": ["profile.json#columns.result", "task.md#section-1"],
    "rationale": "声明语义使分类确定性成立；不做任何插补"
  }
}
```

编译时按表核对（写错一条全表错）：

| 判断 | 规则 | 禁止 |
|---|---|---|
| `NA`/空白/`-999`/`ND`/`<LOD`/`0` | 按字典/工单声明进对应 token；`-999` 等默认进 `suspected_sentinel_tokens` → 状态 `suspected_sentinel`、留空、error 议题、`needs_review`（若确为真实值则显式从该列表移除/覆盖）；空白（仅空格）按缺失；`ND`≠0，`<LOD`≠0 | 四者混为一谈；把 `-999` 静默当普通数值 |
| 单位 | 只有 `unit_conversions` 声明了才换算；`factor`/`offset` 写成十进制字符串，Decimal 精确算；单位字符串先 NFKC 且 `µ`(U+00B5)→`μ`(U+03BC)；其它别名（`ug/mL`、跨量纲）不猜 | 用浮点系数；猜密度/摩尔质量 |
| 精度/舍入 | 每字段二选一：`decimal_places` 或 `significant_figures`（推荐 `"preserve"` 保留源有效数字，避免 1.2345→0.0012 的静默丢精度）；`rounding` 默认 `ROUND_HALF_EVEN`（字典要求 ROUND_HALF_UP 就写它）；**检出限不按测量精度舍入**；每数值字段另出 `__exact` 未舍入值 | 把 `<0.010 mg/kg` 舍成 `0.0000`；只保留 4 位小数掩盖 5 位有效数字 |
| 时间 | 标量 `datetime_format` 或有序列表 `datetime_formats`（首个匹配生效并记录）；朴素时间→有 `target_timezone` 必须同时有 `source_timezone` 或用 `%z`；否则 `ambiguous_timezone`；不自动猜 dd/mm 顺序、不处理 Excel 序列号 | 猜时区；把非法时间改写成看似合理的日期 |
| 重复 | 仅按声明的 `keys.primary`；可选 `keys.normalize`（`strip,nfkc,casefold,collapse_ws,strip_zero_width`）先规范化键；`retention`: `keep_all`（默认）/`first`/`last`/`most_complete`（只是空 vs 非空差异，仍保留非空冲突）→ `duplicates.retention_reason` 记录依据 | 按整行相同去重；近似重复自动合并；键冲突删行 |
| 异常/离群 | `min`/`max` 默认 `out_of_range_action:"flag"`（保留并警告）；只有工单授权硬边界时才设 `"exclude"`（该格清空为 `excluded_physical_violation`、`__exact`/raw 保留、issue 仍 `needs_review`）；IQR 只作描述性 flag | 按 IQR 自动剔除或盖帽；无授权排除物理合理极值 |
| 未映射列 | `extra_fields:"preserve"`（工单明确删才改） | 悄悄丢列 |
| 授权类型 | `workorder`/`dictionary`/`human_confirmation`/`default_policy`/`standard`（标准只用于物理恒等变换：trim、NFKC、全角数字、Unicode 负号、微符号折叠、已声明的同单位） | 用 `standard` 掩盖语义判断；`authority` 写“按惯例” |

## 4. 执行、对账、重放（P3–P5）

```bash
python3 scripts/clean_csv.py --input /input/source.csv --rules /app/work/rules.json \
  --output-dir /app/output --case-id '<CASE_ID>' [--fail-on-error]
python3 scripts/downstream_readiness.py --output-dir /app/output \
  --profile /app/work/profile/profile.json --rules /app/work/rules.json
python3 scripts/validate_outputs.py --output-dir /app/output --input /input/source.csv \
  --rules /app/work/rules.json --case-id '<CASE_ID>' --result-contract /app/work/contract_fields.json
python3 scripts/make_report.py --output-dir /app/output --profile /app/work/profile/profile.json
python3 scripts/gen_replay.py --output-dir /app/output
python3 /app/output/replay_cleaning.py --input /input/source.csv \
  --engine scripts/clean_csv.py --output-dir /app/work/replay_check
```

退出码：`0` 完成/通过；`1` 校验/对账/重放失败；`2` 输入/规则/IO/用法错误；`3` 未预期异常；`5` 仅 `clean_csv --fail-on-error`（或 `run_pipeline --fail-on-error`）在 error 级 QC 存在时。**`clean_csv` exit 0 ≠ 数据干净**：必须看 `result.json.status`（`completed`/`completed_with_warnings`/`completed_with_errors`/`failed`）、`issues.csv`、`review_queue.csv`。

- **P4 之后检查**：`validate_outputs.py` 独立重算哈希、逐格原值、观测/宽表一致、重复账目、决策链（每条改动/议题有 `decision_id`；每个 `auto_applied` 有 `authority`；队列恰好覆盖 `needs_review`/`blocked`）、数值回环（`raw × factor + offset == exact_value` 且 `cleaned == round(exact_value)`）与契约字段。失败按 stderr 重跑受影响阶段，**不手改已哈希产物**。
- **`result.json` 契约映射**：基线顶层键 `case_id,status,summary,sources,artifacts,errors,warnings,uncertainty,reproducibility`；有 `output_contract` 时把其全部字段补到顶层（映射不到的值按契约空值填，并在 `uncertainty` 说明；`status` 不粉饰），再以 `--result-contract` 校验通过。字段表、模板与最终答复模板见 `references/output-formats.md`。
- **重放**：`gen_replay` 逐字节比对 9 个核心产物并拒绝被篡改的运行；只有真跑出 `replay_report.json.verified=true` 才说“已验证”，否则 `unknown`。改过规则/输入必须重新清洗并重新生成。
- **交付前**：`downstream_readiness.py` 生成（可选、不改核心）：`field_issue_list.csv`、`downstream_readiness.json/.md`、`chart_recommendations.csv`（仅字段级类型建议，**不生成图表**）、`imputation_policy.csv`、`outlier_decisions.csv`、`accounting_waterfall.json/.csv`、`cleaned.schema.json`。

## 5. 学术与报告红线（必须遵守）

1. **默认零插补**：不填均值/中位数/0/LOD/2/上一观测/模型预测；缺失/ND/删失/非法/疑似哨兵在清洗表保持为空并保留 qualifier/limit；问题进 `issues.csv`、`review_queue.csv`。仅当**明确授权**时才可运行 `scripts/apply_imputation.py` 把候选值写到**独立的 `<field>__imputed`**（及 method）列、输出 `imputed.csv` 与带授权/参数/seed=null/风险的 `imputation_report.json`，绝不改 `cleaned.csv`。
2. **语义区分**：`true_zero`（真 0）≠`missing`≠`not_detected`≠`below_limit`/`above_limit`（带 qualifier 与未舍入 limit）≠`invalid_*`≠`suspected_sentinel`≠`excluded_physical_violation`。
3. **精确数值**：只用 Decimal；每个数值字段给 `__exact`（未舍入）与声明精度的清洗值（推荐 `significant_figures:"preserve"`）；换算参数写 `observations.csv` 可逆查；不得用浮点或过度舍入掩盖检出限。
4. **时间**：严格格式（或声明列表）+ IANA 时区；输出 ISO 8601 带偏移；无 `source_timezone` 的朴素时间转时区 = `ambiguous_timezone`，不猜。
5. **描述性≠推断性**：分位数/IQR/偏度是对样本的描述；不得报告总体均值/CI/p 值/因果，不得由汇总转录表推断重复实验、测量不确定度或生物/化学机制；`downstream_readiness` 的建议只是提示，不是统计结论。
6. **报告数字必须对账**：`make_report.py` 从实际导出表重算，与 `quality_report.json` 不一致 exit 1；百分比写明分母。
7. **证据可定位、未知显式**：实质结论附产物/工单/字典定位；`authority` 写具体来源；缺失材料、契约缺字段、未跑的验证/重放按 `unknown`/`not_verified`/空值+说明，不编造。
8. **记录级可筛不删行**：`cleaned.csv` 的 `__analysis_include`/`__analysis_reason_code` 标记需复核的行；重复保留 `retention_reason`；下游按标记筛选并报告被排除数量，而不是静默删改。

## 6. 错误与边界（速查，完整见 `references/error-playbook.md`）

| 现象 | 行为 | 应对 |
|---|---|---|
| 缺输入/规则非法/CSV 坏行 | exit 2（`evidence_check` 里给出 failed 结果）；坏行走 `malformed_rows=error` | 修正路径/JSON/`pad`（仅工单授权）后重跑 |
| 未知/未声明单位（含 `ug/mL` 等别名） | `invalid_unit` 空值 + error 议题 `unknown_unit`（`needs_review`）；`result` 为 `completed_with_errors` | 不猜换算；列队列请确认后改 `unit_conversions` 重跑 |
| 主键冲突/近似重复 | 冲突行全保留 + `primary_key_conflict`（error）；近似重复只标记 | 给出冲突字段与证据，不自动删 |
| 疑似哨兵（`-999` 等） | `suspected_sentinel` 空值 + error + 队列 | 以字典/工单确认是缺失令牌还是真实值，更新 tokens 重跑 |
| 非法时间/歧义时区 | 空值 + `invalid_storage`/`ambiguous_timezone` | 索取格式/时区，不改写原值 |
| 超范围且 `out_of_range_action=exclude` | 清洗格空、状态 `excluded_physical_violation`、`__exact`/raw 保留 | 报告排除行数；仍为 `needs_review` 直至确认边界 |
| 整列缺失/仅表头/空表 | 保留列+warning；仅表头导出空表 `empty_cleaned_table` | 如实报告 |
| 契约缺字段/缺材料 | validator `--result-contract` exit 1；`uncertainty` 记录 | 补真实映射或 null+说明后重跑；不编造 |
| 授权插补缺 authorization | `apply_imputation.py` exit 2 拒绝 | 不用默认插补；等明确授权文本 |
| SQLite 无写/无权限/查询失败 | `sqlite_catalog.py` 只读打开，失败写入 `query_failures` | 不代表数据质量结论，另行授权只读查询 |

## 7. 辅助脚本（按需，不改变核心红线）

| 脚本 | 用途 |
|---|---|
| `scripts/draft_rules.py` | 画像+数据字典（支持英文/中文表头别名）→ 合法草稿 `draft_rules.json` + `draft_rules.meta.json`（confidence、unresolved、evidence_refs）；不杜撰换算系数，字典无可用行时回退画像草稿并记 unresolved |
| `scripts/align_tables.py` | 多文件**简单键对齐**：`--table name=file.csv`×2+ `--key sample_id` → `crosstable_key_map.csv` + 孤儿键/重复/失败；**只对齐不合并、不解决冲突** |
| `scripts/sqlite_catalog.py` | SQLite **只读** schema 探查 → `db_field_catalog.csv`+`db_schema.json`（列/类型/PK/FK/索引/查询失败）；不是数据库工具 |
| `scripts/apply_imputation.py` | **仅在明确授权**时输出独立 `__imputed` 列到 `imputed.csv` + `imputation_report.json`（authorization、方法参数、seed=null、风险） |
| `scripts/downstream_readiness.py` | 下游就绪/字段级问题清单/字段级图表建议/插补策略/异常分诊/水位对账/schema（全部由实际输出重算） |
| `scripts/run_pipeline.py` | P1→P5 一键执行（见 §0），支持 `--skip-replay`、`--no-downstream`、`--contract`、`--fail-on-error` |

## 8. 文件地图与参考

- 核心脚本：`profile_csv.py`（P1）、`clean_csv.py`（P3 引擎）、`validate_outputs.py`（P4 校验）、`make_report.py`（P4 报告）、`gen_replay.py`（P5 重放），均只用标准库。
- 参考：`references/rules.md`（规则字段完整契约 + v3 新增项）、`references/operations.md`（运行契约/分步/委派/边界）、`references/audit-and-replay.md`（画像/分诊/报告/重放细节）、`references/output-formats.md`（产物字段表/状态枚举/学术规范/`result.json` 映射/最终答复模板）、`references/error-playbook.md`（异常矩阵/失败用例）、`references/worked_examples.md`（带故障的真实合成输出与正确/错误答话）。
- 资源：`assets/rules.template.json`、`assets/decision_plan.template.json`、`assets/data_dictionary.template.csv`、`assets/synthetic_input.csv`、`assets/synthetic_rules.json`（合成示例，非正式答案）。
- 自测：`python3 tests/selftest.py`（**51 项**确定性断言，覆盖正常 P1–P5、精度/哨兵/键规范化/排除/多日期格式/契约、下游伴生、对齐、SQLite（含含空格/#/中文路径与非数据库拒绝）、授权插补、英文/中文表头字典草稿、中文输出字段名、`__extra_N` 溢出告警、相对路径一键流水线、`random_seed` 与 `__analysis_include` 一致性，以及 6 类故意失败；退出 0 表示全部通过，不代表官方分数）。

```bash
# 最短可复现演示（合成资产）
python3 scripts/run_pipeline.py --input assets/synthetic_input.csv --rules assets/synthetic_rules.json \
  --output-dir /app/work/synthetic-output --work-dir /app/work/synthetic-work --case-id synthetic-example
```
