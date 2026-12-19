---
name: research-data-cleaning
description: "科研汇总表 CSV 的可审计清洗：先只读画像（编码/分隔符/解析率/字面量/IQR），再用外置规则按 decode→parse→normalize→classify→convert_units→precision→qc→duplicates→export 执行；逐格保留原值、before/after、改动证据与授权决策链，区分 missing/not_detected/below_limit/true_zero，精确单位换算与 ISO 8601 时区规范化，冲突重复保留、不确定项进入 review_queue；输出 cleaned/raw_values/observations/change_log/issues/duplicates/decisions/review_queue/quality_report/cleaning_report 与可复跑 replay。适用于科研表格清洗、缺失/异常/重复值处置、单位与日期时区转换、数据质量报告、可复现清洗流水线（含 /input/case.json + output_contract 的评测任务）。不适用：统计建模、假设检验、缺失值插补、因果推断、发表级绘图；XLSX/PDF 须先确定性抽取为 CSV 并保留单元格溯源。"
---

# 科研数据清洗与处理（Research Data Cleaning）

**画像 → 决策 → 执行 → 对账 → 重放** 五段式确定性流水线：规则外置，逐格留证，报告数字从结果表重算，同输入可字节级复跑。只用 Python ≥3.9 标准库，无网络、无 API Key。

> 唯一事实来源：`/input/case.json`、`/input/task.md`、工单/数据字典、`environment/resources.yaml` 与实际 CSV。本文件的数字与片段均为**合成示例**，绝不代表正式案例答案或官方分数。

## 0. 先判断：触发与不触发

| 应当使用（典型说法） | 不要使用（改走别的能力） |
|---|---|
| “帮我清洗这份科研数据 / 数据太脏怎么处理” | 回归、检验、建模、画论文图、写论文 |
| “缺失值、ND、<LOD、0 怎么区分与处理” | 要求“用均值/中位数把缺失补上”（本 Skill 明确禁止插补） |
| “去重 / 主键冲突 / 近似重复怎么保留与留证” | Excel 手工排版、格式美化、做汇报 PPT |
| “单位不一致、mg/kg 换 g/kg、时区统一成 UTC/ISO 8601” | 在线拉数、爬虫、API 数据接入 |
| “生成数据质量报告/清洗报告，数字要跟表对得上” | 私有数据库改数、无样本的凭空造表 |
| “可复现清洗流程，要能逐字段核对/重跑” | 只清洗一二个单值、没有 CSV/表结构的零散任务 |
| 评测任务给了 `/input/case.json`、`/input/task.md` 与 `output_contract` | 只有 `.xlsx/.docx/.pdf` 且没有可用的表格文本（先说明需确定性抽取） |

支持范围：**CSV 汇总/宽表**（UTF-8、UTF-8-SIG、GB18030 等可声明编码）、字段级规则、单位换算、日期时间时区、重复与主键冲突、描述性 IQR 诊断标记、质量报告。**不做**：统计建模/假设检验、缺失插补、总体推断、因果、发表级绘图；XLSX 等格式须先用外部手段确定性转 CSV（保持源文件字节、单元格坐标与哈希可追溯）后再按本文运行。

---

## 1. 工作流总览（按顺序；每步都有产物与退出码）

```
P0 读输入与契约  →  P1 画像(只读)  →  P2 编译规则+决策  →  P3 清洗执行  →  P4 对账+报告  →  P5 重放
   /input/*           profile_csv.py        rules.json           clean_csv.py     validate_outputs.py  gen_replay.py
                                                                                  make_report.py       replay_cleaning.py
```

退出码约定（所有脚本一致）：`0` 完成/通过；`1` 校验或对账失败；`2` 输入/规则/IO/用法错误；`3` 未预期处理异常；`5` 仅 `clean_csv.py --fail-on-error` 在写出全部产物后检测到 error 级 QC 问题时使用。

**关键：`clean_csv.py` 退出 0 只表示“处理完成”，不表示“数据无问题”。** 必须同时看 `result.json.status`、`issues.csv`、`review_queue.csv`。

---

## 2. P0：读输入与契约（不要先写规则）

### 2.1 环境自检（一次）

