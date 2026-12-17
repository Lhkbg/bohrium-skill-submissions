# 科研数据清洗与处理 · 参赛说明

## 好任务：解决什么真实问题

已发表论文汇总表的转录 CSV 在进入分析前普遍带有存储/编码损伤：缺失、未检出（ND）、低于检出限（LOD）、录入缺失与真实零值被混写为空格、`-999`、`NA`；同一样品按不同单位写法重复出现；编码与分隔符不一致。通用 Agent 的典型处置（均值插补、ND 填 0、按整行完全相同去重、静默舍入）会不可逆地污染下游统计，且无法逐字段复核。本 Skill 把这类清洗做成规则外置、逐格留证、可复跑的确定性流水线：只修复有依据的转录/存储错误，绝不插补或推断总体统计量，与赛题 revision 2 的约束一致。

## 好作品：方案怎么用

五段式可审计流水线 **画像 → 决策 → 执行 → 对账 → 重放**，全部确定性脚本仅 Python 标准库（本机实测环境 Python 3.14.7 / Windows）：

- P1 画像 `scripts/profile_csv.py`：先于任何规则编译，只观测零修改（结束重哈希源文件确认未动）；逐列解析率、字面量清单、候选缺失/删失 token、描述性分位数/IQR 围栏、编码/分隔符判定、重复预览。画像只产生观测与候选假设，不产生处理决定。
- P2 决策：规则编译为可读 JSON（`assets/rules.template.json`）+ 决策块（`assets/decision_plan.template.json`）。每条决策含问题、关联议题码/改动类型、动作、**授权来源**（工单条款/字典行/带日期的人工确认）、分诊档、证据引用与理由；语义依据记入数据字典模板。无授权不得 auto；歧义并列决策硬失败而非静默挑选。
- P3 执行 `scripts/clean_csv.py`：固定工序 `decode → parse → normalize → classify → convert_units → precision → qc → duplicates → export`；编码严格解码留痕、Decimal 精确单位换算（可逆）、显式精度与舍入、真实主键精确/近似重复审计（冲突保留、近重复不自动合并）、`datetime` 严格格式与 IANA 时区转换（朴素时间无声明时区判 `invalid_storage`，不猜测时刻）、可选 IQR Tukey 围栏诊断（只标记不删改）。每条改动挂 `decision_id`，议题带 `resolution_class`（auto_applied/needs_review/blocked）。
- 分诊与人工确认：`review_queue.csv` 恰好覆盖 needs_review/blocked 议题，附保守处置、候选选项与所需证据；无人值守默认"标记+保留原值+留空"，流水线照常产出诚实结果，绝不猜测语义。人工确认以新增决策记录进入下一轮重跑，不手改产物。
- P4 对账与报告：`scripts/validate_outputs.py` 独立重算原值保全、观测/宽表一致、重复账目、质量计数、**决策链完整性**（每改动/议题有决策、每 auto 决策有授权、队列覆盖）、哈希闸门与契约必填字段；`scripts/make_report.py` 生成 `cleaning_report.md`（问题发现→处理决策含授权链→逐字段影响评估，比例显式分母→确认队列→复现）与 `before_after.csv`，**全部数字从实际导出重算并与 quality_report 强制一致，不一致 exit 1**。
- P5 重放：`scripts/gen_replay.py` 冻结规则+哈希生成 `replay_cleaning.py`（九个核心产物逐字节比对，`replay_report.json`）与 `run_all.sh`（画像→清洗→验证→报告→重放一条命令）；拒绝打包被篡改的运行。
- 输出：cleaned/raw_values（逐格原值）/observations（逐格 before/after+换算/时区）/change_log（挂决策）/issues（分级分诊）/duplicates/decisions（授权链台账）/review_queue/quality_report（重算计数）/manifest（哈希+复跑命令）/result.json（运行时按当前 output_contract 补齐全部字段与精确 case_id）。
- 最小调用示例（示意输出均为合成数据，非正式答案）：`assets/synthetic_input.csv` + `assets/synthetic_rules.json`，五段命令见 SKILL.md 末节。
- 适用边界：CSV 转录清洗与质量审计；不做统计建模、总体/因果推断、缺失值插补、发表级绘图；XLSX 需另行确定性提取并保持同等单元格溯源。

