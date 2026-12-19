# 错误处理与边界手册（research-data-cleaning v3）

按“现象 → 脚本行为 → 你的处置”查表。所有退出码一致：`0` 完成/通过；`1` 校验/对账/重放失败；`2` 输入/规则/IO/用法错误；`3` 未预期异常；`5` 仅 `clean_csv.py --fail-on-error`（或 `run_pipeline.py --fail-on-error`）在写出全部产物后发现 error 级 QC 时。

## 1. 运行时异常矩阵

| 现象 / 边界 | 脚本行为（产物） | 你应当怎么做 |
|---|---|---|
| 缺输入文件、目录不可写 | `clean_csv.py` exit 2；可写时写 `status=failed` 的 `result.json` 与 stderr 原因 | 停止并报告缺失路径/权限；不伪造产物 |
| 规则 JSON 非法、未知字段/阶段、`schema_version` 不符、重复 JSON 键、`authority_type` 非法 | `validate_rules` 抛 `CleanError`，exit 2；写 failed 结果（若输出可写） | 用 `python3 -m json.tool` 及 `references/rules.md` 修正后重跑，不删字段硬过 |
| `workorder` 缺步/乱序 | 引擎拒绝（必须精确 9 个阶段顺序） | 按文档顺序写全；工单如果不同步骤，先在 rules 描述中声明并在正文说明 |
| CSV 坏行（列数不一致）/无表头/空文件 | 坏行 `malformed_rows=error` exit 2；`pad` 仅工单明确授权时使用并写 `malformed_row_padded` warning；无表头/空文件 exit 2 | 检查原始导出；必要时在授权下 `pad` 并保留 warning |
| 仅表头（0 数据行） | 合法导出空表 + `empty_cleaned_table` warning | 如实交付；不要编造行或统计量 |
| 编码解码失败/疑似乱码 | 严格解码；`encoding=auto` 按 `encoding_candidates` 依次 strict 试并记录；全部失败 exit 2；成功不证语义正确 | 用 profile 的 `encoding_selected`/`non_ascii_cells` 复查；疑似乱码时不要当作已清洗 |
| 未知/空白/未声明单位（`ug/mL`、`mg/L→mg/kg` 等） | 清洗格空、`invalid_unit`、error 议题 `unknown_unit`（`needs_review`），`result.status=completed_with_errors`；`µ`/`μ` 折叠仅处理微符号，其它别名不猜；exit 0（弃用 `--fail-on-error` 时 5） | 保留原值；将行/单位与所需换算写入答复与 `review_queue`，待确认后改 `unit_conversions` 重跑 |
| 主键冲突（同键不同 cleaned 值） | 冲突组**全部保留**；`primary_key_conflict` error（needs_review）；`duplicates.csv` 记录 `conflict_fields`、`retention_reason` | 不自动删；给出冲突字段与保留/合并依据要求 |
| 仅空 vs 非空差异且 `retention=most_complete` | 非空冲突才算硬冲突；空/非空由 `most_complete` 选最完整行，`retention_reason` 记录；`first/last` 下任何差异仍需无冲突 | 保留审计链；不要把 `most_complete` 当任意覆盖授权 |
| 近似重复 | 只标 `near_duplicate`（warning/needs_review），永不自动删 | 保留两行；列出需确认的键/容差 |
| 键规范化后为空（如零宽字符） | `missing_primary_key` error，该行不参与成组、仍保留 | 修键或声明不分组；查看 `evidence.values/normalized` |
| 疑似哨兵 `-999/-9999/9999/...`（未被字典/工单声明） | 状态 `suspected_sentinel`、清洗格空、error `suspected_sentinel`（needs_review）；`result` = completed_with_errors | 问清它是缺失令牌还是真实值：是缺失→加入 `missing_tokens` 等声明；是真实值→从 `suspected_sentinel_tokens` 移除并声明范围 |
| 非法日期/格式不符/不存在日期 | `invalid_storage`、`invalid_datetime_storage` error、清洗格空 | 报告原值；不要改写成“最近似合法日期”；`datetime_formats` 只列声明过的真实格式 |
| 朴素时间转时区但无 `source_timezone` | `invalid_storage` + `ambiguous_timezone`；空值 | 向用户/工单索取源时区或带 `%z` 格式；不猜 UTC |
| 超范围（`min`/`max`）且默认 `out_of_range_action=flag` | 保留值，按 `out_of_range_severity` 出 `below_qc_range`/`above_qc_range` 议题（`needs_review`） | 报告值、界限与依据；保留/剔除需工单条款 |
| 超范围且 `out_of_range_action=exclude`（工单授权硬边界） | 清洗格空、状态 `excluded_physical_violation`、`__exact`/limit/raw 保留、issue 仍 error/warning + needs_review | 报告被排除行；边界被确认前不要当作最终处置 |
| IQR 诊断离群 | 只加 `iqr_outlier_flag`（warning/needs_review），值不变；`n<min_n` 给 `iqr_diagnostic_skipped` | 无工单授权不得删/盖帽；在答复里保留 `outlier_decisions.csv` 依据 |
| 整列缺失 / 全非数值列 | 保留列 + `all_missing_column` / `all_nonvalue_column` warning | 不断言“该列无意义”，不删列 |
| 未映射列 | `extra_fields=preserve` 原样保留（`drop` 只在工单明确要求时） | 不要在清洗中悄悄丢列 |
| 工单/字典/合同字段缺失 | 不猜语义；只做存储层处理；`uncertainty` 记录缺失项 | 在答复中列明缺失材料与待确认项；必要时按契约空值并说明 |
| `output_contract` 字段无法映射 | `validate_outputs.py --result-contract` exit 1 并报缺字段 | 真实产物映射→或按契约空值填+`uncertainty` 说明→重跑校验；不编造 |
| validator 报 hash/round-trip/observation 不一致 | 说明输出被手改/过时或引擎 bug（例如 raw×factor+offset ≠ exact、cleaned ≠ round(exact)） | 重新运行 `clean_csv.py` → `validate_outputs.py` → `make_report.py` → `gen_replay.py`；不手改哈希 |
| 篡改输出/质量报告 | validator exit 1；`make_report.py` 重算不符 exit 1；`gen_replay.py` 拒绝打包 exit 1 | 重跑受影响阶段生成新的哈希链 |
| 重放 `verified=false` 或未运行 | `replay_report.json` 报 mismatch；未运行=unknown | 如实报告 `failed`/`unknown`，检查规则/输入/引擎字节是否变化；不要声称已验证 |
| `run_pipeline.py` 缺 input/rules | exit 2，stderr 明确缺项；不写假结果 | 先 `profile_csv.py`、`draft_rules.py`/编译规则后再一键跑 |
| `apply_imputation.py` 缺 `authorization` 或方法非法/无有效源值 | exit 2，拒绝写入 | 不用默认插补；明确授权后再以 spec 运行；只读 `imputed.csv` 派生结果 |
| `draft_rules.py` 未解析字段/无字典/字典表头不识别 | 写出草稿+`unresolved`（`dictionary_headers_recognised=false` 时回退画像草稿并记录；`draft_valid_for_engine=false` 时 exit 2）；支持中文表头别名（字段名/输出字段/数据类型/说明/精度规则/范围/主键）与 `保留N位有效数字` | 逐条解决 unresolved（单位换算、datetime_format、时区、分类域、键）后再用；字典源列不在 profile 表头时该行不进入草稿并记 unresolved |
| `align_tables.py` 缺表/缺 key 列/非 UTF-8/不足两表 | 失败记录进 `failures`；可读表 <2 时 exit 2；仅读 UTF-8/UTF-8-SIG CSV | 先把其他编码确定性转成 UTF-8 CSV；不要把“对齐”当合并；冲突值需另立授权步骤 |
| `sqlite_catalog.py` 打不开/非 SQLite 文件/查询失败 | 文件缺失、非 SQLite（master schema 查询失败）、URI 实际打开路径与 `--db` 不一致均 exit 2 且不写 schema；仅单条表级 PRAGMA 失败写 `query_failures` 并继续 | 只读探查不代表数据质量；不要写库；路径含空格/`#`/中文由 `Path.as_uri()` 正确编码 |
| 未映射列名与生成列重名（如字段 `val` 而 CSV 另有未映射列 `val`） | `clean_csv.py` exit 2，提示 collide；避免 cleaned.csv 重复列名 | 映射该列或设 `extra_fields="drop"` 后重跑 |
| 相对路径调用 `run_pipeline.py` | 启动时按调用 cwd 解析全部路径，子步骤固定 cwd=work-dir 不再错位；自动清除旧 `imputed.csv`/`imputation_report.json` | 直接用相对或绝对路径均可；需要保留旧派生插补时先另存 |
| 超出预算/中断 | 已生成产物保留；未完成任务不伪造 | 先交付已有诚实部分并列出未完成/未验证项 |

