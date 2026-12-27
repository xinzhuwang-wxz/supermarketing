---
name: skill-collab-proposal
description: 为品牌、创作者或渠道伙伴拟定合作提案。用于双方需要明确投入、交付责任与验收条件的场景。结合目标、受众、档期、报价和审批要求核对费用上限，列明资源分工、使用期限和待确认事项，由负责人审定后接洽。
layer: plan
---

# 合作提案

读取双方已确认的目标、可用资源、受众、窗口、报价和审批要求。按各方能兑现的投入设计合作形式，说明谁提供素材、谁审核、哪些渠道可以使用以及使用期限。

交付 `collab-proposal.md`。写明当前状态、合作形式、逐项交付物与责任人、排期、验收办法、费用和待确认事项。未接洽时标注单方构想。分开列固定成本、可调费用和余量，区分精确预算与上限。

有独立 JSON 约束和方案时可在营销应用目录运行 `python skills/shared/scripts/proposal_check.py --brief brief.json --plan plan.json`。预算输入用 budgetCents、budgetMode（exact 或 ceiling）和 fixedCosts，方案用 costs 数组，每项 item、cents，均以整数分计。超支时保留约定报价并提出删减方案。交给负责人决定，不代为接洽或承诺。