```bash
python3 --version                  # 需要 ≥3.9（Windows 环境可用 python 代替 python3）
python3 -c "import zoneinfo, decimal, csv, hashlib; print('stdlib ok')"
ls -la /input /app/work 2>/dev/null
```

依赖仅标准库；时区功能需要系统 IANA 时区数据（Linux 一般自带，缺失时 `zoneinfo` 相关字段会失败——如实报告，不猜时区）。

### 2.2 固定动作：读 case.json / task.md / 资源清单

```python
import json, pathlib
c = json.loads(pathlib.Path('/input/case.json').read_text(encoding='utf-8-sig'))
print('case_id =', repr(c.get('case_id')))                       # 精确复制，别手敲
print('keys =', list(c.keys()))
print('output_contract =', json.dumps(c.get('output_contract'), ensure_ascii=False, indent=1))
print('files in /input =', [str(p.relative_to('/input')) for p in pathlib.Path('/input').rglob('*') if p.is_file()][:40])
```

然后读 `/input/task.md`（全文）与 `/app/work` 里已有的工单/数据字典/单位表/QC 规则。工单中的处理顺序若与默认 `workorder` 不同，照工单写进规则（引擎会拒绝乱序/未知阶段）。

### 2.3 输入清单与缺口处理

| 材料 | 典型位置/字段 | 找不到时必须怎么做 |
|---|---|---|
| 源 CSV | `/input/*.csv`，或 `case.json` 中 `.csv` 路径字段 | 报“缺少输入文件”，不生成假表；`clean_csv.py` 会以 exit 2 退出 |
| 清洗工单 workorder | `/input/task.md`、`case.json` 文本字段、`/input` 文档 | 不得自创业务语义；只做可证明的存储层处理（编码/空白 trim/声明 token 分类），并在 `uncertainty` 记录“未找到工单” |
| 数据字典/字段语义 | 同目录 `*.csv/.md/.json`；`case.json` 引用 | 字段语义未知 → 该列不做单位换算/精度/删除/合并，相关问题标 `needs_review`，在报告中列为开放问题 |
| 单位与目标单位、换算表 | 字典行/工单条款 | 未声明的换算一律不做；`unit_conversions` 中缺的 unit 走 `invalid_unit`（见 §5） |
| 键、保留规则（retention） | 工单/字典“declared key / retention” | 未声明主键时不得按猜测去重；`retention` 默认 `keep_all`（只标记、保留全部行） |
| `output_contract` | `case.json` 的 `output_contract`（对象/字段数组） | 无契约时至少交付基线 `result.json`；有契约时**逐字段覆盖**（见 §4.4） |

### 2.4 硬约束（先记住）

- 输入只读；产物写 `/app/output`，中间件写 `/app/work`；不要覆盖输入。
- 任何改动必须挂 `decision_id`；没有授权来源的决策不得 `auto_applied`。
- 绝不插补、填 0、LOD/2、截断/盖帽/删除“看起来不对”的数值；异常与不确定只能标记并进入 `review_queue.csv`。
- 预算 64 次模型请求 / 900 秒：四个脚本调用即可完成一轮；先保存可交付部分再迭代，不要空转探索。

---

## 3. 五段执行（P1–P5）

### P1 画像（先于任何规则编译）

```bash
cd /skills/weekly-skill   # Skill 根目录；不确定时用绝对路径 python3 <根目录>/scripts/...
python3 scripts/profile_csv.py \
  --input /input/source.csv \
  --output-dir /app/work/profile \
  --case-id '<COPY_EXACT_CASE_ID>'
```

- 产出 `profile.json`（`stage=P1_profiling`、`policy=observe only`）与 `profile.md`；脚本结束会重哈希源文件，若被改动直接失败（exit 2）。
- 先看：`input.encoding_selected` / `delimiter_selected`、每列 `numeric_parse_rate`、`literal_inventory_top`、`candidate_missing_tokens`、`candidate_censoring_literals`、`numeric_summary_descriptive`（分位数/IQR 围栏）、`exact_full_row_duplicate_groups`。
- 画像只给**观察与候选假设**，不是决策；每条规则/决策的 `evidence_refs` 要指向这里或字典/工单。
- 画像不是“调参”：不要根据 `numeric_summary_descriptive` 改数或删数（IQR 只作为可选 flag-only 诊断）。

