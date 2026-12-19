# 带异常的真实示例（合成数据）

本文件所有数据、规则、输出均为**显式合成示例**（由 `assets/synthetic_input.csv` 或本文件内的小样例生成），用来演示异常情况下的正确行为与答话方式；不是正式案例答案，不代表任何官方评分或真实实验结论。文中的计数与摘录来自 Python 3.14 实际运行输出的节选（省略未展示列）。

---

## 示例 1：缺失 / 未检出 / 低于检出限 / 真实 0 / 重复 / 非法时间混在一张表

**合成输入**（`assets/synthetic_input.csv`，9 行数据）：

```csv
sample_id,analyte,result,unit,batch,comment,optional,collected_at
S01,A,1.2345,mg/kg,B1,near,NA,2024-03-01 08:00
S02,A,ND,mg/kg,B1,,NA,2024-03-01 09:30
S03,A,<0.010,mg/kg,B1,,NA,2024-03-01 10:15
S04,A,0,mg/kg,B1,,NA,2024-03-02 08:00
S05,A,2.000,g/kg,B1,,NA,2024-03-02 09:00
S05,A,2.000,g/kg,B1,,NA,2024-03-02 09:00
S06,A,NA,mg/kg,B1,,NA,2024-13-45 99:99
S07,A,1.2349,mg/kg,B1,near,NA,2024-03-03 08:00
S08,A,50.0,g/kg,B1,,NA,2024-03-03 09:00
```

**规则要点**（`assets/synthetic_rules.json`）：`value` 的 `unit_field=unit`、`target_unit=g/kg`；`unit_conversions` 为 `mg/kg: factor 0.001` 与 `g/kg: factor 1`；`significant_figures="preserve"`（保留源有效数字）、`rounding=ROUND_HALF_EVEN`；`min=0, max=1000`（g/kg=100% 质量分数），`out_of_range_action=flag`；`keys.primary=[sample_id, analyte]`；`duplicates.retention=first` 且 `near` 键为 `comment`、对 `value` 容差 `0.0001`；`collected_at` 声明 `%Y-%m-%d %H:%M` + `source_timezone=Asia/Shanghai` + `target_timezone=UTC`；`diagnostics.iqr` 对 `value` 只标记；三条显式决策（缺失语义 / 单位换算 / 离群仅标记）。

**执行**：

```bash
python3 scripts/profile_csv.py --input assets/synthetic_input.csv --output-dir work/synthetic-profile --case-id synthetic-example
python3 scripts/clean_csv.py --input assets/synthetic_input.csv --rules assets/synthetic_rules.json \
  --output-dir work/synthetic-output --case-id synthetic-example
python3 scripts/validate_outputs.py --output-dir work/synthetic-output --input assets/synthetic_input.csv \
  --rules assets/synthetic_rules.json --case-id synthetic-example
python3 scripts/make_report.py --output-dir work/synthetic-output --profile work/synthetic-profile/profile.json
python3 scripts/gen_replay.py --output-dir work/synthetic-output
python3 work/synthetic-output/replay_cleaning.py --input assets/synthetic_input.csv \
  --engine scripts/clean_csv.py --output-dir work/replay_check
```

**实际输出摘录**（`cleaned.csv`，只取关键列）：

| __source_row | value | value__qc_status | value__qualifier | value__limit_value | collected_at |
|---|---|---|---|---|---|
| 1 | `0.0012345` | `valid` | | | `2024-03-01T00:00:00+00:00` |
| 2 | `` | `not_detected` | | | `2024-03-01T01:30:00+00:00` |
| 3 | `` | `below_limit` | `<` | `0.000010` | `2024-03-01T02:15:00+00:00` |
| 4 | `0` | `true_zero` | | | `2024-03-02T00:00:00+00:00` |
| 5 | `2.000` | `valid` | | | `2024-03-02T01:00:00+00:00` |
| 7 | `` | `missing` | | | `` （`invalid_storage`） |
| 8 | `0.0012349` | `valid` | | | `2024-03-03T00:00:00+00:00` |
| 9 | `50.0` | `valid` | | | `2024-03-03T01:00:00+00:00` |

