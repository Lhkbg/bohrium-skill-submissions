# 科研数据清洗与处理 · 参赛说明（v3）

## 好任务：解决什么真实问题

已发表论文汇总表的转录 CSV 在进入分析前普遍带有存储/编码损伤：缺失、未检出（ND）、低于检出限（LOD）、录入缺失与真实零值被混写为空格、`-999`、`NA`；同一样品按不同单位/大小写/空格重复出现；编码、分隔符、日期格式不一致。通用 Agent 的典型处置（均值/中位数插补、ND 填 0、按整行完全相同去重、静默舍入、非授权异常处理）会不可逆地污染下游统计，且无法逐字段复核。本 Skill 把这类清洗做成规则外置、逐格留证、可复跑的确定性流水线：只修复有依据的转录/存储错误，默认绝不插补或推断总体统计量；需要插补时仅在明确授权下写独立派生列，与赛题 revision 2 的约束一致。

## 好作品：方案怎么用

五段式可审计流水线 **画像 → 决策 → 执行 → 对账 → 重放**，全部脚本仅 Python 标准库（本机实测 Python 3.14.7 / Windows）：

- P1 画像 `scripts/profile_csv.py`：先于任何规则编译，只观测零修改（结束重哈希源文件确认未动）；逐列解析率、字面量清单、空白单元格、候选缺失/删失/疑似哨兵字面量、描述性分位数/IQR 围栏、编码/分隔符判定、重复预览与候选键（`key_candidates`）。画像只产生观测与候选假设，不产生处理决定。
- P2 决策：规则编译为可读 JSON（`assets/rules.template.json`）+ 决策块（`assets/decision_plan.template.json`）；可选 `scripts/draft_rules.py` 从画像+数据字典生成**合法草稿** `draft_rules.json` 与 `draft_rules.meta.json`（逐字段 confidence/evidence_refs/unresolved，不杜撰换算系数与时区）。每条决策含问题、关联议题码/改动类型、动作、**授权来源**（workorder/dictionary/human_confirmation/default_policy/standard）、分诊档、证据引用与理由；无授权不得 auto；歧义并列决策硬失败。
- P3 执行 `scripts/clean_csv.py`：固定工序 `decode → parse → normalize → classify → convert_units → precision → qc → duplicates → export`；严格解码留痕、Decimal 精确单位换算（`µ`/`μ` 折叠、单位声明映射）、精度二选一（`decimal_places` 或 `significant_figures`，推荐 `"preserve"` 保留源有效数字）并输出未舍入 `__exact`、`datetime_format(s)` 严格格式与 IANA 时区（朴素时间转时区必须有 `source_timezone`）、主键规范化（`keys.normalize`）与精确/近似重复审计（冲突保留、`most_complete` 仅处理空/非空差异、绝不自动删近似重复）、可选 IQR Tukey 围栏只标记、疑似哨兵 `-999` 等留空进队列、越界默认只标记或按工单授权 `out_of_range_action="exclude"`（保留 `__exact`/raw）、`__analysis_include`/`__analysis_reason_code` 非破坏性分析就绪标记。每条改动挂 `decision_id`。
- 分诊与人工确认：`review_queue.csv` 恰好覆盖 needs_review/blocked 议题，附保守处置、候选选项与所需证据；无人值守默认“标记+保留原值+留空”，流水线照常产出诚实结果。人工确认以新增决策记录进入下一轮重跑，不手改产物。
- P4 对账与报告：`scripts/validate_outputs.py` 独立重算原值保全、观测/宽表一致（含 `exact_value`/`__exact`）、重复账目、质量计数、决策链完整性、数值回环（`raw × factor + offset == exact_value`、`cleaned == round(exact_value)`）、哈希与契约字段；`scripts/make_report.py` 生成 `cleaning_report.md` 与 `before_after.csv`，全部数字从实际导出重算并与 `quality_report.json` 强制一致（不一致 exit 1）。伴生 `scripts/downstream_readiness.py`（不改核心、只读产物）生成 `field_issue_list.csv`、`downstream_readiness.json/.md`（每字段类型/有效 n/缺失/删失/零膨胀/偏度/假设提示）、`chart_recommendations.csv`（仅字段级图表类型建议，不生成图表/SVG）、`imputation_policy.csv`（默认 no_imputation，列出授权后方法建议与风险）、`outlier_decisions.csv`、`accounting_waterfall.json/.csv`、`cleaned.schema.json`。
- P5 重放：`scripts/gen_replay.py` 冻结规则+哈希生成 `replay_cleaning.py`（9 个核心产物逐字节比对，`replay_report.json`）与 `run_all.sh`；拒绝打包被篡改的运行；跨平台（Windows 字节写入）已修。
- 一键入口 `scripts/run_pipeline.py`（P1→P5+重放，支持 `--skip-replay`、`--no-downstream`、`--contract`、`--fail-on-error`，环境变量/默认路径可覆盖，不依赖 cwd）。
- 周边能力（按需、边界清楚）：`scripts/align_tables.py`（多文件**简单键对齐**：`crosstable_key_map.csv`+孤儿键/重复，不合并、不解决冲突）；`scripts/sqlite_catalog.py`（SQLite **只读** schema 探查：列/类型/PK/FK/索引/查询失败，不是数据库工具）；`scripts/apply_imputation.py`（**仅明确授权**时写 `imputed.csv` 的独立 `__imputed`/`__imputation_method` 列与 `imputation_report.json`，绝不改 `cleaned.csv`）。
- 最小调用示例（合成数据、非正式答案）：`assets/synthetic_input.csv` + `assets/synthetic_rules.json`；一键命令见 `SKILL.md` §0/§8，分步命令见 `SKILL.md` §4 与 `references/operations.md`。
- 适用边界：CSV 转录清洗与质量审计；不做统计建模、总体/因果推断、发表级绘图、XLSX/PDF 原生解析（先确定性抽取为 CSV）、多表合并、任意 SQL、ROS/多重插补；详见 `SKILL.md` §1 与 `references/error-playbook.md`。

