---
name: skill-comment-insights
description: 量化分析评论中的情绪、常见用语与读者诉求。用于了解一批评论集中讨论什么问题。读取获准使用的本地文本、JSON 或 CSV 样本，核对时间窗与去重分母，交付分类计数、高频词和脱敏例句，为后续回复或选题提供依据。
layer: attribute
---

# 评论分析与需求归纳

使用 --input 指定获准分析的本地材料，以去重后的样本为分母。核实原话、类别与时间窗，去除身份信息。

项目内脚本为 `skills/builtin/skill-comment-insights/scripts/comment_insights.py`。先核对脚本输入格式和所需材料，检查导出文件或实际返回值。缺少输入时明确列出待补项。保留原件，修改后复核受影响的部分。
