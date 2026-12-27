---
name: meme-generator
description: 用于给已有图片配字，制作表情包、上下双行文字图或独立字幕条。按原图、确认过的文案和布局选择字体、描边与位置，输出带字图片。检查缩略图是否可读、文字是否挡脸，避免让配字被误认为人物原话。
layer: produce
---

# 图片配字

核对底图许可与配字指代。overlay 使用 --top 或 --bottom，top-bar 和 bottom-bar 使用 --caption。含专名时保留原大小写，选择支持所需字符的本地字体。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/meme_ops.py make --input source.png --layout bottom-bar --caption "确认后的文案" --output captioned.png
```

检查字形、换行、边距与脸部遮挡。确认配字不会被误当作图中人物的真实引语。
