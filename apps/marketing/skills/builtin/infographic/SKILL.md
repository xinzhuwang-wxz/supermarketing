---
name: infographic
description: 用于把操作步骤、方案差异或随时间变化的指标制成信息图。输入已核实的流程节点或带来源的数据，按内容选择流程图、双栏对照图或动画图表，在本地导出 PNG 或 GIF。复核步骤关系、分项数值、单位和动画首尾。
layer: produce
---

# 信息图与动态图表

按因果关系组织流程。每步按编号、标题、说明填写，避免用箭头暗示未经核实的因果。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/builtin/infographic/scripts/flow_html.py --title "流程标题" --step "01|起点|输入说明" --step "02|结果|输出说明" --out-dir graphic
```

对比图用 scripts/comparison_html.py --data comparison.json --output comparison.png，需给标题、副标题、来源网址和日期、columns 及含 label、unit、values 的 rows。动图用 scripts/gif_chart.py 的 bar-race、count-up、progress 或 line-grow，传 --data 和 --output。逐项核对原表、单位及首尾帧，禁止用内置样例代替原数据。

## 按原文分项制图

用事件 JSON 提供 sources 和 chart。来源包含原文摘录 text 和公开地址 url。chart.source 是从零开始的来源序号，period、unit、denominator 与所选 points 的 label、value 均须能在同一句原文中核对。仅选部分项目时保留原总数。

运行 `python skills/builtin/infographic/scripts/count_chart.py --data event.json --output outputs/读者调查/分项.png`。提交实际 PNG 和原始数据，分项不符时回查原始来源。

双方案对比须将原表 columns 和 rows 放入请求正文及制图输入的 source.table，保留同名 HTML 和同名前缀的制图记录。逐项核对栏目、单位和原值。
