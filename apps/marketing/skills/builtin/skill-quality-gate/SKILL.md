---
name: skill-quality-gate
description: 检查稿件质量与功效表述的证据强度。用于将分类后的证据 JSON 与原句逐条对照，核实适用人群、前提限制和措辞，列出待补依据及需要改写的内容。独立复核后记录结论，稿件改动后按新版重审。
layer: publish
---

# 稿件质量与功效证据检查

将已分类的证据 JSON 由标准输入传入，逐句核对适用人群、限制和表述强度。独立复核后记录结论，有修改时按新版重审。

项目内脚本为 `skills/builtin/skill-quality-gate/scripts/check_evidence.py`。先核对脚本输入格式和所需材料，检查导出文件或实际返回值。缺少输入时明确列出待补项。保留原件，修改后复核受影响的部分。