### P2 编译规则 `rules.json`（唯一需要自己动脑的一步）

从 `assets/rules.template.json` 复制到 `/app/work/rules.json` 再改（**不要改 Skill 自带模板**）；字段语义填进 `assets/data_dictionary.template.csv` 的副本；决策块参考 `assets/decision_plan.template.json`。完整字段字典见 `references/rules.md`。

**最小可用规则骨架（合法 JSON，占位值必须按实际工单替换）：**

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
    "not_applicable_tokens": ["not applicable"]
  },
  "keys": {"primary": ["sample_id"]},
  "duplicates": {"retention": "keep_all"},
  "fields": {
    "sample_id": {"source": "sample_id", "type": "string", "required": true, "trim": true},
    "value": {"source": "result", "type": "decimal", "unit_field": "unit", "target_unit": "g/kg",
              "unit_conversions": {"mg/kg": {"factor": "0.000001", "offset": "0"}},
              "decimal_places": 4, "rounding": "ROUND_HALF_EVEN", "min": "0", "max": "5000"},
    "collected_at": {"source": "collected_at", "type": "datetime", "datetime_format": "%Y-%m-%d %H:%M",
                     "source_timezone": "Asia/Shanghai", "target_timezone": "UTC"}
  },
  "diagnostics": {"iqr": {"fields": ["value"], "k": "1.5", "min_n": 4}},
  "extra_fields": "preserve"
}
```

**决策块（可选但推荐；无显式决策时引擎会生成 `AUTO_*` 默认决策并引用规则文件哈希）：**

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

编译规则时必须逐条对照下表（写错一条，全表错）：

| 判断 | 规则 | 反例（禁止） |
|---|---|---|
| 空白/`NA`/`-999` 等是什么 | 按工单/字典声明归入 `missing`/`invalid` 等 token 类别；未声明时默认只按空白与 `NA` 等通用缺失 token，`-999` 不得擅自当缺失 | 把 `NA`、`0`、`ND`、`<LOD` 混为一类 |
| 单位 | 只有声明了 `unit_conversions` 才换算；`factor`/`offset` 写成十进制字符串，用 `Decimal` 精确算 | 用浮点乘系数、对未知单位猜换算 |
| 精度/舍入 | 每字段只选 `decimal_places` 或 `significant_figures` 之一（或都不写=不按位舍入）；`rounding` 默认 `ROUND_HALF_EVEN`；**检出限/限量值不按测量精度舍入** | 把 `<0.010 mg/kg` 舍成 `0.0000` |
| 时间 | `datetime_format` 必须是字典给的严格 `strptime` 模式；朴素时间→有 `target_timezone` 时必须同时声明 `source_timezone`（或用 `%z`），否则 `ambiguous_timezone` | 把无时区的 “2024-03-01 08:00” 猜成 UTC |
| 重复 | 仅按声明的 `keys.primary` 分组；`retention: first/last` 只折叠**无冲突**的精确键组；有冲突全部保留并报 error；`diagnostics.iqr` 只标记 | 按整行完全相同去重；把近似重复自动合并 |
| 未映射列 | `extra_fields: "preserve"`（工单明确要求删才改） | 悄悄丢列 |

### P3 执行清洗引擎

```bash
python3 scripts/clean_csv.py \
  --input /input/source.csv --rules /app/work/rules.json \
  --output-dir /app/output --case-id '<COPY_EXACT_CASE_ID>'
# 需要在有 error 级 QC 问题时让 CI 失败，再追加 --fail-on-error（退出 5）
```

先看三处再决定下一步：

| 看哪里 | 含义 | 动作 |
|---|---|---|
| `result.json.status` | `completed` / `completed_with_warnings` / `completed_with_errors` / `failed` | 有 `errors` 就必须在最终答复与 `uncertainty` 中说明，不得改称成功 |
| `issues.csv`（`severity`、`code`、`resolution_class`、`decision_id`） | info/warning/error 逐条问题及依据 | error/warning 中 `needs_review` 的记录要逐条向用户报告 |
| `review_queue.csv` | 恰好覆盖所有 `needs_review`/`blocked` 议题：保守处置、可选选项、所需证据 | 不得手改产物绕过；要么按选项告知用户，要么在拿到有依据的新决策后改 `rules.json` 重跑 |

失败情形：exit 2 = 输入/规则/IO 错（看 stderr；规则 JSON 非法、CSV 坏行、编码解码失败、单位未知列入规则不合法等）；exit 3 = 未预期异常（保留日志，别静默重试到超时）。

### P4 对账与报告（任何交付前必须执行）

```bash
# 1) 独立复核：哈希、逐格原值保全、观测/宽表一致、重复账目、决策链、质量计数
python3 scripts/validate_outputs.py \
  --output-dir /app/output --input /input/source.csv --rules /app/work/rules.json \
  --case-id '<COPY_EXACT_CASE_ID>' --result-contract /app/work/contract_fields.json