## 好效果：验证证据

- `tests/selftest.py` **51 项确定性断言全部通过**（本提交前实测：`python3 tests/selftest.py` 退出 0，Python 3.14.7 / Windows），覆盖完整 P1–P5、画像、报告对账、重放与以下边界：真实零保留 0、ND/`<LOD` 留空且限定值不舍入、`mg/kg→g/kg`（factor 0.001）保留源有效数字（1.2345→`0.0012345`，非旧版 `0.0012`）、同单位不重缩放、非法时间戳留空、Asia/Shanghai→UTC ISO 8601、歧义时区拒绝猜测、IQR 仅标记不改值、无冲突重复按工单折叠、72 个原值单元格保全、未知单位 `invalid_unit`+`unknown_unit` 入队、主键冲突两行全保留、`--result-contract` 缺字段/齐全、`-999`→`suspected_sentinel` 入队、`keys.normalize` + `most_complete` 保留最完整行、`out_of_range_action=exclude` 仅清空违规格并保留 `__exact`、`datetime_formats` 多格式、微符号单位折叠。
- v3 附加断言：下游就绪/字段问题清单/图表建议/异常分诊写出；多表对齐共享键/孤儿键计数；SQLite 只读目录列与外键捕获；授权插补仅写派生列且 `cleaned.csv` 哈希不变；草稿规则可被引擎校验并带 unresolved 清单。
- 六个故意失败用例均按预期拒绝：非法规则 exit 2、篡改输出 exit 1、缺失输入 exit 2、歧义时区拒绝、篡改 quality_report 使报告对账 exit 1、并列歧义决策 exit 2；另实测篡改产物时重放生成器拒绝打包（exit 1）、错误输入重放 exit 1。
- 附加边界实测：GB18030 中文 CSV 自动编码判定成功且中文类别无损；`run_all.sh` 一条命令完成画像→清洗→验证→报告→重放全链路；`run_pipeline.py` 在 Skill 根目录或任意 cwd（相对 `--input/--rules/--output-dir/--work-dir`）下均一键通过且 replay verified；含空格/中文/`#` 路径的 SQLite 正常探查、非数据库文件 exit 2 拒绝；中文表头字典草稿可被引擎校验；中文输出字段名端到端可用；未映射列与生成列冲突 exit 2 拒绝；`__analysis_include` 由 validator 从 issues+observations 独立重算核对。
- 相对基础 Agent 的可核验增益：授权链（工单条款→decision_id→change_id→单元格）、逐格 before→after+exact 证据链、自动/人工显式分诊、报告数字与结果表强制对账、哈希校验一键重放、失败显式分级（completed/completed_with_warnings/completed_with_errors/failed）、`__analysis_include` 非破坏性分析筛选、字段级问题清单与下游就绪提示。平台固定案例的 A/B 对照分数以官方运行记录为准，本说明不预填任何分数。

## 依赖与复现

仅 Python ≥3.9 标准库（zoneinfo 需系统 IANA 时区数据；sqlite3 为标准库）。无网络、无 API Key。复跑：同一输入与规则字节、同一脚本版本，输出确定性一致（固定 ID、排序与原子写入；无随机步骤，`random_seed` 记为 null）。

## 本版（v3）相对 v2 的优化

