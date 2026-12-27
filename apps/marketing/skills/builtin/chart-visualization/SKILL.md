---
name: chart-visualization
description: 用于将分类数据绘成柱状图，或将按时间排列的数值绘成折线图。输入二至八项同口径记录、指标、单位、统计时段和来源，本地导出 PNG 和 HTML 原值表。逐项核对标签与数值，整页指标看板用 data-report。
layer: produce
---

# 本地图表与数据表

准备 JSON，lang 为 zh 或 en，type 为 bar 或 line，nature 为 observed、internal 或 synthetic，另填 metric、unit、source 和 period。data 含 2 至 8 项，每项为 category 与 value，折线改用 time 与 value。时间递增，period 用首尾日期加两个点连接，粒度保持一致。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/builtin/chart-visualization/scripts/local_chart.py --data series.json --output chart.png
```

核对 PNG 和同名 HTML 中每个标签、数值、轴刻度、来源及合成标识。对调分项时总数可能不变，必须按类别逐项比对。无外部托管步骤。
