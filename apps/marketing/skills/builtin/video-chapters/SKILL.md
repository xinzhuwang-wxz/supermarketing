---
name: video-chapters
description: 用于给录课、访谈或讲座视频制作章节导航。结合带时间码的转录和内容切换点确定每章起止，核对顺序、总时长和定位。交付章节标题、精确时间码及对应原文，便于后续编辑和观众跳转。
layer: produce
---

# 视频章节索引

转录 JSON 提供 duration_sec 和带 text 的 segments。计划为数组，每项 start 用整数秒，title 用单行标题。首章从零开始，随后严格递增。YouTube 模式至少三章，每章含末章至少十秒。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/builtin/video-chapters/scripts/export_chapters.py --transcript transcript.json --plan chapters-plan.json --platform general --output chapter-package
```

使用新的输出目录。回看每章切换点与末章，交付 chapters.txt、chapters.json 和 transcript.txt。