## 2. 内置的自测失败用例（`tests/selftest.py`，51 项断言）

- 规则非法（`schema_version` 错误）→ exit 2 且 `result.status=failed`
- 篡改 `cleaned.csv` → validator exit 1
- 缺失输入文件 → exit 2
- 朴素时间 + 目标时区但无源时区 → `ambiguous_timezone`（不猜）
- 篡改 `quality_report.json` → `make_report.py` 对账 exit 1
- 同一代码两条等具体度决策 → 决策歧义 exit 2
- 另含 v3 边界断言：未知单位 `invalid_unit` + 队列、主键冲突全保留 + `conflict_fields=["val"]`、契约缺字段 exit 1/齐全 exit 0、`-999` → `suspected_sentinel` 入队、键规范化 + `most_complete` 保留完整行、`out_of_range_action=exclude` 仅清空格并保留 `__exact`、`datetime_formats` 多格式、微符号单位折叠、下游产物、多表对齐、SQLite 只读目录（含空格/#/中文路径与非数据库 exit 2）、授权插补不改 `cleaned.csv`、草稿规则（英文与中文表头字典）可被引擎校验、中文输出字段名、`__extra_N` 溢出告警、列名冲突拒绝、相对路径 `run_pipeline.py` 回放 verified、`random_seed=null` 与 `__analysis_include` 重算核对。
