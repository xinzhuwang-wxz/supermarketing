---
name: skill-content-postmortem
description: 复盘单篇作品或一批作品的表现。用于查找高互动作品与普通作品在开头、选题、结构等方面的差异。按指定观察期和分母读取作品数据，单篇逐项拆解，多篇按指标排名并分组比较，交付观测结果、待验证原因与下次改稿建议。
layer: attribute
---

# 作品表现复盘

按 --input 传入单篇观测数据。多篇用 scripts/aggregate.py，固定观察窗口与分母，区分观测结果和有待验证的原因。

项目内脚本为 `skills/builtin/skill-content-postmortem/scripts/single.py`。先核对脚本输入格式和所需材料，检查导出文件或实际返回值。缺少输入时明确列出待补项。保留原件，修改后复核受影响的部分。
