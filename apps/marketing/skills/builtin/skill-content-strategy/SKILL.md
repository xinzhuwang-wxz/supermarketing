---
name: skill-content-strategy
description: 制定一段时期内的内容策略和内部审阅计划。用于明确长期主题、目标读者、渠道分工和更新频次。结合已确认的经营目标、可用素材、预算及观察周期，为各主题匹配读者问题与证据，交付列明预期指标和待确认事项的策略文档。
layer: plan
---

# 内容策略与内审计划

先核对用户确认的受众、目标、可用素材、周期、预算和观察口径。给每个主题说明读者问题、证据、渠道及其分工。缺少量化依据时保留待确认项。将计划写入本次项目的 content-strategy.md，区分预期指标和实际结果。

用户已经给定每周频次、预算、选题和指标时，可使用以下导出器。

```sh
python skills/builtin/skill-content-strategy/scripts/export_brief_plan.py --brief brief.md --requirements requirements.json --drafts drafts.json --output outputs/campaign/content-strategy.md
```

requirements.json 填写 subject、weeks、postsPerWeek、budgetCny 和按周排列的 slots 数组。每个位置要求 id、topic、metric、windowDays、dedupUnit。drafts.json 用 id 对应每篇稿件的 title、body 和 segments。按 copywriting/scripts/check_evidence.py 的格式逐段核验原始简报，片段合并应完整还原标题、换行与正文。缺乏证据时退回修订。

交付已保存的新文件。排期、通知及发布分别取得授权。
