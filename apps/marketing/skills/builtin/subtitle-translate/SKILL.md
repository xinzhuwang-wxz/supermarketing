---
name: subtitle-translate
description: 用于将已有字幕翻译成另一种语言，或把两种语言合并在同一条时间轴。保留原字幕序号、时间码和说话顺序，核对术语、时长和行宽。交付独立译文或双语字幕，明确标出听不清或需要校对的区段。
layer: produce
---

# 字幕翻译与双语合并

用 subtitle_ops.py extract --input original.srt --output lines.txt 提取原文。每条对应一行译文，保持原序。复核说话人、专名和跨条断句。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/subtitle_ops.py merge --input original.srt --trans translations.txt --order orig-top --output bilingual.srt
```

仅保留译文时加 --trans-only。逐条核对数量、起止时点和语义。烧录用 burn 并复看实际视频。
