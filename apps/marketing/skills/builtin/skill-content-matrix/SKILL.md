---
name: skill-content-matrix
description: 将一批已核验的选题卡编排成多渠道选题矩阵。用于规划哪些题目适合哪些渠道和受众。读取审核通过的卡片与渠道分配计划，按编号核对选题依据、目标读者和未决问题，输出可供编辑分工的矩阵，保留各项来源。
layer: plan
---

# 多渠道选题矩阵

以 --reviewed 提供已核验选题卡，以 --plan 明确卡片及渠道，用 --output 保存矩阵。核对每项证据、受众和未决问题。

项目内脚本为 `skills/builtin/skill-content-matrix/scripts/compose_grounded_matrix.py`。先核对脚本输入格式和所需材料，检查导出文件或实际返回值。缺少输入时明确列出待补项。保留原件，修改后复核受影响的部分。
