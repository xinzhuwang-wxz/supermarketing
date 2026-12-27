---
name: video-highlights
description: 用于从已有视频中挑选并导出可独立观看的高光片段。按用户给定的时间段或已确认的候选位置逐段剪切，检查前后语境、起止画面和音画同步。交付短片文件与可回到原视频时间轴的片段清单。
layer: produce
---

# 高光片段与时间清单

先看原片和转录。按音量找候选时用 highlight_cut.py energy --input source.mp4 --output candidates.json。逐段审核后把时间写进 segments 数组，每项给 start、end 秒数及可选 label。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/highlight_cut.py cut --input source.mp4 --segments selected.json --output highlights
```

对照 highlights.json 检查每段文件、起止和实际时长。复看语境和首尾，确认无重复。只要候选时不执行 cut。
