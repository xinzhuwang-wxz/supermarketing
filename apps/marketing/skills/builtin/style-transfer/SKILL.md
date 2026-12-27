---
name: style-transfer
description: 用于把已有文章按指定表达特征改写成可比较的多个版本。以原稿为事实基线，逐项核对专有名词、数字、引语和链接。分别保留各版正文、差异摘要和需要编辑确认的地方，避免改写覆盖原件。
layer: produce
---

# 文字风格改写

在 JSON 中填写 source 和 style，expectedCount 与 variants 数量一致。每版填写 body 和可选 editNote，preserve 列出须逐字保留的原句，unsupportedPhrases 列出缺依据的表达。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/builtin/style-transfer/scripts/export_variants.py --input versions.json --output outputs/星空观察/variants.md --receipt
```

对照原文逐句复核否定词、数字、承诺强度和引语，确保各版本有实际差异。保留摘要供重开核对。