- 输入 9 行 → 保留输出 8 行（仅折叠了 1 行**无冲突**的完全重复 S05；`raw_values.csv` 仍保存 9×8=72 个原值单元格，含被折叠行与未映射列）。
- S03：`<0.010 mg/kg` 的检出限按同一换算换成 `0.000010 g/kg` 写入 `value__limit_value`，**没有按测量精度舍入成 0**；正文本格留空。
- 精度：`1.2345 mg/kg → 0.0012345 g/kg`（`__exact` 同为 `0.0012345`），5 位有效数字全部保留（旧版 4 位小数会把 5 位有效数字压成 2 位 `0.0012`）；`__analysis_include` 对 8 行中除 1 行非法时间（row 7 为 false / invalid_storage）外均为 true。
- S06：`2024-13-45 99:99` 不符合声明的 `datetime_format` → `cleaned.csv` 的 `collected_at` 留空、状态 `invalid_storage`、issue `invalid_datetime_storage`（error，needs_review）。
- `issues.csv` 共 25 条（info 20 / warning 4 / error 1）；`review_queue.csv` 恰好 3 条：非法时间、`near_duplicate`（第 1/8 行）、`iqr_outlier_flag`（第 9 行 S08=50.0，保留原值不变）。
- `result.json.status = completed_with_errors`（`error_count=1, warning_count=4, needs_review_count=3`）。
- 重放：`replay_report.json.verified = true`（9 个核心产物逐字节一致）。

**Agent 应答示范（错误写法 vs 正确写法）**：

| 场景 | 错误写法（低分） | 正确写法 |
|---|---|---|
| S03 检出限 | “低于检出限，按 0 计” | “`<0.010 mg/kg` 全部保留为 `below_limit`，清洗值留空，限定符 `<` 与换算后的检出限 `0.000010 g/kg` 单独保留，未计入 0” |
| S06 非法时间 | “日期错了，已修正为 2024-03-06” | “时间 `2024-13-45 99:99` 与声明格式不符，保留原值、清洗格留空、标记 error，列入待确认” |
| S02 ND | “ND 视为缺失” | “ND 为 `not_detected`（区别于空白/NA 的 `missing` 与数值 0 的 `true_zero`）” |
| S08 高值 | “已按 IQR 剔除离群值” | “IQR 仅作描述性标记（`iqr_outlier_flag`），数值 50.0 原样保留；是否剔除需工单授权与来源核对” |
| 总体结论 | “清洗后平均值为 X，明显高于…” | 不报告总体均值/显著性/因果；只报告样本计数、处理动作与待确认项 |

---

## 示例 2：未知单位——留空、报错、进队列，绝不猜

**合成输入** `edge_unit.csv`：

```csv
id,val,unit
1,5.0,mg/kg
2,7.0,ug/mL
```

**规则要点**：`val` 的 `unit_conversions` 只声明 `mg/kg → g/kg`（`factor=0.001`，即 1 mg/kg = 0.001 g/kg），未声明 `ug/mL`；`decimal_places=6`。

**执行**：`python3 scripts/clean_csv.py --input edge_unit.csv --rules edge_unit_rules.json --output-dir out --case-id edge-unknown-unit`
退出码 `0`（加 `--fail-on-error` 时为 `5`），但 `result.json.status = completed_with_errors`、`error_count=1`。

**实际输出摘录**：

- `cleaned.csv`：第 1 行 `val=0.005000, val__qc_status=valid`（`val__exact=0.005`）；第 2 行 `val=`（空）、`val__qc_status=invalid_unit`。
- `issues.csv`：`severity=error, code=unknown_unit, resolution="raw retained; no imputation; cleaned value left empty", resolution_class=needs_review, decision_id=AUTO_issue_unknown_unit`。
- `review_queue.csv`：`conservative_action="raw retained; cleaned cell left empty; no imputation"`，附候选选项与所需证据（工单条款 / 字典行 / 带日期的人工确认）。
- `raw_values.csv` 保留 `7.0` 与 `ug/mL` 原值。

**Agent 应答示范**：

> 已完成清洗（status=completed_with_errors）。第 2 行单位 `ug/mL` 不在声明的换算表中，已保留原值、清洗值留空并标 `invalid_unit`（error），列入待确认队列。请确认 `ug/mL` 是否等于 `mg/mL`/`mg/L` 或提供与 `g/kg` 的换算系数；确认后我会把换算写入规则并重跑，再由校验器复核。