1. **物理恒等规范化与授权类**：新增 `authority_type="standard"`；numeric 字面量支持全角数字/全角符号/Unicode 负号 NFKC 归一；单位字符串 NFKC 且 `µ`(U+00B5)→`μ`(U+03BC)；trim/NFKC 等标准变换的默认分诊为 `auto_applied`，不再挤占 `needs_review`。
2. **防静默精度丢失**：新增 `significant_figures:"preserve"`（合成规则已切换）；所有数值字段输出 `__exact` 与 `observations.exact_value`；validator 新增 `raw×factor+offset == exact` 与 `cleaned == round(exact)` 回环校验；合成示例最大边界改为物理可解释的 1000 g/kg；文档强调舍入模式由数据字典决定（如 ROUND_HALF_UP）。
3. **疑似哨兵与空白**：`suspected_sentinel_tokens` 默认含 -999/-9999/9999/-99999/99999 → 状态 `suspected_sentinel`、清洗格空、error 议题、`needs_review`；字典声明后可用 `missing_tokens` 覆盖或清空列表；画像报告空白单元格与候选哨兵字面量。
4. **异常分级可落地**：新增字段 `out_of_range_action:"flag"|"exclude"`（仅工单授权时排除硬越界，状态 `excluded_physical_violation`，`__exact`/raw 保留）；`outlier_decisions.csv` 按 Tier（A 物理/QC 边界、B 统计离群、missing sentinel）汇总当前处置与建议；IQR 仍只描述性标记。
5. **重复识别与保留依据**：新增 `keys.normalize`（strip/nfkc/casefold/collapse_ws/strip_zero_width）；新增 `retention:"most_complete"`（仅解决空 vs 非空，非空冲突仍保留）；`duplicates.csv` 新增 `retention_reason`；冲突字段比较排除键与生成列；重复在单位换算/精度归一后运行（mg/L 与 µg/mL 归一到同目标值才判重）。
6. **格式面扩展**：数值解析支持全角数字/全角分隔符/Unicode 负号；新增 `datetime_formats` 有序多格式（首个匹配并记录使用格式）；`analysis_include` 非破坏性分析就绪列（非法/哨兵/排除/键冲突行标 false 并给原因）。
7. **下游就绪与字段级问题清单**：新增 `downstream_readiness.py` 产出字段级问题清单、每字段类型/有效 n/缺失/删失/零膨胀/偏度与假设状态、字段级图表建议（不生成图表）、插补策略矩阵（默认不插补；授权后方法建议与风险）、异常分诊、行/单元水位、cleaned schema。
8. **插补政策改写（保留零静默插补优势）**：从“永不插补”改为“默认禁止；仅在 `authorization` 明确时由 `apply_imputation.py` 写入独立 `__imputed` 派生列与报告（方法/参数/seed=null/风险）”，并在 `imputation_policy.csv` 列出 LOD/2、LOD/√2、ROS、KM 等仅供下游授权分析的方法与风险；`cleaned.csv` 永不被插补。
9. **多表/XLSX/图表/SQLite 的边界取舍**：`align_tables.py` 只做多文件简单键对齐（共享键/孤儿键/重复/失败记录，不合并）；XLSX/PDF 保持“先确定性抽取为 CSV”的策略；图表仅字段级建议；`sqlite_catalog.py` 仅只读 schema 探查（不写库、不执行任意 SQL）。
10. **效率与生态**：新增一键 `run_pipeline.py`、草拟规则 `draft_rules.py`（带 confidence/unresolved）、`cleaned.schema.json`、三份新文档（`output-formats.md`、`error-playbook.md`、更新后的 `worked_examples.md`）、README/CHANGELOG/LICENSE.md；SKILL.md 精简为核心手册并把字段表/错误矩阵/示例移入 references；自测 34→44→51 项。
11. **终筛加固（v3.1）**：`run_pipeline.py` 在启动时把相对路径按调用 cwd 解析为绝对路径（修复子进程 cwd=work-dir 导致相对 `--input/--rules/--output-dir` 失败或输出错位、回放被跳过的缺陷），并清理上次残留的 `imputed.csv`/`imputation_report.json`、多 CSV 默认输入跳过 dict/dictionary/rules 等辅助表；`sqlite_catalog.py` 用 `Path.as_uri()` 构造只读 URI、校验 `PRAGMA database_list` 实际打开路径、非 SQLite 文件 exit 2（修复路径含 `#` 时静默报 0 表）；`clean_csv.py` 支持 Unicode 输出字段名（仍拒绝空格/前导下划线/保留名）、拒绝未映射列与生成列重名（exit 2）、`malformed_rows=pad` 为溢出列写 dataset 级 warning、integer 字段恒按整数输出、`manifest.json`/`result.json.reproducibility` 记录 `random_seed: null`；`validate_outputs.py` 独立重算 `__analysis_include`/`__analysis_reason_code`；`draft_rules.py` 支持中文/别名表头字典（`字段名/输出字段/数据类型/说明/缺失令牌/精度规则/范围/主键`）并解析 `保留N位有效数字`，无可用行时回退画像草稿并记 unresolved；`profile.json` 记录输入 `header` 以保留字段顺序；`apply_imputation.py` 校验 `applies_to` 为已知状态。

**未在本版实现（如实边界）**：原生 XLSX 解析；多表合并与跨表冲突合并；完整单位量纲/别名注册表（仅 NFKC+微符号折叠，其余别名须在 `unit_conversions` 声明）；dd/mm 自动消歧与 Excel 序列号日期；分组/偏度感知的稳健 z/MAD 离群模型（仅 IQR 描述性标记）；ROS/多重插补；正式图表/SVG；任意 SQL 查询；统计建模与总体推断。

**提交前提醒**：`GITHUB_URL.txt` 第一行为 `https://github.com/Lhkbg/bohrium-skill-submissions/tree/main/research-data-cleaning-v3`；本 v3 目录同步在公开仓库的独立目录 `research-data-cleaning-v3/`（原 `research-data-cleaning/` 为历史版本，保持原样不覆盖），已用未登录 API 确认可读取。
