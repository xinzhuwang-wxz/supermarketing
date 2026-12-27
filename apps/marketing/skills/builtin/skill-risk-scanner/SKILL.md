---
name: skill-risk-scanner
description: 初审稿件风险和素材使用权。当用户要求排查敏感表述、授权缺口或素材来源时，结合原稿、复核 JSON 和素材证据，逐项列出原句、风险依据和改写建议。无法核实的问题保留给人工审阅。
layer: publish
---

# 稿件风险和素材权利初审

逐项列出原句、风险依据和改写建议。将复核 JSON 从标准输入传入，素材证据另用 scripts/asset_evidence.py 检查。待核问题保留给人工审阅。

项目内脚本为 `skills/builtin/skill-risk-scanner/scripts/draft_review.py`。先核对脚本输入格式和所需材料，检查导出文件或实际返回值。缺少输入时明确列出待补项。保留原件，修改后复核受影响的部分。