---

## 示例 3：主键冲突——两行都保留，不自动去重

**合成输入** `edge_conflict.csv`：

```csv
id,val
1,1.0
1,2.0
```

**规则要点**：`keys.primary=["id"]`；`duplicates.retention="first"`；`val` 为 `decimal, decimal_places=2`。

**实际输出摘录**：

- `cleaned.csv`：**两行都在**（`1.00` 与 `2.00`，各带 `__source_row` 1/2）。
- `issues.csv`：`primary_key_conflict`（severity=error，`resolution_class=needs_review`）。
- `duplicates.csv`：`duplicate_group_id=D00001, kind=primary_exact, member_source_rows=[1, 2], retained_source_rows=[1, 2], dropped_source_rows=[]（空）, conflict_fields=["val"]`。
- `result.json.status = completed_with_errors`。

**Agent 应答示范**：

> 键 `id=1` 出现冲突：`val` 分别为 1.00 与 2.00。按规则冲突组全部保留（未删任何行），已报 `primary_key_conflict`（error）并列入人工确认；请确认哪条是正确记录，或提供保留/合并依据，我再更新决策并重跑。

**错误写法**：“按去重保留第一条，已删除重复行 2。” —— 即使 `retention=first`，有冲突的键组也不得折叠。

---

## 示例 4：材料/契约不完整时怎么做

| 情形 | 错误做法 | 正确做法与产物 |
|---|---|---|
| `task.md` 未给单位表/目标单位 | 按常识把 `ug/mL` 换成 `mg/L` 写进清洗表 | 声明只做存储层处理；`val` 保持原单位不换算（或在规则中不设 `unit_conversions`），在 `uncertainty` 写“缺单位表，未换算”；单位相关议题 `needs_review` |
| 数据字典缺失、列名语义不明 | 凭列名猜 `batch` 是键并用来去重 | 不设 `keys.primary`（或 `retention=keep_all` 只标记）；在报告“开放问题”列出缺字典的列；不删不改 |
| `output_contract` 要求 `quality_summary`/`deliverable_report`，但无对应产物 | 编一段“清洗质量良好”的文字填进去 | 先映射真实 `summary`/`cleaning_report.md`/`quality_report.json`；确无来源则按契约允许的空值填 `null`/空，并在 `uncertainty` 写明“契约字段 X 无对应产物”；`validate_outputs.py --result-contract` 必须通过 |
| 契约字段缺填后 validator 报错 | 删掉契约文件绕过校验 | 修复 `result.json` 的字段映射或补产物后重跑校验（exit 0 前不结束）；`--result-contract` 支持数组 / `{"fields":[...]}` / `{"required":[...]}` |
| 发现漏了一个单位换算规则 | 手改 `cleaned.csv` 或只改 `quality_report.json` | 改 `rules.json` 后重跑 `clean_csv.py` → 重新 `validate_outputs.py` → `make_report.py` → `gen_replay.py`；被改过的哈希会 fail |

---

## 示例 5：输出与窗口对接（`result.json` 映射前后）

基线 `clean_csv.py` 写出的 `result.json` 顶层键（无需契约时已可用）：

```json
{
  "case_id": "synthetic-example",
  "status": "completed_with_errors",
  "summary": {"input_rows": 9, "output_rows": 8, "issue_count": 25, "error_count": 1,
              "warning_count": 4, "change_count": 35, "needs_review_count": 3,
              "blocked_count": 0, "review_queue_count": 3},
  "sources": ["manifest.json", "raw_values.csv"],
  "artifacts": {"cleaned_csv": "cleaned.csv", "issues_csv": "issues.csv", "...": "..."},
  "errors": [{"code": "invalid_datetime_storage", "field": "collected_at", "source_row": "7", "issue_id": "I000017"}],
  "warnings": ["..."],
  "uncertainty": ["..."],
  "reproducibility": {"input_sha256": "...", "output_sha256": {"cleaned.csv": "..."}}
}
```

