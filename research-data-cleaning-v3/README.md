# research-data-cleaning (v3)

可审计的科研表格 CSV 清洗 Skill：**画像 → 决策 → 执行 → 对账 → 重放**，仅用 Python ≥3.9 标准库，无网络、无第三方包、无 API Key。

> 面向 Bohrium 北化分站赛「科研数据清洗与处理」（challenge-a0e888fa）场景，亦可用于日常科研汇总表的清洗与质量报告。所有示例为显式合成数据，不是正式案例答案。

## 快速开始

```bash
# 1) 安装：无依赖；确认 Python >= 3.9
python3 --version

# 2) 画像（只读）
python3 scripts/profile_csv.py --input assets/synthetic_input.csv \
  --output-dir work/profile --case-id synthetic-example

# 3) 编译 rules.json（可先让 draft_rules.py 生成合法草稿，再按工单/字典修正 unresolved）
python3 scripts/draft_rules.py --profile work/profile/profile.json \
  --dictionary assets/data_dictionary.template.csv --output-dir work

# 4) 一键执行 P1–P5（画像→清洗→下游伴生→校验→报告→重放并实跑；相对路径按调用 cwd 解析）
python3 scripts/run_pipeline.py --input assets/synthetic_input.csv \
  --rules assets/synthetic_rules.json --output-dir work/out --work-dir work/run --case-id synthetic-example

# 5) 自测（51 项）
python3 tests/selftest.py
```

## 文档地图

- `SKILL.md`：核心运行手册（触发判定、P0–P5、红线、错误速查、文件地图）
- `references/rules.md`：规则 JSON 完整契约（含 v3 新增 `suspected_sentinel_tokens`、`significant_figures:"preserve"`、`keys.normalize`、`most_complete`、`out_of_range_action`、`datetime_formats` 等）
- `references/operations.md`：运行契约、独立 Agent 调用与 v3 辅助脚本边界
- `references/output-formats.md`：产物字段表、状态枚举、学术规范、`result.json` 契约映射、最终答复模板
- `references/error-playbook.md`：异常矩阵与自测失败用例
- `references/worked_examples.md`：真实合成输出摘录、错误/正确答话对照
- `references/audit-and-replay.md`：画像/分诊/报告/重放细节

## 边界（不做什么）

- 默认不做任何插补；仅在明确授权时 `scripts/apply_imputation.py` 写入独立 `__imputed` 派生列（`cleaned.csv` 永不被插补）。
- 不做统计建模/假设检验/总体推断/因果/发表级绘图；图表只给字段级类型建议，不生成 SVG。
- XLSX/PDF 需先确定性抽取为 CSV；多表仅做键对齐报告（`align_tables.py`），不合并；SQLite 仅只读 schema 探查（`sqlite_catalog.py`），不写库、不执行任意 SQL。

## 测试

`python3 tests/selftest.py` → 期望 `{"checks": 51, "failed": []}` 且退出码 0。测试只使用合成资产（`assets/` 与运行时临时文件），不写源资产。

## 许可

MIT（见 `LICENSE.md`）。
