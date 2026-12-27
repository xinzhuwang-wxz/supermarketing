---
name: skill-publish-checklist
description: 发布前逐项核对账号、稿件与配图是否齐备。用于将目标平台规则、授权证据、标题正文和图片实物整理成本地检查表，标明通过项、待补材料与阻塞原因。修改后重新核对相关项目，不提交平台。
layer: publish
---

# 发布前核对单

用 --input 提供材料与规则证据。逐项核对平台、账号、标题、正文、实图、授权和来源。缺件标作待补，交付本地检查表。

项目内脚本为 `skills/builtin/skill-publish-checklist/scripts/checklist.py`。先核对脚本输入格式和所需材料，检查导出文件或实际返回值。缺少输入时明确列出待补项。保留原件，修改后复核受影响的部分。