若当前 `output_contract` 额外声明必填字段（例如 `deliverable_summary`、`open_questions`、`reproduce_command`），在 Agent 交付前把它们补到 `result.json` 顶层：能映射真实产物的填真实值（如 `open_questions` 从 `review_queue.csv` 摘要），映射不到的按契约空值 + `uncertainty` 说明；然后以 `--result-contract` 校验通过为准。不得改 `case_id`，不得把 `completed_with_errors` 改成 `completed`。

---

## 快速排错表（运行时先查这里）

| 看到的现象 | 可能原因 | 处理 |
|---|---|---|
| `exit 2` 且 stderr 提示未知阶段/版本 | `workorder` 写错或规则 JSON 不合法 | 对照 §3 P2 的 9 步顺序修正；用 `python3 -m json.tool rules.json` 检查 JSON 合法性 |
| `exit 2` / `malformed_rows` | CSV 列数不一致/引号未闭合 | 查看 `input.malformed_rows`；只有工单明确授权时才改 `pad`，并记录 |
| 清洗表某列为空但原值存在 | 该格为 ND/`<LOD`/缺失/非法单位/非法时间/超范围 | 查 `cleaned.csv` 对应 `__qc_status` 与 `issues.csv`；不要去“补数” |
| `cleaning_report.md` 生成失败（exit 1） | `quality_report.json` 与实际表不一致（可能被手改或不同步） | 重跑 `clean_csv.py` 生成新产物后再 `make_report.py`，不要修报告文字 |
| `replay_cleaning.py` 返回 1 / `verified=false` | 输入、规则文本或引擎脚本字节变了；或跨平台换行差异 | 确认 `rules.json`/输入未改；重新执行 P3→P4→P5 生成新的重放包；仍不一致时如实报告 `unknown`/`failed` |
| validator 报某契约字段缺失 | 未按 §4.4 映射 `output_contract` | 补字段（真实值或契约空值 + `uncertainty`）后重跑校验 |


---

## 示例 6（v3）：疑似哨兵 `-999`、`analysis_include` 与硬边界排除

**合成输入** `sentinel.csv`：`id,val\n1,-999\n2,5.25\n3,NA\n`，规则：`val decimal, decimal_places 2`，未把 `-999` 声明为缺失。

**实际输出摘录**：

- `cleaned.csv`：第 1 行 `val=`（空）、`val__qc_status=suspected_sentinel`、`__analysis_include=false`、`__analysis_reason_code=suspected_sentinel`；第 2 行 `val=5.25`、`__analysis_include=true`、`__analysis_reason_code=ok`；第 3 行 `val__qc_status=missing` 仍为 `analysis_include=true`（缺失属常见可报告状态，不视为阻止行；按下游策略处理）。
- `issues.csv`：`severity=error, code=suspected_sentinel, resolution_class=needs_review`；`review_queue.csv` 收录并给出保守处置（保持为空、不插补、需字典/工单确认是缺失令牌还是真实值）。
- 若同时有 `out_of_range_action="exclude"` 且 `max=10`：第 1 行值 12.5 会被清空为 `excluded_physical_violation`，`val__exact="12.5"` 与 `raw_value` 仍保留，`above_qc_range` 议题仍需确认；`__analysis_include=false`。

**Agent 应答示范**：“第 1 行 `-999` 命中疑似缺失哨兵列表，已留空并列入待确认（不改写为 -999，也不当作真实值）；请用字典/工单确认它是缺失编码还是合法测量后，我更新 `tokens` 并重跑。”

---

## 示例 7（v3）：授权派生插补（只写入 `__imputed`，不改 `cleaned.csv`）

spec：

```json
{"authorization": "工单 §7.2；PI 2026-12-19 批准", "methods": [{"field": "value", "method": "median"}]}
```

执行：`python3 scripts/apply_imputation.py --output-dir OUT --spec spec.json` → 写出 `imputed.csv`（新增 `value__imputed`、`value__imputation_method`）与 `imputation_report.json`（authorization、方法参数 value=中位数、n_imputed=2、seed=null、风险），`cleaned.csv` 的哈希不变。缺 `authorization` 时 exit 2 拒绝。默认 `cleaned.csv` 与 `downstream_readiness.md` 仍保持零插补口径；`imputation_policy.csv` 把“LOD/2、LOD/√2、ROS、Kaplan-Meier”等列为仅在下游另行分析的建议，并提示其假设与风险。
