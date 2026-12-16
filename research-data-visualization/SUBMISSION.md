# 科研数据可视化 · 参赛说明

## 好任务：解决什么真实问题

科研图件的失败多数不在"画不出来"，而在不可投稿与不可复核：图型与数据结构错配（饼图比较无序分类、柱状图画时间序列）、截断基线、误差线不写 SD/SE/CI 定义、导出分辨率不足、字体未嵌入、中文乱码、换机器重跑得到另一张图。本 Skill 把"原始表 → 可投稿图件"做成一条留证链条：数据口径（缺失/零/删失三态分离）→ 编码选择（含不推荐理由）→ 标注（单位、n、误差线定义）→ 期刊栏宽画布与字号线宽审计 → 矢量/300 dpi 导出与灰度可辨性自检，每个视觉元素可回溯到源数据行。

## 好作品：方案怎么用

链条：**先分析→推荐（含理由）→诚实编码→强制标注→发表级导出→可复现代码**。

- 先分析后推荐 `scripts/analyze_and_recommend.py`：只观测画像变量类型/分布，按"研究问题+数据结构"决策表推荐图型，产出 `chart_recommendation.json/md`（chosen_reason + 不推荐理由 + 逐列画像）与 `recommended_spec.json` 骨架；地理purpose显式声明超出 CLI 边界。推荐是提案，须对照字典核实。
- 输入：只读 CSV 或 SQLite（单条 SELECT/WITH 查询或单表，查询文本与源哈希入溯源），加 JSON 图规范。
- 引擎：`scripts/plot.py`（依赖 matplotlib/pandas/numpy；scipy 仅用于可选 bar 95% t CI，能力探测）。**七种图型** scatter/line/bar/box/histogram/**heatmap/stacked_bar**，长/宽表显式转换，分组/分面（多图面板/组合图），删失阈值开标记，缺失行入排除台账；零值恒为观测值，对数轴遇零显式失败而非静默删除。heatmap 用原生矢量矩形+手工矢量 colorbar（绝不 imshow 内嵌位图），格内数字标注保证灰度可读；stacked_bar 零基线+部件 hatch+显式总和，拒绝负部件/误差线/删失。
- **探索性 vs 发表级双模式**：`mode=publication`（默认）强制期刊画布/字号线宽审计/300dpi/矢量/灰度证明/强制 selection_rationale；`mode=exploratory` 放宽画布字号但图注标 EXPLORATORY、绝不声称可投稿，诚实不变量仍成立。
- **强制产物**：publication 模式必须给 `purpose` + `selection_rationale`（chosen_reason + rejected）；caption 与 mapping 携带选择理由与 `encoding_explanation`（逐通道数据→视觉映射）。
- 发表级导出（`export` 块）：期刊栏宽预设 nature_single 89 mm / nature_double 183 mm / elsevier 90/140/190 mm / ieee 88.9/181.9 mm，画布按 mm 精确建模；PNG 默认 300 dpi；导出前对实际渲染的文本与线条艺术家做最小字号（默认 5 pt）/最小线宽（默认 0.25 pt）硬审计，不达标 exit 2；PDF fonttype 42 嵌入 TrueType、SVG 文本保留可编辑；每次运行附灰度亮度证明图与 Okabe–Ito 调色板最小亮度差记录。
- 可复现绑图代码 `scripts/gen_replay.py`：冻结 spec+输入哈希+图件哈希生成 `reproduce_figure.py`（同库版本下逐字节重生成图件与数据台账，`replay_report.json`）与 `run_all.sh`（推荐→绘图→复现一条命令）；拒绝打包失败/被改动的运行。
- 输出：`figure.pdf/svg/png` + `figure_grayscale.png`、`plot_data.csv`（逐行溯源）、`excluded_rows.csv`、`caption.md`（独立图注：n、排除、删失、误差线定义、刻度、画布、选择理由、编码说明、模式）、`mapping.json`（mode+选择理由+编码说明+数据→编码映射+查询/哈希+版本）、`validation.json`（结构/字体/字号/dpi/模式实测）、`result.json`（运行时按当前 output_contract 补齐）、`reproduce_figure.py`/`run_all.sh`。
- 中文字体：按 Noto/Source Han/WenQuanYi/YaHei/SimHei 候选做 FreeType 字形覆盖实测，无覆盖即非零退出，不下载字体、不假装可读。
- 最小调用示例（合成数据，示意输出非正式答案）：`assets/synthetic_measurements.csv` + `assets/plot-spec.journal.example.json`，命令见 SKILL.md。
- 适用边界：定量科研图的选择、编码、标注与发表级导出；不做统计检验本身、概念艺术/生成式图片、网页仪表盘；CLI 不支持的图型走 SKILL.md 规定的受审自定义 Matplotlib 路径，保持同等溯源与审计。

## 好效果：验证证据

- `tests/selftest.py` **25 项确定性断言全部通过**（本提交前实测；Python 3.12.4、matplotlib 3.10.9、pandas 2.3.1、numpy 2.3.2）：183 mm 画布 300 dpi 实测 2161 px、最小渲染字号 ≥5 pt、灰度证明、SVG 无嵌入位图且文本可编辑、PDF fonttype 42、**两次独立运行 PDF/SVG/PNG 逐字节一致**、mapping 携带 mode+选择理由+编码说明、**heatmap 全矢量（0 内嵌位图）**、stacked_bar 零基线、analyze-first 推荐 heatmap 含拒绝理由、**reproduce_figure 逐字节重生成 6 个产物**、exploratory 模式标注且不强制字号下限。
- 八个故意失败用例均按预期拒绝：对数轴遇零、journal+figsize 冲突、不可能字号下限、不支持图型、publication 缺 selection_rationale、heatmap 重复格、stacked 负部件、地理 purpose 声明边界（均 exit 2 或推荐 None）。
- 附加边界实测：SQLite 只读查询出图成功且查询文本入 mapping 溯源；Nature 单栏 89 mm 预设通过全部技术检查；字号审计曾真实拦截 4.5 pt 格内标注（机制有效）。
- 相对基础 Agent 的可核验增益：先分析后推荐+强制选择理由/不推荐理由、逐通道数据→视觉映射说明、可复现绑图代码（哈希校验）、探索/发表显式分模式、误差线定义/n/删失计数强制入图注、字号/线宽/dpi 为实测值、灰度打印独立证明图。平台固定案例（UCI Concrete/Iris/Wine + SQLite）的 A/B 对照分数以官方运行记录为准，本说明不预填任何分数。

## 依赖与复现

matplotlib/pandas/numpy 必装，scipy 可选；无网络、无 API Key。同一输入/规范字节与同一库版本下输出确定性一致；跨机器复现需安装同等版本与覆盖所需字形的字体，字体选择与尝试记录在 validation.json。