## 好效果：验证证据

- `tests/selftest.py` **34 项确定性断言全部通过**（本提交前实测：Python 3.14.7，Windows；`python3 tests/selftest.py` 退出 0），覆盖完整 P1–P5 与边界：画像只读且先于规则、每条改动挂接存在的决策、每个 auto 决策有授权来源、显式工单决策治理 IQR 标记、人工队列恰好覆盖 3 个待确认议题、报告生成并对账通过、重放九个核心产物逐字节一致（含 Windows 换行场景）；真实零保留为数值 0、ND/LOD 清洗格为空且限定值单独保留（`<0.010 mg/kg → 0.000010 g/kg` 不舍入）、mg/kg→g/kg 精确换算、同单位不重缩放、非法时间戳留空报错、Asia/Shanghai→UTC 规范化、歧义时区拒绝猜测、IQR 仅标记且原值不变、无冲突精确重复按工单合并、72 个原值单元格逐一保全；未知单位（`ug/mL` 未声明）→ `invalid_unit` 留空 + `unknown_unit` error 进 `needs_review`；主键冲突（同键不同值）→ 两行全部保留 + `primary_key_conflict`；`--result-contract` 缺字段必报 exit 1、字段齐全 exit 0。
- 六个故意失败用例均按预期拒绝：非法规则 exit 2、篡改输出 exit 1、缺失输入 exit 2、歧义时区拒绝、篡改 quality_report 使报告对账 exit 1、并列歧义决策 exit 2；另实测篡改产物时重放生成器拒绝打包（exit 1）、错误输入重放 exit 1。
- 附加边界实测：GB18030 中文 CSV 自动编码判定成功且中文类别无损；`run_all.sh` 一条命令完成画像→清洗→验证→报告→重放全链路。
- 相对基础 Agent 的可核验增益：授权链（工单条款→decision_id→change_id→单元格）、逐格 before→after 证据链、自动/人工显式分诊、报告数字与结果表强制对账、哈希校验一键重放、失败显式分级（completed/completed_with_warnings/completed_with_errors/failed）。平台固定案例的 A/B 对照分数以官方运行记录为准，本说明不预填任何分数。

## 依赖与复现

仅 Python ≥3.9 标准库（zoneinfo 需系统 IANA 时区数据）。无网络、无 API Key。复跑：同一输入与规则字节、同一脚本版本，输出确定性一致（固定 ID、排序与原子写入）。

## 本版（v2）相对上一版的优化

1. **SKILL.md 重写为可执行运行手册**：收紧 description；新增触发/不触发判定表；新增 P0 输入发现协议（读 `case.json`/`task.md`/契约的固定代码与缺口处理表）；给出最小可用 `rules.json` 骨架与决策块示例；明确输出格式规范（核心产物字段表、状态枚举）、`result.json` 契约映射 5 步、学术与报告规范红线 10 条、错误与边界速查矩阵（含未知单位、主键冲突、歧义时区、缺字典、契约缺字段、重放不一致等）、交付前 10 项自检清单。
2. **修复重放跨平台确定性缺陷**：`gen_replay.py` 生成的 `replay_cleaning.py` 原先用文本模式写冻结规则，在 Windows 下把 LF 换成 CRLF，导致 `rules.json` 哈希变化、`decisions.csv` 不一致、重放校验失败；改为按原始 UTF-8 字节写回（`run_all.sh` 同为字节写入）。修复后自测在本机从 30/31 变为 34/34 全过。
3. **新增真实异常示例与边界测试**：新增 `references/worked_examples.md`（未知单位、主键冲突、缺失/ND/LOD/真实 0 混排、材料或契约缺失、`result.json` 映射前后、快速排错表，含正确/错误应答对照）；`tests/selftest.py` 新增 3 项边界断言（31→34）。
4. **一致性与文档更新**：`operations.md`、`audit-and-replay.md`、`SKILL.md` 中的自测数量（34）与新增行为同步；所有数字仍由实际运行复核，不预填官方分数；`GITHUB_URL.txt` 仍为占位符，提交前须替换为公开仓库地址（否则该项 5 分按规则为 0）。