# 2) 生成报告（数字全部从导出表重算；与 quality_report.json 不一致则 exit 1）
python3 scripts/make_report.py --output-dir /app/output --profile /app/work/profile/profile.json
```

- `contract_fields.json` 由当前 `output_contract` 的必填字段生成（支持 3 种形状：`["case_id", ...]`、`{"fields": [...]}` 或 JSON Schema `{"required": [...]}`）；`--result-contract` 可省略但**有契约时必须传**。
- `validate_outputs.py`：exit 0 通过 / 1 校验失败 / 2 无法校验。失败即按 stderr 定位并重跑受影响的阶段，**不要手改已哈希产物**。
- `make_report.py` 产出 `cleaning_report.md`（问题发现 → 处理决策与授权链 → 字段级影响评估（显式分母）→ 人工确认队列 → 复现）与 `before_after.csv`。
- 若 `validate_outputs.py` 报某契约字段缺失：优先从真实产物映射；确实没有可用信息时按契约允许的空值填写（如 `null` / 空列表）并在 `uncertainty` 写明“字段 X 无对应产物，原因 Y”，**不得编造一个看似合理的值**。

### P5 重放（冻结哈希；能跑就跑，跳过要如实标 unknown）

```bash
python3 scripts/gen_replay.py --output-dir /app/output
# 写出 replay_cleaning.py（9 个核心产物逐字节比对）与 run_all.sh（画像→清洗→对账→报告→重放一条命令）
python3 /app/output/replay_cleaning.py --input /input/source.csv \
  --engine scripts/clean_csv.py --output-dir /app/work/replay_check
