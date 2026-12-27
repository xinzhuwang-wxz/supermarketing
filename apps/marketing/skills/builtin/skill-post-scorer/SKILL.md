---
name: skill-post-scorer
description: 给稿件打分并提供逐项编辑建议。用于根据编辑评分 JSON 和稿件原文核对分数依据，标出需要修改的句子和具体改法。若提供已发表作品的数据，另行分析实际表现，编辑分不计入业务效果。
layer: attribute
---

# 稿件评分与编辑反馈

以标准输入提供编辑逐项评分 JSON。每项引用原文并说明改法。使用 scripts/score.py 对已发表数据单独分析，编辑分不计入业务效果。

项目内脚本为 `skills/builtin/skill-post-scorer/scripts/draft_review.py`。先核对脚本输入格式和所需材料，检查导出文件或实际返回值。缺少输入时明确列出待补项。保留原件，修改后复核受影响的部分。