# 或一步：bash /app/output/run_all.sh /app/work/run_all
```

- 重放输出 `replay_report.json`：`verified: true/false` + 每个文件逐字节检查。只在真的跑出 `verified: true` 时报告“重放已验证”；未跑或超预算标 `unknown`，不得写成通过。
- `gen_replay.py` 会拒绝打包被篡改的运行（manifest 哈希不符时 exit 1）；改了 `rules.json` 或任何输入就必须重新清洗并重新生成重放包。
- `run_all.sh` 内嵌的是生成时的绝对路径，换路径/换机器时直接传参数或运行单个脚本。

---

## 4. 输出格式规范（交付清单与字段）

### 4.1 必交核心产物（`/app/output`，UTF-8，CSV 为 LF、JSON 稳定键序）

| 文件 | 格式/关键字段 | 用途 |
|---|---|---|
| `cleaned.csv` | 宽表：`__source_row` + 每映射字段值 + `<field>__qc_status`、`<field>__qualifier`、`<field>__limit_value` | 清洗后可直接下游使用的主结果 |
| `raw_values.csv` | `source_row,source_line,field,raw_value` | 每一个原始单元格的原值保全（含未映射列/未改动格） |
| `observations.csv` | `source_row,source_line,field,source_field,raw_value,raw_status,cleaned_value,cleaned_status,qualifier,limit_value,source_unit,target_unit,conversion_factor,conversion_offset,datetime_format,timezone_from,timezone_to,retained,duplicate_group_id` | 逐格 before/after 与证据链 |
| `change_log.csv` | `change_id,source_row,source_line,field,change_type,raw_value,cleaned_value,unit_from,unit_to,rule,detail,decision_id`（`field="*"` 表示整行重复删除） | 每次改动挂决策 ID |
| `issues.csv` | `issue_id,severity,scope,source_row,field,code,message,raw_value,evidence_json,resolution,decision_id,resolution_class` | 问题清单与分诊 |
| `duplicates.csv` | `duplicate_group_id,kind,key_json,member_source_rows,retained_source_rows,dropped_source_rows,conflict_fields,evidence_json` | 精确/近似重复证据与保留结果 |
| `decisions.csv` | `decision_id,origin,problem,category,codes_json,change_types_json,fields_json,action,authority,authority_type,resolution_class,evidence_refs_json,rationale` | 已执行决策台账（显式 + 默认） |
| `review_queue.csv` | `queue_id,issue_id,decision_id,severity,resolution_class,source_row,field,code,message,raw_value,conservative_action,options_json,required_evidence,status` | 需人工确认项（不自动猜） |
| `quality_report.json` | `input_rows,output_rows,raw_value_cells,change_count,issue_count,issue_severity_counts,status_counts,issue_resolution_class_counts,decision_count,review_queue_count,duplicate_group_count,field_metrics,...`（全部由实际表重算） | 质量计数；报告数字必须与之相等 |
| `manifest.json` | 输入/规则/脚本哈希、所选编码与分隔符、workorder、复现命令、软件版本 | 可复跑的来源证据 |
| `result.json` | 见 §4.4 | 平台/上级 Agent 读取的结构化结果索引 |
| `cleaning_report.md` + `before_after.csv`（P4 后） | 问题发现、处理决策与授权链、逐字段影响（显式分母）、确认队列、复现 | 人类可读报告 |
| `replay_cleaning.py` + `replay_report.json`（P5 后） | `verified` 布尔值 + 9 文件逐字节结果 | 复现性证据 |

### 4.2 状态与分类枚举（写报告时照用）

- `cleaned` QC 状态：`valid`、`valid_text`、`true_zero`、`missing`、`not_detected`、`below_limit`、`above_limit`、`invalid_storage`、`invalid_unit`、`not_applicable` 等。
- `resolution_class`：`auto_applied`（有授权、确定性）、`needs_review`（保守处置 + 进队列）、`blocked`（显式决策声明时）。
- `severity`：`info` / `warning` / `error`；`result.status`：`completed` / `completed_with_warnings` / `completed_with_errors` / `failed`。

### 4.3 学术与报告规范红线（必须遵守）

1. **不做任何插补或伪数值**：缺失/未检出/删失/非法值不得用均值、中位数、众数、0、LOD/2、上一观测或模型预测填充；清洗后这些格保持为空并保留 qualifier/limit，问题入 `issues.csv`/`review_queue.csv`。
2. **区分语义**：真实 0 保留为数值 0（`true_zero`）；`ND`=未检出（`not_detected`）；`<LOD`/`<LOQ`=低于检出限（`below_limit` + `qualifier` + 未舍入的 `limit_value`）；缺失/非法值是另一类。任何把四者混同或推断“检出以下等于 0”的写法都算错误。
3. **精确数值与可逆换算**：换算与舍入只用 `Decimal`；换算参数（factor/offset、源/目标单位）写入 `observations.csv` 与 `change_log.csv`，可按逆参数复核；不得用浮点误差或四舍五入掩盖小量检出限。
4. **精度口径显式**：每个数值字段在规则中声明 `decimal_places` 或 `significant_figures`，并写明 `rounding`（默认 `ROUND_HALF_EVEN`）；报告中出现的数值位数与规则一致，不额外“美化”位数或添加未声明的有效位。
5. **时间规范**：声明严格 `datetime_format` 与 IANA 时区（`source_timezone`/`target_timezone`）；输出 `ISO 8601` 带时区偏移；无时区声明的朴素时间不得猜成 UTC，保留 `invalid_storage` + `ambiguous_timezone` 记录。
6. **描述性≠推断性**：`diagnostics.iqr` 的分位/围栏是对样本的描述性统计，不是总体参数；不得报告总体均值/置信区间/p 值/因果结论，也不得基于汇总转录表推断实验重复、测量不确定度或生物/化学机制。
7. **报告数字必须对账**：`cleaning_report.md` 的每个计数/比例由 `make_report.py` 从实际导出表重算，并与 `quality_report.json` 强制一致（不一致 exit 1）；百分比必须写明分母（默认输入行数/指定分母）。
8. **证据可定位**：每条实质结论附来源（文件名/表/列/行/哈希或工单条款编号）；`authority` 写具体来源（工单第几节、字典行、带日期的人工确认），不写“按惯例”。
9. **不确定性显式**：语义缺失、字典未覆盖、时区/单位歧义、抽检失败都要在 `result.json.uncertainty` 与最终答复中列出；不得用被动语态掩盖。
10. **不伪造未验证事项**：未运行的校验/重放/导出按 `unknown` 或 `not_verified` 报告；技术校验通过不等于科学结论正确或官方得分。

### 4.4 `result.json` 契约映射（平台/`output_contract` 必做）

`clean_csv.py` 写出的 `result.json` 是**基线**，顶层键为：
`case_id, status, summary, sources, artifacts, errors, warnings, uncertainty, reproducibility`。

评测环境给了 `output_contract` 时，在最终交付前由 Agent 完成映射并再次校验：

1. `case_id` **逐字符复制**当前 case 的值（不得用示例或上一案例的值）。
2. 读取当前 `output_contract`（可能是对象、字段数组或 JSON Schema）；把其声明的**全部**字段写到 `result.json` 顶层；缺值按契约允许形式留空并在 `uncertainty` 写明原因（绝不编造）。
3. 保留基线字段（`artifacts` 引用用相对路径，实际文件必须存在）；`status` 保持诚实（`completed_with_errors`/`failed` 不得改写成成功）。
4. 把 `errors`/`warnings`/`review_queue` 摘要和来源写进契约字段（若契约中有对应字段），否则放伴生文件并在 `result.json` 里引用。
5. 映射后重跑：`validate_outputs.py --output-dir /app/output --case-id '<CASE_ID>' --result-contract /app/work/contract_fields.json`；通过前不得结束任务。

---

## 5. 错误处理与边界（按现象查表）

| 现象/边界 | 脚本行为（产物） | 你应当怎么做 |
|---|---|---|
| 缺输入文件、目录不可写 | exit 2；可写时会写 `status=failed` 的 `result.json` 与 stderr 原因 | 停止并报告缺失路径/权限；不伪造产物 |
| 规则 JSON 非法、未知阶段/乱序、重复键、`schema_version` 不符 | exit 2；写 `failed` 结果（若输出可写） | 修正规则后重跑；不要“删字段让它过” |
| CSV 坏行（列数不一致）、无表头、空表/仅表头 | 坏行走 `malformed_rows=error` 默认 exit 2；仅表头合法导出空表并给 `empty_cleaned_table` warning | 坏行仅在工单明确授权时改 `pad` 并记录；空表如实交付 + warning |
| 编码解码失败/疑似乱码 | 严格解码；`encoding=auto` 按候选顺序试并记录选中项；失败 exit 2 | 用画像的 `encoding_selected` 和 `non_ascii_cells` 复核；不静默用替换字符 |
| 未知/空白/未映射单位（如 `ug/mL` 不在 `unit_conversions`） | 清洗格留空、`invalid_unit`、error 议题 `unknown_unit`（`needs_review`）；`result.status=completed_with_errors`；exit 0（加 `--fail-on-error` 则 5） | 不改写原值；把该行/单位列入答复与 `review_queue`，请用户确认单位后再改规则重跑 |
| 主键冲突（同键不同值） | 冲突组**全部保留**；`primary_key_conflict` error 议题（needs_review）；`duplicates.csv` 记录 `conflict_fields` | 不自动删任何一行；给出冲突字段与保留/合并所需证据 |
| 近似重复 | 只标记 `near_duplicate`（warning/needs_review），不自动删除 | 保留两行；列出需要用户确认的键/容差 |
| 无时区来源的朴素时间要转时区 | `ambiguous_timezone`/`invalid_storage`：清洗格空、保留原值 | 向用户索取 `source_timezone` 或声明格式；不猜时区 |
| 非法时间/格式不符/超范围 | 清洗格空 + `invalid_storage`；超 `min/max` 保留原值并标 warning/error | 在报告中列出原始值与违规原因，不截断/不清零 |
| 整列缺失（如 `optional` 全空） | 保留该列 + `all_missing_column` warning | 不断言“该字段无意义”，不删列 |
| 工单/字典/时限缺失 | 不猜语义；只做存储层处理；`uncertainty` 明确记录“缺少 X” | 在最终答复与报告中列为阻塞/待确认项；必要时按契约 `blocked` 或 null |
| IQR 诊断把某值标为离群 | 只加 `iqr_outlier_flag`（needs_review），数值不变 | 如无工单授权，不得删除/盖帽；在报告说明物理边界与来源核对项 |
| `output_contract` 缺字段/字段无来源 | `validate_outputs.py --result-contract` exit 1 并报缺字段 | 按 §4.4 补齐或 null+uncertainty；重跑验证 |
| 产物/质量报告被改过、哈希不符 | validator exit 1；`gen_replay` 拒绝打包 exit 1；报告重算不符 exit 1 | 重跑受影响阶段生成新产物，不手改哈希 |
| 重放不一致/无法重放 | `replay_report.json` `verified=false` 或未运行 | 如实记录（unknown/failed）；检查是否改过规则/输入/脚本版本 |
| 只提供 XLSX/PDF 等非 CSV | 不直接接收 | 先做确定性提取（保持源字节、坐标/哈希），再走本流程；否则明确说明不支持 |
| 超 64 请求/900 秒或中断 | 保存已产出部分 | 先写 `failed`/部分结果并说明已完成到哪一步，不空转重试 |

---

## 6. 真实感示例（合成数据，展示异常与正确响应）

> 完整输入/规则/输出摘录与「Agent 应怎么回话」见 `references/worked_examples.md`。以下均为合成示例，不是正式案例答案。

**示例 A：ND / <LOD / 真实 0 / 重复混合（`assets/synthetic_input.csv`）**
输入行含 `S01 1.2345 mg/kg`、`S02 ND`、`S03 <0.010 mg/kg`、`S04 0`、`S05` 两行完全相同的 `2.000 g/kg`、`S06` 时间 `2024-13-45 99:99`、`S08 50.0 g/kg`。
运行后（实际输出摘录）：`cleaned.csv` 中 S01 为 `0.0012`（mg/kg→g/kg，4 位）；S02 `not_detected` 空；S03 `below_limit`，`value__qualifier="<"`、`value__limit_value="0.000010"`（**未舍入成 0**）；S04 为 `0.0000` 且状态 `true_zero`；S06 的 `collected_at` 空且 `invalid_storage`；S05 重复被折叠 1 行（`retention=first` 且无冲突）但 `raw_values.csv` 仍保留全部 72 个原值单元格；`review_queue.csv` 3 条（非法时间、近似重复、IQR 离群），`result.json.status=completed_with_errors`。
**正确答复示范**：“已完成清洗并产出报告；其中 S06 时间戳不符合声明格式已留空并标 error；S03 的检出限以 `<0.000010 g/kg` 单独保留；S08 被 IQR 标记为离群但保留原值待确认（3 项待确认见 review_queue）。”

**示例 B：未知单位不猜（真实运行输出）**
输入 `2,7.0,ug/mL`，规则只声明了 `mg/kg` 的换算。结果：`cleaned.csv` 第 2 行 `val` 为空、`val__qc_status=invalid_unit`；`issues.csv` 有 `unknown_unit`（severity=error，`resolution_class=needs_review`）；`review_queue.csv` 给出保守处置（保留原值、清洗格留空、不插补）与所需证据；`result.json.status=completed_with_errors`。
**正确答复示范**：“第 2 行单位 `ug/mL` 未在声明的换算表中，已按 `invalid_unit` 留空并列入待确认；请确认是否应换算为 g/kg 及换算系数，我不会猜测。”

**示例 C：主键冲突保留两行（真实运行输出）**
`id=1` 两行 `val` 分别为 `1.0` 与 `2.0`，`retention=first`。结果：`cleaned.csv` **两行都保留**（1.00/2.00）；`issues.csv` 报 `primary_key_conflict`（error，needs_review）；`duplicates.csv` 的 `conflict_fields=["val"]`、`dropped_source_rows=[]`。
**正确答复示范**：“键 `id=1` 存在冲突字段 `val`（1.00 vs 2.00），按规则全部保留并进入人工确认队列，没有自动删除任何一行。”

**示例 D：契约字段缺失 / 材料缺失**
若 `output_contract` 要求 `quality_summary` 或 `audit_report`，先映射真实产物；没有对应来源则填 null 并在 `uncertainty` 写明“契约字段 X 无对应产物”；`validate_outputs.py --result-contract` 报缺字段（exit 1）时必须修复映射/补产物后再结束。若 `task.md` 未给单位表或字典，则不做任何单位换算与语义删改，把相关问题标 `needs_review` 并在答复中列出缺少的材料。

---

## 7. 交付前自检清单（逐项打勾后再汇报）

- [ ] P1 画像已先运行；源 CSV 未被修改（哈希一致）；未把画像的分位数当决策。
- [ ] `rules.json` 的 `workorder` 与工单一致；未知语义无 auto 决策。
- [ ] `issues.csv` 中每条改动/问题都能追到存在的 `decision_id`；每个 `auto_applied` 决策都有具体 `authority`。
- [ ] `review_queue.csv` 恰好等于所有 `needs_review`/`blocked` 议题，且带 `conservative_action`、`options_json`、`required_evidence`。
- [ ] 真实 0、ND、<LOD、缺失、非法值在 `cleaned.csv` 中状态与值正确（未混同、未插补）。
- [ ] `validate_outputs.py`（带 `--input`、`--rules`、`--case-id`、`--result-contract`）通过（exit 0）。
- [ ] `make_report.py` exit 0；报告中的计数与 `quality_report.json` 一致；百分比有明确分母。
- [ ] `result.json` 顶层含 `case_id` 精确值及当前 `output_contract` 的全部字段；`status` 诚实。
- [ ] 重放：已运行则 `replay_report.json.verified=true`；未运行则答 `unknown`。
- [ ] 最终答复包含：状态（含 error/warning 数）、关键清洗决定、待确认项、限制/未知项、产物路径；不夸大“全部通过”。

---

## 8. 文件地图

| 文件 | 作用 |
|---|---|
| `scripts/profile_csv.py` | P1 只读画像（`profile.json`/`profile.md`） |
| `scripts/clean_csv.py` | P3 确定性清洗引擎（产出 §4 核心产物） |
| `scripts/validate_outputs.py` | P4 独立校验器（哈希/逐格/重复/决策链/契约；exit 0/1/2） |
| `scripts/make_report.py` | P4 报告生成与对账（`cleaning_report.md`/`before_after.csv`；不一致 exit 1） |
| `scripts/gen_replay.py` | P5 生成重放包（`replay_cleaning.py`/`run_all.sh`，拒绝被篡改的运行） |
| `references/rules.md` | 规则 JSON 完整契约（字段类型、token、精度、时区、重复、诊断、决策） |
| `references/operations.md` | 运行时契约、失败处理、委派说明、独立 Agent 调用 |
| `references/audit-and-replay.md` | 画像、分诊、报告与重放细节 |
| `references/worked_examples.md` | 带异常的真实输出摘录与答话示范（合成数据） |
| `assets/rules.template.json` | 规则模板（复制后替换） |
| `assets/decision_plan.template.json` | 决策块模板 |
| `assets/data_dictionary.template.csv` | 数据字典模板（记录语义与来源） |
| `assets/synthetic_input.csv` + `assets/synthetic_rules.json` | 合成演示样例（非正式答案） |
| `tests/selftest.py` | 34 项确定性自测；`python3 tests/selftest.py` 退出 0 表示全部通过 |

**最短可复现演示（合成数据）：**

```bash
python3 scripts/profile_csv.py --input assets/synthetic_input.csv --output-dir /app/work/synthetic-profile --case-id synthetic-example
python3 scripts/clean_csv.py --input assets/synthetic_input.csv --rules assets/synthetic_rules.json --output-dir /app/work/synthetic-output --case-id synthetic-example
python3 scripts/validate_outputs.py --output-dir /app/work/synthetic-output --input assets/synthetic_input.csv --rules assets/synthetic_rules.json --case-id synthetic-example
python3 scripts/make_report.py --output-dir /app/work/synthetic-output --profile /app/work/synthetic-profile/profile.json
python3 scripts/gen_replay.py --output-dir /app/work/synthetic-output
```
